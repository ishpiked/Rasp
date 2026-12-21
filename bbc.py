from html.parser import HTMLParser
from threading import Lock
from time import time
from urllib.parse import urlparse
from urllib.request import Request, urlopen

DEFAULT_URL = "https://www.bbc.com/"
TIMEOUT = 4
CACHE_TTL = 300
MAX_BYTES = 180000
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; rasp/1.0; +https://www.bbc.com/)",
    "Accept": "text/html,application/xhtml+xml",
    "Accept-Encoding": "identity",
}

_CACHE = {}
_LOCK = Lock()


class _Parser(HTMLParser):
    def __init__(self):
        super().__init__()
        self._href = None
        self._text = []
        self._in_a = False
        self._in_heading = False
        self._heading_text = []
        self._in_h1 = False
        self._h1 = []
        self._in_p = False
        self._p = []
        self._in_time = False
        self._time = []
        self._in_figure = False
        self._in_figcaption = False
        self._figcaption = []
        self._figure_img = ""
        self._skip = 0
        self.headings = []
        self.links = []
        self.title = ""
        self.paragraphs = []
        self.times = []
        self.timestamps = []
        self.images = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ("script", "style", "noscript", "svg"):
            self._skip += 1
            return
        if tag == "h1":
            self._in_h1 = True
            self._h1 = []
        if tag in ("h2", "h3"):
            self._in_heading = True
            self._heading_text = []
        if tag == "p":
            self._in_p = True
            self._p = []
        if tag == "time":
            self._in_time = True
            self._time = []
            dt = (attrs.get("datetime") or attrs.get("dateTime") or "").strip()
            if dt:
                self.timestamps.append(dt)
        if tag == "figure":
            self._in_figure = True
            self._figure_img = ""
            self._figcaption = []
        if tag == "figcaption":
            self._in_figcaption = True
            self._figcaption = []
        if tag == "img":
            src = (attrs.get("src") or "").strip()
            srcset = (attrs.get("srcSet") or attrs.get("srcset") or "").strip()
            pick = ""
            if "ichef.bbci.co.uk" in src and "grey-placeholder" not in src:
                pick = src
            elif "ichef.bbci.co.uk" in srcset:
                parts = [p.strip().split(" ")[0] for p in srcset.split(",") if "ichef.bbci.co.uk" in p]
                if parts:
                    pick = parts[-1]
            if pick and self._in_figure and not self._figure_img:
                self._figure_img = pick
        if tag == "a":
            href = (attrs.get("href") or "").strip()
            if href.startswith("/"):
                href = "https://www.bbc.com" + href
            if href.startswith("https://www.bbc.com/"):
                self._in_a = True
                self._href = href
                self._text = []

    def handle_data(self, data):
        if self._skip:
            return
        text = " ".join(data.split())
        if not text:
            return
        if self._in_h1:
            self._h1.append(text)
        if self._in_heading:
            self._heading_text.append(text)
        if self._in_p:
            self._p.append(text)
        if self._in_time:
            self._time.append(text)
        if self._in_figcaption:
            self._figcaption.append(text)
        if self._in_a:
            self._text.append(text)

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "svg"):
            if self._skip:
                self._skip -= 1
            return
        if tag == "h1" and self._in_h1:
            title = " ".join(self._h1).strip()
            if title and not self.title:
                self.title = title
            self._in_h1 = False
            self._h1 = []
        if tag in ("h2", "h3") and self._in_heading:
            title = " ".join(self._heading_text).strip()
            if title:
                self.headings.append(title)
            self._in_heading = False
            self._heading_text = []
        if tag == "p" and self._in_p:
            text = " ".join(self._p).strip()
            if text:
                self.paragraphs.append(text)
            self._in_p = False
            self._p = []
        if tag == "time" and self._in_time:
            text = " ".join(self._time).strip()
            if text:
                self.times.append(text)
            self._in_time = False
            self._time = []
        if tag == "figcaption" and self._in_figcaption:
            self._in_figcaption = False
        if tag == "figure" and self._in_figure:
            caption = " ".join(self._figcaption).strip()
            if self._figure_img:
                self.images.append({"src": self._figure_img, "caption": caption})
            self._in_figure = False
            self._figure_img = ""
            self._figcaption = []
        if tag == "a" and self._in_a:
            title = " ".join(self._text).strip()
            if title and self._href:
                self.links.append({"title": title, "url": self._href})
            self._in_a = False
            self._href = None
            self._text = []


