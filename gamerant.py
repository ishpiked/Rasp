import json, re
from html.parser import HTMLParser
from threading import Lock
from time import time
from urllib.parse import urlparse
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET

DEFAULT_URL = "https://gamerant.com/"
RSS_URL = "https://gamerant.com/feed/"
TIMEOUT = 8
CACHE_TTL = 300
MAX_BYTES = 800000
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "text/html,application/xml,*/*",
}
_CACHE = {}
_LOCK = Lock()
_FEED = {"ts": 0.0, "items": []}
_FEED_LOCK = Lock()


class _P(HTMLParser):
    def __init__(self):
        super().__init__()
        self._skip = 0
        self._in_h1 = False; self._h1 = []
        self._in_p = False; self._p = []
        self._in_title = False; self._title = []
        self._in_time = False; self._time = []
        self._in_jsonld = False; self._ld = []
        self._in_fig = False; self._figimg = ""; self._in_cap = False; self._cap = []
        self._in_a = False; self._href = ""; self._a = []
        self.title = ""; self.h1 = ""; self.paragraphs = []; self.times = []; self.jsonld = []; self.images = []; self.links = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("script", "style", "noscript", "svg"):
            self._skip += 1
            if tag == "script" and "ld+json" in (a.get("type") or "").lower():
                self._in_jsonld = True; self._ld = []
            return
        if tag == "title":
            self._in_title = True; self._title = []
        if tag == "h1":
            self._in_h1 = True; self._h1 = []
        if tag == "p":
            self._in_p = True; self._p = []
        if tag == "time":
            self._in_time = True; self._time = []
            dt = (a.get("datetime") or "").strip()
            if dt: self.times.append(dt)
        if tag == "figure":
            self._in_fig = True; self._figimg = ""; self._cap = []
        if tag == "figcaption":
            self._in_cap = True; self._cap = []
        if tag == "img":
            src = (a.get("src") or a.get("data-src") or "").strip()
            if src.startswith("//"): src = "https:" + src
            if src.startswith("http") and self._in_fig and not self._figimg:
                self._figimg = src
        if tag == "a":
            href = (a.get("href") or "").strip()
            if href.startswith("/"):
                href = "https://gamerant.com" + href
            if href.startswith("https://gamerant.com/") or href.startswith("https://www.gamerant.com/"):
                self._in_a = True; self._href = href; self._a = []

    def handle_data(self, data):
        if self._in_jsonld: self._ld.append(data)
        if self._skip: return
        t = " ".join(data.split())
        if not t: return
        if self._in_title: self._title.append(t)
        if self._in_h1: self._h1.append(t)
        if self._in_p: self._p.append(t)
        if self._in_time: self._time.append(t)
        if self._in_cap: self._cap.append(t)
        if self._in_a: self._a.append(t)

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "svg"):
            if self._in_jsonld and tag == "script":
                raw = "".join(self._ld).strip()
                if raw: self.jsonld.append(raw)
                self._in_jsonld = False; self._ld = []
            if self._skip: self._skip -= 1
            return
        if tag == "title" and self._in_title:
            self.title = " ".join(self._title).strip(); self._in_title = False
        if tag == "h1" and self._in_h1:
            v = " ".join(self._h1).strip()
            if v and not self.h1: self.h1 = v
            self._in_h1 = False
        if tag == "p" and self._in_p:
            v = " ".join(self._p).strip()
            if v: self.paragraphs.append(v)
            self._in_p = False
        if tag == "time" and self._in_time:
            self._in_time = False
        if tag == "figcaption":
            self._in_cap = False
        if tag == "figure" and self._in_fig:
            if self._figimg: self.images.append({"src": self._figimg, "caption": " ".join(self._cap).strip()})
            self._in_fig = False
        if tag == "a" and self._in_a:
            v = " ".join(self._a).strip()
            if v and self._href: self.links.append({"title": v, "url": self._href})
            self._in_a = False


def _clean(url):
    url = (url or "").strip() or DEFAULT_URL
    p = urlparse(url)
    host = (p.hostname or "").lower()
    if p.scheme not in ("http", "https") or not (host == "gamerant.com" or host.endswith(".gamerant.com")):
        raise ValueError("link must be a gamerant.com URL")
    return url


def _is_article(url):
    p = urlparse(url).path.strip("/")
    if not p: return False
    parts = [x for x in p.split("/") if x]
    if len(parts) != 1: return False
    slug = parts[0].lower()
    bad = {"feed","about","contact","privacy","terms","advertise","newsletter","page","category","tag","author","search"}
    if slug in bad: return False
    if slug.startswith("db-") or slug.startswith("wp-"): return False
    # article slugs are usually hyphenated
    return "-" in slug and len(slug) >= 10


def _fetch(url, max_bytes=MAX_BYTES):
    req = Request(url, headers=HEADERS)
    with urlopen(req, timeout=TIMEOUT) as resp:
        return resp.read(max_bytes).decode("utf-8", "ignore")


