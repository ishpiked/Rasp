from html.parser import HTMLParser
from threading import Lock
from time import time
from urllib.parse import quote_plus, urlparse
from urllib.request import Request, urlopen

DEFAULT_URL = "https://www.reuters.com/"
TIMEOUT = 6
CACHE_TTL = 300
MAX_BYTES = 220000
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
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
            if src.startswith("//"):
                src = "https:" + src
            if src.startswith("https://") and "reuters" in src and "placeholder" not in src.lower():
                if self._in_figure and not self._figure_img:
                    self._figure_img = src
        if tag == "a":
            href = (attrs.get("href") or "").strip()
            if href.startswith("/"):
                href = "https://www.reuters.com" + href
            if href.startswith("https://www.reuters.com/"):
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
    path = urlparse(url).path
    bad = ("/video/", "/pictures/", "/graphics/", "/authors/", "/tags/")
    if any(part in path for part in bad):
        return False
    # Reuters article URLs usually end with -YYYY-MM-DD/ or contain a long slug.
    return path.count("/") >= 3 and len(path) > 20


def _is_article(url):
    path = urlparse(url).path.rstrip("/")
    return path.count("/") >= 3 and len(path) > 25 and not path.endswith("/site-search")


def _extract_time(text):
    import re

    m = re.search(r"\b(?:\d+\s+(?:min|mins|minute|minutes|hr|hrs|hour|hours|day|days)\s+ago|just now)\b", text, re.I)
    if m:
        return m.group(0)
    m = re.search(r"\b(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},\s+\d{4}\b", text)
    if m:
        return m.group(0)
    return ""


def _clean_link(link):
    url = (link or "").strip() or DEFAULT_URL
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or not (host == "reuters.com" or host.endswith(".reuters.com")):
        raise ValueError("link must be a reuters.com URL")
    return url


def _fetch_page(source):
    req = Request(source, headers=HEADERS)
    try:
        with urlopen(req, timeout=TIMEOUT) as resp:
            return resp.read(MAX_BYTES).decode("utf-8", errors="ignore")
    except Exception as err:
        last = err
        for prefix in ("https://r.jina.ai/http://", "https://defuddle.md/"):
            try:
                alt = prefix + source.removeprefix("https://").removeprefix("http://")
                req2 = Request(alt, headers={"User-Agent": "Mozilla/5.0", "Accept": "text/plain,text/markdown,*/*"})
                with urlopen(req2, timeout=TIMEOUT) as resp:
                    return resp.read(MAX_BYTES).decode("utf-8", errors="ignore")
            except Exception as e:
                last = e
        raise last


def _collect_items(parser, needle):
    seen = set()
    items = []
    for item in parser.links:
        url = item["url"]
        title = item["title"]
        item_key = (title.lower(), url)
        if item_key in seen:
            continue
        if not _is_story(url):
            continue
        if len(title) < 20:
            continue
        if needle and needle not in title.lower() and needle not in url.lower():
            continue
        seen.add(item_key)
        entry = {"title": title, "url": url}
        ts = _extract_time(title)
        if ts:
            entry["timestamp"] = ts
        items.append(entry)
    return items


def scrape(link=None, query=None, limit=10, offset=0):
    source = _clean_link(link)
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
        cached = _CACHE.get(key)
        if cached and now - cached[0] < CACHE_TTL:
            return cached[1]

    if needle and source.rstrip("/") == "https://www.reuters.com":
        items = []
        seen = set()
        page_offset = offset
        while len(items) < limit and page_offset < offset + 60:
            search_url = f"https://www.reuters.com/site-search/?query={quote_plus(needle)}&offset={page_offset}"
            parser = _Parser()
            parser.feed(_fetch_page(search_url))
            page_items = _collect_items(parser, "")
            if not page_items:
                break
            added = 0
            for item in page_items:
                k = (item["title"].lower(), item["url"])
                if k in seen:
                    continue
                seen.add(k)
                items.append(item)
                added += 1
                if len(items) >= limit:
                    break
            if added == 0:
                break
            page_offset += 10
        data = {
            "source": "https://www.reuters.com/site-search/",
            "query": query or "",
            "limit": limit,
            "offset": offset,
            "count": len(items),
            "items": items,
        }
        with _LOCK:
            _CACHE[key] = (now, data)
        return data

    parser = _Parser()
    parser.feed(_fetch_page(source))

    if _is_article(source):
        paragraphs = []
        seen_p = set()
        for text in parser.paragraphs:
            if len(text) < 40:
                continue
            low = text.lower()
            if low in seen_p:
                continue
            if "all rights reserved" in low:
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

    items = _collect_items(parser, needle)
    window = items[offset : offset + limit]
    data = {
        "source": source,
        "query": query or "",
        "limit": limit,
        "offset": offset,
        "count": len(window),
        "items": window,
    }
    with _LOCK:
        _CACHE[key] = (now, data)
    return data
