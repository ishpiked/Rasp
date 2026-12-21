from html.parser import HTMLParser
from threading import Lock
from time import time
from urllib.parse import quote_plus, urlparse
from urllib.request import Request, urlopen

DEFAULT_URL = "https://www.accuweather.com/"
TIMEOUT = 6
CACHE_TTL = 300
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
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
        self._in_h = False
        self._h = []
        self._in_p = False
        self._p = []
        self.links = []
        self.headings = []
        self.paragraphs = []
        self.title = ""
        self._in_title = False
        self._title = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ("script", "style", "noscript", "svg"):
            self._skip += 1
            return
        if tag == "title":
            self._in_title = True
            self._title = []
        if tag in ("h1", "h2", "h3"):
            self._in_h = True
            self._h = []
        if tag == "p":
            self._in_p = True
            self._p = []
        if tag == "a":
            href = (attrs.get("href") or "").strip()
            if href.startswith("/"):
                href = "https://www.accuweather.com" + href
            if href.startswith("https://www.accuweather.com/"):
                self._in_a = True
                self._href = href
                self._text = []

    def handle_data(self, data):
        if self._skip:
            return
        text = " ".join(data.split())
        if not text:
            return
        if self._in_title:
            self._title.append(text)
        if self._in_h:
            self._h.append(text)
        if self._in_p:
            self._p.append(text)
        if self._in_a:
            self._text.append(text)

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "svg"):
            if self._skip:
                self._skip -= 1
            return
        if tag == "title" and self._in_title:
            self.title = " ".join(self._title).strip()
            self._in_title = False
        if tag in ("h1", "h2", "h3") and self._in_h:
            t = " ".join(self._h).strip()
            if t:
                self.headings.append(t)
            self._in_h = False
        if tag == "p" and self._in_p:
            t = " ".join(self._p).strip()
            if len(t) > 30:
                self.paragraphs.append(t)
            self._in_p = False
        if tag == "a" and self._in_a:
            t = " ".join(self._text).strip()
            if t and self._href:
                self.links.append({"title": t, "url": self._href})
            self._in_a = False


def _clean_link(link):
    url = (link or "").strip() or DEFAULT_URL
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or not (host == "accuweather.com" or host.endswith(".accuweather.com")):
        raise ValueError("link must be an accuweather.com URL")
    return url


def _fetch(source):
    req = Request(source, headers=HEADERS)
    try:
        with urlopen(req, timeout=TIMEOUT) as resp:
            return resp.read(250000).decode("utf-8", errors="ignore")
    except Exception as err:
        last = err
        for prefix in ("https://r.jina.ai/http://",):
            try:
                alt = prefix + source.removeprefix("https://").removeprefix("http://")
                req2 = Request(alt, headers={"User-Agent": "Mozilla/5.0", "Accept": "text/plain,text/markdown,*/*"})
                with urlopen(req2, timeout=TIMEOUT) as resp:
                    return resp.read(250000).decode("utf-8", errors="ignore")
            except Exception as e:
                last = e
        raise last


def scrape(link=None, query=None, limit=10, offset=0):
    source = _clean_link(link)
    needle = " ".join((query or "").split())
    try:
        limit = max(1, min(int(limit), 20))
    except Exception:
        limit = 10
    try:
        offset = max(0, int(offset))
    except Exception:
        offset = 0

    if needle and source.rstrip("/") == "https://www.accuweather.com":
        source = f"https://www.accuweather.com/en/search-locations?query={quote_plus(needle)}"

    key = (source, needle, limit, offset)
    now = time()
    with _LOCK:
        cached = _CACHE.get(key)
        if cached and now - cached[0] < CACHE_TTL:
            return cached[1]

    html_text = _fetch(source)
    p = _Parser()
    p.feed(html_text)

    seen = set()
    items = []
    for item in p.links:
        title = item["title"]
        url = item["url"]
        k = (title.lower(), url)
        if k in seen or len(title) < 8:
            continue
        seen.add(k)
        items.append({"title": title, "url": url})

    window = items[offset: offset + limit]
    content = p.paragraphs[:20]
    title = p.title
    headings = p.headings[:20]

    # Fallback for markdown/blocked pages (e.g. consent wall)
    if not window and not content:
        lines = [ln.strip("# ").strip() for ln in html_text.splitlines() if ln.strip()]
        lines = [
            ln for ln in lines
            if not ln.startswith("URL Source:") and not ln.startswith("Markdown Content:") and not ln.startswith("Final URL:")
        ]
        if lines and not title:
            title = lines[0][:200]
        content = [ln for ln in lines[1:40] if len(ln) > 30][:20]

    data = {
        "source": source,
        "query": needle,
        "title": title,
        "headings": headings,
        "count": len(window),
        "items": window,
        "content": content,
    }
    with _LOCK:
        _CACHE[key] = (now, data)
    return data
