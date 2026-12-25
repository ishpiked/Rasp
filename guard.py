import http.client
import ipaddress
import socket
import ssl
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit, urlunsplit

ALLOWED_PORTS = {80, 443}
MAX_REDIRECTS = 5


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
    # Unwrap mapped/translated IPv6 forms to their IPv4 address.
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        elif ip.sixtofour:
            ip = ip.sixtofour
        elif getattr(ip, "teredo", None):
            ip = ip.teredo[1]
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


def _resolve_public(host, port):
    # Resolve and validate ALL addresses to prevent rebinding/TOCTOU surprises.
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise UnsafeURLError(f"unresolvable host: {host}") from exc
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
    # normalize: lowercase host, drop default port, keep path/query
    netloc = host if use_port == default_port else f"{host}:{use_port}"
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


def fetch(url, headers=None, timeout=10, max_bytes=2000000, allowed_hosts=None, allow_any_public_host=False, method="GET", body=None):
    current = url
    redirects = 0
    while True:
        normalized, host, port, scheme, path = normalize_url(
            current, allowed_hosts=allowed_hosts, allow_any_public_host=allow_any_public_host
        )
        ips = _resolve_public(host, port)
        # bind/connect to a validated IP (first). All were validated.
        _family, ip, _sockaddr = ips[0]
        req_headers = {}
        if headers:
            req_headers.update(headers)
        # Preserve original Host header (include port if non-default).
        default_port = 443 if scheme == "https" else 80
        req_headers.setdefault("Host", host if port == default_port else f"{host}:{port}")
        req_headers.setdefault("Accept-Encoding", "identity")
        req_headers.setdefault("Connection", "close")
        conn = None
        try:
            if scheme == "https":
                context = ssl.create_default_context()
                conn = _HTTPSConn(ip, port, host, context, timeout)
            else:
                conn = _HTTPConn(ip, port, timeout)
            conn.request(method.upper(), path, body=body, headers=req_headers)
            resp = conn.getresponse()
            status = resp.status
            resp_headers = {k.lower(): v for k, v in resp.getheaders()}
            location = resp_headers.get("location")
            if status in (301, 302, 303, 307, 308) and location:
                try:
                    resp.read(0)
                except Exception:
                    pass
                redirects += 1
                if redirects > MAX_REDIRECTS:
                    raise UnsafeURLError("too many redirects")
                next_url = urljoin(normalized, location)
                # Validate redirect destination before connecting.
                current = next_url
                # method/body handling: for 303 or 301/302 from POST, switch to GET
                if status == 303 or (status in (301, 302) and method.upper() == "POST"):
                    method = "GET"
                    body = None
                continue
            data = resp.read(max_bytes + 1)
            if len(data) > max_bytes:
                data = data[:max_bytes]
            return _Response(status=status, headers=resp_headers, body=data, url=normalized)
        except SafeHTTPError:
            raise
        except UnsafeURLError:
            raise
        except (HTTPError, URLError):
            raise
        except (socket.timeout, TimeoutError) as exc:
            raise URLError(exc) from exc
        except (socket.gaierror, OSError, http.client.HTTPException, ssl.SSLError) as exc:
            raise URLError(exc) from exc
        finally:
            try:
                if conn is not None:
                    conn.close()
            except Exception:
                pass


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