def _is_story(url):
    path = url.removeprefix("https://www.bbc.com")
    if "/articles/" in path or "/article/" in path:
        return True
    if "/audio/play/" in path or "/reel/video/" in path:
        return True
    if "/news/videos/" in path:
        return True
    return False


def _clean_link(link):
    url = (link or "").strip() or DEFAULT_URL
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or not (host == "bbc.com" or host.endswith(".bbc.com")):
        raise ValueError("link must be a bbc.com URL")
    return url


def _is_article(url):
    path = urlparse(url).path
    return "/articles/" in path or "/article/" in path


def _extract_time(text):
    import re

    m = re.search(r"\b(?:\d+\s+(?:min|mins|minute|minutes|hr|hrs|hour|hours|day|days)\s+ago|just now)\b", text, re.I)
    if m:
        return m.group(0)
    m = re.search(r"\b(?:\d{1,2}\s+[A-Za-z]+\s+\d{4})\b", text)
    if m:
        return m.group(0)
    return ""


def scrape(link=None, query=None):
    source = _clean_link(link)
    needle = " ".join((query or "").lower().split())
    key = (source, needle)
    now = time()
    with _LOCK:
        cached = _CACHE.get(key)
        if cached and now - cached[0] < CACHE_TTL:
            return cached[1]

    req = Request(source, headers=HEADERS)
    with urlopen(req, timeout=TIMEOUT) as resp:
        html = resp.read(MAX_BYTES).decode("utf-8", errors="ignore")

    parser = _Parser()
    parser.feed(html)

    if _is_article(source):
        paragraphs = []
        seen_p = set()
        for text in parser.paragraphs:
            if len(text) < 40:
                continue
            low = text.lower()
            if low in seen_p:
                continue
            if low.startswith("copyright ") or "all rights reserved" in low:
                continue
            if needle and needle not in low and needle not in (parser.title or "").lower():
                continue
            seen_p.add(low)
            paragraphs.append(text)
        images = []
        seen_img = set()
        for img in parser.images:
            src = img.get("src", "")
            if not src or src in seen_img:
                continue
            seen_img.add(src)
            images.append({"src": src, "caption": img.get("caption", "")})
        data = {
            "source": source,
            "query": query or "",
            "title": parser.title,
            "date": parser.times[0] if parser.times else "",
            "timestamp": parser.timestamps[0] if parser.timestamps else (parser.times[0] if parser.times else ""),
            "images": images,
            "content": paragraphs,
        }
        with _LOCK:
            _CACHE[key] = (now, data)
        return data

    seen = set()
    stories = []
    for item in parser.links:
        url = item["url"]
        title = item["title"]
        item_key = (title.lower(), url)
        if item_key in seen:
            continue
        if not _is_story(url):
            continue
        if len(title) < 15:
            continue
        if needle and needle not in title.lower() and needle not in url.lower():
            continue
        seen.add(item_key)
        stories.append(item)

    heading_set = {h.lower() for h in parser.headings}
    ranked = []
    rest = []
    for item in stories:
        (ranked if item["title"].lower() in heading_set else rest).append(item)

    items = []
    for item in ranked + rest:
        entry = {"title": item["title"], "url": item["url"]}
        ts = _extract_time(item["title"])
        if ts:
            entry["timestamp"] = ts
        items.append(entry)

    data = {"source": source, "query": query or "", "count": len(items), "items": items}
    with _LOCK:
        _CACHE[key] = (now, data)
    return data
