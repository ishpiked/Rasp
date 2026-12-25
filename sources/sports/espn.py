from html.parser import HTMLParser
import json
import re
from threading import Lock
from time import time
from urllib.parse import quote_plus, urlparse
import guard
from urllib.error import HTTPError, URLError

DEFAULT_URL = "https://www.espn.in/"
TIMEOUT = 6
CACHE_TTL = 180
MAX_BYTES = 1500000
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; rasp/1.0)",
    "Accept": "text/html,application/xhtml+xml,application/json,*/*",
}

SECTIONS = {
    "football": "https://www.espn.in/football/",
    "soccer": "https://www.espn.in/football/",
    "cricket": "https://www.espn.in/cricket/",
    "nba": "https://www.espn.in/nba/",
    "nfl": "https://www.espn.in/nfl/",
    "nhl": "https://www.espn.in/nhl/",
    "mlb": "https://www.espn.in/mlb/",
    "tennis": "https://www.espn.in/tennis/",
    "f1": "https://www.espn.in/f1/",
    "formula1": "https://www.espn.in/f1/",
    "golf": "https://www.espn.in/golf/",
    "mma": "https://www.espn.in/mma/",
    "ufc": "https://www.espn.in/mma/",
    "boxing": "https://www.espn.in/boxing/",
    "rugby": "https://www.espn.in/rugby/",
    "olympics": "https://www.espn.in/olympics/",
}

SCOREBOARD = {
    "football": "https://www.espn.in/football/scoreboard",
    "soccer": "https://www.espn.in/football/scoreboard",
    "cricket": "https://www.espn.in/cricket/scores",
    "nba": "https://www.espn.in/nba/scoreboard",
    "nfl": "https://www.espn.in/nfl/scoreboard",
    "nhl": "https://www.espn.in/nhl/scoreboard",
    "mlb": "https://www.espn.in/mlb/scoreboard",
    "tennis": "https://www.espn.in/tennis/scoreboard",
    "golf": "https://www.espn.in/golf/leaderboard",
    "mma": "https://www.espn.in/mma/scoreboard",
    "ufc": "https://www.espn.in/mma/scoreboard",
    "boxing": "https://www.espn.in/boxing/scoreboard",
    "rugby": "https://www.espn.in/rugby/scoreboard",
}

_CACHE = {}
_PAGES = {}
_LOCK = Lock()


class _Parser(HTMLParser):
    def __init__(self):
        super().__init__()
        self._skip = 0
        self._in_a = False
        self._href = ""
        self._text = []
        self._in_h1 = False
        self._h1 = []
        self._in_p = False
        self._p = []
        self._in_title = False
        self._title = []
        self._in_jsonld = False
        self._jsonld = []
        self.title = ""
        self.h1 = ""
        self.paragraphs = []
        self.links = []
        self.jsonld = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ("script", "style", "noscript", "svg"):
            self._skip += 1
            t = (attrs.get("type") or "").lower()
            if tag == "script" and "ld+json" in t:
                self._in_jsonld = True
                self._jsonld = []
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
        if tag == "a":
            href = (attrs.get("href") or "").strip()
            if href.startswith("/"):
                href = "https://www.espn.in" + href
            if href.startswith("http://www.espn.in/"):
                href = "https://www.espn.in/" + href[len("http://www.espn.in/") :]
            if "espn.in" in href or "espn.com" in href:
                self._in_a = True
                self._href = href
                self._text = []

    def handle_data(self, data):
        if self._in_jsonld:
            self._jsonld.append(data)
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
        if self._in_a:
            self._text.append(text)

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "svg"):
            if self._in_jsonld and tag == "script":
                raw = "".join(self._jsonld).strip()
                if raw:
                    self.jsonld.append(raw)
                self._in_jsonld = False
                self._jsonld = []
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
        if tag == "a" and self._in_a:
            t = " ".join(self._text).strip()
            if t and self._href:
                self.links.append({"title": t, "url": self._href})
            self._in_a = False
            self._href = ""
            self._text = []


def _clean_link(link):
    url = (link or "").strip() or DEFAULT_URL
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or not (
        host == "espn.in" or host.endswith(".espn.in") or host == "espn.com" or host.endswith(".espn.com")
    ):
        raise ValueError("link must be an espn.in/espn.com URL")
    return url


