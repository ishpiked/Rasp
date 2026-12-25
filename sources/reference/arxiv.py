import json, re
import xml.etree.ElementTree as ET
from threading import Lock
from time import time
from urllib.parse import urlparse, quote_plus
import guard

BASE = "https://export.arxiv.org/api/query"
TIMEOUT = 12
CACHE_TTL = 300
HEADERS = {"User-Agent": "rasp/1.0", "Accept": "application/atom+xml,application/xml,text/xml,*/*"}
_CACHE = {}
_LOCK = Lock()
NS = {"a": "http://www.w3.org/2005/Atom"}


def _clean(url):
    url = (url or "").strip()
    if not url:
        return "https://arxiv.org/"
    p = urlparse(url)
    host = (p.hostname or "").lower()
    if p.scheme not in ("http", "https") or not (host == "arxiv.org" or host.endswith(".arxiv.org")):
        raise ValueError("link must be a arxiv.org URL")
    return url


def scrape(link=None, query=None, limit=10, offset=0, topic=None):
    source = _clean(link)
    needle = " ".join((query or "").split())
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

    q = "all:" + (needle if needle else "science")
    url = BASE + "?search_query=" + quote_plus(q) + "&start=" + str(offset) + "&max_results=" + str(limit) + "&sortBy=submittedDate&sortOrder=descending"
    xml = guard.fetch_text(url, headers=HEADERS, timeout=TIMEOUT, max_bytes=2000000, allowed_hosts={"arxiv.org"})
    root = ET.fromstring((xml or "").lstrip("\ufeff").strip())
    items = []
    for entry in root.findall("a:entry", NS):
        title = " ".join((entry.findtext("a:title", default="", namespaces=NS) or "").split()).strip()
        summary = " ".join((entry.findtext("a:summary", default="", namespaces=NS) or "").split()).strip()
        link_url = ""
        for ln in entry.findall("a:link", NS):
            if ln.get("rel") == "alternate" and ln.get("href"):
                link_url = ln.get("href").strip()
                break
        if not link_url:
            link_url = (entry.findtext("a:id", default="", namespaces=NS) or "").strip()
        published = (entry.findtext("a:published", default="", namespaces=NS) or "").strip()
        if not title:
            continue
        items.append({"title": title, "url": link_url, "date": published, "summary": summary[:400]})
    out = {"source": source, "query": query or "", "limit": limit, "offset": offset, "count": len(items), "items": items}
    with _LOCK:
        guard.cache_put(_CACHE, key, (now, out), 256)
    return out
