import os
import sys
import threading

os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.dont_write_bytecode = True

# Ensure test key before import.
os.environ["RASP_API_KEY"] = "test-key-0123456789abcdef0123456789abcdef0123456789abcdef0123456789ab"
for m in list(sys.modules):
    if m == "main" or m.startswith("sources") or m == "find":
        del sys.modules[m]

from fastapi.testclient import TestClient
import main


def make_client():
    return TestClient(main.app, raise_server_exceptions=False)


def auth():
    return {"x-api-key": os.environ["RASP_API_KEY"]}


def reset_limits():
    with main._rate_lock:
        main._rate.clear()
    with main._pending_lock:
        main._pending = 0


def test_valid_search_unicode():
    reset_limits()
    called = {}
    def fake_search(term, limit, offset):
        called["term"] = term
        return {"query": term, "limit": limit, "offset": offset, "count": 0, "sources": [], "items": []}
    orig = main.find.search
    main.find.search = fake_search
    try:
        c = make_client()
        r = c.get("/search=भारत%20news", headers=auth())
        assert r.status_code == 200
        body = r.json()
        assert body["query"] == "भारत news"
        assert body["limit"] == 10
        assert "latency_ms" in body
        assert r.headers.get("cache-control") == "private, no-store"
    finally:
        main.find.search = orig


def test_valid_link_and_params():
    reset_limits()
    def fake_link(url):
        return {"url": url, "title": "ok", "items": []}
    orig = main.find.link
    main.find.link = fake_link
    try:
        c = make_client()
        r = c.get("/link=https://example.com/path", headers=auth())
        assert r.status_code == 200
        assert r.json()["url"].startswith("https://example.com/path")
        r2 = c.get("/link", params={"link": "https://example.com/path?a=1&b=2"}, headers=auth())
        assert r2.status_code == 200
        assert "example.com" in r2.json()["url"]
    finally:
        main.find.link = orig


def test_rejects_oversized_and_malformed_before_work():
    reset_limits()
    called = {"n": 0}
    def boom(*a, **k):
        called["n"] += 1
        raise AssertionError("work should not run")
    orig = main._run_blocking
    main._run_blocking = boom
    try:
        c = make_client()
        cases = [
            "/search=" + ("a" * 600),
            "/link=" + ("https://example.com/" + "a" * 3000),
            "/search=ok?limit=101",
            "/search=ok?offset=-1",
            "/search=ok?limit=1&limit=2",
            "/search=ok?query=a&search=b",
            "/search=ok?foo=1",
            "/search=ok?limit=abc",
            "/search=ok%ZZbad",
            "/search=ok%2",
            "/search=hello%00world",
        ]
        for path in cases:
            r = c.get(path, headers=auth())
            assert r.status_code == 400, (path, r.status_code, r.text)
            assert r.headers.get("cache-control") == "private, no-store"
        assert called["n"] == 0
    finally:
        main._run_blocking = orig


def test_rejects_control_chars_and_bad_encoding():
    reset_limits()
    c = make_client()
    # control char in query param value
    r = c.get("/search=ok", params={"query": "ok\x01bad"}, headers=auth())
    assert r.status_code == 400
    # malformed utf-8 percent encoding (same client, second request)
    r = c.get("/search=%ff%fe", headers=auth())
    assert r.status_code == 400
    # malformed percent encoding in query string
    r = c.get("/search=ok?query=%zz", headers=auth())
    assert r.status_code == 400


def test_numeric_bounds():
    reset_limits()
    def fake_search(term, limit, offset):
        return {"query": term, "limit": limit, "offset": offset, "count": 0, "sources": [], "items": []}
    orig = main.find.search
    main.find.search = fake_search
    try:
        c = make_client()
        ok = c.get("/search=test?limit=1&offset=0", headers=auth())
        assert ok.status_code == 200
        assert ok.json()["limit"] == 1
        assert ok.json()["offset"] == 0
        ok2 = c.get("/search=test?limit=100&offset=1000", headers=auth())
        assert ok2.status_code == 200
        bad = ["/search=test?limit=0", "/search=test?limit=101", "/search=test?offset=-1", "/search=test?offset=1001", "/search=test?limit=1.5"]
        for path in bad:
            r = c.get(path, headers=auth())
            assert r.status_code == 400, path
    finally:
        main.find.search = orig


def test_unknown_source_404_and_existing_routes_preserved():
    reset_limits()
    c = make_client()
    r = c.get("/nope", headers=auth())
    assert r.status_code == 404
    # health still works
    r2 = c.get("/health")
    assert r2.status_code == 200
    assert r2.json()["message"] == "ok"


def test_embedded_path_params_validated():
    reset_limits()
    c = make_client()
    # unsupported embedded param
    r = c.get("/search=ok&foo=1", headers=auth())
    assert r.status_code == 400
    # malformed embedded limit
    r = c.get("/search=ok&limit=abc", headers=auth())
    assert r.status_code == 400
    # bad encoding in embedded param
    r = c.get("/search=ok&limit=1%ZZ", headers=auth())
    assert r.status_code == 400


def test_fuzz_malformed_inputs_rejected_before_work():
    reset_limits()
    called = {"n": 0}
    def boom(*a, **k):
        called["n"] += 1
        raise AssertionError("work should not run")
    orig = main._run_blocking
    main._run_blocking = boom
    try:
        c = make_client()
        bad_paths = [
            "/search=%00",
            "/search=%0d%0a",
            "/search=" + ("x" * 501),
            "/link=" + ("u" * 3000),
            "/search=ok&limit=",
            "/search=ok&offset=99999999999999999999",
            "/search=ok&limit=-1",
            "/search=ok&limit=1&offset=1&extra=1",
            "/%2e%2e/search=ok",  # odd but still valid as path chars; may 404 or 400 depending; ensure no work
        ]
        for p in bad_paths:
            r = c.get(p, headers=auth())
            assert r.status_code in (400, 404), (p, r.status_code)
        # fuzz query params / malformed values
        bad_queries = [
            ("/search=ok", {"limit": "999999999999999999999"}),
            ("/search=ok", {"offset": "999999999999999999999"}),
            ("/search=ok", {"limit": "1;drop"}),
            ("/search=ok", {"offset": "1 2"}),
            ("/search=ok", {"filter": "x" * 101}),
            ("/search=ok", {"query": "x" * 501}),
            ("/search=ok", {"link": "https://example.com/" + ("a" * 3000)}),
            ("/search=ok", {"unknown": "1"}),
        ]
        for path, params in bad_queries:
            r = c.get(path, params=params, headers=auth())
            assert r.status_code == 400, (path, params, r.status_code)
        assert called["n"] == 0
    finally:
        main._run_blocking = orig


def main_test():
    tests = [
        test_valid_search_unicode,
        test_valid_link_and_params,
        test_rejects_oversized_and_malformed_before_work,
        test_rejects_control_chars_and_bad_encoding,
        test_numeric_bounds,
        test_unknown_source_404_and_existing_routes_preserved,
        test_embedded_path_params_validated,
        test_fuzz_malformed_inputs_rejected_before_work,
    ]
    failed = 0
    for t in tests:
        try:
            t()
            print("OK", t.__name__)
        except Exception:
            failed += 1
            print("FAIL", t.__name__)
            import traceback
            traceback.print_exc()
    print(f"{len(tests)-failed}/{len(tests)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main_test())