def _is_story(url):
    p = urlparse(url).path
    return "/story/_/id/" in p or "/story/" in p


def _is_match(url):
    p = urlparse(url).path
    if any(x in p for x in ("/match/_/gameId/", "/game/_/gameId/", "/matchup/_/gameId/", "/fight/_/gameId/")):
        return True
    # cricket style: /cricket/series/.../game/... or /scorecard/...
    if "/cricket/" in p and ("/game/" in p or "/scorecard/" in p):
        return True
    return False


def _is_scoreboard(url):
    p = urlparse(url).path
    return p.endswith("/scoreboard") or p.endswith("/scores") or p.endswith("/leaderboard") or "/fixtures" in p


def _fetch(source, max_bytes=None):
    return guard.fetch_text(source, headers=HEADERS, timeout=TIMEOUT, max_bytes=(max_bytes or MAX_BYTES), allowed_hosts={'espn.com', 'espn.in'})


def _fetch_cached(source):
    # Page-level cache: different query/limit combos against the same ESPN
    # page reuse one fetch+download instead of refetching up to 1.5MB.
    now = time()
    with _LOCK:
        c = _PAGES.get(source)
        if c and now - c[0] < CACHE_TTL:
            return c[1]
    html = _fetch(source)
    with _LOCK:
        if len(_PAGES) >= 32:
            _PAGES.clear()
        _PAGES[source] = (now, html)
    return html


def _fitt(html):
    m = re.search(r"window\['__espnfitt__'\]\s*=\s*(\{.*?\});\s*</script>", html, re.S)
    if not m:
        m = re.search(r'window\["__espnfitt__"\]\s*=\s*(\{.*?\});\s*</script>', html, re.S)
    if not m:
        return {}
    try:
        return json.loads(m.group(1))
    except Exception:
        return {}


def _initial_state(html):
    m = re.search(r"window\['__INITIAL_STATE__'\]\s*=\s*(\{.*?\});\s*</script>", html, re.S)
    if not m:
        m = re.search(r'window\["__INITIAL_STATE__"\]\s*=\s*(\{.*?\});\s*</script>', html, re.S)
    if not m:
        # sometimes assigned without quotes/brackets
        m = re.search(r"__INITIAL_STATE__\s*=\s*(\{.*?\});\s*(?:window\.|</script>)", html, re.S)
    if not m:
        return {}
    try:
        return json.loads(m.group(1))
    except Exception:
        return {}


def _jsonld_news(parser):
    for raw in parser.jsonld:
        try:
            data = json.loads(raw)
        except Exception:
            continue
        items = data if isinstance(data, list) else [data]
        for item in items:
            if not isinstance(item, dict):
                continue
            t = item.get("@type")
            types = t if isinstance(t, list) else [t]
            if "NewsArticle" in types or "Article" in types:
                return item
    return {}


def _image_from_ld(ld):
    img = ld.get("image")
    if isinstance(img, str):
        return [{"src": img, "caption": ""}]
    if isinstance(img, dict):
        src = img.get("url") or img.get("contentUrl") or ""
        return [{"src": src, "caption": ""}] if src else []
    if isinstance(img, list):
        for it in img:
            if isinstance(it, str):
                return [{"src": it, "caption": ""}]
            if isinstance(it, dict):
                src = it.get("url") or it.get("contentUrl") or ""
                if src:
                    return [{"src": src, "caption": ""}]
    return []


def _clean_title(title):
    t = " ".join((title or "").split()).strip()
    t = re.sub(r"\s*[-|]\s*ESPN\s*$", "", t, flags=re.I).strip()
    t = re.sub(r"\s+\d+\s*(?:m|min|mins|h|hr|hrs|d|day|days)\b.*$", "", t, flags=re.I).strip()
    if len(t) > 140:
        cut = t[:140].rsplit(" ", 1)[0].strip()
        if len(cut) >= 40:
            t = cut
    return t


