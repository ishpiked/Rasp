from html.parser import HTMLParser
import json
import re
from threading import Lock
from time import time
from urllib.parse import quote_plus, urlparse
from urllib.request import Request, urlopen

DEFAULT_URL = "https://www.espn.in/"
TIMEOUT = 8
CACHE_TTL = 300
MAX_BYTES = 350000
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; rasp/1.0)",
    "Accept": "text/html,application/xhtml+xml,application/json,*/*",
}

SECTIONS = {
    "football": "https://www.espn.in/football/",
    "soccer": "https://www.espn.in/football/",
    "cricket": "https://www.espn.in/cricket/",
    "nba": "https://www.espn.in/nba/",
    "nfl": "https://www.espn.in/nfl/",
    "tennis": "https://www.espn.in/tennis/",
    "f1": "https://www.espn.in/f1/",
    "formula1": "https://www.espn.in/f1/",
    "golf": "https://www.espn.in/golf/",
    "mma": "https://www.espn.in/mma/",
    "boxing": "https://www.espn.in/boxing/",
    "rugby": "https://www.espn.in/rugby/",
}

_CACHE = {}
_LOCK = Lock()


class _Parser(HTMLParser):
    def __init__(self):
        super().__init__()
        self._skip = 0
        self._in_a = False
        self._href = ""
        self._text = []
        self._in_h1 = False
        self._h1 = []
        self._in_p = False
        self._p = []
        self._in_title = False
        self._title = []
        self._in_jsonld = False
        self._jsonld = []
        self.title = ""
        self.h1 = ""
        self.paragraphs = []
        self.links = []
        self.jsonld = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ("script", "style", "noscript", "svg"):
            self._skip += 1
            t = (attrs.get("type") or "").lower()
            if tag == "script" and "ld+json" in t:
                self._in_jsonld = True
                self._jsonld = []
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
        if tag == "a":
            href = (attrs.get("href") or "").strip()
            if href.startswith("/"):
                href = "https://www.espn.in" + href
            if href.startswith("http://www.espn.in/"):
                href = "https://www.espn.in/" + href[len("http://www.espn.in/"):]
            if href.startswith("https://www.espn.in/") or href.startswith("https://www.espn.com/"):
                self._in_a = True
                self._href = href
                self._text = []

    def handle_data(self, data):
        if self._in_jsonld:
            self._jsonld.append(data)
        if self._skip:
            return
        text = " ".join(data.split())
        if not text:
            return
        if self._in_title:
            self._title.append(text)
        if self._in_h1:
            self._h1.append(text)
        if self._in_p:
            self._p.append(text)
        if self._in_a:
            self._text.append(text)

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "svg"):
            if self._in_jsonld and tag == "script":
                raw = "".join(self._jsonld).strip()
                if raw:
                    self.jsonld.append(raw)
                self._in_jsonld = False
                self._jsonld = []
            if self._skip:
                self._skip -= 1
            return
        if tag == "title" and self._in_title:
            self.title = " ".join(self._title).strip()
            self._in_title = False
        if tag == "h1" and self._in_h1:
            t = " ".join(self._h1).strip()
            if t and not self.h1:
                self.h1 = t
            self._in_h1 = False
        if tag == "p" and self._in_p:
            t = " ".join(self._p).strip()
            if t:
                self.paragraphs.append(t)
            self._in_p = False
        if tag == "a" and self._in_a:
            t = " ".join(self._text).strip()
            if t and self._href:
                self.links.append({"title": t, "url": self._href})
            self._in_a = False
            self._href = ""
            self._text = []


def _clean_link(link):
    url = (link or "").strip() or DEFAULT_URL
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or not (host == "espn.in" or host.endswith(".espn.in") or host == "espn.com" or host.endswith(".espn.com")):
        raise ValueError("link must be an espn.in/espn.com URL")
    return url


def _is_story(url):
    path = urlparse(url).path
    return "/story/_/id/" in path or "/story/" in path


def _fetch(source):
    req = Request(source, headers=HEADERS)
    with urlopen(req, timeout=TIMEOUT) as resp:
        return resp.read(MAX_BYTES).decode("utf-8", errors="ignore")


