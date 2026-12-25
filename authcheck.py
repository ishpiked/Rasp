import os
import sys
import unittest

sys.dont_write_bytecode = True
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
sys.path.insert(0, os.path.dirname(__file__))

KEY = "test-key-0123456789abcdef0123456789abcdef0123456789abcdef0123456789ab"
os.environ["RASP_API_KEY"] = KEY

# Fresh import.
for m in list(sys.modules):
    if m == "main" or m.startswith("sources"):
        del sys.modules[m]

from fastapi.testclient import TestClient
from main import app


def make_client():
    return TestClient(app, raise_server_exceptions=False)


class CacheAuthTests(unittest.TestCase):
    def test_authenticated_response_is_private_no_store(self):
        c = make_client()
        # /nope requires auth and returns a normal JSON 404 (no network).
        r = c.get("/nope", headers={"x-api-key": KEY})
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.headers.get("cache-control"), "private, no-store")
        cc = r.headers.get("cache-control", "")
        self.assertNotIn("s-maxage", cc)
        self.assertNotIn("stale-while-revalidate", cc)
        self.assertNotIn("public", cc)

    def test_unauthenticated_is_401_private_no_store(self):
        c = make_client()
        r = c.get("/bbc?limit=1")
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r.text.strip(), "eeh hee cheeky boy")
        self.assertEqual(r.headers.get("cache-control"), "private, no-store")

    def test_invalid_key_is_401_private_no_store(self):
        c = make_client()
        r = c.get("/bbc?limit=1", headers={"x-api-key": "wrong"})
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r.headers.get("cache-control"), "private, no-store")

    def test_repeated_identical_url_no_shared_cache_headers(self):
        c = make_client()
        url = "/nope"  # protected path, no outbound scrape
        r1 = c.get(url)  # unauthenticated
        r2 = c.get(url, headers={"x-api-key": KEY})  # authenticated
        r3 = c.get(url)  # unauthenticated again
        r4 = c.get(url, headers={"x-api-key": "wrong"})  # invalid key
        r5 = c.get(url, headers={"x-api-key": KEY})  # authenticated again
        self.assertEqual(r1.status_code, 401)
        self.assertEqual(r2.status_code, 404)
        self.assertEqual(r3.status_code, 401)
        self.assertEqual(r4.status_code, 401)
        self.assertEqual(r5.status_code, 404)
        for r in (r1, r2, r3, r4, r5):
            cc = (r.headers.get("cache-control") or "").lower()
            self.assertEqual(cc, "private, no-store")
            self.assertNotIn("public", cc)
            self.assertNotIn("s-maxage", cc)
            self.assertNotIn("stale-while-revalidate", cc)

    def test_public_paths_also_no_store(self):
        c = make_client()
        for path in ["/", "/health"]:
            r = c.get(path)
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.headers.get("cache-control"), "private, no-store")

    def test_docs_blocked_no_store(self):
        c = make_client()
        r = c.get("/docs")
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.headers.get("cache-control"), "private, no-store")


if __name__ == "__main__":
    unittest.main()