def _article(source, parser):
    ld = _jsonld_news(parser)
    title = _clean_title(ld.get("headline") or parser.h1 or parser.title)
    desc = ld.get("description") or ""
    date = ld.get("datePublished") or ld.get("dateModified") or ""
    images = _image_from_ld(ld)
    paragraphs = []
    seen = set()
    for t in parser.paragraphs:
        if len(t) < 35:
            continue
        low = t.lower()
        if low in seen:
            continue
        if "privacy policy" in low or "interest-based ads" in low:
            continue
        seen.add(low)
        paragraphs.append(t)
    return {
        "source": source,
        "source_type": "espn",
        "title": title,
        "date": date,
        "description": " ".join(desc.split())[:400] if isinstance(desc, str) else "",
        "images": images,
        "content": paragraphs[:60],
    }


def _collect_items(parser, needle, limit, offset):
    seen = set()
    items = []
    for item in parser.links:
        url = item["url"].split("?", 1)[0]
        if not _is_story(url):
            continue
        title = _clean_title(item["title"])
        if len(title) < 20:
            continue
        if url in seen:
            for it in items:
                if it["url"] == url and len(title) < len(it["title"]):
                    it["title"] = title
            continue
        if needle and needle not in title.lower() and needle not in url.lower():
            continue
        seen.add(url)
        items.append({"title": title, "url": url})
    window = items[offset : offset + limit]
    return window


def _team(t):
    if not isinstance(t, dict):
        return {}
    out = {
        "id": t.get("id"),
        "name": t.get("displayName") or t.get("name") or t.get("teamDisplayName"),
        "short": t.get("shortDisplayName") or t.get("abbrev"),
        "abbrev": t.get("abbrev"),
        "logo": t.get("logo"),
        "score": t.get("score"),
    }
    if t.get("recordSummary") or t.get("record"):
        rec = t.get("recordSummary")
        if not rec and isinstance(t.get("record"), list):
            rec = next((r.get("displayValue") or r.get("summary") for r in t["record"] if isinstance(r, dict)), None)
        if rec:
            out["record"] = rec
    for k in ("winner", "homeAway", "uid", "location", "color", "altColor"):
        if t.get(k) is not None:
            out[k] = t.get(k)
    return {k: v for k, v in out.items() if v not in (None, "", [])}


def _game_strip(gp):
    gs = gp.get("gmStrp") or {}
    status = gs.get("status") or {}
    teams = [_team(t) for t in (gs.get("tms") or []) if isinstance(t, dict)]
    out = {
        "id": gs.get("gid") or gs.get("id"),
        "date": gs.get("dt"),
        "status": status.get("desc") or status.get("det") or gs.get("statusState"),
        "status_detail": status.get("det"),
        "state": status.get("state") or gs.get("statusState"),
        "teams": teams,
    }
    # keep only useful extras
    for k in ("nte", "league", "seasonType"):
        if gs.get(k):
            out[k] = gs.get(k)
    return {k: v for k, v in out.items() if v not in (None, "", [], {})}


def _game_info(gp):
    gi = gp.get("gmInfo") or {}
    out = {}
    for k in ("dtTm", "loc", "cvrg", "attnd", "attnd_display"):
        if gi.get(k):
            out[k] = gi.get(k)
    if isinstance(gi.get("locAddr"), dict):
        out["location"] = gi.get("locAddr")
    if gi.get("venue"):
        out["venue"] = gi.get("venue")
    if gi.get("refs") or gi.get("officials"):
        out["officials"] = gi.get("refs") or gi.get("officials")
    # sometimes officials are nested
    if isinstance(gi.get("officials"), list):
        names = []
        for o in gi["officials"]:
            if isinstance(o, dict):
                n = o.get("displayName") or o.get("name")
                if n:
                    names.append(n)
            elif isinstance(o, str):
                names.append(o)
        if names:
            out["officials"] = names
    return out


def _compact(obj, depth=0, max_items=12):
    # compact a nested structure to a reasonable size
    if depth > 4:
        return None
    if isinstance(obj, (str, int, float, bool)) or obj is None:
        if isinstance(obj, str) and len(obj) > 300:
            return obj[:300] + "..."
        return obj
    if isinstance(obj, list):
        out = []
        for v in obj[:max_items]:
            cv = _compact(v, depth + 1, max_items)
            if cv not in (None, {}, []):
                out.append(cv)
        return out
    if isinstance(obj, dict):
        # drop heavy/noisy keys
        drop = {"uid", "guid", "links", "lnk", "href", "logoDk", "ltMdColor", "dkMdColor", "isHome", "altColor", "teamColor"}
        out = {}
        for i, (k, v) in enumerate(obj.items()):
            if i > 40:
                break
            if k in drop:
                continue
            cv = _compact(v, depth + 1, max_items)
            if cv in (None, {}, []):
                continue
            out[k] = cv
        return out
    return str(obj)


