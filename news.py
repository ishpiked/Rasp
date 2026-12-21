import html
import re
from email.utils import parsedate_to_datetime
from threading import Lock
from time import time
from urllib.parse import parse_qs, quote_plus, urlparse
from urllib.request import Request, urlopen
from xml.etree import ElementTree

DEFAULT_URL = "https://news.google.com/home?hl=en-IN&gl=IN&ceid=IN:en"
TIMEOUT = 6
CACHE_TTL = 300
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; rasp/1.0)",
    "Accept": "application/rss+xml,application/xml,text/xml,*/*",
}

_CACHE = {}
_LOCK = Lock()


def _clean_link(link):
    url = (link or "").strip() or DEFAULT_URL
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or not (host == "news.google.com" or host.endswith(".google.com")):
        raise ValueError("link must be a news.google.com URL")
    return url


def _rss_url(source, query):
    parsed = urlparse(source)
    qs = parse_qs(parsed.query)
    hl = (qs.get("hl") or ["en-IN"])[0]
    gl = (qs.get("gl") or ["IN"])[0]
    ceid = (qs.get("ceid") or ["IN:en"])[0]
    base = f"hl={quote_plus(hl)}&gl={quote_plus(gl)}&ceid={quote_plus(ceid)}"
    if query:
        return f"https://news.google.com/rss/search?q={quote_plus(query)}&{base}"
    return f"https://news.google.com/rss?{base}"


def _text(node, name):
    el = node.find(name)
    return (el.text or "").strip() if el is not None and el.text else ""


def _ts(value):
    if not value:
        return ""
    try:
        return parsedate_to_datetime(value).isoformat()
    except Exception:
        return value


def _strip(text):
    text = html.unescape(text or "")
    text = re.sub(r"<[^>]+>", " ", text)
    return " ".join(text.split()).strip()


def _fetch(url):
    req = Request(url, headers=HEADERS)
    with urlopen(req, timeout=TIMEOUT) as resp:
        return resp.read().decode("utf-8", errors="ignore")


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

    parsed = urlparse(source)
    if "/rss/articles/" in parsed.path or "/articles/" in parsed.path:
        return {
            "source": source,
            "error": "Google News article redirect URLs cannot be resolved directly. Use /news for the feed, or pass the publisher article URL to /link.",
            "items": [],
            "count": 0,
        }

    rss = _rss_url(source, needle)
    key = (rss, limit, offset)
    now = time()
    with _LOCK:
        cached = _CACHE.get(key)
        if cached and now - cached[0] < CACHE_TTL:
            return cached[1]

    xml = _fetch(rss)
    root = ElementTree.fromstring(xml)
    items = []
    for item in root.findall(".//item"):
        title = _text(item, "title")
        link_url = _text(item, "link")
        pub = _text(item, "pubDate")
        desc = _strip(_text(item, "description"))
        source_name = ""
        source_el = item.find("source")
        if source_el is not None and source_el.text:
            source_name = source_el.text.strip()
        row = {
            "title": title,
            "url": link_url,
            "timestamp": _ts(pub),
        }
        if source_name:
            row["publisher"] = source_name
        if desc:
            row["description"] = desc[:300]
        items.append(row)

    window = items[offset : offset + limit]
    data = {
        "source": rss,
        "query": needle,
        "limit": limit,
        "offset": offset,
        "count": len(window),
        "items": window,
    }
    with _LOCK:
        _CACHE[key] = (now, data)
    return data
