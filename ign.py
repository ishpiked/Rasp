import json, re
from concurrent.futures import ThreadPoolExecutor, as_completed
from html.parser import HTMLParser
from threading import Lock
from time import time
from urllib.parse import urlparse
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET

DEFAULT_URL = "https://www.ign.com/"
RSS_URL = "https://www.ign.com/rss/v2/articles/feed"
TIMEOUT = 6
CACHE_TTL = 300
FEED_TTL = 300
FEED_PAGES = 5
FEED_BUDGET_S = 3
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
        self._in_h1 = False
        self._h1 = []
        self._in_p = False
        self._p = []
        self._in_title = False
        self._title = []
        self._in_time = False
        self._time = []
        self._in_jsonld = False
        self._ld = []
        self._in_fig = False
        self._figimg = ""
        self._in_cap = False
        self._cap = []
        self.title = ""
        self.h1 = ""
        self.paragraphs = []
        self.times = []
        self.jsonld = []
        self.images = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("script", "style", "noscript", "svg"):
            self._skip += 1
            if tag == "script" and "ld+json" in (a.get("type") or "").lower():
                self._in_jsonld = True
                self._ld = []
            return
        if tag == "title":
            self._in_title = True
            self._title = []
        if tag == "h1":
            self._in_h1 = True
            self._h1 = []
        if tag == "p":
            self._in_p = True
            self._p = []
        if tag == "time":
            self._in_time = True
            self._time = []
            dt = (a.get("datetime") or "").strip()
            if dt:
                self.times.append(dt)
        if tag == "figure":
            self._in_fig = True
            self._figimg = ""
            self._cap = []
        if tag == "figcaption":
            self._in_cap = True
            self._cap = []
        if tag == "img":
            src = (a.get("src") or a.get("data-src") or "").strip()
            if src.startswith("//"):
                src = "https:" + src
            if src.startswith("http") and self._in_fig and not self._figimg:
                self._figimg = src

    def handle_data(self, data):
        if self._in_jsonld:
            self._ld.append(data)
        if self._skip:
            return
        t = " ".join(data.split())
        if not t:
            return
        if self._in_title:
            self._title.append(t)
        if self._in_h1:
            self._h1.append(t)
        if self._in_p:
            self._p.append(t)
        if self._in_time:
            self._time.append(t)
        if self._in_cap:
            self._cap.append(t)

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "svg"):
            if self._in_jsonld and tag == "script":
                raw = "".join(self._ld).strip()
                if raw:
                    self.jsonld.append(raw)
                self._in_jsonld = False
                self._ld = []
            if self._skip:
                self._skip -= 1
            return
        if tag == "title" and self._in_title:
            self.title = " ".join(self._title).strip()
            self._in_title = False
        if tag == "h1" and self._in_h1:
            v = " ".join(self._h1).strip()
            if v and not self.h1:
                self.h1 = v
            self._in_h1 = False
        if tag == "p" and self._in_p:
            v = " ".join(self._p).strip()
            if v:
                self.paragraphs.append(v)
            self._in_p = False
        if tag == "time" and self._in_time:
            self._in_time = False
        if tag == "figcaption":
            self._in_cap = False
        if tag == "figure" and self._in_fig:
            if self._figimg:
                self.images.append({"src": self._figimg, "caption": " ".join(self._cap).strip()})
            self._in_fig = False


def _clean(url):
    url = (url or "").strip() or DEFAULT_URL
    p = urlparse(url)
    host = (p.hostname or "").lower()
    if p.scheme not in ("http", "https") or not (host == "ign.com" or host.endswith(".ign.com")):
        raise ValueError("link must be an ign.com URL")
    return url


def _is_article(url):
    path = urlparse(url).path.strip("/")
    if not path:
        return False
    parts = [x for x in path.split("/") if x]
    # e.g. /articles/..., /reviews/..., /videos/..., /wikis/..., /games/...
    if len(parts) >= 2 and parts[0] in ("articles", "reviews", "videos", "news", "previews", "features", "deals", "tech"):
        return True
    # sometimes /games/<name>/review style
    if len(parts) >= 3 and parts[-1] in ("review", "preview"):
        return True
    return False


def _fetch(url, max_bytes=MAX_BYTES):
    req = Request(url, headers=HEADERS)
    with urlopen(req, timeout=TIMEOUT) as resp:
        return resp.read(max_bytes).decode("utf-8", "ignore")