def _pick_sections(gp):
    sections = {}
    # summary/story
    story = gp.get("gmStry") or gp.get("gameStory")
    if isinstance(story, dict):
        txt = story.get("headline") or story.get("description") or story.get("lstMdfdStr")
        body = story.get("body") or story.get("story") or ""
        if isinstance(body, list):
            body = "\n".join(str(x.get("data") or x.get("text") or "") for x in body if isinstance(x, dict))
        s = {"headline": txt, "text": (str(body)[:4000] if body else "")}
        s = {k: v for k, v in s.items() if v}
        if s:
            sections["summary"] = s

    # statistics
    stats = gp.get("statistics") or gp.get("tmStats") or gp.get("boxscore")
    if stats:
        c = _compact(stats, 0, 20)
        if c:
            sections["statistics"] = c

    # leaders
    leaders = gp.get("gmLdrs") or gp.get("leaders")
    if leaders:
        c = _compact(leaders, 0, 10)
        if c:
            sections["leaders"] = c

    # lineups / rosters
    lineups = gp.get("lineUps") or gp.get("rosters")
    if lineups:
        c = _compact(lineups, 0, 30)
        if c:
            sections["lineups"] = c

    # commentary / play by play
    comm = gp.get("mtchCmmntry") or gp.get("commentary") or gp.get("plyByPly") or gp.get("allPly")
    if comm:
        c = _compact(comm, 0, 30)
        if c:
            sections["commentary"] = c

    # timeline / key events
    tml = gp.get("tmlne") or gp.get("keyEvents") or gp.get("scoringPlays")
    if tml:
        c = _compact(tml, 0, 30)
        if c:
            sections["timeline"] = c

    # head to head
    h2h = gp.get("headToHead")
    if h2h:
        c = _compact(h2h, 0, 10)
        if c:
            sections["head_to_head"] = c

    # injuries
    inj = gp.get("injrs") or gp.get("injuries")
    if inj:
        c = _compact(inj, 0, 20)
        if c:
            sections["injuries"] = c

    # standings
    st = gp.get("stndngs") or gp.get("standings")
    if st:
        c = _compact(st, 0, 20)
        if c:
            sections["standings"] = c

    # pickcenter / odds
    pc = gp.get("pickcenter") or gp.get("odds")
    if pc:
        c = _compact(pc, 0, 10)
        if c:
            sections["odds"] = c

    # news links
    news = gp.get("news")
    if isinstance(news, dict):
        arts = news.get("articles") or news.get("news") or []
        links = []
        for a in arts[:10]:
            if not isinstance(a, dict):
                continue
            links.append({k: v for k, v in {
                "headline": a.get("headline") or a.get("title"),
                "description": a.get("description"),
                "link": (a.get("links") or {}).get("web", {}).get("href") or (a.get("links") or {}).get("api", {}).get("news", {}).get("href") or a.get("link"),
                "published": a.get("published"),
            }.items() if v})
        if links:
            sections["news"] = links

    return sections


def _match(source, html):
    data = _fitt(html)
    gp = (((data.get("page") or {}).get("content") or {}).get("gamepackage") or {})
    state = {}
    if not gp:
        state = _initial_state(html)
        gp = (state.get("gamePackage") or {})
    if not gp:
        # fallback to generic parse
        parser = _Parser()
        parser.feed(html)
        return _article(source, parser)

    # cricket/initial-state shape
    if "gameStrip" in gp or "matchDetails" in gp or "scorecardSummary" in gp:
        return _cricket_match(source, gp, state)

    out = {
        "source": source,
        "source_type": "espn_match",
        "match": _game_strip(gp),
        "info": _game_info(gp),
    }
    out.update(_pick_sections(gp))
    meta = (data.get("page") or {}).get("meta") or {}
    if meta.get("title"):
        out["title"] = meta.get("title")
    return {k: v for k, v in out.items() if v not in (None, "", [], {})}


