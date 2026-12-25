import json
from threading import Lock
from time import time
from urllib.parse import urlparse, quote_plus
import guard

BASE = "https://gutendex.com/books/"
TIMEOUT = 12
CACHE_TTL = 600
HEADERS = {"User-Agent": "rasp/1.0", "Accept": "application/json"}
_CACHE = {}
_LOCK = Lock()


def _clean(url):
    url = (url or "").strip()
    if not url:
        return "https://www.gutenberg.org/"
    p = urlparse(url)
    host = (p.hostname or "").lower()
    if p.scheme not in ("http", "https") or not (host == "gutenberg.org" or host.endswith(".gutenberg.org") or host == "gutendex.com" or host.endswith(".gutendex.com")):
        raise ValueError("link must be a gutenberg.org/gutendex.com URL")
    return url


def scrape(link=None, query=None, limit=10, offset=0, topic=None):
    source = _clean(link)
    term = " ".join((query or "").split()) or "science"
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

    url = BASE + "?search=" + quote_plus(term)
    data = guard.fetch_json(url, headers=HEADERS, timeout=TIMEOUT, max_bytes=2000000, allowed_hosts={"gutendex.com"})
    results = data.get("results") or [] if isinstance(data, dict) else []
    items = []
    for b in results:
        if not isinstance(b, dict):
            continue
        title = " ".join(str(b.get("title") or "").split()).strip()
        bid = b.get("id")
        link_url = "https://www.gutenberg.org/ebooks/" + str(bid) if bid else ""
        authors = b.get("authors") or []
        author = ""
        if authors and isinstance(authors[0], dict):
            author = " ".join(str(authors[0].get("name") or "").split()).strip()
        if not title:
            continue
        items.append({"title": title, "url": link_url, "author": author, "id": bid})
    page = items[offset:offset + limit]
    out = {"source": source, "query": query or term, "limit": limit, "offset": offset, "count": len(page), "items": page}
    with _LOCK:
        guard.cache_put(_CACHE, key, (now, out), 256)
    return out
