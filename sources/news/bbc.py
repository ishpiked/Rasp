from html.parser import HTMLParser
from threading import Lock
from time import time
from urllib.parse import urlparse
import guard

DEFAULT_URL = "https://www.bbc.com/"
TIMEOUT = 6
CACHE_TTL = 300
MAX_BYTES = 300000
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; rasp/1.0; +https://www.bbc.com/)",
    "Accept": "text/html,application/xhtml+xml",
    "Accept-Encoding": "identity",
}

SECTIONS = {
    "news": "https://www.bbc.com/news",
    "sport": "https://www.bbc.com/sport",
    "sports": "https://www.bbc.com/sport",
    "business": "https://www.bbc.com/business",
    "technology": "https://www.bbc.com/technology",
    "tech": "https://www.bbc.com/technology",
    "health": "https://www.bbc.com/health",
    "science": "https://www.bbc.com/innovation",
    "culture": "https://www.bbc.com/culture",
    "arts": "https://www.bbc.com/arts",
    "travel": "https://www.bbc.com/travel",
    "future": "https://www.bbc.com/future-planet",
    "earth": "https://www.bbc.com/future-planet",
    "world": "https://www.bbc.com/news/world",
    "us": "https://www.bbc.com/news/us-canada",
    "uk": "https://www.bbc.com/news/uk",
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
    # Sport/story pages often use numeric IDs (e.g. /sport/football/66291755)
    parts = [p for p in path.split("/") if p]
    if len(parts) >= 3 and parts[-1].isdigit():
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


def _fetch_page(source, max_bytes=None):
    limit = max_bytes or MAX_BYTES
    return guard.fetch_text(source, headers=HEADERS, timeout=TIMEOUT, max_bytes=limit, allowed_hosts={'bbc.co.uk', 'bbc.com'})


_JUNK_TITLES = {"set preferred source", "sign in", "register"}


def _collect_items(parser, needle):
    seen = set()
    stories = []
    for item in parser.links:
        url = item["url"]
        title = " ".join(item["title"].split()).strip()
        if title.lower() in _JUNK_TITLES:
            continue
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
        stories.append({"title": title, "url": url})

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
    return items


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

    base = source.rstrip("/") == "https://www.bbc.com"
    section = SECTIONS.get(topic, "https://www.bbc.com/" + topic.strip("/")) if topic else source
    if topic and base:
        source = section

    key = (source, needle, limit, offset, topic)
    now = time()
    with _LOCK:
        cached = _CACHE.get(key)
        if cached and now - cached[0] < CACHE_TTL:
            return cached[1]

    # For search terms, use BBC search pages so we can go beyond the latest homepage links.
    if needle and (base or topic):
        search_source = "https://www.bbc.com/search"
        items = []
        seen = set()
        page = 1 + (offset // 10)
        skip = offset % 10
        section_path = urlparse(section).path.rstrip("/") if topic else ""
        while len(items) < (skip + limit) and page <= 10:
            search_url = f"https://www.bbc.com/search?q={needle.replace(' ', '+')}&page={page}"
            parser = _Parser()
            parser.feed(_fetch_page(search_url))
            page_items = _collect_items(parser, "")
            if not page_items:
                break
            for item in page_items:
                k = (item["title"].lower(), item["url"])
                if k in seen:
                    continue
                if section_path and not urlparse(item["url"]).path.startswith(section_path):
                    continue
                seen.add(k)
                items.append(item)
            page += 1
        window = items[skip : skip + limit]
        data = {
            "source": search_source,
            "query": query or "",
            "filter": topic,
            "limit": limit,
            "offset": offset,
            "count": len(window),
            "items": window,
        }
        with _LOCK:
            guard.cache_put(_CACHE, key, (now, data), 256)
        return data

    parser = _Parser()
    # BBC article HTML (Next.js payload first, body later) often exceeds
    # 140KB; truncating there yields title/images but zero paragraphs.
    size = 2000000 if _is_article(source) else MAX_BYTES
    parser.feed(_fetch_page(source, size))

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
            guard.cache_put(_CACHE, key, (now, data), 256)
        return data

    items = _collect_items(parser, needle)
    window = items[offset : offset + limit]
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
        guard.cache_put(_CACHE, key, (now, data), 256)
    return data
