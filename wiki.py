import json
from threading import Lock
from time import time
from urllib.parse import quote, quote_plus, urlparse
from urllib.request import Request, urlopen

DEFAULT_URL = "https://en.wikipedia.org/wiki/Main_Page"
TIMEOUT = 6
CACHE_TTL = 300
HEADERS = {
    "User-Agent": "rasp/1.0 (https://raspie.vercel.app/)",
    "Accept": "application/json,text/html,*/*",
}

_CACHE = {}
_LOCK = Lock()


def _clean_link(link):
    url = (link or "").strip() or DEFAULT_URL
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or not (host == "en.wikipedia.org" or host.endswith(".wikipedia.org")):
        raise ValueError("link must be a wikipedia.org URL")
    return url


def _fetch_json(url):
    req = Request(url, headers=HEADERS)
    with urlopen(req, timeout=TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8", errors="ignore"))


def _title_from_url(url):
    parsed = urlparse(url)
    path = parsed.path
    if path.startswith("/wiki/"):
        return path.split("/wiki/", 1)[1]
    return ""


def _search(query, limit, offset):
    api = (
        "https://en.wikipedia.org/w/api.php?action=query&list=search&format=json"
        f"&srsearch={quote_plus(query)}&srlimit={limit}&sroffset={offset}"
    )
    data = _fetch_json(api)
    items = []
    for row in data.get("query", {}).get("search", []):
        title = row.get("title", "")
        items.append(
            {
                "title": title,
                "url": f"https://en.wikipedia.org/wiki/{quote(title.replace(' ', '_'))}",
                "timestamp": row.get("timestamp", ""),
                "snippet": " ".join((row.get("snippet") or "").replace('<span class="searchmatch">', "").replace("</span>", "").split()),
            }
        )
    return {
        "source": "https://en.wikipedia.org/w/index.php",
        "query": query,
        "limit": limit,
        "offset": offset,
        "count": len(items),
        "items": items,
    }


def _article(url):
    title = _title_from_url(url)
    if not title:
        return {"source": url, "error": "unsupported wikipedia URL"}
    api = f"https://en.wikipedia.org/api/rest_v1/page/summary/{quote(title, safe='')}"
    data = _fetch_json(api)
    image = ""
    thumb = data.get("thumbnail") or {}
    original = data.get("originalimage") or {}
    if thumb.get("source"):
        image = thumb.get("source")
    elif original.get("source"):
        image = original.get("source")
    out = {
        "source": data.get("content_urls", {}).get("desktop", {}).get("page", url),
        "title": data.get("title", title.replace("_", " ")),
        "timestamp": data.get("timestamp", ""),
        "description": data.get("description", ""),
        "content": [data.get("extract", "")] if data.get("extract") else [],
    }
    if image:
        out["images"] = [{"src": image, "caption": data.get("description", "")}]
    else:
        out["images"] = []
    return out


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

    key = (source, needle, limit, offset)
    now = time()
    with _LOCK:
        cached = _CACHE.get(key)
        if cached and now - cached[0] < CACHE_TTL:
            return cached[1]

    if needle:
        data = _search(needle, limit, offset)
    elif _title_from_url(source) and _title_from_url(source) != "Main_Page":
        data = _article(source)
    else:
        # Default: show featured/main-page style links via search-less trending fallback not available;
        # return main page summary.
        data = _article("https://en.wikipedia.org/wiki/Main_Page")

    with _LOCK:
        _CACHE[key] = (now, data)
    return data