def _cricket_match(source, gp, state=None):
    state = state or {}
    strip = gp.get("gameStrip") or {}
    # teams from gameStrip (can be list or dict with home/away)
    raw_teams = strip.get("teams") or []
    if isinstance(raw_teams, dict):
        raw_teams = [raw_teams.get("away"), raw_teams.get("home")]
    teams = []
    for t in raw_teams:
        if not isinstance(t, dict):
            continue
        teams.append({k: v for k, v in {
            "name": t.get("name") or t.get("displayName"),
            "abbrev": t.get("abbrev") or t.get("abbreviation"),
            "score": t.get("score") or t.get("scoreString") or t.get("runDetails"),
            "overs": t.get("overDetails"),
            "logo": t.get("logo"),
            "winner": t.get("winner") if t.get("winner") not in ("false", False, "0") else None,
            "homeAway": "home" if t.get("isHome") else ("away" if t.get("isHome") is False else t.get("homeAway")),
        }.items() if v not in (None, "", [])})

    status = strip.get("status") or strip.get("gameStatus") or {}
    if isinstance(status, str):
        status = {"text": status}
    match = {k: v for k, v in {
        "title": strip.get("header") or strip.get("title") or strip.get("description") or gp.get("matchShortName"),
        "status": status.get("text") or status.get("detail") or status.get("description") or gp.get("gameStatusText"),
        "state": status.get("state") or gp.get("gameState"),
        "note": strip.get("status") if isinstance(strip.get("status"), str) else None,
        "teams": teams,
        "toss": gp.get("tossStatus"),
        "result": gp.get("gameStatusText") or strip.get("result"),
    }.items() if v not in (None, "", [], {})}

    info = _compact(gp.get("matchDetails") or {}, 0, 20) or {}

    out = {
        "source": source,
        "source_type": "espn_cricket_match",
        "title": gp.get("matchShortName") or (strip.get("title") if isinstance(strip.get("title"), str) else None),
        "match": match,
        "info": info,
    }

    # summary
    summary = gp.get("summary") or gp.get("scorecardSummary")
    if summary:
        out["summary"] = _compact(summary, 0, 20)

    # scorecard
    scorecard = gp.get("scorecard") or gp.get("innings")
    if scorecard:
        out["scorecard"] = _compact(scorecard, 0, 30)

    # rosters
    rosters = gp.get("rosters")
    if rosters:
        out["rosters"] = _compact(rosters, 0, 30)

    # commentary
    comm = gp.get("partCommentary") or gp.get("commentary")
    if comm:
        out["commentary"] = _compact(comm, 0, 30)

    # article
    art = gp.get("article")
    if isinstance(art, dict):
        a = {k: v for k, v in {
            "headline": art.get("headline") or art.get("title"),
            "description": art.get("description") or art.get("summary"),
            "published": art.get("published") or art.get("lastModified"),
        }.items() if v}
        body = art.get("body") or art.get("story")
        if isinstance(body, str) and body:
            a["text"] = body[:4000]
        if a:
            out["article"] = a

    return {k: v for k, v in out.items() if v not in (None, "", [], {})}


