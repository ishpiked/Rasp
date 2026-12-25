import json, re
import xml.etree.ElementTree as ET
from threading import Lock
from time import time
from urllib.parse import urlparse, quote_plus
import guard

BASE = "https://wsearch.nlm.nih.gov/ws/query"
TIMEOUT = 10
CACHE_TTL = 300
HEADERS = {"User-Agent": "rasp/1.0", "Accept": "application/xml,text/xml,*/*"}
_CACHE = {}
_LOCK = Lock()


def _clean(url):
    url = (url or "").strip()
    if not url:
        return "https://medlineplus.gov/"
    p = urlparse(url)
    host = (p.hostname or "").lower()
    if p.scheme not in ("http", "https") or not (host == "nlm.nih.gov" or host.endswith(".nlm.nih.gov") or host == "medlineplus.gov" or host.endswith(".medlineplus.gov")):
        raise ValueError("link must be a medlineplus.gov/nlm.nih.gov URL")
    return url


def _strip_tags(t):
    return " ".join(re.sub(r"<[^>]+>", " ", str(t or "")).split()).strip()


def _text(el, name):
    if el is None:
        return ""
    found = el.find(name)
    if found is None:
        return ""
    return _strip_tags("".join(found.itertext()))


def scrape(link=None, query=None, limit=10, offset=0, topic=None):
    source = _clean(link)
    needle = " ".join((query or "").split()) or "health"
    try:
        limit = max(1, min(int(limit), 20))
    except Exception:
        limit = 10
    try:
        offset = max(0, int(offset))
    except Exception:
        offset = 0
    key = (source, needle.lower(), limit, offset)
    now = time()
    with _LOCK:
        c = _CACHE.get(key)
        if c and now - c[0] < CACHE_TTL:
            return c[1]

    url = BASE + "?db=healthTopics&term=" + quote_plus(needle) + "&retmax=" + str(limit + offset)
    xml = guard.fetch_text(url, headers=HEADERS, timeout=TIMEOUT, max_bytes=2000000, allowed_hosts={"nlm.nih.gov", "medlineplus.gov"})
    root = ET.fromstring((xml or "").lstrip("\ufeff").strip())
    items = []
    for doc in root.findall('.//document'):
        title = ""
        urlv = (doc.get('url') or "").strip()
        snippet = ""
        for c in doc.findall('content'):
            nm = c.get('name')
            val = _strip_tags("".join(c.itertext()))
            if nm == 'title' and not title:
                title = val
            elif not urlv and nm in ('url', 'link'):
                urlv = val
            elif nm == 'snippet' and not snippet:
                snippet = val[:400]
            elif nm == 'FullSummary' and not snippet:
                snippet = val[:400]
        if not title and not urlv:
            continue
        items.append({"title": title or urlv, "url": urlv, "description": snippet})
    page = items[offset:offset + limit]
    out = {"source": source, "query": query or needle, "limit": limit, "offset": offset, "count": len(page), "items": page}
    with _LOCK:
        guard.cache_put(_CACHE, key, (now, out), 256)
    return out
