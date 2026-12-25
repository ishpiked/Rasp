import json
from threading import Lock
from time import time
from urllib.parse import urlparse, quote_plus
import guard

BASE = "https://earthquake.usgs.gov/fdsnws/event/1/query"
TIMEOUT = 10
CACHE_TTL = 300
HEADERS = {"User-Agent": "rasp/1.0", "Accept": "application/json"}
_CACHE = {}
_LOCK = Lock()


def _clean(url):
    url = (url or "").strip()
    if not url:
        return BASE
    p = urlparse(url)
    host = (p.hostname or "").lower()
    if p.scheme not in ("http", "https") or not (host == "usgs.gov" or host.endswith(".usgs.gov")):
        raise ValueError("link must be a usgs.gov URL")
    return url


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

    url = BASE + "?format=geojson&orderby=time&limit=" + str(limit + offset)
    # USGS query doesn't do text search; we filter by place if query provided.
    data = guard.fetch_json(url, headers=HEADERS, timeout=TIMEOUT, max_bytes=2000000, allowed_hosts={"usgs.gov"})
    features = data.get("features") or [] if isinstance(data, dict) else []
    items = []
    for f in features:
        props = (f.get("properties") or {}) if isinstance(f, dict) else {}
        title = " ".join(str(props.get("title") or props.get("place") or "").split()).strip()
        link_url = (props.get("url") or "").strip()
        mag = props.get("mag")
        ts = props.get("time")
        place = (props.get("place") or "").strip()
        if not title and place:
            title = place
        if not title:
            continue
        if needle and needle not in ('earthquake','earthquakes','quake','quakes','all'):
            if needle not in title.lower() and needle not in place.lower():
                continue
        items.append({"title": title, "url": link_url, "magnitude": mag, "time_ms": ts, "place": place})
    page = items[offset:offset + limit]
    out = {"source": source, "query": query or "", "limit": limit, "offset": offset, "count": len(page), "items": page}
    with _LOCK:
        guard.cache_put(_CACHE, key, (now, out), 256)
    return out
