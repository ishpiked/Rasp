import json
from threading import Lock
from time import time
from urllib.parse import urlparse, quote_plus
import guard

BASE = "https://en.wiktionary.org/w/api.php"
TIMEOUT = 10
CACHE_TTL = 600
HEADERS = {"User-Agent": "rasp/1.0", "Accept": "application/json"}
_CACHE = {}
_LOCK = Lock()


def _clean(url):
    url = (url or "").strip()
    if not url:
        return "https://en.wiktionary.org/"
    p = urlparse(url)
    host = (p.hostname or "").lower()
    if p.scheme not in ("http", "https") or not (host == "wiktionary.org" or host.endswith(".wiktionary.org")):
        raise ValueError("link must be a wiktionary.org URL")
    return url


def scrape(link=None, query=None, limit=10, offset=0, topic=None):
    source = _clean(link)
    term = " ".join((query or "").split()) or "dictionary"
    try:
        limit = max(1, min(int(limit), 20))
    except Exception:
        limit = 10
    try:
        offset = max(0, int(offset))
    except Exception:
        offset = 0
    key = (source, term.lower(), limit, offset)
    now = time()
    with _LOCK:
        c = _CACHE.get(key)
        if c and now - c[0] < CACHE_TTL:
            return c[1]

    url = BASE + "?action=opensearch&search=" + quote_plus(term) + "&limit=" + str(limit + offset) + "&namespace=0&format=json"
    data = guard.fetch_json(url, headers=HEADERS, timeout=TIMEOUT, max_bytes=2000000, allowed_hosts={"wiktionary.org"})
    items = []
    if isinstance(data, list) and len(data) >= 4:
        titles = data[1] or []
        descs = data[2] or []
        urls = data[3] or []
        for i, t in enumerate(titles):
            title = " ".join(str(t).split()).strip()
            if not title:
                continue
            desc = " ".join(str(descs[i] if i < len(descs) else "").split()).strip()
            link_url = (urls[i] if i < len(urls) else "").strip()
            items.append({"title": title, "url": link_url, "description": desc[:400]})
    page = items[offset:offset + limit]
    out = {"source": source, "query": query or term, "limit": limit, "offset": offset, "count": len(page), "items": page}
    with _LOCK:
        guard.cache_put(_CACHE, key, (now, out), 256)
    return out
