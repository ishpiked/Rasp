import json
from threading import Lock
from time import time
from urllib.parse import urlparse, quote_plus
import guard

BASE = "https://search.worldbank.org/api/v2/news"
TIMEOUT = 10
CACHE_TTL = 300
HEADERS = {"User-Agent": "rasp/1.0", "Accept": "application/json"}
_CACHE = {}
_LOCK = Lock()


def _clean(url):
    url = (url or "").strip() or "https://www.worldbank.org/en/news/all"
    p = urlparse(url)
    host = (p.hostname or "").lower()
    if p.scheme not in ("http", "https") or not (host == "worldbank.org" or host.endswith(".worldbank.org")):
        raise ValueError("link must be a worldbank.org URL")
    return url


def _title(v):
    if isinstance(v, dict):
        v = v.get("cdata!") or v.get("cdata") or v.get("#text") or ""
    return " ".join(str(v or "").split()).strip()


def scrape(link=None, query=None, limit=10, offset=0, topic=None):
    source = _clean(link)
    needle = " ".join((query or "").lower().split())
    try:
        limit = max(1, min(int(limit), 20))
    except Exception:
        limit = 10
    try:
        offset = max(0, int(offset))
    except Exception:
        offset = 0
    key = (source, needle, limit, offset)
    now = time()
    with _LOCK:
        c = _CACHE.get(key)
        if c and now - c[0] < CACHE_TTL:
            return c[1]

    rows = max(1, min(limit + offset + 5, 50))
    url = BASE + "?format=json&rows=" + str(rows) + "&fl=display_title,title,url,lnchdt,lang_exact"
    if needle:
        url += "&qterm=" + quote_plus(needle)
    data = guard.fetch_json(url, headers=HEADERS, timeout=TIMEOUT, max_bytes=2000000, allowed_hosts={"worldbank.org"})
    docs = data.get("documents", {}) if isinstance(data, dict) else {}
    items = []
    if isinstance(docs, dict):
        for k, v in docs.items():
            if k == "facets" or not isinstance(v, dict):
                continue
            title = _title(v.get("display_title")) or _title(v.get("title"))
            link_url = (v.get("url") or "").strip()
            if link_url.startswith("http://"):
                link_url = "https://" + link_url[len("http://"):]
            date = (v.get("lnchdt") or "").strip()
            if not title or not link_url:
                continue
            if needle and needle not in title.lower() and needle not in link_url.lower():
                continue
            items.append({"title": title, "url": link_url, "date": date})
    page = items[offset:offset + limit]
    out = {"source": source, "query": query or "", "limit": limit, "offset": offset, "count": len(page), "items": page}
    with _LOCK:
        guard.cache_put(_CACHE, key, (now, out), 256)
    return out
