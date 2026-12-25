from threading import Lock
from time import time
from urllib.parse import urlparse
import guard

BASE = "https://hacker-news.firebaseio.com"
TIMEOUT = 8
CACHE_TTL = 300
HEADERS = {"User-Agent": "rasp/1.0", "Accept": "application/json"}
_CACHE = {}
_LOCK = Lock()


def _clean(url):
    url = (url or "").strip() or BASE
    p = urlparse(url)
    host = (p.hostname or "").lower()
    if p.scheme not in ("http", "https") or host != "hacker-news.firebaseio.com":
        raise ValueError("link must be a hacker-news.firebaseio.com URL")
    return url


def _fetch(url):
    return guard.fetch_json(url, headers=HEADERS, timeout=TIMEOUT, max_bytes=2000000, allowed_hosts={"hacker-news.firebaseio.com"})


def _ids():
    with _LOCK:
        cached = _CACHE.get("ids")
        if cached is not None and time() - cached[0] < CACHE_TTL:
            return cached[1]
    data = _fetch(BASE + "/v0/topstories.json")
    ids = data if isinstance(data, list) else []
    with _LOCK:
        guard.cache_put(_CACHE, "ids", (time(), ids), 16)
    return ids


def _item(n):
    data = _fetch(BASE + "/v0/item/" + str(n) + ".json")
    return data if isinstance(data, dict) else None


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
    ids = _ids()
    if needle:
        window = ids[:offset + limit]
    else:
        window = ids[offset:offset + limit]
    items = []
    seen = set()
    for n in window:
        if n in seen:
            continue
        seen.add(n)
        d = _item(n)
        if not d or d.get("deleted") or d.get("dead"):
            continue
        title = " ".join((d.get("title") or "").split()).strip()
        url = d.get("url") or ""
        if needle and needle not in title.lower() and needle not in url.lower():
            continue
        items.append({"title": title, "url": url, "score": d.get("score")})
    if needle:
        items = items[offset:offset + limit]
    data = {
        "source": source,
        "query": query or "",
        "limit": limit,
        "offset": offset,
        "count": len(items),
        "items": items,
    }
    key = (source, offset, limit)
    with _LOCK:
        guard.cache_put(_CACHE, key, (time(), data), 256)
    return data
