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


def test_endpoint_specific_length_limits():
    reset_limits()
    def fake_search(term, limit, offset):
        return {"query": term, "limit": limit, "offset": offset, "count": 0, "sources": [], "items": []}
    def fake_link(url):
        return {"url": url, "title": "ok", "items": []}
    orig_s = main.find.search
    orig_l = main.find.link
    main.find.search = fake_search
    main.find.link = fake_link
    try:
        c = make_client()
        # search query allows >256 but <=500
        q300 = "a" * 300
        r = c.get("/search=" + q300, headers=auth())
        assert r.status_code == 200
        # query over 500 rejected
        r = c.get("/search=" + ("a" * 501), headers=auth())
        assert r.status_code == 400
        # link allows >256 but <=2048
        long_link = "https://example.com/" + ("b" * 300)
        r = c.get("/link", params={"link": long_link}, headers=auth())
        assert r.status_code == 200
        # link over 2048 rejected
        r = c.get("/link", params={"link": "https://example.com/" + ("b" * 2100)}, headers=auth())
        assert r.status_code == 400
    finally:
        main.find.search = orig_s
        main.find.link = orig_l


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
    # conflicting duplicate embedded params
    r = c.get("/search=ok&limit=1&limit=2", headers=auth())
    assert r.status_code == 400
    r = c.get("/search=ok&offset=0&offset=1", headers=auth())
    assert r.status_code == 400
    # search/query conflict in embedded params
    r = c.get("/search=ok&query=other", headers=auth())
    assert r.status_code == 400
    # same-value duplicates are allowed (mock search so no real work)
    orig = main.find.search
    main.find.search = lambda *a, **k: {"query": a[0] if a else "", "limit": 1, "offset": 0, "count": 0, "sources": [], "items": []}
    try:
        r = c.get("/search=ok&limit=1&limit=1", headers=auth())
        assert r.status_code == 200
    finally:
        main.find.search = orig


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


def test_hn_source_validation():
    reset_limits()
    assert "hn" in main._ROUTES
    c = make_client()
    # non-hn link host rejected by the dedicated hn adapter
    r = c.get("/hn?link=https://example.com/", headers=auth())
    assert r.status_code == 400
    r = c.get("/hn", params={"link": "ftp://example.com/"}, headers=auth())
    assert r.status_code == 400


def test_new_tech_source_validation():
    reset_limits()
    c = make_client()
    for name in ("theverge", "theregister", "techradar", "phoronix", "androidauthority", "tomshardware"):
        assert name in main._ROUTES
        r = c.get(f"/{name}?link=https://example.com/", headers=auth())
        assert r.status_code == 400, (name, r.status_code)
        r = c.get(f"/{name}", params={"link": "ftp://example.com/"}, headers=auth())
        assert r.status_code == 400, (name, r.status_code)


def test_new_science_source_validation():
    reset_limits()
    c = make_client()
    for name in ("sciencedaily", "phys", "nasa", "quanta"):
        assert name in main._ROUTES
        r = c.get(f"/{name}?link=https://example.com/", headers=auth())
        assert r.status_code == 400, (name, r.status_code)
        r = c.get(f"/{name}", params={"link": "ftp://example.com/"}, headers=auth())
        assert r.status_code == 400, (name, r.status_code)


def test_new_bulk_source_validation():
    reset_limits()
    c = make_client()
    for removed in ("eurekalert", "coindesk", "imf", "reliefweb", "unocha", "firstpost", "fred"):
        assert removed not in main._ROUTES
    names = (
        "thehackernews", "securityweek", "krebs", "conversation", "thehill",
        "newshour", "msf", "cointelegraph", "medicalxpress", "yahoosports",
        "worldbank", "owid", "fed", "boe", "who", "geonames",
        "usgs", "arxiv", "medlineplus", "cisa", "bleepingcomputer", "arstechnica", "mitnews", "skysports", "wiktionary", "gutenberg",
    )
    for name in names:
        assert name in main._ROUTES
        r = c.get(f"/{name}?link=https://example.com/", headers=auth())
        assert r.status_code == 400, (name, r.status_code)
        r = c.get(f"/{name}", params={"link": "ftp://example.com/"}, headers=auth())
        assert r.status_code == 400, (name, r.status_code)


def test_no_sensitive_leakage_on_exceptions():
    reset_limits()
    sensitive = "SECRET_TOKEN=abc123 /home/unkno/.env 10.0.0.5 169.254.169.254 Traceback"
    def boom(*a, **k):
        raise RuntimeError(sensitive)
    orig = main.find.search
    main.find.search = boom
    try:
        c = make_client()
        r = c.get("/search=trigger", headers=auth())
        assert r.status_code == 502
        body = r.text
        assert "SECRET_TOKEN" not in body
        assert "/home/unkno" not in body
        assert "10.0.0.5" not in body
        assert "169.254.169.254" not in body
        assert "Traceback" not in body
        assert body == main.BLOCKED_TEXT
    finally:
        main.find.search = orig


def test_upstream_failure_sanitized():
    reset_limits()
    from urllib.error import URLError, HTTPError
    cases = [
        URLError("tcp connect to 10.0.0.1:8080 failed /etc/passwd"),
        HTTPError("http://internal.local/x", 503, "secret-backend", hdrs=None, fp=None),
    ]
    orig = main.find.search
    try:
        c = make_client()
        for exc in cases:
            def boom(*a, _exc=exc, **k):
                raise _exc
            main.find.search = boom
            r = c.get("/search=trigger", headers=auth())
            assert r.status_code == 200
            body = r.text
            assert "10.0.0.1" not in body
            assert "internal.local" not in body
            assert "secret" not in body.lower() or body == main.BLOCKED_TEXT
            assert "Traceback" not in body
            assert body == main.BLOCKED_TEXT
    finally:
        main.find.search = orig


def test_unexpected_handler_exception_sanitized():
    reset_limits()
    # Force an unexpected exception from inside handler path
    orig = main._client_ip
    def boom(request):
        raise RuntimeError("env RASP_API_KEY=leak /srv/app")
    main._client_ip = boom
    try:
        c = make_client()
        r = c.get("/search=ok", headers=auth())
        assert r.status_code == 500
        body = r.text
        assert "RASP_API_KEY" not in body
        assert "/srv/app" not in body
        assert "Traceback" not in body
        assert body == main.BLOCKED_TEXT
        assert r.headers.get("cache-control") == "private, no-store"
    finally:
        main._client_ip = orig


def main_test():
    tests = [
        test_valid_search_unicode,
        test_valid_link_and_params,
        test_rejects_oversized_and_malformed_before_work,
        test_rejects_control_chars_and_bad_encoding,
        test_numeric_bounds,
        test_endpoint_specific_length_limits,
        test_unknown_source_404_and_existing_routes_preserved,
        test_embedded_path_params_validated,
        test_hn_source_validation,
        test_new_tech_source_validation,
        test_new_science_source_validation,
        test_new_bulk_source_validation,
        test_fuzz_malformed_inputs_rejected_before_work,
        test_no_sensitive_leakage_on_exceptions,
        test_upstream_failure_sanitized,
        test_unexpected_handler_exception_sanitized,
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
