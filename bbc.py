from html.parser import HTMLParser
from threading import Lock
from time import time
from urllib.parse import urlparse
from urllib.request import Request, urlopen

DEFAULT_URL = "https://www.bbc.com/"
TIMEOUT = 3
CACHE_TTL = 120
MAX_BYTES = 300000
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
        self.headings = []
        self.links = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ("h2", "h3"):
            self._in_heading = True
            self._heading_text = []
        if tag == "a":
            href = (attrs.get("href") or "").strip()
            if href.startswith("/"):
                href = "https://www.bbc.com" + href
            if href.startswith("https://www.bbc.com/"):
                self._in_a = True
                self._href = href
                self._text = []

    def handle_data(self, data):
        text = " ".join(data.split())
        if not text:
            return
        if self._in_heading:
            self._heading_text.append(text)
        if self._in_a:
            self._text.append(text)

    def handle_endtag(self, tag):
        if tag in ("h2", "h3") and self._in_heading:
            title = " ".join(self._heading_text).strip()
            if title:
                self.headings.append(title)
            self._in_heading = False
            self._heading_text = []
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

    items = ranked + rest
    data = {"source": source, "query": query or "", "count": len(items), "items": items}
    with _LOCK:
        _CACHE[key] = (now, data)
    return data
