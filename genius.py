import json, re
from html.parser import HTMLParser
from threading import Lock
from time import time
from urllib.parse import quote_plus, urlparse
from urllib.request import Request, urlopen

DEFAULT_URL = "https://genius.com/"
SEARCH_API = "https://genius.com/api/search/multi?q="
CHARTS_URL = "https://genius.com/charts"
TIMEOUT = 8
CACHE_TTL = 300
MAX_BYTES = 1000000
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "text/html,application/json,*/*",
    "Accept-Language": "en-US,en;q=0.9",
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
        self._lyr_depth = 0
        self.title = ""; self.h1 = ""; self.paragraphs = []; self.lyric_paragraphs = []
        self.times = []; self.jsonld = []; self.images = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "div" and "data-lyrics-container" in a:
            self._lyr_depth = 1
            return
        if self._lyr_depth and tag == "div":
            self._lyr_depth += 1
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
        if self._lyr_depth and tag == "div":
            self._lyr_depth -= 1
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
            if v:
                self.paragraphs.append(v)
                if self._lyr_depth:
                    self.lyric_paragraphs.append(v)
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
    if p.scheme not in ("http", "https") or not (host == "genius.com" or host.endswith(".genius.com")):
        raise ValueError("link must be a genius.com URL")
    return url


def _is_article(url):
    parts = [x for x in urlparse(url).path.strip("/").split("/") if x]
    return len(parts) == 1 and parts[0].lower().endswith("-lyrics")


def _fetch(url, max_bytes=MAX_BYTES):
    req = Request(url, headers=HEADERS)
    with urlopen(req, timeout=TIMEOUT) as resp:
        return resp.read(max_bytes).decode("utf-8", "ignore")


def _pretty_title(url):
    slug = urlparse(url).path.strip("/").removesuffix("-lyrics")
    words = [w for w in slug.split("-") if w]
    return " ".join(w if w.isupper() and len(w) > 1 else w.capitalize() for w in words).strip()


def _chart_items():
    # Genius has no public chart feed; harvest song URLs embedded in the
    # charts/homepage payloads (cached like other providers' feeds).
    now = time()
    if _FEED["items"] and now - _FEED["ts"] < CACHE_TTL:
        return list(_FEED["items"])
    with _FEED_LOCK:
        now = time()
        if _FEED["items"] and now - _FEED["ts"] < CACHE_TTL:
            return list(_FEED["items"])
        items = []
        seen = set()
        for u in (CHARTS_URL, DEFAULT_URL):
            try:
                h = _fetch(u, 1200000)
            except Exception:
                continue
            for url in re.findall(r"https://genius\.com/[A-Za-z0-9\-]+-lyrics", h):
                if url in seen:
                    continue
                seen.add(url)
                items.append({"title": _pretty_title(url), "url": url})
            if items:
                break
        if items:
            _FEED["ts"] = time()
            _FEED["items"] = items
            return list(items)
        return list(_FEED["items"])


def _search_items(query, limit, offset):
    data = json.loads(_fetch(SEARCH_API + quote_plus(query), 1500000))
    items = []
    seen = set()
    for sec in (data.get("response") or {}).get("sections") or []:
        if sec.get("type") not in ("top_hit", "song", "lyric"):
            continue
        for hit in sec.get("hits") or []:
            res = hit.get("result") or {}
            url = (res.get("url") or "").strip()
            if not url or url in seen:
                continue
            seen.add(url)
            title = (res.get("full_title") or "").strip()
            if not title:
                t = (res.get("title") or "").strip()
                a = (res.get("artist_names") or "").strip()
                title = f"{t} — {a}".strip(" —") if t else a
            date = ""
            comp = res.get("release_date_components") or {}
            if comp.get("year"):
                try:
                    date = f"{int(comp['year']):04d}-{int(comp.get('month') or 1):02d}-{int(comp.get('day') or 1):02d}"
                except Exception:
                    date = ""
            if not date:
                date = (res.get("release_date_for_display") or "").strip()
            items.append({
                "title": " ".join(title.split()),
                "url": url,
                "date": date,
                "description": " ".join((res.get("artist_names") or "").split())[:200],
            })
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
    source_paras = p.lyric_paragraphs if len(p.lyric_paragraphs) >= 3 else p.paragraphs
    paras = []; seen = set()
    for t in source_paras:
        if len(t) < 20: continue
        k = t.lower()
        if k in seen: continue
        seen.add(k); paras.append(t)
    return {"source": url, "source_type": "genius", "title": p.h1 or p.title, "date": date, "description": " ".join(str(desc).split())[:400], "images": p.images[:10], "content": paras[:80]}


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
        if q:
            try:
                items = _search_items(q, limit, offset)
            except Exception:
                items = []
            if not items:
                items = [it for it in _chart_items() if q in it["title"].lower() or q in it["url"].lower()][offset:offset + limit]
        else:
            items = _chart_items()[offset:offset + limit]
        data = {"source": source, "query": query or "", "limit": limit, "offset": offset, "count": len(items), "items": items}
    # Don't cache empty listings (often transient upstream failures).
    should_cache = True
    if isinstance(data, dict) and data.get("items") is not None and not data.get("items") and not data.get("error"):
        should_cache = False
    if should_cache:
        with _LOCK:
            _CACHE[key] = (now, data)
    return data