def _jsonld_news(parser):
    for raw in parser.jsonld:
        try:
            data = json.loads(raw)
        except Exception:
            continue
        items = data if isinstance(data, list) else [data]
        for item in items:
            if not isinstance(item, dict):
                continue
            t = item.get("@type")
            types = t if isinstance(t, list) else [t]
            if "NewsArticle" in types or "Article" in types:
                return item
    return {}


def _image_from_ld(ld):
    img = ld.get("image")
    if isinstance(img, str):
        return [{"src": img, "caption": ""}]
    if isinstance(img, dict):
        src = img.get("url") or img.get("contentUrl") or ""
        if src:
            return [{"src": src, "caption": ""}]
    if isinstance(img, list):
        for it in img:
            if isinstance(it, str):
                return [{"src": it, "caption": ""}]
            if isinstance(it, dict):
                src = it.get("url") or it.get("contentUrl") or ""
                if src:
                    return [{"src": src, "caption": ""}]
    return []


def _clean_title(title):
    t = " ".join((title or "").split()).strip()
    t = re.sub(r"\s*[-|]\s*ESPN\s*$", "", t, flags=re.I).strip()
    # strip trailing mashed metadata like " 8h Name Name" or " 2d Reuters"
    t = re.sub(r"\s+\d+\s*(?:m|min|mins|h|hr|hrs|d|day|days)\b.*$", "", t, flags=re.I).strip()
    if len(t) > 140:
        cut = t[:140].rsplit(" ", 1)[0].strip()
        if len(cut) >= 40:
            t = cut
    return t


def _article(source, parser):
    ld = _jsonld_news(parser)
    title = ld.get("headline") or parser.h1 or parser.title
    title = _clean_title(title)
    desc = ld.get("description") or ""
    date = ld.get("datePublished") or ld.get("dateModified") or ""
    images = _image_from_ld(ld)

    paragraphs = []
    seen = set()
    for t in parser.paragraphs:
        if len(t) < 35:
            continue
        low = t.lower()
        if low in seen:
            continue
        if low.startswith("espn") and "terms of use" in low:
            continue
        if "privacy policy" in low or "interest-based ads" in low:
            continue
        seen.add(low)
        paragraphs.append(t)

    return {
        "source": source,
        "source_type": "espn",
        "title": title,
        "date": date,
        "description": " ".join(desc.split())[:400] if isinstance(desc, str) else "",
        "images": images,
        "content": paragraphs[:60],
    }


def _collect_items(parser, needle, limit, offset):
    seen = set()
    items = []
    for item in parser.links:
        url = item["url"].split("?", 1)[0]
        if not _is_story(url):
            continue
        title = _clean_title(item["title"])
        if len(title) < 20:
            continue
        if url in seen:
            # keep shorter/cleaner title
            for it in items:
                if it["url"] == url and len(title) < len(it["title"]):
                    it["title"] = title
            continue
        if needle and needle not in title.lower() and needle not in url.lower():
            continue
        seen.add(url)
        items.append({"title": title, "url": url})
    window = items[offset : offset + limit]
    return window, len(items)


def scrape(link=None, query=None, limit=10, offset=0, topic=None):
    source = _clean_link(link)
    needle = " ".join((query or "").lower().split())
    topic = " ".join((topic or "").lower().split())
    try:
        limit = max(1, min(int(limit), 20))
    except Exception:
        limit = 10
    try:
        offset = max(0, int(offset))
    except Exception:
        offset = 0

    base = urlparse(source).path in ("", "/")
    if topic and base:
        source = SECTIONS.get(topic, "https://www.espn.in/" + topic.strip("/") + "/")

    key = (source, needle, limit, offset, topic)
    now = time()
    with _LOCK:
        cached = _CACHE.get(key)
        if cached and now - cached[0] < CACHE_TTL:
            return cached[1]

    parser = _Parser()
    parser.feed(_fetch(source))

    if _is_story(source):
        data = _article(source, parser)
        with _LOCK:
            _CACHE[key] = (now, data)
        return data

    window, total = _collect_items(parser, needle, limit, offset)
    data = {
        "source": source,
        "query": query or "",
        "filter": topic,
        "limit": limit,
        "offset": offset,
        "count": len(window),
        "items": window,
    }
    with _LOCK:
        _CACHE[key] = (now, data)
    return data
