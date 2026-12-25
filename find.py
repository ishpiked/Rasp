from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
import re
import threading
import time
from urllib.parse import urlparse

import guard

from sources.entertainment import (
    ann,
    animecorner,
    cbr,
    collider,
    comicbook,
    gamerant,
    ign,
    nme,
    screenrant,
)
from sources.news import aljazeera, bbc, dw, guardian, hn, telegram, sciencedaily, phys, nasa, quanta, thehackernews, securityweek, krebs, conversation, thehill, newshour, msf, cointelegraph, medicalxpress, mitnews
from sources.reference import wiki, worldbank, owid, fed, boe, who, geonames, usgs, arxiv, medlineplus, cisa, wiktionary, gutenberg
from sources.sports import espn, yahoosports, skysports
from sources.tech import deepmind, techcrunch, theverge, theregister, techradar, phoronix, androidauthority, tomshardware, bleepingcomputer, arstechnica
from sources.tech import openai as openai_news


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


def _is_hn(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "hacker-news.firebaseio.com"

def _is_sciencedaily(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "sciencedaily.com" or host.endswith(".sciencedaily.com")

def _is_phys(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "phys.org" or host.endswith(".phys.org")

def _is_nasa(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "nasa.gov" or host.endswith(".nasa.gov")

def _is_quanta(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "quantamagazine.org" or host.endswith(".quantamagazine.org")


def _is_thehackernews(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "thehackernews.com" or host.endswith(".thehackernews.com")

def _is_securityweek(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "securityweek.com" or host.endswith(".securityweek.com")

def _is_krebs(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "krebsonsecurity.com" or host.endswith(".krebsonsecurity.com")

def _is_firstpost(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "firstpost.com" or host.endswith(".firstpost.com")

def _is_conversation(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "theconversation.com" or host.endswith(".theconversation.com")

def _is_thehill(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "thehill.com" or host.endswith(".thehill.com")

def _is_newshour(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "pbs.org" or host.endswith(".pbs.org")

def _is_usgs(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "usgs.gov" or host.endswith(".usgs.gov")

def _is_arxiv(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "arxiv.org" or host.endswith(".arxiv.org")

def _is_medlineplus(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "medlineplus.gov" or host.endswith(".medlineplus.gov")

def _is_cisa(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "cisa.gov" or host.endswith(".cisa.gov")

def _is_bleepingcomputer(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "bleepingcomputer.com" or host.endswith(".bleepingcomputer.com")

def _is_arstechnica(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "arstechnica.com" or host.endswith(".arstechnica.com")

def _is_mitnews(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "mit.edu" or host.endswith(".mit.edu")

def _is_skysports(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "skysports.com" or host.endswith(".skysports.com")

def _is_wiktionary(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "wiktionary.org" or host.endswith(".wiktionary.org")

def _is_gutenberg(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "gutenberg.org" or host.endswith(".gutenberg.org")

def _is_msf(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "doctorswithoutborders.org" or host.endswith(".doctorswithoutborders.org")

def _is_cointelegraph(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "cointelegraph.com" or host.endswith(".cointelegraph.com")

def _is_medicalxpress(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "medicalxpress.com" or host.endswith(".medicalxpress.com")

def _is_yahoosports(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "sports.yahoo.com" or host.endswith(".sports.yahoo.com")

def _is_fred(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "stlouisfed.org" or host.endswith(".stlouisfed.org")

def _is_worldbank(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "worldbank.org" or host.endswith(".worldbank.org")

def _is_owid(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "ourworldindata.org" or host.endswith(".ourworldindata.org")

def _is_fed(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "federalreserve.gov" or host.endswith(".federalreserve.gov")

def _is_boe(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "bankofengland.co.uk" or host.endswith(".bankofengland.co.uk")

def _is_who(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "who.int" or host.endswith(".who.int")

def _is_geonames(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "geonames.org" or host.endswith(".geonames.org")
def _is_theverge(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "theverge.com" or host.endswith(".theverge.com")

def _is_theregister(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "theregister.com" or host.endswith(".theregister.com")

def _is_techradar(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "techradar.com" or host.endswith(".techradar.com")

def _is_phoronix(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "phoronix.com" or host.endswith(".phoronix.com")

def _is_androidauthority(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "androidauthority.com" or host.endswith(".androidauthority.com")

def _is_tomshardware(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "tomshardware.com" or host.endswith(".tomshardware.com")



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


def _is_ann(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "animenewsnetwork.com" or host.endswith(".animenewsnetwork.com")


def _is_animecorner(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "animecorner.me" or host.endswith(".animecorner.me")


def _is_comicbook(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "comicbook.com" or host.endswith(".comicbook.com")


def _is_collider(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "collider.com" or host.endswith(".collider.com")


def _is_screenrant(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "screenrant.com" or host.endswith(".screenrant.com")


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


def _page(url):
    # Generic scraper: allow any public host, but enforce full SSRF protections.

    resp = guard.fetch(
        url,
        headers={"User-Agent": "Mozilla/5.0 (compatible; rasp/1.0)", "Accept": "text/html,*/*"},
        timeout=6,
        max_bytes=250000,
        allowed_hosts=None,
        allow_any_public_host=True,
    )
    html_text = resp.read().decode("utf-8", errors="ignore")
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
        "source": resp.url,
        "source_type": "page",
        "title": p.h1 or p.title,
        "description": p.meta_desc,
        "images": images[:10],
        "content": paragraphs[:60],
    }


_MONTHS = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
           "jul": 7, "aug": 8, "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12}
_REL_SECONDS = {"second": 1, "minute": 60, "hour": 3600, "day": 86400,
                "week": 604800, "month": 2592000, "year": 31536000}
_STOP = {"vs", "v", "in", "the", "of", "a", "an",
         "for", "to", "and", "on", "at", "with", "from"}


def _parse_dt(value, now=None):
    if not value or not isinstance(value, str):
        return None
    s = value.strip()
    if not s:
        return None
    low = s.lower()
    if now is not None:
        m = re.search(r"(\d+)\s*(second|minute|hour|day|week|month|year)s?\s*ago", low)
        if m:
            return now - timedelta(seconds=int(m.group(1)) * _REL_SECONDS[m.group(2)])
        if low in ("just now", "now", "today"):
            return now
        if low == "yesterday":
            return now - timedelta(days=1)
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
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
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d", "%d %B %Y", "%d %b %Y", "%B %d, %Y", "%b %d, %Y", "%d %B %Y %H:%M"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)
        except Exception:
            continue
    return None


def _url_dt(url):
    # Dates embedded in article URLs, e.g. /2026/12/22/..., /2026/dec/22/...
    if not url:
        return None
    try:
        m = re.search(r"/(20\d{2})/(\d{1,2})/(\d{1,2})(?:/|$)", url)
        if m:
            y, mo, d = (int(x) for x in m.groups())
        else:
            m = re.search(r"/(20\d{2})/([a-z]{3,9})/(\d{1,2})(?:/|$)", url.lower())
            if not m or m.group(2)[:3] not in _MONTHS:
                m = re.search(r"(20\d{2})-(\d{1,2})-(\d{1,2})", url)
                if not m:
                    return None
                y, mo, d = (int(x) for x in m.groups())
            else:
                y, d = int(m.group(1)), int(m.group(3))
                mo = _MONTHS[m.group(2)[:3]]
        if not (1 <= mo <= 12 and 1 <= d <= 31):
            return None
        return datetime(y, mo, d, tzinfo=timezone.utc)
    except Exception:
        return None


def _item_dt(item, now):
    for field in ("date", "timestamp", "published", "datetime", "pubDate", "time"):
        dt = _parse_dt(item.get(field), now)
        if dt:
            return dt
    return _url_dt(item.get("url") or "")


def _tokens(q):
    toks = [t for t in re.findall(r"[a-z0-9]+", (q or "").lower()) if len(t) > 2 and t not in _STOP]
    return toks or [t for t in re.findall(r"[a-z0-9]+", (q or "").lower()) if t]


def _norm(s):
    return " ".join(re.findall(r"[a-z0-9]+", (s or "").lower()))


def _has(padded, token):
    return f" {token} " in padded or f" {token}s " in padded


def _score_item(item, query, now, position):
    title_n = _norm(item.get("title"))
    desc_n = _norm(item.get("description") or item.get("snippet"))
    url_n = _norm(item.get("url"))
    title_p, desc_p, url_p = f" {title_n} ", f" {desc_n} ", f" {url_n} "
    dt = _item_dt(item, now)
    if dt:
        age_days = max(0.0, (now - dt).total_seconds() / 86400.0)
        recency = 1.0 / (1.0 + age_days / 5.0)
        if item.get("source") == "wiki":
            # Wikipedia timestamps are last-edited times, not publication
            # dates; cap their freshness so evergreen pages edited recently
            # do not outrank genuinely newer reporting.
            recency = min(recency, 0.4)
    else:
        # No usable date: within-source position is the freshness proxy
        # (homepage/feed order is newest-first at each source).
        recency = 0.8 * (0.85 ** position)
    tokens = _tokens(query)
    if query and tokens:
        phrase = " ".join(tokens)
        hits = 0
        relevance = 0.0
        for t in tokens:
            if _has(title_p, t):
                relevance += 4.0; hits += 1
            elif _has(desc_p, t):
                relevance += 2.0; hits += 1
            elif _has(url_p, t):
                relevance += 1.0; hits += 1
        relevance *= (0.5 + hits / len(tokens))
        if phrase and f" {phrase} " in title_p:
            relevance += 6.0
        elif phrase and (f" {phrase} " in desc_p or f" {phrase} " in url_p):
            relevance += 3.0
        score = relevance * (0.55 + 0.45 * recency) + recency * 1.0
    else:
        # Home feed: freshness first.
        score = recency * 10.0 + (0.85 ** position)
    return score, dt


SEARCH_BUDGET_S = 2.5
_SEARCH_WORKERS = 6
_SEARCH_EXECUTOR = ThreadPoolExecutor(max_workers=_SEARCH_WORKERS, thread_name_prefix="rasp-search")
_SEARCH_TASK_SLOTS = threading.BoundedSemaphore(_SEARCH_WORKERS)  # global across concurrent searches
_SEARCH_INFLIGHT = {}
_SEARCH_INFLIGHT_LOCK = threading.Lock()
_SEARCH_INFLIGHT_MAX = 64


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

    # Listing + scoreboards sequentially (no nested executor).
    items.extend(_run_listing() or [])
    boards = []
    for url in sport_urls[:2]:
        boards.append((url, _run_board(url) or {}))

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
    ("techcrunch", lambda q, per, offset: techcrunch.scrape("https://techcrunch.com/", q, per, offset)),    ("theverge", lambda q, per, offset: theverge.scrape("https://www.theverge.com/", q, per, offset)),
    ("theregister", lambda q, per, offset: theregister.scrape("https://theregister.com/", q, per, offset)),
    ("techradar", lambda q, per, offset: techradar.scrape("https://www.techradar.com/", q, per, offset)),
    ("phoronix", lambda q, per, offset: phoronix.scrape("https://www.phoronix.com/", q, per, offset)),
    ("androidauthority", lambda q, per, offset: androidauthority.scrape("https://www.androidauthority.com/", q, per, offset)),
    ("tomshardware", lambda q, per, offset: tomshardware.scrape("https://www.tomshardware.com/", q, per, offset)),

    ("ign", lambda q, per, offset: ign.scrape("https://www.ign.com/", q, per, offset)),
    ("gamerant", lambda q, per, offset: gamerant.scrape("https://gamerant.com/", q, per, offset)),
    ("nme", lambda q, per, offset: nme.scrape("https://www.nme.com/", q, per, offset)),
    ("cbr", lambda q, per, offset: cbr.scrape("https://www.cbr.com/", q, per, offset)),
    ("openai", lambda q, per, offset: openai_news.scrape("https://openai.com/news/", q, per, offset)),
    ("deepmind", lambda q, per, offset: deepmind.scrape("https://deepmind.google/blog/", q, per, offset)),
    ("telegram", lambda q, per, offset: telegram.scrape("https://telegram.org/blog", q, per, offset)),
    ("sciencedaily", lambda q, per, offset: sciencedaily.scrape("https://www.sciencedaily.com/", q, per, offset)),
    ("phys", lambda q, per, offset: phys.scrape("https://phys.org/", q, per, offset)),
    ("nasa", lambda q, per, offset: nasa.scrape("https://www.nasa.gov/", q, per, offset)),
    ("quanta", lambda q, per, offset: quanta.scrape("https://www.quantamagazine.org/", q, per, offset)),
    ("thehackernews", lambda q, per, offset: thehackernews.scrape("https://thehackernews.com/", q, per, offset)),
    ("securityweek", lambda q, per, offset: securityweek.scrape("https://www.securityweek.com/", q, per, offset)),
    ("krebs", lambda q, per, offset: krebs.scrape("https://krebsonsecurity.com/", q, per, offset)),
    ("conversation", lambda q, per, offset: conversation.scrape("https://theconversation.com/global", q, per, offset)),
    ("thehill", lambda q, per, offset: thehill.scrape("https://thehill.com/", q, per, offset)),
    ("newshour", lambda q, per, offset: newshour.scrape("https://www.pbs.org/newshour/", q, per, offset)),
    ("msf", lambda q, per, offset: msf.scrape("https://www.doctorswithoutborders.org/", q, per, offset)),
    ("cointelegraph", lambda q, per, offset: cointelegraph.scrape("https://cointelegraph.com/", q, per, offset)),
    ("medicalxpress", lambda q, per, offset: medicalxpress.scrape("https://medicalxpress.com/", q, per, offset)),
    ("yahoosports", lambda q, per, offset: yahoosports.scrape("https://sports.yahoo.com/", q, per, offset)),
    ("worldbank", lambda q, per, offset: worldbank.scrape("https://www.worldbank.org/", q, per, offset)),
    ("owid", lambda q, per, offset: owid.scrape("https://ourworldindata.org/", q, per, offset)),
    ("fed", lambda q, per, offset: fed.scrape("https://www.federalreserve.gov/", q, per, offset)),
    ("boe", lambda q, per, offset: boe.scrape("https://www.bankofengland.co.uk/news", q, per, offset)),
    ("who", lambda q, per, offset: who.scrape("https://www.who.int/", q, per, offset)),
    ("geonames", lambda q, per, offset: geonames.scrape("https://www.geonames.org/", q, per, offset)),
    # fred excluded from unified search until validated (upstream timeout in prod)
    ("hn", lambda q, per, offset: hn.scrape("https://hacker-news.firebaseio.com/", q, per, offset)),
    ("ann", lambda q, per, offset: ann.scrape("https://www.animenewsnetwork.com/", q, per, offset)),
    ("animecorner", lambda q, per, offset: animecorner.scrape("https://animecorner.me/", q, per, offset)),
    ("comicbook", lambda q, per, offset: comicbook.scrape("https://comicbook.com/", q, per, offset)),
    ("collider", lambda q, per, offset: collider.scrape("https://collider.com/", q, per, offset)),
    ("screenrant", lambda q, per, offset: screenrant.scrape("https://screenrant.com/", q, per, offset)),
    ("espn", lambda q, per, offset: _espn_search(q, per, offset)),
]


def _search_run(query, limit=10, offset=0):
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
    pending = list(SEARCH_SOURCES)
    futs = {}
    deadline = time.monotonic() + SEARCH_BUDGET_S

    def _submit_next():
        if not pending:
            return False
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        # Global admission across all concurrent searches (bounded queueing).
        if not _SEARCH_TASK_SLOTS.acquire(timeout=min(remaining, 0.25)):
            return False
        name, fn = pending.pop(0)

        def _wrapped(n=name, fnn=fn):
            try:
                return _run(n, fnn)
            finally:
                try:
                    _SEARCH_TASK_SLOTS.release()
                except Exception:
                    pass

        fut = _SEARCH_EXECUTOR.submit(_wrapped)
        futs[fut] = name
        return True

    for _ in range(min(_SEARCH_WORKERS, len(pending))):
        if not _submit_next():
            break

    while futs:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        done, _ = wait(set(futs.keys()), timeout=min(remaining, 0.2), return_when=FIRST_COMPLETED)
        if not done:
            # no completion yet; loop to recheck deadline
            continue
        for f in done:
            name = futs.pop(f, None)
            if name is None:
                continue
            try:
                _name, items_list = f.result()
            except Exception:
                items_list = []
            results[name] = items_list
            while time.monotonic() < deadline and len(futs) < _SEARCH_WORKERS and pending:
                if not _submit_next():
                    break
    # Budget exceeded/cancelled: don't wait for unfinished work; slots release when workers finish.
    for f in futs:
        cancelled = f.cancel()
        if cancelled:
            # Never started, wrapper won't run to release slot.
            try:
                _SEARCH_TASK_SLOTS.release()
            except Exception:
                pass


    now = datetime.now(timezone.utc)
    order = [name for name, _ in SEARCH_SOURCES]
    tokens = _tokens(q)
    pool = []
    for name in order:
        rows = [{"source": name, **it} for it in results.get(name, []) if isinstance(it, dict)]
        scored = []
        for idx, it in enumerate(rows):
            s, dt = _score_item(it, q, now, idx)
            it["_score"] = s
            if dt and not it.get("date"):
                it["date"] = dt.isoformat()
            scored.append(it)
        if q and tokens:
            def _matches(it):
                hay = _norm(str(it.get("title") or "") + " " + str(it.get("description") or it.get("snippet") or "") + " " + str(it.get("url") or ""))
                hay_p = f" {hay} "
                m = sum(1 for t in tokens if _has(hay_p, t))
                strong = any(len(t) >= 5 and _has(hay_p, t) for t in tokens)
                if m == 0:
                    return False
                if len(tokens) >= 2 and m < 2 and not strong:
                    return False
                return True

            matched = [it for it in scored if _matches(it)]
            scored = matched if matched else scored
        pool.extend(scored)

    # Global ranking by relevance x recency, with per-source diversity
    # decay so one source cannot fill the feed with older/weaker items.
    items = []
    counts = {}
    while pool and len(items) < limit:
        best = None
        best_key = -1.0
        for it in pool:
            key = it["_score"] * (0.72 ** counts.get(it["source"], 0))
            if key > best_key:
                best_key = key
                best = it
        pool.remove(best)
        counts[best["source"]] = counts.get(best["source"], 0) + 1
        best.pop("_score", None)
        items.append(best)

    return {
        "query": q,
        "limit": limit,
        "offset": offset,
        "count": len(items),
        "sources": [name for name in order if any(it.get("source") == name for it in items)],
        "items": items,
    }


def search(query, limit=10, offset=0):
    q = (query or "").strip()
    try:
        limit = max(1, min(100, int(limit)))
    except Exception:
        limit = 10
    try:
        offset = max(0, int(offset))
    except Exception:
        offset = 0
    key = (q.lower(), limit, offset)
    with _SEARCH_INFLIGHT_LOCK:
        existing = _SEARCH_INFLIGHT.get(key)
        if existing is not None:
            ev, slot = existing
            slot["waiters"] = slot.get("waiters", 0) + 1
            leader = False
        elif len(_SEARCH_INFLIGHT) >= _SEARCH_INFLIGHT_MAX:
            existing = None
            leader = True
            ev = slot = None
        else:
            ev = threading.Event()
            slot = {"event": ev, "waiters": 0, "result": None, "err": None}
            _SEARCH_INFLIGHT[key] = (ev, slot)
            existing = (ev, slot)
            leader = True
    if not leader:
        ev.wait(timeout=SEARCH_BUDGET_S + 2)
        with _SEARCH_INFLIGHT_LOCK:
            slot["waiters"] = max(0, slot.get("waiters", 0) - 1)
        err = slot.get("err")
        if err is not None:
            raise err
        res = slot.get("result")
        if isinstance(res, dict):
            return dict(res)
        # fallback
    try:
        res = _search_run(query, limit, offset)
        if existing is not None:
            slot["result"] = res
        return dict(res) if isinstance(res, dict) else res
    except Exception as e:
        if existing is not None:
            slot["err"] = e
        raise
    finally:
        if existing is not None:
            ev.set()
            with _SEARCH_INFLIGHT_LOCK:
                if slot.get("waiters", 0) <= 0:
                    _SEARCH_INFLIGHT.pop(key, None)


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
    if _is_theverge(target):
        data = dict(theverge.scrape(target, "", 10, 0))
        data["source_type"] = "theverge"
        return data

    if _is_theregister(target):
        data = dict(theregister.scrape(target, "", 10, 0))
        data["source_type"] = "theregister"
        return data

    if _is_techradar(target):
        data = dict(techradar.scrape(target, "", 10, 0))
        data["source_type"] = "techradar"
        return data

    if _is_phoronix(target):
        data = dict(phoronix.scrape(target, "", 10, 0))
        data["source_type"] = "phoronix"
        return data

    if _is_androidauthority(target):
        data = dict(androidauthority.scrape(target, "", 10, 0))
        data["source_type"] = "androidauthority"
        return data

    if _is_tomshardware(target):
        data = dict(tomshardware.scrape(target, "", 10, 0))
        data["source_type"] = "tomshardware"
        return data

    if _is_hn(target):
        data = dict(hn.scrape(target, "", 10, 0))
        data["source_type"] = "hn"
        return data
    if _is_sciencedaily(target):
        data = dict(sciencedaily.scrape(target, "", 10, 0))
        data["source_type"] = "sciencedaily"
        return data
    if _is_phys(target):
        data = dict(phys.scrape(target, "", 10, 0))
        data["source_type"] = "phys"
        return data
    if _is_nasa(target):
        data = dict(nasa.scrape(target, "", 10, 0))
        data["source_type"] = "nasa"
        return data
    if _is_quanta(target):
        data = dict(quanta.scrape(target, "", 10, 0))
        data["source_type"] = "quanta"
        return data
    if _is_thehackernews(target):
        data = dict(thehackernews.scrape(target, "", 10, 0))
        data["source_type"] = "thehackernews"
        return data
    if _is_securityweek(target):
        data = dict(securityweek.scrape(target, "", 10, 0))
        data["source_type"] = "securityweek"
        return data
    if _is_krebs(target):
        data = dict(krebs.scrape(target, "", 10, 0))
        data["source_type"] = "krebs"
        return data
    if _is_conversation(target):
        data = dict(conversation.scrape(target, "", 10, 0))
        data["source_type"] = "conversation"
        return data
    if _is_thehill(target):
        data = dict(thehill.scrape(target, "", 10, 0))
        data["source_type"] = "thehill"
        return data
    if _is_newshour(target):
        data = dict(newshour.scrape(target, "", 10, 0))
        data["source_type"] = "newshour"
        return data
    if _is_usgs(target):
        data = dict(usgs.scrape(target, "", 10, 0))
        data["source_type"] = "usgs"
        return data
    if _is_arxiv(target):
        data = dict(arxiv.scrape(target, "", 10, 0))
        data["source_type"] = "arxiv"
        return data
    if _is_medlineplus(target):
        data = dict(medlineplus.scrape(target, "", 10, 0))
        data["source_type"] = "medlineplus"
        return data
    if _is_cisa(target):
        data = dict(cisa.scrape(target, "", 10, 0))
        data["source_type"] = "cisa"
        return data
    if _is_bleepingcomputer(target):
        data = dict(bleepingcomputer.scrape(target, "", 10, 0))
        data["source_type"] = "bleepingcomputer"
        return data
    if _is_arstechnica(target):
        data = dict(arstechnica.scrape(target, "", 10, 0))
        data["source_type"] = "arstechnica"
        return data
    if _is_mitnews(target):
        data = dict(mitnews.scrape(target, "", 10, 0))
        data["source_type"] = "mitnews"
        return data
    if _is_skysports(target):
        data = dict(skysports.scrape(target, "", 10, 0))
        data["source_type"] = "skysports"
        return data
    if _is_wiktionary(target):
        data = dict(wiktionary.scrape(target, "", 10, 0))
        data["source_type"] = "wiktionary"
        return data
    if _is_gutenberg(target):
        data = dict(gutenberg.scrape(target, "", 10, 0))
        data["source_type"] = "gutenberg"
        return data
    if _is_msf(target):
        data = dict(msf.scrape(target, "", 10, 0))
        data["source_type"] = "msf"
        return data
    if _is_cointelegraph(target):
        data = dict(cointelegraph.scrape(target, "", 10, 0))
        data["source_type"] = "cointelegraph"
        return data
    if _is_medicalxpress(target):
        data = dict(medicalxpress.scrape(target, "", 10, 0))
        data["source_type"] = "medicalxpress"
        return data
    if _is_yahoosports(target):
        data = dict(yahoosports.scrape(target, "", 10, 0))
        data["source_type"] = "yahoosports"
        return data
    if _is_worldbank(target):
        data = dict(worldbank.scrape(target, "", 10, 0))
        data["source_type"] = "worldbank"
        return data
    if _is_owid(target):
        data = dict(owid.scrape(target, "", 10, 0))
        data["source_type"] = "owid"
        return data
    if _is_fed(target):
        data = dict(fed.scrape(target, "", 10, 0))
        data["source_type"] = "fed"
        return data
    if _is_boe(target):
        data = dict(boe.scrape(target, "", 10, 0))
        data["source_type"] = "boe"
        return data
    if _is_who(target):
        data = dict(who.scrape(target, "", 10, 0))
        data["source_type"] = "who"
        return data
    if _is_geonames(target):
        data = dict(geonames.scrape(target, "", 10, 0))
        data["source_type"] = "geonames"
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
    if _is_ann(target):
        data = dict(ann.scrape(target, "", 10, 0))
        data["source_type"] = "ann"
        return data
    if _is_animecorner(target):
        data = dict(animecorner.scrape(target, "", 10, 0))
        data["source_type"] = "animecorner"
        return data
    if _is_comicbook(target):
        data = dict(comicbook.scrape(target, "", 10, 0))
        data["source_type"] = "comicbook"
        return data
    if _is_collider(target):
        data = dict(collider.scrape(target, "", 10, 0))
        data["source_type"] = "collider"
        return data
    if _is_screenrant(target):
        data = dict(screenrant.scrape(target, "", 10, 0))
        data["source_type"] = "screenrant"
        return data
    return _page(target)