def _parse_page(xml):
    try:
        root = ET.fromstring(xml)
    except Exception:
        return []
    out = []
    for item in root.findall('.//item'):
        title = (item.findtext('title') or '').strip()
        link = (item.findtext('link') or '').strip()
        if not link:
            continue
        desc = re.sub('<[^>]+>', ' ', (item.findtext('description') or ''))
        desc = ' '.join(desc.split()).strip()
        date = (item.findtext('pubDate') or '').strip()
        out.append({"title": title, "url": link, "date": date, "description": desc[:300]})
    return out


def _fetch_page(i):
    url = RSS_URL if i == 0 else f"{RSS_URL}?start={i*20}&count=20"
    try:
        return _parse_page(_fetch(url, 600000))
    except Exception:
        return []


def _get_feed():
    # Shared cached feed (100 recent items). Fetched once in parallel,
    # then reused for every listing/search until FEED_TTL expires.
    now = time()
    if _FEED["items"] and now - _FEED["ts"] < FEED_TTL:
        return list(_FEED["items"])
    with _FEED_LOCK:
        now = time()
        if _FEED["items"] and now - _FEED["ts"] < FEED_TTL:
            return list(_FEED["items"])
        items = []
        seen = set()
        pages = [[] for _ in range(FEED_PAGES)]
        ex = ThreadPoolExecutor(max_workers=FEED_PAGES)
        try:
            futs = {ex.submit(_fetch_page, i): i for i in range(FEED_PAGES)}
            try:
                for fut in as_completed(futs, timeout=FEED_BUDGET_S):
                    try:
                        pages[futs[fut]] = fut.result()
                    except Exception:
                        pass
            except Exception:
                # Budget exceeded: keep pages that finished, ignore stalled ones.
                pass
        finally:
            # Don't block on stalled page fetches; they time out on their own.
            ex.shutdown(wait=False, cancel_futures=True)
        for batch in pages:
            for it in batch:
                if it["url"] in seen:
                    continue
                seen.add(it["url"])
                items.append(it)
        if items:
            _FEED["ts"] = time()
            _FEED["items"] = items
            return list(items)
        # Refresh failed: fall back to stale cache if we have any.
        return list(_FEED["items"])


def _rss_items(needle, limit, offset):
    # IGN has no server-side search; filter the cached recent feed in memory.
    feed = _get_feed()
    if needle:
        tokens = needle.split()

        def _hit(it):
            hay = f"{it.get('title', '')} {it.get('description', '')} {it.get('url', '')}".lower()
            return needle in hay or (tokens and all(t in hay for t in tokens))

        feed = [it for it in feed if _hit(it)]
    return [dict(it) for it in feed[offset:offset + limit]], len(feed)


def _article(url):
    html = _fetch(url)
    p = _P()
    p.feed(html)
    date = ""
    desc = ""
    for raw in p.jsonld:
        try:
            d = json.loads(raw)
        except Exception:
            continue
        arr = d if isinstance(d, list) else [d]
        for it in arr:
            if not isinstance(it, dict):
                continue
            if isinstance(it.get('@graph'), list):
                arr.extend([x for x in it['@graph'] if isinstance(x, dict)])
            date = date or it.get('datePublished') or it.get('dateModified') or it.get('uploadDate') or ''
            desc = desc or it.get('description') or ''
            # images from jsonld
            img = it.get('image')
            if isinstance(img, str) and img.startswith('http'):
                if not any(x.get('src') == img for x in p.images):
                    p.images.append({"src": img, "caption": ""})
            elif isinstance(img, dict):
                u = img.get('url') or img.get('contentUrl') or ''
                if isinstance(u, str) and u.startswith('http') and not any(x.get('src') == u for x in p.images):
                    p.images.append({"src": u, "caption": ""})
    if not date and p.times:
        date = p.times[0]
    paras = []
    seen = set()
    for t in p.paragraphs:
        if len(t) < 35:
            continue
        k = t.lower()
        if k in seen:
            continue
        seen.add(k)
        paras.append(t)
    return {
        "source": url,
        "source_type": "ign",
        "title": p.h1 or p.title,
        "date": date,
        "description": " ".join(str(desc).split())[:400],
        "images": p.images[:10],
        "content": paras[:80],
    }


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
    if _is_article(source):
        data = _article(source)
    else:
        items, _total = _rss_items(needle, limit, offset)
        data = {"source": source, "query": query or "", "limit": limit, "offset": offset, "count": len(items), "items": items}
    # Don't cache empty listings (often transient RSS/network failures).
    should_cache = True
    if isinstance(data, dict) and data.get("items") is not None and not data.get("items") and not data.get("error"):
        should_cache = False
    if should_cache:
        with _LOCK:
            _CACHE[key] = (now, data)
    return data
