from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from urllib.parse import urlparse
from urllib.request import Request, urlopen

import aljazeera
import bbc
import deepmind
import dw
import espn
import guardian
import openai as openai_news
import techcrunch
import telegram
import wiki


def _is_bbc(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "bbc.com" or host.endswith(".bbc.com")


def _is_wiki(url):
    host = (urlparse(url).hostname or "").lower()
    return host.endswith("wikipedia.org")


def _is_espn(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "espn.in" or host.endswith(".espn.in") or host == "espn.com" or host.endswith(".espn.com")


def _is_aljazeera(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "aljazeera.com" or host.endswith(".aljazeera.com")


def _is_dw(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "dw.com" or host.endswith(".dw.com")


def _is_guardian(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "theguardian.com" or host.endswith(".theguardian.com")



def _is_telegram(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "telegram.org" or host.endswith(".telegram.org")


def _is_deepmind(url):
    host = (urlparse(url).hostname or "").lower()
    return "deepmind.google" in host


def _is_openai(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "openai.com" or host.endswith(".openai.com")


def _is_techcrunch(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "techcrunch.com" or host.endswith(".techcrunch.com")


class _Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self._skip = 0
        self._in_h1 = False
        self._h1 = []
        self._in_p = False
        self._p = []
        self._in_title = False
        self._title = []
        self._in_figcaption = False
        self._figcaption = []
        self._in_figure = False
        self._figure_img = ""
        self.title = ""
        self.h1 = ""
        self.paragraphs = []
        self.images = []
        self.meta_image = ""
        self.meta_desc = ""

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ("script", "style", "noscript", "svg"):
            self._skip += 1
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
        if tag == "figure":
            self._in_figure = True
            self._figure_img = ""
            self._figcaption = []
        if tag == "figcaption":
            self._in_figcaption = True
            self._figcaption = []
        if tag == "meta":
            key = (attrs.get("property") or attrs.get("name") or "").lower()
            content = (attrs.get("content") or "").strip()
            if content and key in ("og:image", "twitter:image") and not self.meta_image:
                self.meta_image = content
            if content and key in ("og:description", "description") and not self.meta_desc:
                self.meta_desc = content
        if tag == "img":
            src = (attrs.get("src") or "").strip()
            if src.startswith("//"):
                src = "https:" + src
            if src.startswith("http") and not src.lower().endswith(".svg"):
                if self._in_figure and not self._figure_img:
                    self._figure_img = src
                elif not self._in_figure and not self.meta_image:
                    pass

    def handle_data(self, data):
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
        if self._in_figcaption:
            self._figcaption.append(text)

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "svg"):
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
        if tag == "figcaption":
            self._in_figcaption = False
        if tag == "figure" and self._in_figure:
            cap = " ".join(self._figcaption).strip()
            if self._figure_img:
                self.images.append({"src": self._figure_img, "caption": cap})
            self._in_figure = False


def _page(url):
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("unsupported link")
    req = Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; rasp/1.0)", "Accept": "text/html,*/*"})
    with urlopen(req, timeout=6) as resp:
        html_text = resp.read(250000).decode("utf-8", errors="ignore")
    p = _Page()
    p.feed(html_text)
    paragraphs = []
    seen = set()
    for t in p.paragraphs:
        if len(t) < 40:
            continue
        k = t.lower()
        if k in seen:
            continue
        seen.add(k)
        paragraphs.append(t)
    images = []
    if p.meta_image:
        images.append({"src": p.meta_image, "caption": ""})
    for im in p.images:
        if im["src"] not in {i["src"] for i in images}:
            images.append(im)
    return {
        "source": url,
        "source_type": "page",
        "title": p.h1 or p.title,
        "description": p.meta_desc,
        "images": images[:10],
        "content": paragraphs[:60],
    }


def search(query, limit=10, offset=0):
    q = " ".join((query or "").split())
    try:
        limit = max(1, min(int(limit), 20))
    except Exception:
        limit = 10
    try:
        offset = max(0, int(offset))
    except Exception:
        offset = 0

    per = max(3, min(6, limit))

    def _bbc():
        try:
            return ("bbc", bbc.scrape("https://www.bbc.com/", q, per, offset).get("items", []))
        except Exception:
            return ("bbc", [])

    def _wiki():
        if not q:
            return ("wiki", [])
        try:
            return ("wiki", wiki.scrape("https://en.wikipedia.org/wiki/Main_Page", q, per, offset).get("items", []))
        except Exception:
            return ("wiki", [])

    def _aljazeera():
        try:
            return ("aljazeera", aljazeera.scrape("https://www.aljazeera.com/", q, per, offset).get("items", []))
        except Exception:
            return ("aljazeera", [])

    def _guardian():
        try:
            return ("guardian", guardian.scrape("https://www.theguardian.com/", q, per, offset).get("items", []))
        except Exception:
            return ("guardian", [])

    def _dw():
        try:
            return ("dw", dw.scrape("https://www.dw.com/en/", q, per, offset).get("items", []))
        except Exception:
            return ("dw", [])

    def _techcrunch():
        try:
            return ("techcrunch", techcrunch.scrape("https://techcrunch.com/", q, per, offset).get("items", []))
        except Exception:
            return ("techcrunch", [])

    def _openai():
        try:
            return ("openai", openai_news.scrape("https://openai.com/news/", q, per, offset).get("items", []))
        except Exception:
            return ("openai", [])

    def _deepmind():
        try:
            return ("deepmind", deepmind.scrape("https://deepmind.google/blog/", q, per, offset).get("items", []))
        except Exception:
            return ("deepmind", [])

    def _telegram():
        try:
            return ("telegram", telegram.scrape("https://telegram.org/blog", q, per, offset).get("items", []))
        except Exception:
            return ("telegram", [])

    def _espn():
        try:
            return ("espn", espn.scrape("https://www.espn.in/", q, per, offset).get("items", []))
        except Exception:
            return ("espn", [])

    jobs = [_bbc, _wiki, _aljazeera, _guardian, _dw, _techcrunch, _openai, _deepmind, _telegram, _espn]
    results = {}
    with ThreadPoolExecutor(max_workers=len(jobs)) as ex:
        futs = [ex.submit(fn) for fn in jobs]
        for f in futs:
            try:
                name, items_list = f.result()
            except Exception:
                continue
            results[name] = list(items_list or [])

    # priority order: news/world + reference + tech + sports (mixed)
    order = ["bbc", "aljazeera", "guardian", "dw", "wiki", "techcrunch", "openai", "deepmind", "telegram", "espn"]
    buckets = []
    for name in order:
        rows = []
        for it in results.get(name, []):
            if not isinstance(it, dict):
                continue
            rows.append({"source": name, **it})
        if rows:
            buckets.append(rows)

    items = []
    while len(items) < limit and buckets:
        next_buckets = []
        for bucket in buckets:
            if len(items) >= limit:
                break
            if bucket:
                items.append(bucket.pop(0))
            if bucket:
                next_buckets.append(bucket)
        buckets = next_buckets

    return {
        "query": q,
        "limit": limit,
        "offset": offset,
        "count": len(items),
        "sources": [name for name in order if results.get(name)],
        "items": items,
    }


def link(url):
    target = (url or "").strip()
    if not target:
        raise ValueError("link is required")
    if _is_bbc(target):
        data = bbc.scrape(target, "", 10, 0)
        data["source_type"] = "bbc"
        return data
    if _is_wiki(target):
        data = wiki.scrape(target, "", 10, 0)
        data["source_type"] = "wiki"
        return data
    if _is_espn(target):
        data = espn.scrape(target, "", 10, 0)
        data["source_type"] = "espn"
        return data
    if _is_aljazeera(target):
        data = aljazeera.scrape(target, "", 10, 0)
        data["source_type"] = "aljazeera"
        return data
    if _is_dw(target):
        data = dw.scrape(target, "", 10, 0)
        data["source_type"] = "dw"
        return data
    if _is_guardian(target):
        data = guardian.scrape(target, "", 10, 0)
        data["source_type"] = "guardian"
        return data
    if _is_telegram(target):
        data = telegram.scrape(target, "", 10, 0)
        data["source_type"] = "telegram"
        return data
    if _is_deepmind(target):
        data = deepmind.scrape(target, "", 10, 0)
        data["source_type"] = "deepmind"
        return data
    if _is_openai(target):
        data = openai_news.scrape(target, "", 10, 0)
        data["source_type"] = "openai"
        return data
    if _is_techcrunch(target):
        data = techcrunch.scrape(target, "", 10, 0)
        data["source_type"] = "techcrunch"
        return data
    return _page(target)
