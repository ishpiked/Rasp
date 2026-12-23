import html as _html
import json, re
from html.parser import HTMLParser
from threading import Lock
from time import time
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET

DEFAULT_URL = "https://www.nme.com/"
API_URL = "https://www.nme.com/wp-json/wp/v2/posts"
RSS_URL = "https://www.nme.com/feed"
TIMEOUT = 8
CACHE_TTL = 300
MAX_BYTES = 800000
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "text/html,application/json,application/xml,*/*",
}
_CACHE = {}
_LOCK = Lock()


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
        self.title = ""; self.h1 = ""; self.paragraphs = []; self.times = []; self.jsonld = []; self.images = []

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


def _clean(url):
    url = (url or "").strip() or DEFAULT_URL
    p = urlparse(url)
    host = (p.hostname or "").lower()
    if p.scheme not in ("http", "https") or not (host == "nme.com" or host.endswith(".nme.com")):
        raise ValueError("link must be an nme.com URL")
    return url


def _is_article(url):
    path = urlparse(url).path.strip("/")
    if not path: return False
    parts = [x for x in path.split("/") if x]
    # e.g. /news/music/<slug>-3979726, /features/.../<slug>-3979452, /guides/.../<slug>-3171240
    return len(parts) >= 2 and bool(re.search(r"-\d{5,}$", parts[-1]))


def _fetch(url, max_bytes=MAX_BYTES):
    req = Request(url, headers=HEADERS)
    with urlopen(req, timeout=TIMEOUT) as resp:
        return resp.read(max_bytes).decode("utf-8", "ignore")


def _text(raw):
    return " ".join(_html.unescape(re.sub('<[^>]+>', ' ', raw or '')).split()).strip()


def _api_items(query, limit, offset):
    # Real server-side search via the WordPress API (full catalog).
    count = min(100, max(limit, offset + limit))
    params = {
        "per_page": count,
        "orderby": "date",
        "order": "desc",
        "_fields": "title,link,date,excerpt",
    }
    if query:
        params["search"] = query
    data = json.loads(_fetch(f"{API_URL}?{urlencode(params)}", 1500000))
    items = []
    for it in data if isinstance(data, list) else []:
        link = (it.get("link") or "").strip()
        title = _text(((it.get("title") or {}).get("rendered") or ""))
        if not link or len(title) < 5:
            continue
        items.append({
            "title": title,
            "url": link,
            "date": (it.get("date") or "").strip(),
            "description": _text(((it.get("excerpt") or {}).get("rendered") or ""))[:300],
        })
    return items[offset:offset + limit]


def _rss_items(needle, limit, offset):
    try:
        xml = _fetch(RSS_URL, 1500000)
        root = ET.fromstring(xml)
    except Exception:
        return []
    items = []
    tokens = needle.split()
    for item in root.findall('.//item'):
        title = _text(item.findtext('title') or '')
        link = (item.findtext('link') or '').strip()
        desc = _text(item.findtext('description') or '')
        date = (item.findtext('pubDate') or '').strip()
        if tokens:
            hay = f"{title} {desc} {link}".lower()
            if needle not in hay and not all(t in hay for t in tokens):
                continue
        items.append({"title": title, "url": link, "date": date, "description": desc[:300]})
    return items[offset:offset + limit]


def _listing(query, limit, offset):
    try:
        items = _api_items(query, limit, offset)
    except Exception:
        items = []
    if not items:
        items = _rss_items(" ".join((query or "").lower().split()), limit, offset)
    return items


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
            candidates = []
            if isinstance(img, str):
                candidates = [img]
            elif isinstance(img, dict):
                candidates = [img.get('url') or img.get('contentUrl') or '']
            elif isinstance(img, list):
                for im in img:
                    candidates.append(im if isinstance(im, str) else (im.get('url') or im.get('contentUrl') or '') if isinstance(im, dict) else '')
            for u in candidates:
                if isinstance(u, str) and u.startswith('http') and not any(x.get('src') == u for x in p.images):
                    p.images.append({"src": u, "caption": ""})
    if not date and p.times: date = p.times[0]
    paras = []; seen = set()
    for t in p.paragraphs:
        if len(t) < 35: continue
        k = t.lower()
        if k in seen: continue
        seen.add(k); paras.append(t)
    return {"source": url, "source_type": "nme", "title": p.h1 or p.title, "date": date, "description": " ".join(str(desc).split())[:400], "images": p.images[:10], "content": paras[:80]}


def scrape(link=None, query=None, limit=10, offset=0, topic=None):
    source = _clean(link)
    needle = " ".join((query or "").lower().split())
    try: limit = max(1, min(int(limit), 20))
    except Exception: limit = 10
    try: offset = max(0, int(offset))
    except Exception: offset = 0
    q = topic if (topic and not needle) else needle
    key = (source, q, limit, offset)
    now = time()
    with _LOCK:
        c = _CACHE.get(key)
        if c and now - c[0] < CACHE_TTL:
            return c[1]
    if _is_article(source):
        data = _article(source)
    else:
        items = _listing(q, limit, offset)
        data = {"source": source, "query": query or "", "limit": limit, "offset": offset, "count": len(items), "items": items}
    # Don't cache empty listings (often transient upstream failures).
    should_cache = True
    if isinstance(data, dict) and data.get("items") is not None and not data.get("items") and not data.get("error"):
        should_cache = False
    if should_cache:
        with _LOCK:
            _CACHE[key] = (now, data)
    return data
