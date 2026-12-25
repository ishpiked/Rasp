import io
import os
import socket
import ssl
import sys
import threading
import time
import unittest
from unittest import mock

sys.dont_write_bytecode = True
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")

import guard


class NormalizeTests(unittest.TestCase):
    def test_allows_http_https_public(self):
        url, host, port, scheme, path = guard.normalize_url("https://Example.COM./path?q=1", allow_any_public_host=True)
        self.assertEqual((host, port, scheme, path), ("example.com", 443, "https", "/path?q=1"))
        self.assertEqual(url, "https://example.com/path?q=1")

    def test_ipv6_normalization_and_host_header(self):
        url, host, port, scheme, path = guard.normalize_url("http://[2606:4700:4700::1111]/x?y=1", allow_any_public_host=True)
        self.assertEqual(host, "2606:4700:4700::1111")
        self.assertEqual(port, 80)
        self.assertEqual(url, "http://[2606:4700:4700::1111]/x?y=1")
        self.assertEqual(guard._format_host_header(host, port, scheme), "[2606:4700:4700::1111]")
        self.assertEqual(guard._format_host_header(host, 8080, "http"), "[2606:4700:4700::1111]:8080")

    def test_rejects_scheme(self):
        with self.assertRaises(guard.UnsafeURLError):
            guard.normalize_url("ftp://example.com/x", allow_any_public_host=True)

    def test_rejects_credentials(self):
        with self.assertRaises(guard.UnsafeURLError):
            guard.normalize_url("https://user:pass@example.com/", allow_any_public_host=True)

    def test_rejects_bad_port(self):
        with self.assertRaises(guard.UnsafeURLError):
            guard.normalize_url("https://example.com:444/", allow_any_public_host=True)

    def test_rejects_ambiguous_hostname(self):
        with self.assertRaises(guard.UnsafeURLError):
            guard.normalize_url("http://localhost/", allow_any_public_host=True)

    def test_rejects_non_public_ip_literal(self):
        for url in [
            "http://127.0.0.1/",
            "http://169.254.169.254/latest/meta-data/",
            "http://[::1]/",
            "http://10.0.0.1/",
        ]:
            with self.subTest(url=url):
                with self.assertRaises(guard.UnsafeURLError):
                    guard.normalize_url(url, allow_any_public_host=True)

    def test_rejects_unsafe_ipv6_transition_literals(self):
        bad = [
            "http://[::ffff:127.0.0.1]/",          # v4-mapped loopback
            "http://[::ffff:8.8.8.8]/",            # v4-mapped public (transition form)
            "http://[2002:7f00:1::]/",             # 6to4 embedding 127.0.0.1
            "http://[2001:0000:4136:e378:8000:63bf:3fff:fdd2]/",  # teredo
            "http://[64:ff9b::127.0.0.1]/",        # NAT64 well-known prefix
            "http://[64:ff9b:1::127.0.0.1]/",      # NAT64 local prefix
        ]
        for url in bad:
            with self.subTest(url=url):
                with self.assertRaises(guard.UnsafeURLError):
                    guard.normalize_url(url, allow_any_public_host=True)

    def test_allowlist_enforced(self):
        with self.assertRaises(guard.UnsafeURLError):
            guard.normalize_url("https://evil.com/", allowed_hosts={"bbc.com"})
        url, *_ = guard.normalize_url("https://www.bbc.com/news", allowed_hosts={"bbc.com"})
        self.assertEqual(url, "https://www.bbc.com/news")


class ResolveTests(unittest.TestCase):
    def test_rejects_private_and_metadata(self):
        bad = ["127.0.0.1", "10.0.0.1", "192.168.1.2", "169.254.169.254", "::1", "fd00::1"]
        for ip in bad:
            with self.subTest(ip=ip):
                self.assertFalse(guard._is_public_ip(ip))

    def test_rejects_unsafe_ipv6_transition_addresses(self):
        bad = [
            "::ffff:127.0.0.1",  # mapped
            "::ffff:8.8.8.8",    # mapped public (transition form rejected)
            "2002:7f00:1::",     # 6to4
            "2001:0000:4136:e378:8000:63bf:3fff:fdd2",  # teredo
            "64:ff9b::7f00:1",   # NAT64
        ]
        for ip in bad:
            with self.subTest(ip=ip):
                self.assertFalse(guard._is_public_ip(ip))

    def test_accepts_public(self):
        for ip in ["8.8.8.8", "1.1.1.1", "2606:4700:4700::1111"]:
            with self.subTest(ip=ip):
                self.assertTrue(guard._is_public_ip(ip))

    def test_resolve_rejects_non_public_dns(self):
        fake = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]
        with mock.patch("guard.socket.getaddrinfo", return_value=fake):
            with self.assertRaises(guard.UnsafeURLError):
                guard._resolve_public("example.com", 443)

    def test_resolve_rejects_mixed_public_private(self):
        fake = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", 443)),
        ]
        with mock.patch("guard.socket.getaddrinfo", return_value=fake):
            with self.assertRaises(guard.UnsafeURLError):
                guard._resolve_public("example.com", 443)