def _scoreboard(source, html):
    data = _fitt(html)
    sb = (((data.get("page") or {}).get("content") or {}).get("scoreboard") or {})
    if not sb:
        sb = (((data.get("page") or {}).get("content") or {}).get("gamepackage") or {})

    raw_events = sb.get("evts") or sb.get("events") or []
    if not raw_events and isinstance(sb.get("gmsByLeague"), list):
        for grp in sb.get("gmsByLeague") or []:
            if isinstance(grp, dict):
                raw_events.extend(grp.get("evts") or grp.get("events") or [])

    events = []
    for ev in raw_events[:40]:
        if not isinstance(ev, dict):
            continue
        comps = ev.get("competitors") or ev.get("comps") or []
        teams = []
        for c in comps:
            if not isinstance(c, dict):
                continue
            t = c.get("team") or {}
            # football scoreboard shape has team fields directly on competitor
            name = t.get("displayName") or t.get("name") or c.get("displayName") or c.get("name")
            abbrev = t.get("abbreviation") or t.get("abbrev") or c.get("abbrev")
            logo = t.get("logo") or c.get("logo")
            rec = None
            records = c.get("records") or t.get("record")
            if isinstance(records, list) and records:
                rec = records[0].get("summary") or records[0].get("displayValue")
            elif isinstance(records, str):
                rec = records
            teams.append({k: v for k, v in {
                "name": name,
                "abbrev": abbrev,
                "logo": logo,
                "score": c.get("score"),
                "homeAway": c.get("homeAway"),
                "winner": c.get("winner"),
                "record": rec,
            }.items() if v not in (None, "", [])})
        status = ev.get("status") or {}
        stype = status.get("type") or {} if isinstance(status, dict) else {}
        if not isinstance(stype, dict):
            stype = {}
        status_text = (stype.get("shortDetail") or stype.get("description") or stype.get("name")
                       or (status.get("desc") if isinstance(status, dict) else None)
                       or (status.get("detail") if isinstance(status, dict) else None))
        state = stype.get("state") or (status.get("state") if isinstance(status, dict) else None)
        link = ev.get("link")
        if not link and isinstance(ev.get("links"), list) and ev["links"]:
            link = ev["links"][0].get("href")
        if isinstance(link, str) and link.startswith('/'):
            link = 'https://www.espn.in' + link
        item = {k: v for k, v in {
            "id": ev.get("id"),
            "name": ev.get("name") or ev.get("shortName"),
            "date": ev.get("date"),
            "status": status_text,
            "state": state,
            "venue": (ev.get("vnue") or {}).get("fullName") if isinstance(ev.get("vnue"), dict) else None,
            "teams": teams,
            "link": link,
        }.items() if v not in (None, "", [], {})}
        if item:
            events.append(item)

    links = []
    if not events:
        parser = _Parser()
        parser.feed(html)
        seen = set()
        junk = {"summary", "gamecast", "box score", "play-by-play", "commentary", "highlights", "recap", "scorecard", "report", "videos", "photos"}
        for it in parser.links:
            u = it["url"].split("?", 1)[0]
            if not _is_match(u) or u in seen:
                continue
            title = _clean_title(it["title"])
            if title.lower() in junk:
                continue
            seen.add(u)
            links.append({"title": title, "url": u})
            if len(links) >= 30:
                break

    out = {"source": source, "source_type": "espn_scoreboard"}
    leagues = sb.get("leaguesDropdown") or sb.get("dropdownDefault")
    if leagues:
        out["league"] = leagues if isinstance(leagues, str) else _compact(leagues, 0, 10)
    if events:
        out["count"] = len(events)
        out["events"] = events
    if links:
        out["matches"] = links
    if not events and not links:
        # try alternate shapes (tennis/golf/etc.)
        for k in ("competitions", "tournaments", "events", "groups", "calendar"):
            v = sb.get(k)
            if v:
                out[k] = _compact(v, 0, 25)
        if len(out) <= 3:
            out["note"] = "No structured scoreboard data found"
            # last resort generic
            generic = _compact(sb, 0, 15)
            if generic:
                out["data"] = generic
    return out


def _is_standings(url):
    p = urlparse(url).path
    return '/standings' in p or p.endswith('/table') or '/table/' in p


def _is_stats(url):
    p = urlparse(url).path
    return '/stats' in p or '/statistics' in p or '/leaders' in p


def _is_schedule(url):
    p = urlparse(url).path
    return '/schedule' in p or '/fixtures' in p


def _is_teams(url):
    p = urlparse(url).path
    return p.endswith('/teams') or '/teams/' in p


