import http.client
import ipaddress
import socket
import ssl
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit, urlunsplit

ALLOWED_PORTS = {80, 443}
MAX_REDIRECTS = 5
_TLS_CONTEXT = ssl.create_default_context()
DNS_MAX_INFLIGHT = 16
_DNS_SLOTS = threading.Semaphore(DNS_MAX_INFLIGHT)
_DNS_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="rasp-dns")


class UnsafeURLError(ValueError):
    pass


def _split_host_port(netloc):
    # returns (host, port_or_None). Raises on malformed.
    if not netloc:
        raise UnsafeURLError("missing host")
    if "@" in netloc:
        # reject embedded credentials
        raise UnsafeURLError("embedded credentials are not allowed")
    # IPv6 literal: [::1]:80
    if netloc.startswith("["):
        end = netloc.find("]")
        if end == -1:
            raise UnsafeURLError("malformed IPv6 host")
        host = netloc[1:end]
        rest = netloc[end + 1 :]
        if rest == "":
            return host.lower(), None
        if not rest.startswith(":"):
            raise UnsafeURLError("malformed host")
        port_s = rest[1:]
        if not port_s.isdigit():
            raise UnsafeURLError("invalid port")
        return host.lower(), int(port_s)
    # reject ambiguous forms like host:port:port or bare IPv6 without brackets
    if netloc.count(":") > 1:
        raise UnsafeURLError("ambiguous host")
    if ":" in netloc:
        host, port_s = netloc.rsplit(":", 1)
        if not port_s.isdigit():
            raise UnsafeURLError("invalid port")
        if not host:
            raise UnsafeURLError("missing host")
        return host.lower().rstrip("."), int(port_s)
    return netloc.lower().rstrip("."), None


def _is_public_ip(ip_str):
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    # Reject unsafe IPv6 transition/translation addresses.
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped or ip.sixtofour or (getattr(ip, "teredo", None) is not None):
            return False
        # NAT64 / translation / well-known prefix ranges that can target internal IPv4.
        nat64_prefixes = [
            ipaddress.ip_network("64:ff9b::/96"),
            ipaddress.ip_network("64:ff9b:1::/48"),
            ipaddress.ip_network("2001::/32"),  # Teredo
            ipaddress.ip_network("2002::/16"),  # 6to4
        ]
        if any(ip in net for net in nat64_prefixes):
            return False
        # IPv4-compatible (deprecated) addresses.
        v4compat = getattr(ip, "ipv4_compatible", None)
        if v4compat:
            return False
    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        return False
    if not ip.is_global:
        return False
    # Explicit deny for common metadata endpoints (defense in depth).
    if str(ip) in {"169.254.169.254", "169.254.170.2", "100.100.100.200"}:
        return False
    return True


def _resolve_public(host, port, deadline=None):
    # Resolve and validate ALL addresses to prevent rebinding/TOCTOU surprises.
    remaining = _remaining(deadline) if deadline is not None else 5.0
    acquired = _DNS_SLOTS.acquire(timeout=max(0.05, min(remaining, 0.5)))
    if not acquired:
        raise URLError("dns resolver busy")
    fut = _DNS_EXECUTOR.submit(socket.getaddrinfo, host, port, 0, socket.SOCK_STREAM)

    def _release_slot(_f=None):
        try:
            _DNS_SLOTS.release()
        except Exception:
            pass

    try:
        remaining = _remaining(deadline) if deadline is not None else 5.0
        infos = fut.result(timeout=max(0.1, min(remaining, 5.0)))
    except FutureTimeout as exc:
        # Keep slot occupied until the actual DNS lookup completes.
        fut.add_done_callback(_release_slot)
        raise URLError(f"dns deadline exceeded: {host}") from exc
    except socket.gaierror as exc:
        _release_slot()
        raise UnsafeURLError(f"unresolvable host: {host}") from exc
    except Exception as exc:
        _release_slot()
        raise URLError(exc) from exc
    else:
        _release_slot()

    if not infos:
        raise UnsafeURLError(f"unresolvable host: {host}")
    ips = []
    seen = set()
    for family, _type, _proto, _canon, sockaddr in infos:
        ip = sockaddr[0]
        if ip in seen:
            continue
        seen.add(ip)
        if not _is_public_ip(ip):
            raise UnsafeURLError("non-public destination")
        ips.append((family, ip, sockaddr))
    return ips