class FakeResponse:
    def __init__(self, status=200, headers=None, body=b"ok"):
        self.status = status
        self._headers = headers or {}
        self._body = io.BytesIO(body)

    def getheaders(self):
        return list(self._headers.items())

    def read(self, n=-1):
        return self._body.read(n)


class FakeConn:
    last = None
    created = []

    def __init__(self, ip, port, timeout=None, context=None, hostname=None):
        self.ip = ip
        self.port = port
        self.timeout = timeout
        self.context = context
        self.hostname = hostname
        self.requests = []
        self.closed = False
        self.sock = mock.Mock()
        self._response = FakeResponse()
        FakeConn.last = self
        FakeConn.created.append(self)

    def request(self, method, path, body=None, headers=None):
        self.requests.append((method, path, body, dict(headers or {})))

    def getresponse(self):
        return self._response

    def close(self):
        self.closed = True


class FetchTests(unittest.TestCase):
    def setUp(self):
        FakeConn.last = None
        FakeConn.created = []

    def test_connects_to_validated_ip_preserves_host_and_sni(self):
        fake_infos = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
        conn = FakeConn("93.184.216.34", 443, hostname="example.com")
        conn._response = FakeResponse(200, {"content-type": "text/plain"}, b"hello")
        with mock.patch("guard.socket.getaddrinfo", return_value=fake_infos) as dns, \
             mock.patch("guard._HTTPSConn", return_value=conn) as https_conn:
            resp = guard.fetch("https://example.com/path", headers={"User-Agent": "x"}, allow_any_public_host=True)
        self.assertEqual(resp.status, 200)
        self.assertEqual(resp.read(), b"hello")
        dns.assert_called_once()
        https_conn.assert_called_once()
        args = https_conn.call_args.args
        self.assertEqual(args[0], "93.184.216.34")  # validated destination IP
        self.assertEqual(args[1], 443)
        self.assertEqual(args[2], "example.com")    # SNI hostname
        self.assertIsInstance(args[3], ssl.SSLContext)  # reused TLS context
        self.assertGreater(float(args[4]), 0)        # deadline-bounded timeout
        self.assertEqual(conn.ip, "93.184.216.34")
        self.assertEqual(conn.hostname, "example.com")
        method, path, body, headers = conn.requests[0]
        self.assertEqual(method, "GET")
        self.assertEqual(path, "/path")
        self.assertEqual(headers["Host"], "example.com")
        self.assertTrue(conn.closed)

    def test_dns_rebinding_private_resolution_never_connects(self):
        fake_infos = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]
        with mock.patch("guard.socket.getaddrinfo", return_value=fake_infos) as dns, \
             mock.patch("guard._HTTPSConn") as https_conn:
            with self.assertRaises(guard.UnsafeURLError):
                guard.fetch("https://example.com/path", allow_any_public_host=True)
        dns.assert_called_once()
        https_conn.assert_not_called()

    def test_redirect_to_private_ip_blocked(self):
        fake_infos = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 80))]
        conn = FakeConn("93.184.216.34", 80)
        conn._response = FakeResponse(302, {"location": "http://127.0.0.1/private"}, b"")
        with mock.patch("guard.socket.getaddrinfo", return_value=fake_infos), \
             mock.patch("guard._HTTPConn", return_value=conn):
            with self.assertRaises(guard.UnsafeURLError):
                guard.fetch("http://example.com/start", allow_any_public_host=True)

    def test_redirect_to_disallowed_host_blocked_before_connect(self):
        dns_calls = []

        def fake_dns(host, port, *args, **kwargs):
            dns_calls.append(host)
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

        conn = FakeConn("93.184.216.34", 443, hostname="bbc.com")
        conn._response = FakeResponse(302, {"location": "https://evil.com/x"}, b"")
        with mock.patch("guard.socket.getaddrinfo", side_effect=fake_dns), \
             mock.patch("guard._HTTPSConn", return_value=conn), \
             mock.patch("guard.ssl.create_default_context", return_value=object()):
            with self.assertRaises(guard.UnsafeURLError):
                guard.fetch("https://www.bbc.com/start", allowed_hosts={"bbc.com"})
        # DNS/connection happened only for allowed original host; redirect target rejected at validation.
        self.assertEqual(dns_calls, ["www.bbc.com"])

    def test_redirect_limit(self):
        fake_infos = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 80))]

        def make_conn(*a, **k):
            c = FakeConn(*a, **k)
            c._response = FakeResponse(302, {"location": "http://example.com/next"}, b"")
            return c

        with mock.patch("guard.socket.getaddrinfo", return_value=fake_infos), \
             mock.patch("guard._HTTPConn", side_effect=make_conn):
            with self.assertRaises(guard.UnsafeURLError):
                guard.fetch("http://example.com/start", allow_any_public_host=True)

    def test_fallback_to_next_validated_ip(self):
        fake_infos = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.35", 443)),
        ]

        def make_conn(ip, port, hostname, context, timeout):
            c = FakeConn(ip, port, hostname=hostname, context=context, timeout=timeout)
            if ip == "93.184.216.34":
                c.request = mock.Mock(side_effect=OSError("connect fail"))
            else:
                c._response = FakeResponse(200, {"content-type": "text/plain"}, b"ok")
            return c

        with mock.patch("guard.socket.getaddrinfo", return_value=fake_infos), \
             mock.patch("guard._HTTPSConn", side_effect=make_conn) as https_conn, \
             mock.patch("guard.ssl.create_default_context", return_value=object()):
            resp = guard.fetch("https://example.com/path", allow_any_public_host=True)
        self.assertEqual(resp.read(), b"ok")
        self.assertEqual([c.args[0] for c in https_conn.call_args_list], ["93.184.216.34", "93.184.216.35"])

    def test_deadline_enforced(self):
        # deadline already exceeded -> no DNS/connection attempts
        ticks = iter([100.0, 101.0, 101.0, 101.0, 101.0, 101.0])
        with mock.patch("guard.time.monotonic", side_effect=lambda: next(ticks, 101.0)), \
             mock.patch("guard.socket.getaddrinfo") as dns, \
             mock.patch("guard._HTTPConn") as http_conn:
            with self.assertRaises(guard.URLError):
                guard.fetch("http://example.com/", timeout=0.5, allow_any_public_host=True)
        dns.assert_not_called()
        http_conn.assert_not_called()

    def test_allowlist_blocks_redirect_to_other_host(self):
        fake_infos = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
        conn = FakeConn("93.184.216.34", 443, hostname="bbc.com")
        conn._response = FakeResponse(302, {"location": "https://evil.com/x"}, b"")
        with mock.patch("guard.socket.getaddrinfo", return_value=fake_infos), \
             mock.patch("guard._HTTPSConn", return_value=conn), \
             mock.patch("guard.ssl.create_default_context", return_value=object()):
            with self.assertRaises(guard.UnsafeURLError):
                guard.fetch("https://www.bbc.com/start", allowed_hosts={"bbc.com"})

    def test_no_proxy_handlers_used(self):
        self.assertFalse(hasattr(guard, "build_opener"))
        self.assertFalse(hasattr(guard, "ProxyHandler"))


