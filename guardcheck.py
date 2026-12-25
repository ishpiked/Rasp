import io
import os
import socket
import sys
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
        with self.assertRaises(guard.UnsafeURLError):
            guard.normalize_url("http://127.0.0.1/", allow_any_public_host=True)
        with self.assertRaises(guard.UnsafeURLError):
            guard.normalize_url("http://169.254.169.254/latest/meta-data/", allow_any_public_host=True)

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

    def __init__(self, ip, port, timeout=None, context=None, hostname=None):
        self.ip = ip
        self.port = port
        self.timeout = timeout
        self.context = context
        self.hostname = hostname
        self.requests = []
        self.closed = False
        self._response = FakeResponse()
        FakeConn.last = self

    def request(self, method, path, body=None, headers=None):
        self.requests.append((method, path, body, dict(headers or {})))

    def getresponse(self):
        return self._response

    def close(self):
        self.closed = True


class FetchTests(unittest.TestCase):
    def test_connects_to_validated_ip_preserves_host_and_sni(self):
        fake_infos = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
        conn = FakeConn("93.184.216.34", 443, hostname="example.com")
        conn._response = FakeResponse(200, {"content-type": "text/plain"}, b"hello")
        with mock.patch("guard.socket.getaddrinfo", return_value=fake_infos), \
             mock.patch("guard._HTTPSConn", return_value=conn), \
             mock.patch("guard.ssl.create_default_context", return_value=object()):
            resp = guard.fetch("https://example.com/path", headers={"User-Agent": "x"}, allow_any_public_host=True)
        self.assertEqual(resp.status, 200)
        self.assertEqual(resp.read(), b"hello")
        self.assertEqual(conn.ip, "93.184.216.34")
        self.assertEqual(conn.hostname, "example.com")
        method, path, body, headers = conn.requests[0]
        self.assertEqual(method, "GET")
        self.assertEqual(path, "/path")
        self.assertEqual(headers["Host"], "example.com")
        self.assertTrue(conn.closed)

    def test_redirect_to_private_ip_blocked(self):
        fake_infos = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 80))]
        conn = FakeConn("93.184.216.34", 80)
        conn._response = FakeResponse(302, {"location": "http://127.0.0.1/private"}, b"")
        with mock.patch("guard.socket.getaddrinfo", return_value=fake_infos), \
             mock.patch("guard._HTTPConn", return_value=conn):
            with self.assertRaises(guard.UnsafeURLError):
                guard.fetch("http://example.com/start", allow_any_public_host=True)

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
        # direct http.client connections are used; no urllib opener/proxy handler API exists in guard
        self.assertFalse(hasattr(guard, "build_opener"))
        self.assertFalse(hasattr(guard, "ProxyHandler"))


if __name__ == "__main__":
    unittest.main()