def normalize_url(url, allowed_hosts=None, allow_any_public_host=False):
    if not isinstance(url, str) or not url.strip():
        raise UnsafeURLError("missing url")
    raw = url.strip()
    parts = urlsplit(raw)
    scheme = (parts.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise UnsafeURLError("unsupported URL scheme")
    if not parts.netloc:
        raise UnsafeURLError("missing host")
    if parts.username or parts.password:
        raise UnsafeURLError("embedded credentials are not allowed")
    host, port = _split_host_port(parts.netloc)
    if not host:
        raise UnsafeURLError("missing host")
    # Reject ambiguous local/single-label hostnames for public fetches.
    if allow_any_public_host:
        if "." not in host and not _looks_like_ip_literal(host):
            raise UnsafeURLError("ambiguous hostname")
    # Always reject non-public IP literals.
    if _looks_like_ip_literal(host) and not _is_public_ip(host):
        raise UnsafeURLError("non-public destination")
    default_port = 443 if scheme == "https" else 80
    use_port = port if port is not None else default_port
    if use_port not in ALLOWED_PORTS:
        raise UnsafeURLError("unauthorized port")
    if allowed_hosts is not None and not _host_allowed(host, allowed_hosts):
        raise UnsafeURLError("host not allowed")
    # Normalize: lowercase host, bracket IPv6 literals, drop default port.
    host_part = f"[{host}]" if ":" in host else host
    netloc = host_part if use_port == default_port else f"{host_part}:{use_port}"
    path = parts.path or "/"
    # strip fragment
    normalized = urlunsplit((scheme, netloc, path, parts.query, ""))
    return normalized, host, use_port, scheme, path + (f"?{parts.query}" if parts.query else "")


def _looks_like_ip_literal(host):
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def _host_allowed(host, allowed_hosts):
    host = (host or "").lower().rstrip(".")
    for allowed in allowed_hosts:
        a = allowed.lower().rstrip(".")
        if host == a or host.endswith("." + a):
            return True
    return False


def _format_host_header(host, port, scheme):
    default_port = 443 if scheme == "https" else 80
    host_part = f"[{host}]" if ":" in host else host
    if port == default_port:
        return host_part
    return f"{host_part}:{port}"


class _Response:
    def __init__(self, status, headers, body, url):
        self.status = status
        self.headers = headers
        self._body = body
        self.url = url

    def read(self, n=-1):
        if n is None or n < 0:
            return self._body
        return self._body[:n]

    def getheader(self, name, default=None):
        return self.headers.get(name, self.headers.get(name.lower(), default))


class _HTTPSConn(http.client.HTTPSConnection):
    def __init__(self, ip, port, hostname, context, timeout):
        super().__init__(ip, port, timeout=timeout, context=context)
        self._hostname = hostname
        self._ip = ip

    def connect(self):
        # Connect to validated IP, but verify cert / SNI against original hostname.
        sock = socket.create_connection((self._ip, self.port), self.timeout, self.source_address)
        if self._tunnel_host:
            self.sock = sock
            self._tunnel()
            sock = self.sock
        self.sock = self._context.wrap_socket(sock, server_hostname=self._hostname)


class _HTTPConn(http.client.HTTPConnection):
    def __init__(self, ip, port, timeout):
        super().__init__(ip, port, timeout=timeout)
        self._ip = ip

    def connect(self):
        self.sock = socket.create_connection((self._ip, self.port), self.timeout, self.source_address)


MAX_IP_FALLBACKS = 3


def _remaining(deadline):
    left = deadline - time.monotonic()
    if left <= 0:
        raise URLError("request deadline exceeded")
    return left


def _entry_bytes(value):
    try:
        import json as _json
        return len(_json.dumps(value, default=str, ensure_ascii=False).encode("utf-8", "ignore"))
    except Exception:
        try:
            return len(str(value))
        except Exception:
            return 0


def cache_put(cache, key, value, max_items=256, max_bytes=2000000):
    cache[key] = value
    while len(cache) > max_items:
        try:
            oldest = next(iter(cache))
        except StopIteration:
            break
        cache.pop(oldest, None)
    if max_bytes and max_bytes > 0 and len(cache) > 1:
        total = 0
        keys = list(cache.keys())
        sizes = {}
        for k in keys:
            sizes[k] = _entry_bytes(cache[k])
            total += sizes[k]
        for k in keys:
            if total <= max_bytes or len(cache) <= 1:
                break
            if k not in cache:
                continue
            total -= sizes.pop(k, 0)
            cache.pop(k, None)


def fetch(url, headers=None, timeout=10, max_bytes=2000000, allowed_hosts=None, allow_any_public_host=False, method="GET", body=None):
    current = url
    redirects = 0
    deadline = time.monotonic() + float(timeout)
    while True:
        _remaining(deadline)
        normalized, host, port, scheme, path = normalize_url(
            current, allowed_hosts=allowed_hosts, allow_any_public_host=allow_any_public_host
        )
        ips = _resolve_public(host, port, deadline)
        req_headers = {}
        if headers:
            req_headers.update(headers)
        # Preserve original Host header (include port if non-default, bracket IPv6).
        req_headers.setdefault("Host", _format_host_header(host, port, scheme))
        req_headers.setdefault("Accept-Encoding", "identity")
        req_headers.setdefault("Connection", "close")

        last_err = None
        response = None
        for _family, ip, _sockaddr in ips[:MAX_IP_FALLBACKS]:
            remaining = _remaining(deadline)
            conn = None
            try:
                if scheme == "https":
                    conn = _HTTPSConn(ip, port, host, _TLS_CONTEXT, remaining)
                else:
                    conn = _HTTPConn(ip, port, remaining)
                conn.timeout = _remaining(deadline)
                conn.request(method.upper(), path, body=body, headers=req_headers)
                try:
                    if conn.sock:
                        conn.sock.settimeout(_remaining(deadline))
                except Exception:
                    pass
                resp = conn.getresponse()
                status = resp.status
                resp_headers = {k.lower(): v for k, v in resp.getheaders()}
                location = resp_headers.get("location")
                if status in (301, 302, 303, 307, 308) and location:
                    try:
                        resp.read(0)
                    except Exception:
                        pass
                    response = ("redirect", status, resp_headers, location, normalized, method, body)
                else:
                    # Enforce absolute remaining deadline for body read (not inactivity-only).
                    chunks = []
                    total = 0
                    limit = max_bytes + 1
                    while total < limit:
                        remaining = _remaining(deadline)
                        try:
                            conn.sock.settimeout(min(remaining, 5.0))
                        except Exception:
                            pass
                        chunk = resp.read(min(65536, limit - total))
                        if not chunk:
                            break
                        chunks.append(chunk)
                        total += len(chunk)
                    data = b"".join(chunks)
                    if len(data) > max_bytes:
                        data = data[:max_bytes]
                    response = ("ok", status, resp_headers, data, normalized)
                break
            except (SafeHTTPError, UnsafeURLError, HTTPError, URLError, ValueError):
                raise
            except (socket.timeout, TimeoutError) as exc:
                last_err = URLError(exc)
                # timeout means deadline likely hit or this IP too slow; don't try more if no budget
                if deadline - time.monotonic() <= 0:
                    raise last_err from exc
                continue
            except (socket.gaierror, OSError, http.client.HTTPException, ssl.SSLError) as exc:
                last_err = URLError(exc)
                continue
            finally:
                try:
                    if conn is not None:
                        conn.close()
                except Exception:
                    pass

        if response is None:
            if last_err is not None:
                raise last_err
            raise URLError("connection failed")

        if response[0] == "redirect":
            _kind, status, _resp_headers, location, normalized, method, body = response
            redirects += 1
            if redirects > MAX_REDIRECTS:
                raise UnsafeURLError("too many redirects")
            next_url = urljoin(normalized, location)
            # Validate redirect destination before connecting.
            current = next_url
            if status == 303 or (status in (301, 302) and method.upper() == "POST"):
                method = "GET"
                body = None
            continue

        _kind, status, resp_headers, data, normalized = response
        return _Response(status=status, headers=resp_headers, body=data, url=normalized)


def fetch_text(url, headers=None, timeout=10, max_bytes=2000000, allowed_hosts=None, allow_any_public_host=False, encoding="utf-8"):
    resp = fetch(url, headers=headers, timeout=timeout, max_bytes=max_bytes, allowed_hosts=allowed_hosts, allow_any_public_host=allow_any_public_host)
    if resp.status >= 400:
        raise SafeHTTPError(resp.url, resp.status)
    return resp.read().decode(encoding, "ignore")


def fetch_json(url, headers=None, timeout=10, max_bytes=2000000, allowed_hosts=None, allow_any_public_host=False):
    import json as _json
    text = fetch_text(url, headers=headers, timeout=timeout, max_bytes=max_bytes, allowed_hosts=allowed_hosts, allow_any_public_host=allow_any_public_host)
    return _json.loads(text)


class SafeHTTPError(HTTPError):
    def __init__(self, url, code, msg=None):
        super().__init__(url, code, msg or f"HTTP {code}", hdrs=None, fp=None)