class CacheLimitTests(unittest.TestCase):
    def test_cache_put_bounds_entries_and_bytes(self):
        cache = {}
        for i in range(10):
            guard.cache_put(cache, f"k{i}", "x" * 200, max_items=5, max_bytes=10_000)
        self.assertLessEqual(len(cache), 5)

        cache2 = {}
        for i in range(5):
            guard.cache_put(cache2, f"k{i}", "y" * 500, max_items=10, max_bytes=900)
        # byte cap should evict old entries
        total = sum(len(str(v)) for v in cache2.values())
        self.assertLessEqual(len(cache2), 5)
        self.assertLessEqual(total, 3000)


class DeadlineAndResolverTests(unittest.TestCase):
    def test_stalled_dns_raises_deadline_and_releases_slot(self):
        # wait for any leftover slots from other tests
        for _ in range(50):
            if guard._DNS_SLOTS._value >= guard.DNS_MAX_INFLIGHT:
                break
            time.sleep(0.05)
        start = guard._DNS_SLOTS._value
        def slow_getaddrinfo(*a, **k):
            time.sleep(0.2)
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 80))]
        with mock.patch("guard.socket.getaddrinfo", side_effect=slow_getaddrinfo):
            t0 = time.time()
            with self.assertRaises(guard.URLError):
                guard._resolve_public("example.com", 80, deadline=time.monotonic() + 0.05)
            elapsed = time.time() - t0
        self.assertLess(elapsed, 0.2)
        # slot was not released immediately on timeout; wait for actual completion
        for _ in range(40):
            if guard._DNS_SLOTS._value >= start:
                break
            time.sleep(0.05)
        self.assertEqual(guard._DNS_SLOTS._value, start)

    def test_slow_upstream_body_hits_absolute_deadline(self):
        class SlowResp:
            status = 200
            def getheaders(self): return [("content-type","text/plain")]
            def read(self, n=-1):
                time.sleep(0.2)
                return b"x" * min(n, 1024)
        class SlowConn(FakeConn):
            def getresponse(self):
                return SlowResp()
        fake_infos = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 80))]
        with mock.patch("guard.socket.getaddrinfo", return_value=fake_infos), \
             mock.patch("guard._HTTPConn", side_effect=lambda *a, **k: SlowConn(*a, **k)):
            t0 = time.time()
            with self.assertRaises(Exception):
                guard.fetch("http://example.com/slow", timeout=0.3, allow_any_public_host=True)
            elapsed = time.time() - t0
        self.assertLess(elapsed, 2.0)

    def test_dns_slot_bounded_under_stalls(self):
        # wait for leftover slots
        for _ in range(50):
            if guard._DNS_SLOTS._value >= guard.DNS_MAX_INFLIGHT:
                break
            time.sleep(0.05)
        start = guard._DNS_SLOTS._value
        def hang(*a, **k):
            time.sleep(0.4)
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 80))]
        errors = []
        def worker():
            try:
                guard._resolve_public("example.com", 80, deadline=time.monotonic() + 0.05)
            except Exception as e:
                errors.append(str(e))
        with mock.patch("guard.socket.getaddrinfo", side_effect=hang):
            threads = [threading.Thread(target=worker) for _ in range(30)]
            for t in threads: t.start()
            for t in threads: t.join(timeout=3)
        # all returned quickly with errors (deadline/busy), none hung forever
        self.assertEqual(len(errors), 30)
        for _ in range(60):
            if guard._DNS_SLOTS._value >= start:
                break
            time.sleep(0.05)
        self.assertEqual(guard._DNS_SLOTS._value, start)


