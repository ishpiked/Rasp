import re
from html import unescape
from html.parser import HTMLParser
from threading import Lock
from time import time
from urllib.parse import quote_plus, urljoin, urlparse
from urllib.request import Request, urlopen

DEFAULT_URL = "https://www.weather.gov/"
TIMEOUT = 8
CACHE_TTL = 300
HEADERS = {"User-Agent": "rasp/1.0 (contact: local)", "Accept": "text/html,*/*"}

_CACHE = {}
_LOCK = Lock()


class _Doc(HTMLParser):
    def __init__(self):
        super().__init__()
        self._skip = 0
        self._tag = None
        self._buf = []
        self._href = ""
        self._a = []
        self._in_a = False
        self.title = ""
        self._in_title = False
        self._title = []
        self.links = []
        self.texts = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ("script", "style", "noscript", "svg"):
            self._skip += 1
            return
        if tag == "title":
            self._in_title = True
            self._title = []
        if tag == "a":
            href = (attrs.get("href") or "").strip()
            if href:
                self._in_a = True
                self._href = href
                self._a = []
        if tag in ("h1", "h2", "h3", "h4", "p", "li", "div", "span", "td", "th"):
            self._tag = tag
            self._buf = []

    def handle_data(self, data):
        if self._skip:
            return
        t = " ".join(data.split())
        if not t:
            return
        if self._in_title:
            self._title.append(t)
        if self._in_a:
            self._a.append(t)
        if self._tag:
            self._buf.append(t)

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "svg"):
            if self._skip:
                self._skip -= 1
            return
        if tag == "title" and self._in_title:
            self.title = " ".join(self._title).strip()
            self._in_title = False
        if tag == "a" and self._in_a:
            txt = " ".join(self._a).strip()
            if txt and self._href:
                self.links.append({"title": txt, "url": self._href})
            self._in_a = False
        if tag == self._tag:
            txt = " ".join(self._buf).strip()
            if txt:
                self.texts.append((tag, txt))
            self._tag = None
            self._buf = []


def _clean_link(link):
    url = (link or "").strip() or DEFAULT_URL
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or not (host.endswith("weather.gov")):
        raise ValueError("link must be a weather.gov URL")
    return url


def _fetch(url):
    req = Request(url, headers=HEADERS)
    with urlopen(req, timeout=TIMEOUT) as resp:
        final = resp.url
        html = resp.read(200000).decode("utf-8", errors="ignore")
    return final, html


def _pick_location(html, query):
    links = re.findall(r'href=["\']([^"\']*MapClick\.php[^"\']+)["\']', html, re.I)
    if not links:
        return None
    q = query.lower().strip().replace(" ", "+")
    best = links[0]
    for href in links:
        text = href.lower()
        if q and f"cityname={q}&" in text:
            # prefer direct city match; for common case prefer NY/NYC
            if "state=ny" in text and ("site=okx" in text or q == "new+york"):
                return href
            best = href
    return best


def _forecast(source, html):
    # Current conditions
    def grab(pattern):
        m = re.search(pattern, html, re.I | re.S)
        return " ".join(unescape(re.sub("<[^>]+>", " ", m.group(1))).split()).strip() if m else ""

    location = grab(r'<h2 class="panel-title">([^<]+)</h2>')
    if not location:
        location = grab(r'<span class="smallTxt">([^<]+)</span>')
    conditions = grab(r'<p class="myforecast-current">([^<]+)</p>')
    temp = grab(r'<p class="myforecast-current-lrg">([^<]+)</p>')
    temp_f = grab(r'<p class="myforecast-current-sm">([^<]+)</p>')

    # Forecast periods
    names = re.findall(r'<p class="period-name[^"]*">([^<]*(?:<br\s*/?>[^<]*)*)</p>', html, re.I)
    descs = re.findall(r'<p class="short-desc[^"]*">([^<]*(?:<br\s*/?>[^<]*)*)</p>', html, re.I)
    temps = re.findall(r'<p class="temp[^"]*">([^<]*(?:<br\s*/?>[^<]*)*)</p>', html, re.I)
    details = re.findall(r'<div class="col-sm-10 forecast-text">([^<]+(?:<[^d][^<]*)*?)</div>', html, re.I)

    def clean(s):
        return " ".join(unescape(re.sub("<[^>]+>", " ", s)).split()).strip()

    periods = []
    for i in range(max(len(names), len(descs), len(temps))):
        p = {}
        if i < len(names):
            p["period"] = clean(names[i])
        if i < len(descs):
            p["forecast"] = clean(descs[i])
        if i < len(temps):
            p["temperature"] = clean(temps[i])
        if p:
            periods.append(p)

    detail_items = []
    # detailed labels
    labels = re.findall(r'<div class="col-sm-2 forecast-label"><b>([^<]+)</b></div>', html, re.I)
    texts = re.findall(r'<div class="col-sm-10 forecast-text">([\s\S]*?)</div>', html, re.I)
    for i in range(min(len(labels), len(texts))):
        detail_items.append({"period": clean(labels[i]), "detail": clean(texts[i])})

    return {
        "source": source,
        "location": location,
        "current": {
            "conditions": conditions,
            "temperature": temp,
            "temperature_alt": temp_f,
        },
        "forecast": periods[:14],
        "details": detail_items[:14],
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

    target = source
    if needle:
        search_url = f"https://forecast.weather.gov/zipcity.php?inputstring={quote_plus(needle)}"
        final, html = _fetch(search_url)
        if "MapClick.php" not in final:
            picked = _pick_location(html, needle)
            if picked:
                picked = picked.replace("&amp;", "&")
                if picked.startswith("//"):
                    picked = "https:" + picked
                elif picked.startswith("/"):
                    picked = "https://forecast.weather.gov" + picked
                final, html = _fetch(picked)
            else:
                data = {
                    "source": final,
                    "query": needle,
                    "error": "No matching US location found (weather.gov supports US locations only).",
                    "forecast": [],
                    "details": [],
                }
                with _LOCK:
                    _CACHE[key] = (now, data)
                return data
        target = final
        data = _forecast(target, html)
        data["query"] = needle
        if not data.get("location") and not data.get("forecast"):
            data["error"] = "No forecast data found for this location (weather.gov supports US locations only)."
        with _LOCK:
            _CACHE[key] = (now, data)
        return data

    final, html = _fetch(target)
    if "MapClick.php" in final or "forecast.weather.gov" in final:
        data = _forecast(final, html)
        data["query"] = needle
        with _LOCK:
            _CACHE[key] = (now, data)
        return data

    # Homepage/generic weather.gov page
    doc = _Doc()
    doc.feed(html)
    seen = set()
    items = []
    for it in doc.links:
        href = it["url"]
        if href.startswith("/"):
            href = urljoin(final, href)
        if "weather.gov" not in href:
            continue
        k = (it["title"].lower(), href)
        if k in seen or len(it["title"]) < 8:
            continue
        seen.add(k)
        items.append({"title": it["title"], "url": href})
    window = items[offset: offset + limit]
    data = {
        "source": final,
        "query": needle,
        "title": doc.title,
        "count": len(window),
        "items": window,
    }
    with _LOCK:
        _CACHE[key] = (now, data)
    return data