def _standings(source, html):
    data = _fitt(html)
    content = ((data.get("page") or {}).get("content") or {})
    st = content.get("standings") or {}
    out = {"source": source, "source_type": "espn_standings"}

    # top-level metadata
    for k in ("pageHeading", "leagueNameApi", "currentSeason", "md", "div"):
        if st.get(k) not in (None, "", []):
            out[k] = st.get(k)

    seasons = st.get("seasons") or []
    if isinstance(seasons, list) and seasons:
        out["seasons"] = _compact(seasons, 0, 20)

    # groups/standings can be nested
    groups = st.get("groups")
    tables = []
    header_map = {}
    if isinstance(groups, dict):
        inner = groups.get("groups") or []
        hdrs = groups.get("headers")
        if isinstance(hdrs, dict):
            # map index -> abbreviation/label
            for name, meta in hdrs.items():
                if isinstance(meta, dict) and isinstance(meta.get("i"), int):
                    header_map[meta["i"]] = meta.get("a") or meta.get("t") or name
            out["headers"] = [header_map[i] for i in sorted(header_map.keys())]
        elif isinstance(hdrs, list):
            out["headers"] = hdrs
        groups_list = inner if isinstance(inner, list) else []
    elif isinstance(groups, list):
        groups_list = groups
    else:
        groups_list = []

    for grp in groups_list[:30]:
        if not isinstance(grp, dict):
            continue
        gname = grp.get("name") or grp.get("abbreviation") or ""
        note = grp.get("note")
        entries = grp.get("standings")
        rows = []
        if isinstance(entries, list):
            raw_entries = entries
        elif isinstance(entries, dict):
            raw_entries = entries.get("entries") or []
        else:
            raw_entries = []

        for e in raw_entries[:80]:
            if not isinstance(e, dict):
                continue
            team = e.get("team") or {}
            stats = e.get("stats") or []
            stat_map = {}
            if isinstance(stats, list):
                for idx, s in enumerate(stats):
                    if isinstance(s, dict):
                        name = s.get("shortDisplayName") or s.get("abbreviation") or s.get("name") or s.get("displayName")
                        val = s.get("displayValue") if s.get("displayValue") is not None else s.get("value")
                        if name:
                            stat_map[name] = val
                    else:
                        # plain value - map by header index
                        name = header_map.get(idx, str(idx))
                        stat_map[name] = s
            elif isinstance(stats, dict):
                stat_map = _compact(stats, 0, 20)
            row = {
                "team": team.get("displayName") or team.get("name"),
                "abbrev": team.get("abbreviation") or team.get("shortDisplayName"),
                "logo": (team.get("logos") or [{}])[0].get("href") if isinstance(team.get("logos"), list) and team.get("logos") else team.get("logo"),
                "stats": stat_map,
            }
            if e.get("note"):
                row["note"] = _compact(e.get("note"), 0, 5)
            rows.append({k: v for k, v in row.items() if v not in (None, "", [], {})})

        tables.append({k: v for k, v in {"name": gname, "note": note, "rows": rows}.items() if v not in (None, "", [], {})})

    if tables:
        out["groups"] = tables

    # if nothing parsed, return compacted raw standings
    if not tables and st:
        out["raw"] = _compact(st, 0, 25)

    return out


def _stats_page(source, html):
    data = _fitt(html)
    content = ((data.get("page") or {}).get("content") or {})
    stats = content.get("stats") or content.get("statistics") or content.get("leaders") or {}
    out = {"source": source, "source_type": "espn_stats"}

    # try common shapes
    if not stats:
        # look for any stats-ish key
        for k in ("athleteStats", "teamStats", "stats", "leaders", "records"):
            if content.get(k):
                stats = content.get(k)
                break

    if isinstance(stats, dict):
        # categories / groups
        cats = stats.get("categories") or stats.get("groups") or stats.get("leaders") or []
        parsed = []
        if isinstance(cats, list):
            for cat in cats[:20]:
                if not isinstance(cat, dict):
                    continue
                name = cat.get("name") or cat.get("displayName") or cat.get("shortName")
                leaders = cat.get("leaders") or cat.get("athletes") or cat.get("items") or []
                rows = []
                for it in leaders[:20]:
                    if not isinstance(it, dict):
                        continue
                    athlete = it.get("athlete") or it.get("team") or {}
                    row = {
                        "name": athlete.get("displayName") or athlete.get("name") or it.get("name"),
                        "team": (athlete.get("team") or {}).get("abbreviation") if isinstance(athlete.get("team"), dict) else None,
                        "value": it.get("displayValue") or it.get("value"),
                        "stats": it.get("statistics") or it.get("stats"),
                    }
                    rows.append({k: v for k, v in row.items() if v not in (None, "", [], {})})
                parsed.append({k: v for k, v in {"category": name, "leaders": rows}.items() if v not in (None, "", [], {})})
        if parsed:
            out["categories"] = parsed
        else:
            out["data"] = _compact(stats, 0, 25)
    elif isinstance(stats, list):
        out["data"] = _compact(stats, 0, 25)

    # also include standings-ish leaderboards if present
    for k in ("standings", "glossary"):
        if content.get(k) and k not in out:
            out[k] = _compact(content.get(k), 0, 15)

    if len(out) <= 2:
        # fallback: compact whole content
        out["content"] = _compact(content, 0, 20)
    return out


