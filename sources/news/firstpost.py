import json, re
import xml.etree.ElementTree as ET
from threading import Lock
from time import time
from urllib.parse import urlparse
import guard

DEFAULT_URL = "https://www.firstpost.com/"
FEEDS = [
    "https://www.firstpost.com/commonfeeds/v1/mfp/rss/world.xml",
    "https://www.firstpost.com/commonfeeds/v1/mfp/rss/india.xml",
]
TIMEOUT = 10
CACHE_TTL = 300
MAX_BYTES = 800000
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36", "Accept": "application/rss+xml,application/xml,text/xml,*/*"}
_CACHE = {}
_LOCK = Lock()


def _clean(url):
    url = (url or "").strip() or DEFAULT_URL
    p = urlparse(url)
    host = (p.hostname or "").lower()
    if p.scheme not in ("http", "https") or not (host == "firstpost.com" or host.endswith(".firstpost.com")):
        raise ValueError("link must be a firstpost.com URL")
    return url


def _parse_feed(xml):
    xml = (xml or "").lstrip("\ufeff").strip()
    try:
        return ET.fromstring(xml)
    except Exception:
        for tag in ('</item>', '</entry>'):
            i = xml.rfind(tag)
            if i != -1:
                frag = xml[:i + len(tag)]
                for root_close in ('</channel></rss>', '</feed>', '</rss>'):
                    try:
                        return ET.fromstring(frag + root_close)
                    except Exception:
                        pass
        raise


def _rss_items(needle, limit, offset):
    last_err = None
    root = None
    for feed in FEEDS:
        try:
            xml = guard.fetch_text(feed, headers=HEADERS, timeout=TIMEOUT, max_bytes=2000000, allowed_hosts={"firstpost.com"})
            root = _parse_feed(xml)
            break
        except Exception as e:
            last_err = e
            root = None
    if root is None:
        if last_err:
            raise last_err
        return []
    items = []
    for item in root.findall('.//item'):
        title = (item.findtext('title') or '').strip()
        link = (item.findtext('link') or '').strip()
        desc = re.sub('<[^>]+>', ' ', (item.findtext('description') or ''))
        desc = ' '.join(desc.split()).strip()
        date = (item.findtext('pubDate') or '').strip()
        if needle and needle not in title.lower() and needle not in desc.lower() and needle not in link.lower():
            continue
        items.append({"title": title, "url": link, "date": date, "description": desc[:300]})
    return items[offset:offset + limit]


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
    items = _rss_items(needle, limit, offset)
    data = {"source": source, "query": query or "", "limit": limit, "offset": offset, "count": len(items), "items": items}
    with _LOCK:
        guard.cache_put(_CACHE, key, (now, data), 256)
    return data
