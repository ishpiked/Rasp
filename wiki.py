import json
import re
from concurrent.futures import ThreadPoolExecutor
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


def _strip_html(text):
    text = re.sub(r"<[^>]+>", " ", text or "")
    return " ".join(text.split()).strip()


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
                "snippet": _strip_html(row.get("snippet") or ""),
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


def _images(title, limit=8):
    url = (
        "https://en.wikipedia.org/w/api.php?action=query&generator=images&format=json&redirects=1"
        f"&titles={quote(title)}&gimlimit=20&prop=imageinfo&iiprop=url|extmetadata&iiurlwidth=1200"
    )
    try:
        data = _fetch_json(url)
    except Exception:
        return []
    pages = (data.get("query") or {}).get("pages", {})
    out = []
    for p in pages.values():
        name = p.get("title", "")
        lower = name.lower()
        if lower.endswith(".svg") or "icon" in lower or "logo" in lower or "ambox" in lower:
            continue
        info = (p.get("imageinfo") or [{}])[0]
        src = info.get("thumburl") or info.get("url") or ""
        if not src or src.lower().endswith(".svg"):
            continue
        meta = info.get("extmetadata") or {}
        caption = _strip_html((meta.get("ImageDescription") or {}).get("value", ""))
        if not caption:
            caption = _strip_html((meta.get("ObjectName") or {}).get("value", ""))
        out.append({"src": src, "caption": caption[:300]})
        if len(out) >= limit:
            break
    return out


def _article(url):
    title = _title_from_url(url)
    if not title:
        return {"source": url, "error": "unsupported wikipedia URL"}
    api = (
        "https://en.wikipedia.org/w/api.php?action=query&prop=extracts|pageimages|info&inprop=url"
        "&explaintext=1&redirects=1&format=json&piprop=original|thumbnail&pithumbsize=1200"
        f"&titles={quote(title)}"
    )

    def _main():
        return _fetch_json(api)

    def _imgs():
        return _images(title.replace("_", " "))

    with ThreadPoolExecutor(max_workers=2) as ex:
        f_main = ex.submit(_main)
        f_imgs = ex.submit(_imgs)
        data = f_main.result()
        extra_images = f_imgs.result()

    page = next(iter((data.get("query") or {}).get("pages", {}).values()), {})
    extract = (page.get("extract") or "").strip()
    paragraphs = [p.strip() for p in re.split(r"\n+", extract) if p.strip()]
    paragraphs = [p for p in paragraphs if len(p) > 30][:60]

    images = []
    thumb = page.get("thumbnail") or {}
    original = page.get("originalimage") or {}
    thumb_src = thumb.get("source") or original.get("source") or ""
    if thumb_src:
        images.append({"src": thumb_src, "caption": ""})

    for img in extra_images:
        if img["src"] not in {i["src"] for i in images}:
            images.append(img)

    return {
        "source": page.get("fullurl") or url,
        "title": page.get("title", title.replace("_", " ")),
        "timestamp": page.get("touched", ""),
        "description": "",
        "images": images,
        "content": paragraphs,
    }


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
        data = _article("https://en.wikipedia.org/wiki/Main_Page")

    with _LOCK:
        _CACHE[key] = (now, data)
    return data
