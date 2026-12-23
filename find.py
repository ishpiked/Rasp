from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
import ipaddress
import re
import socket
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

import aljazeera
import bbc
import cbr
import deepmind
import dw
import espn
import gamerant
import guardian
import ign
import nme
import openai as openai_news
import techcrunch
import telegram
import wiki


def _is_bbc(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "bbc.com" or host.endswith(".bbc.com")


def _is_wiki(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "wikipedia.org" or host.endswith(".wikipedia.org")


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
    return host == "deepmind.google" or host.endswith(".deepmind.google")


def _is_openai(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "openai.com" or host.endswith(".openai.com")


def _is_techcrunch(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "techcrunch.com" or host.endswith(".techcrunch.com")


def _is_ign(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "ign.com" or host.endswith(".ign.com")


def _is_gamerant(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "gamerant.com" or host.endswith(".gamerant.com")


def _is_nme(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "nme.com" or host.endswith(".nme.com")


def _is_cbr(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "cbr.com" or host.endswith(".cbr.com")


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


def _assert_public(url):
    # SSRF guard for the generic fetcher: only http(s) URLs whose host
    # resolves exclusively to public addresses may be fetched.
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("unsupported link")
    host = (parsed.hostname or "").lower()
    if not host or host == "localhost" or host.endswith(".local") or host.endswith(".internal"):
        raise ValueError("link host is not allowed")
    try:
        addresses = socket.gethostbyname_ex(host)[2]
    except Exception:
        raise ValueError("link host could not be resolved")
    if not addresses:
        raise ValueError("link host could not be resolved")
    for ip in addresses:
        try:
            addr = ipaddress.ip_address(ip)
        except Exception:
            continue
        if (
            addr.is_private
            or addr.is_loopback
            or addr.is_link_local
            or addr.is_multicast
            or addr.is_reserved
            or addr.is_unspecified
        ):
            raise ValueError("link host is not allowed")


class _GuardedRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _assert_public(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _page(url):
    _assert_public(url)
    req = Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; rasp/1.0)", "Accept": "text/html,*/*"})
    with build_opener(_GuardedRedirect()).open(req, timeout=6) as resp:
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


def _parse_dt(value):
    if not value or not isinstance(value, str):
        return None
    s = value.strip()
    if not s:
        return None
    try:
        # ISO
        iso = s.replace("Z", "+00:00")
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        pass
    try:
        dt = parsedate_to_datetime(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _score_item(item, query, now):
    title = str(item.get("title") or "")
    desc = str(item.get("description") or item.get("snippet") or "")
    url = str(item.get("url") or "")
    hay = f"{title} {desc} {url}".lower()
    score = 0.0

    q = (query or "").strip().lower()
    if q:
        tokens = [t for t in re.split(r"\s+", q) if t]
        if tokens:
            hits = sum(1 for t in tokens if t in hay)
            score += hits * 3.0
            if q in hay:
                score += 6.0
            if q in title.lower():
                score += 4.0
    else:
        # no query: prefer latest feeds
        score += 1.0

    dt = _parse_dt(item.get("date") or item.get("timestamp") or item.get("published"))
    if dt:
        age_days = max(0.0, (now - dt).total_seconds() / 86400.0)
        # newer = higher score; decay over time
        recency = max(0.0, 30.0 - age_days) / 30.0  # 0..1 over ~30 days
        score += recency * 8.0
        item["_ts"] = dt.isoformat()
    return score


SEARCH_BUDGET_S = 2.5


def _espn_search(q, per, offset):
    items = []
    sport_urls = []
    if q:
        ql = q.lower()
        sport_urls = ["https://www.espn.in/football/scoreboard", "https://www.espn.in/nba/scoreboard", "https://www.espn.in/cricket/scores"]
        if any(w in ql for w in ("nba", "basketball", "lakers", "celtics", "warriors")):
            sport_urls = ["https://www.espn.in/nba/scoreboard"] + sport_urls
        if any(w in ql for w in ("cricket", "ipl", "t20", "odi", "test")):
            sport_urls = ["https://www.espn.in/cricket/scores"] + sport_urls

    def _run_listing():
        try:
            return (espn.scrape("https://www.espn.in/", q, per, offset) or {}).get("items", [])
        except Exception:
            return []

    def _run_board(url):
        try:
            return espn.scrape(url, "", 20, 0) or {}
        except Exception:
            return {}

    # Listing + scoreboards in parallel instead of serially.
    boards = []
    with ThreadPoolExecutor(max_workers=3) as ex:
        futs = {ex.submit(_run_listing): "listing"}
        for url in sport_urls[:2]:
            futs[ex.submit(_run_board, url)] = url
        for fut, tag in futs.items():
            try:
                res = fut.result()
            except Exception:
                continue
            if tag == "listing":
                items.extend(res or [])
            else:
                boards.append((tag, res or {}))

    if q:
        ql = q.lower()
        stop = {"latest", "match", "game", "today", "vs", "v", "in", "the", "of", "a", "an", "for", "to", "and", "on", "at", "with", "from", "news", "live", "update", "updates"}
        tokens = [t for t in re.split(r"\s+", ql) if len(t) > 2 and t not in stop]
        for board_url, data in boards:
            for ev in (data.get("events") or []):
                name = str(ev.get("name") or "")
                teams = " ".join(str(t.get("name") or t.get("abbrev") or "") for t in (ev.get("teams") or []))
                hay = (name + " " + teams).lower()
                if tokens:
                    matches = sum(1 for t in tokens if t in hay)
                    strong = any(len(t) >= 5 and t in hay for t in tokens)
                    if matches == 0:
                        continue
                    if len(tokens) >= 2 and matches < 2 and not strong:
                        continue
                title = name or teams
                status = ev.get("status") or ""
                if status: title = f"{title} ({status})"
                link = ev.get("link") or board_url
                items.append({"title": title, "url": link, "date": ev.get("date") or ""})
    # dedupe by url
    seen = set(); out = []
    for it in items:
        u = it.get('url')
        if not u or u in seen: continue
        seen.add(u); out.append(it)
    return {"items": out}


# Unified search sources. Add new providers here (one line) to include them automatically.
SEARCH_SOURCES = [
    ("bbc", lambda q, per, offset: bbc.scrape("https://www.bbc.com/", q, per, offset)),
    ("aljazeera", lambda q, per, offset: aljazeera.scrape("https://www.aljazeera.com/", q, per, offset)),
    ("guardian", lambda q, per, offset: guardian.scrape("https://www.theguardian.com/", q, per, offset)),
    ("dw", lambda q, per, offset: dw.scrape("https://www.dw.com/en/", q, per, offset)),
    ("wiki", lambda q, per, offset: wiki.scrape("https://en.wikipedia.org/wiki/Main_Page", q, per, offset) if q else {"items": []}),
    ("techcrunch", lambda q, per, offset: techcrunch.scrape("https://techcrunch.com/", q, per, offset)),
    ("ign", lambda q, per, offset: ign.scrape("https://www.ign.com/", q, per, offset)),
    ("gamerant", lambda q, per, offset: gamerant.scrape("https://gamerant.com/", q, per, offset)),
    ("nme", lambda q, per, offset: nme.scrape("https://www.nme.com/", q, per, offset)),
    ("cbr", lambda q, per, offset: cbr.scrape("https://www.cbr.com/", q, per, offset)),
    ("openai", lambda q, per, offset: openai_news.scrape("https://openai.com/news/", q, per, offset)),
    ("deepmind", lambda q, per, offset: deepmind.scrape("https://deepmind.google/blog/", q, per, offset)),
    ("telegram", lambda q, per, offset: telegram.scrape("https://telegram.org/blog", q, per, offset)),
    ("espn", lambda q, per, offset: _espn_search(q, per, offset)),
]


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

    per = max(4, min(8, limit if limit >= 6 else limit + 2))

    def _run(name, fn):
        try:
            data = fn(q, per, offset) or {}
            rows = data.get("items", []) if isinstance(data, dict) else []
            return (name, list(rows or []))
        except Exception:
            return (name, [])

    results = {}
    ex = ThreadPoolExecutor(max_workers=len(SEARCH_SOURCES))
    try:
        futs = {ex.submit(_run, name, fn): name for name, fn in SEARCH_SOURCES}
        try:
            for f in as_completed(futs, timeout=SEARCH_BUDGET_S):
                try:
                    name, items_list = f.result()
                except Exception:
                    continue
                results[name] = items_list
        except Exception:
            # Budget exceeded: keep sources that finished, drop stalled ones.
            pass
    finally:
        ex.shutdown(wait=False, cancel_futures=True)

    now = datetime.now(timezone.utc)
    # Round-robin across every source that returned items (no source excluded).
    order = [name for name, _ in SEARCH_SOURCES]
    buckets = []
    for name in order:
        rows = [{"source": name, **it} for it in results.get(name, []) if isinstance(it, dict)]
        # score and sort within source (most relevant/latest first)
        scored = []
        for it in rows:
            s = _score_item(it, q, now)
            it["_score"] = s
            scored.append(it)
        if q:
            stop = {"latest","match","game","today","vs","v","in","the","of","a","an","for","to","and","on","at","with","from","news","live","update","updates"}
            tokens = [t for t in re.split(r"\s+", q.lower()) if len(t) > 2 and t not in stop] or [t for t in re.split(r"\s+", q.lower()) if t]
            # keep items that match query; prefer stronger matches
            def _matches(it):
                hay = (str(it.get("title") or "") + " " + str(it.get("description") or "") + " " + str(it.get("url") or "")).lower()
                m = sum(1 for t in tokens if t in hay)
                strong = any(len(t) >= 5 and t in hay for t in tokens)
                if m == 0:
                    return False
                if len(tokens) >= 2 and m < 2 and not strong:
                    return False
                return True
            matched = [it for it in scored if _matches(it)]
            scored = matched if matched else scored
        scored.sort(key=lambda x: (x.get("_score", 0), x.get("_ts", "")), reverse=True)
        # clean internal fields
        clean_rows = []
        for it in scored:
            it.pop("_score", None)
            it.pop("_ts", None)
            clean_rows.append(it)
        if clean_rows:
            buckets.append(clean_rows)

    items = []
    while len(items) < limit and buckets:
        next_buckets = []
        for bucket in buckets:
            if len(items) >= limit:
                break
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
        data = dict(bbc.scrape(target, "", 10, 0))
        data["source_type"] = "bbc"
        return data
    if _is_wiki(target):
        data = dict(wiki.scrape(target, "", 10, 0))
        data["source_type"] = "wiki"
        return data
    if _is_espn(target):
        data = dict(espn.scrape(target, "", 10, 0))
        data["source_type"] = "espn"
        return data
    if _is_aljazeera(target):
        data = dict(aljazeera.scrape(target, "", 10, 0))
        data["source_type"] = "aljazeera"
        return data
    if _is_dw(target):
        data = dict(dw.scrape(target, "", 10, 0))
        data["source_type"] = "dw"
        return data
    if _is_guardian(target):
        data = dict(guardian.scrape(target, "", 10, 0))
        data["source_type"] = "guardian"
        return data
    if _is_telegram(target):
        data = dict(telegram.scrape(target, "", 10, 0))
        data["source_type"] = "telegram"
        return data
    if _is_deepmind(target):
        data = dict(deepmind.scrape(target, "", 10, 0))
        data["source_type"] = "deepmind"
        return data
    if _is_openai(target):
        data = dict(openai_news.scrape(target, "", 10, 0))
        data["source_type"] = "openai"
        return data
    if _is_techcrunch(target):
        data = dict(techcrunch.scrape(target, "", 10, 0))
        data["source_type"] = "techcrunch"
        return data
    if _is_ign(target):
        data = dict(ign.scrape(target, "", 10, 0))
        data["source_type"] = "ign"
        return data
    if _is_gamerant(target):
        data = dict(gamerant.scrape(target, "", 10, 0))
        data["source_type"] = "gamerant"
        return data
    if _is_nme(target):
        data = dict(nme.scrape(target, "", 10, 0))
        data["source_type"] = "nme"
        return data
    if _is_cbr(target):
        data = dict(cbr.scrape(target, "", 10, 0))
        data["source_type"] = "cbr"
        return data
    return _page(target)