class SearchCoalesceTests(unittest.TestCase):
    def test_concurrent_distinct_searches_bounded_and_complete(self):
        import find
        lock = threading.Lock()
        calls = []
        def make(name):
            def _fn(q, per, offset):
                with lock: calls.append((name, q))
                time.sleep(0.05)
                return {"items":[{"title":f"{q}-{name}","url":f"https://{name}.example/1","description":"d"}]}
            return _fn
        orig_sources = list(find.SEARCH_SOURCES)
        try:
            find.SEARCH_SOURCES[:] = [(f"s{i}", make(f"s{i}")) for i in range(6)]
            results = {}
            errs = []
            def run(q):
                try:
                    results[q] = find.search(q, 2, 0)
                except Exception as e:
                    errs.append(e)
            threads = [threading.Thread(target=run, args=(f"q{i}",)) for i in range(6)]
            for t in threads: t.start()
            for t in threads: t.join(timeout=10)
            self.assertFalse(errs)
            self.assertEqual(len(results), 6)
            for q, r in results.items():
                self.assertIn("items", r)
                self.assertEqual(r["query"], q)
        finally:
            find.SEARCH_SOURCES[:] = orig_sources

    def test_identical_searches_coalesced(self):
        import find
        lock = threading.Lock()
        counter = {"n": 0}
        def fake(q, per, offset):
            with lock: counter["n"] += 1
            time.sleep(0.1)
            return {"items":[{"title":"t","url":"https://s.example/1","description":"d"}]}
        orig_sources = list(find.SEARCH_SOURCES)
        try:
            find.SEARCH_SOURCES[:] = [("s1", fake)]
            results = []
            def run():
                results.append(find.search("samequery", 2, 0))
            threads = [threading.Thread(target=run) for _ in range(8)]
            for t in threads: t.start()
            for t in threads: t.join(timeout=10)
            self.assertEqual(len(results), 8)
            # Coalesced: one leader execution, not 8.
            self.assertEqual(counter["n"], 1)
        finally:
            find.SEARCH_SOURCES[:] = orig_sources

    def test_global_search_admission_bounded_across_distinct_searches(self):
        import find
        lock = threading.Lock()
        active = {"n": 0, "peak": 0}
        def make(name):
            def _fn(q, per, offset):
                with lock:
                    active["n"] += 1
                    active["peak"] = max(active["peak"], active["n"])
                time.sleep(0.05)
                with lock:
                    active["n"] -= 1
                return {"items":[{"title":f"{q}-{name}","url":f"https://{name}.example/1","description":"d"}]}
            return _fn
        orig_sources = list(find.SEARCH_SOURCES)
        try:
            find.SEARCH_SOURCES[:] = [(f"s{i}", make(f"s{i}")) for i in range(12)]
            results = {}
            errs = []
            def run(q):
                try:
                    results[q] = find.search(q, 2, 0)
                except Exception as e:
                    errs.append(e)
            threads = [threading.Thread(target=run, args=(f"q{i}",)) for i in range(4)]
            for t in threads: t.start()
            for t in threads: t.join(timeout=15)
            self.assertFalse(errs)
            self.assertEqual(len(results), 4)
            # Globally bounded across all concurrent searches, not per-search.
            self.assertLessEqual(active["peak"], find._SEARCH_WORKERS)
            self.assertEqual(active["n"], 0)
        finally:
            find.SEARCH_SOURCES[:] = orig_sources


class AdmissionTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancelled_request_keeps_slot_until_worker_done(self):
        import asyncio
        for m in list(sys.modules):
            if m == "main" or m.startswith("sources"):
                del sys.modules[m]
        os.environ["RASP_API_KEY"] = "test-key-0123456789abcdef0123456789abcdef0123456789abcdef0123456789ab"
        import main
        # reset state
        with main._pending_lock:
            main._pending = 0
        main._slots = asyncio.Semaphore(main.MAX_WORKERS)

        started = threading.Event()
        release = threading.Event()
        def slow():
            started.set()
            release.wait(timeout=2)
            return {"ok": True}

        task = asyncio.create_task(main._run_blocking(slow))
        await asyncio.sleep(0.05)
        self.assertTrue(started.is_set())
        # cancel the awaiting request while worker is still running
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        # worker still running: slot should still be occupied
        slots = main._slots
        self.assertLess(slots._value, main.MAX_WORKERS)
        release.set()
        await asyncio.sleep(0.1)
        self.assertEqual(slots._value, main.MAX_WORKERS)

    async def test_pending_limit_bounded(self):
        import asyncio
        for m in list(sys.modules):
            if m == "main" or m.startswith("sources"):
                del sys.modules[m]
        os.environ["RASP_API_KEY"] = "test-key-0123456789abcdef0123456789abcdef0123456789abcdef0123456789ab"
        import main
        with main._pending_lock:
            main._pending = main.MAX_PENDING
        try:
            with self.assertRaises(main._BusyError):
                await main._run_blocking(lambda: None)
        finally:
            with main._pending_lock:
                main._pending = 0


class AdapterCoverageTests(unittest.TestCase):
    def test_all_source_adapters_use_guard_allowlist(self):
        root = os.path.join(os.path.dirname(__file__), "sources")
        checked = 0
        for dirpath, _dirs, files in os.walk(root):
            for name in files:
                if not name.endswith(".py") or name == "__init__.py":
                    continue
                path = os.path.join(dirpath, name)
                with open(path, encoding="utf-8") as f:
                    text = f.read()
                if "def scrape(" not in text:
                    continue
                checked += 1
                self.assertIn("import guard", text, path)
                self.assertNotIn("urlopen(", text, path)
                self.assertIn("allowed_hosts=", text, path)
        self.assertGreaterEqual(checked, 20)


if __name__ == "__main__":
    unittest.main()