def _get_feed():
    # Shared cached RSS feed; parsed once, then filtered in memory for
    # every listing/search until CACHE_TTL expires.
    now = time()
    if _FEED["items"] and now - _FEED["ts"] < CACHE_TTL:
        return list(_FEED["items"])
    with _FEED_LOCK:
        now = time()
        if _FEED["items"] and now - _FEED["ts"] < CACHE_TTL:
            return list(_FEED["items"])
        try:
            xml = _fetch(RSS_URL, 600000)
            root = ET.fromstring(xml)
        except Exception:
            return list(_FEED["items"])
        items = []
        for item in root.findall('.//item'):
            title = (item.findtext('title') or '').strip()
            link = (item.findtext('link') or '').strip()
            if not link:
                continue
            desc = re.sub('<[^>]+>', ' ', (item.findtext('description') or ''))
            desc = ' '.join(desc.split()).strip()
            date = (item.findtext('pubDate') or '').strip()
            items.append({"title": title, "url": link, "date": date, "description": desc[:300]})
        if items:
            _FEED["ts"] = time()
            _FEED["items"] = items
            return list(items)
        return list(_FEED["items"])


def _rss_items(needle, limit, offset):
    feed = _get_feed()
    if needle:
        tokens = needle.split()

        def _hit(it):
            hay = f"{it.get('title', '')} {it.get('description', '')} {it.get('url', '')}".lower()
            return needle in hay or (tokens and all(t in hay for t in tokens))

        feed = [it for it in feed if _hit(it)]
    return [dict(it) for it in feed[offset:offset + limit]], len(feed)



_HOME = {}


def _home_links(source):
    # Cache parsed homepage links so miss-term searches filter in memory
    # instead of refetching/reparsing the full homepage every time.
    now = time()
    with _FEED_LOCK:
        c = _HOME.get(source)
        if c and now - c[0] < CACHE_TTL:
            return list(c[1])
    html = _fetch(source)
    p = _P(); p.feed(html)
    links = list(p.links)
    if links:
        with _FEED_LOCK:
            if len(_HOME) >= 8:
                _HOME.clear()
            _HOME[source] = (now, links)
    return links


def _listing_from_html(source, needle, limit, offset):
    seen = set(); items = []
    for it in _home_links(source):
        url = it["url"].split("?", 1)[0]
        if not _is_article(url): continue
        title = " ".join(it["title"].split()).strip()
        if len(title) < 10: continue
        key = url.lower()
        if key in seen: continue
        hay = (title + " " + url).lower()
        if needle and needle not in hay: continue
        seen.add(key)
        items.append({"title": title, "url": url})
    return items[offset:offset + limit]


def _article(url):
    html = _fetch(url)
    p = _P(); p.feed(html)
    date = ""; desc = ""
    for raw in p.jsonld:
        try: d = json.loads(raw)
        except Exception: continue
        arr = d if isinstance(d, list) else [d]
        for it in arr:
            if not isinstance(it, dict): continue
            if isinstance(it.get('@graph'), list):
                arr.extend([x for x in it['@graph'] if isinstance(x, dict)])
            date = date or it.get('datePublished') or it.get('dateModified') or it.get('uploadDate') or ''
            desc = desc or it.get('description') or ''
            img = it.get('image')
            if isinstance(img, str) and img.startswith('http'):
                if not any(x.get('src') == img for x in p.images):
                    p.images.append({"src": img, "caption": ""})
            elif isinstance(img, dict):
                u = img.get('url') or img.get('contentUrl') or ''
                if isinstance(u, str) and u.startswith('http') and not any(x.get('src') == u for x in p.images):
                    p.images.append({"src": u, "caption": ""})
            elif isinstance(img, list):
                for im in img:
                    if isinstance(im, str) and im.startswith('http') and not any(x.get('src') == im for x in p.images):
                        p.images.append({"src": im, "caption": ""})
                    elif isinstance(im, dict):
                        u = im.get('url') or im.get('contentUrl') or ''
                        if isinstance(u, str) and u.startswith('http') and not any(x.get('src') == u for x in p.images):
                            p.images.append({"src": u, "caption": ""})
    if not date and p.times: date = p.times[0]
    paras = []; seen = set()
    for t in p.paragraphs:
        if len(t) < 35: continue
        k = t.lower()
        if k in seen: continue
        seen.add(k); paras.append(t)
    return {"source": url, "source_type": "gamerant", "title": p.h1 or p.title, "date": date, "description": " ".join(str(desc).split())[:400], "images": p.images[:10], "content": paras[:80]}


def scrape(link=None, query=None, limit=10, offset=0, topic=None):
    source = _clean(link)
    needle = " ".join((query or "").lower().split())
    try: limit = max(1, min(int(limit), 20))
    except Exception: limit = 10
    try: offset = max(0, int(offset))
    except Exception: offset = 0
    key = (source, needle, limit, offset)
    now = time()
    with _LOCK:
        c = _CACHE.get(key)
        if c and now - c[0] < CACHE_TTL:
            return c[1]
    if _is_article(source):
        data = _article(source)
    else:
        items, _total = _rss_items(needle, limit, offset)
        if not items:
            items = _listing_from_html(source, needle, limit, offset)
        data = {"source": source, "query": query or "", "limit": limit, "offset": offset, "count": len(items), "items": items}
    # Don't cache empty listings (often transient RSS/network failures).
    should_cache = True
    if isinstance(data, dict) and data.get("items") is not None and not data.get("items") and not data.get("error"):
        should_cache = False
    if should_cache:
        with _LOCK:
            _CACHE[key] = (now, data)
    return data