def _generic_espn(source, html):
    data = _fitt(html)
    content = ((data.get("page") or {}).get("content") or {})
    meta = ((data.get("page") or {}).get("meta") or {})
    out = {"source": source, "source_type": "espn_page"}
    if meta.get("title"):
        out["title"] = meta.get("title")
    # try to expose known interesting blocks
    interesting = [
        "standings", "stats", "statistics", "leaders", "schedule", "teams", "athletes",
        "news", "league", "leagues", "events", "results", "fixtures", "rankings",
        "scoreboard", "gamepackage", "profile", "bio",
    ]
    picked = {}
    for k in interesting:
        if content.get(k):
            picked[k] = _compact(content.get(k), 0, 20)
    if picked:
        out["data"] = picked
    else:
        # last resort: compact content with limited keys
        keep = {}
        for i, (k, v) in enumerate(content.items()):
            if i > 20:
                break
            if k in ("navigation", "ads", "analytics", "tracking", "wheretowatchmenu"):
                continue
            keep[k] = _compact(v, 0, 10)
        out["data"] = keep
    return out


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

    base = urlparse(source).path in ("", "/")
    if topic and base:
        # allow /espn?scores=cricket or /espn/cricket style
        source = SECTIONS.get(topic, "https://www.espn.in/" + topic.strip("/") + "/")

    # topic can also request scoreboard
    if topic and topic.endswith(" scores"):
        t = topic.replace(" scores", "").strip()
        source = SCOREBOARD.get(t, source)

    key = (source, needle, limit, offset, topic)
    now = time()
    with _LOCK:
        cached = _CACHE.get(key)
        if cached and now - cached[0] < CACHE_TTL:
            return cached[1]

    try:
        html = _fetch_cached(source)
    except HTTPError as e:
        return {
            "source": source,
            "source_type": "espn",
            "error": f"upstream unavailable ({e.code})",
            "status": e.code,
        }
    except URLError as e:
        return {
            "source": source,
            "source_type": "espn",
            "error": f"upstream unavailable ({getattr(e, 'reason', e)})",
        }
    except Exception as e:
        return {
            "source": source,
            "source_type": "espn",
            "error": f"upstream unavailable ({e})",
        }
    if _is_match(source):
        data = _match(source, html)
        with _LOCK:
            guard.cache_put(_CACHE, key, (now, data), 256)
        return data

    if _is_scoreboard(source):
        data = _scoreboard(source, html)
        # allow filtering scoreboard links by needle
        if needle and data.get("matches"):
            data["matches"] = [m for m in data["matches"] if needle in (m.get("title","" ).lower() + " " + m.get("url","" ).lower())][:limit]
            data["count"] = len(data["matches"])
        with _LOCK:
            guard.cache_put(_CACHE, key, (now, data), 256)
        return data

    if _is_story(source):
        parser = _Parser()
        parser.feed(html)
        data = _article(source, parser)
        with _LOCK:
            guard.cache_put(_CACHE, key, (now, data), 256)
        return data

    if _is_standings(source):
        data = _standings(source, html)
        with _LOCK:
            guard.cache_put(_CACHE, key, (now, data), 256)
        return data

    if _is_stats(source):
        data = _stats_page(source, html)
        with _LOCK:
            guard.cache_put(_CACHE, key, (now, data), 256)
        return data

    # schedule/teams/generic ESPN pages - try generic structured extraction
    if _is_schedule(source) or _is_teams(source) or "/team/" in urlparse(source).path or "/leagues" in urlparse(source).path:
        data = _generic_espn(source, html)
        with _LOCK:
            guard.cache_put(_CACHE, key, (now, data), 256)
        return data

    parser = _Parser()
    parser.feed(html)
    window = _collect_items(parser, needle, limit, offset)
    # if no story items found, try generic extraction (could be a league/team/stats page)
    if not window:
        generic = _generic_espn(source, html)
        if generic.get("data"):
            with _LOCK:
                guard.cache_put(_CACHE, key, (now, generic), 256)
            return generic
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
