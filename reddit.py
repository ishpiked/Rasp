import base64
import html as _html
import json, os, re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from threading import Lock
from time import sleep, time
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

DEFAULT_URL = "https://www.reddit.com/"
HOT_URL = "https://www.reddit.com/hot.json"
SEARCH_URL = "https://www.reddit.com/search.json"
ARCTIC_SEARCH = "https://arctic-shift.photon-reddit.com/api/posts/search"
ARCTIC_IDS = "https://arctic-shift.photon-reddit.com/api/posts/ids"
ARCTIC_TREE = "https://arctic-shift.photon-reddit.com/api/comments/tree"
PULLPUSH_SUB = "https://api.pullpush.io/reddit/search/submission/"
PULLPUSH_COM = "https://api.pullpush.io/reddit/search/comment/"
TIMEOUT = 6
CACHE_TTL = 300
_POST_FIELDS = "id,author,subreddit,score,num_comments,post_hint,selftext,title,url,created_utc,permalink"
_REDDIT_HOSTS = {
    "reddit.com", "www.reddit.com", "old.reddit.com", "new.reddit.com",
    "np.reddit.com", "redd.it", "www.redd.it",
}
HEADERS = {"User-Agent": "rasp/1.0 (reddit-scraper)", "Accept": "application/json,text/html;q=0.9,*/*;q=0.8"}
_CACHE = {}
_LOCK = Lock()
_BACKOFF = {}
_TOKEN = {"value": "", "expires": 0.0, "resume": 0.0}
_TOKEN_LOCK = Lock()

CLIENT_ID = (os.environ.get("RASP_REDDIT_CLIENT_ID") or os.environ.get("TRAWLER_REDDIT_CLIENT_ID") or "").strip()
CLIENT_SECRET = (os.environ.get("RASP_REDDIT_CLIENT_SECRET") or os.environ.get("TRAWLER_REDDIT_CLIENT_SECRET") or "").strip()
AGENT = (os.environ.get("RASP_REDDIT_USER_AGENT") or os.environ.get("TRAWLER_REDDIT_USER_AGENT") or "rasp/1.0 (reddit-scraper)").strip()
OAUTH_CONFIGURED = bool(CLIENT_ID and CLIENT_SECRET and AGENT)


def is_reddit_url(url):
    try:
        p = urlparse(url or "")
    except Exception:
        return False
    host = (p.hostname or "").lower()
    return p.scheme in ("http", "https") and (host in _REDDIT_HOSTS or host.endswith(".reddit.com"))


def get_post_id(url):
    if not is_reddit_url(url):
        return ""
    p = urlparse(url)
    if (p.hostname or "").lower() in {"redd.it", "www.redd.it"}:
        pattern = r"^/([a-z0-9]{1,16})/?$"
    else:
        pattern = r"/(?:comments|gallery)/([a-z0-9]{1,16})(?:/|\.json$|$)"
    m = re.search(pattern, p.path, re.I)
    return m.group(1).lower() if m else ""


def _clean(url):
    url = (url or "").strip() or DEFAULT_URL
    if not is_reddit_url(url):
        raise ValueError("link must be a reddit.com URL")
    return url


def _is_article(url):
    return bool(get_post_id(url))


def _retry_delay(headers, status=0):
    val = ""
    try:
        val = headers.get("Retry-After") or headers.get("X-RateLimit-Reset") or ""
    except Exception:
        val = ""
    try:
        secs = int(float(str(val).strip()))
    except Exception:
        secs = 60 if status == 429 else 10
    return max(0, min(60, secs))


def _backoff_left(host):
    return max(0.0, _BACKOFF.get(host, 0.0) - time())


def _set_backoff(host, secs):
    with _LOCK:
        _BACKOFF[host] = time() + max(0.0, secs)


def _fetch_json(url, params=None, timeout=TIMEOUT, headers=None):
    host = (urlparse(url).hostname or "").lower()
    if _backoff_left(host) > 0:
        return None
    full = url + (("?" + urlencode(params)) if params else "")
    req = Request(full, headers=headers or HEADERS)
    try:
        with urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read(6000000).decode("utf-8", "ignore"))
    except HTTPError as e:
        body = ""
        try:
            body = e.read(512).decode("utf-8", "ignore")
        except Exception:
            pass
        hdrs = e.headers
        if e.code == 429 or (e.code in (422, 503) and hdrs.get("Retry-After")) or (
            e.code == 422 and re.search(r"slow down|timeout", body[:256], re.I)
        ):
            _set_backoff(host, _retry_delay(hdrs, e.code))
        return None
    except Exception:
        return None


def _get_json(url, params=None, timeout=TIMEOUT):
    # Arctic Shift cold-query timeouts get one smaller retry with explicit
    # fields (mirrors the reference implementation); refusals never retry.
    data = _fetch_json(url, params, timeout)
    if data is not None:
        return data
    if url in (ARCTIC_IDS, ARCTIC_SEARCH):
        host = (urlparse(url).hostname or "").lower()
        if _backoff_left(host) > 0:
            return None
        sleep(2)
        retry_params = dict(params or {})
        retry_params["fields"] = _POST_FIELDS
        return _fetch_json(url, retry_params, min(timeout, 4))
    return None


# --- optional application-only OAuth (env: RASP_REDDIT_CLIENT_ID/SECRET/USER_AGENT) ---
def _oauth_token():
    if not OAUTH_CONFIGURED:
        return ""
    now = time()
    if _TOKEN["value"] and _TOKEN["expires"] > now:
        return _TOKEN["value"]
    with _TOKEN_LOCK:
        now = time()
        if _TOKEN["value"] and _TOKEN["expires"] > now:
            return _TOKEN["value"]
        if _TOKEN["resume"] > now:
            return ""
        basic = base64.b64encode(f"{CLIENT_ID}:{CLIENT_SECRET}".encode()).decode()
        req = Request(
            "https://www.reddit.com/api/v1/access_token",
            data=urlencode({"grant_type": "client_credentials"}).encode(),
            headers={
                "Authorization": "Basic " + basic,
                "User-Agent": AGENT,
                "Content-Type": "application/x-www-form-urlencoded",
            },
            method="POST",
        )
        try:
            with urlopen(req, timeout=6) as resp:
                data = json.loads(resp.read().decode("utf-8", "ignore"))
        except HTTPError as e:
            _TOKEN["resume"] = time() + _retry_delay(e.headers, e.code)
            return ""
        except Exception:
            return ""
        token = data.get("access_token") if isinstance(data, dict) else ""
        if not isinstance(token, str) or not token:
            return ""
        _TOKEN["value"] = token
        try:
            exp = int(data.get("expires_in") or 0)
        except Exception:
            exp = 0
        _TOKEN["expires"] = time() + max(0, min(3600, exp) - 60)
        return token


def _oauth_get(path, params=None):
    if not OAUTH_CONFIGURED:
        return None
    token = _oauth_token()
    if not token:
        return None
    full_params = {"raw_json": 1}
    full_params.update(params or {})
    req = Request(
        "https://oauth.reddit.com" + path + "?" + urlencode(full_params),
        headers={"Authorization": "Bearer " + token, "User-Agent": AGENT},
    )
    try:
        with urlopen(req, timeout=6) as resp:
            return json.loads(resp.read(4000000).decode("utf-8", "ignore"))
    except HTTPError as e:
        if e.code == 401:
            _TOKEN["value"] = ""
        if e.code == 429 or (e.headers.get("X-Ratelimit-Remaining") in {"0", "0.0"}):
            _TOKEN["resume"] = time() + _retry_delay(e.headers, e.code)
        return None
    except Exception:
        return None


# --- parsing helpers (same shapes as the reference implementation) ---
def _clean_text(s):
    return " ".join(str(s or "").split())


def _listing(data):
    if not isinstance(data, dict) or not isinstance(data.get("data"), dict):
        return []
    children = data["data"].get("children") or []
    return [
        c["data"] for c in children
        if isinstance(c, dict) and isinstance(c.get("data"), dict)
    ]


def _comments(items, cap=12):
    out = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        body = _clean_text(item.get("body") or "")
        if not body or body in {"[deleted]", "[removed]"}:
            continue
        out.append({"author": item.get("author") or "[deleted]", "score": item.get("score") or 0, "body": body})
        if len(out) >= cap:
            break
    return out


def _thread(data, post_id):
    listings = data if isinstance(data, list) else [data]
    posts = _listing(listings[0]) if listings else []
    if not posts or str(posts[0].get("id", post_id)).lower() != post_id:
        return None, []
    comments = _comments(_listing(listings[1])) if len(listings) > 1 else []
    return posts[0], comments


def _removed(post):
    if not isinstance(post, dict):
        return False
    if post.get("removed_by_category"):
        return True
    return any(
        str(post.get(k, "")).strip().lower() in {"[removed]", "[deleted]"}
        for k in ("selftext", "title")
    )


def _iso_and_ts(post):
    ts = post.get("created_utc")
    try:
        ts_int = int(float(ts))
    except Exception:
        return "", None
    try:
        return datetime.fromtimestamp(ts_int, tz=timezone.utc).isoformat(), ts_int
    except Exception:
        return "", ts_int


def _permalink(post, post_id=""):
    pid = post_id or str(post.get("id") or "")
    perm = str(post.get("permalink") or "").strip()
    if perm.startswith("/"):
        perm = "https://www.reddit.com" + perm
    return perm or (f"https://www.reddit.com/comments/{pid}" if pid else "")


def _post_item(post):
    date, ts = _iso_and_ts(post)
    desc = _clean_text(post.get("selftext") or "")[:300]
    if not desc:
        desc = str(post.get("url_overridden_by_dest") or post.get("url") or "").strip()[:300]
    return {
        "title": _clean_text(post.get("title") or ""),
        "url": _permalink(post),
        "date": date,
        "timestamp": ts,
        "description": desc,
        "author": post.get("author") or "",
        "subreddit": post.get("subreddit") or "",
        "score": post.get("score") or post.get("ups") or 0,
        "num_comments": post.get("num_comments") or 0,
    }


def _items_from_posts(posts, needle="", limit=100):
    out = []
    tokens = [t for t in re.findall(r"[a-z0-9]+", (needle or "").lower()) if len(t) > 2]
    for post in posts or []:
        if not isinstance(post, dict) or _removed(post):
            continue
        pid = str(post.get("id") or "")
        if not re.fullmatch(r"[a-z0-9]{1,16}", pid or " ") or not post.get("title"):
            continue
        if tokens:
            hay = f"{post.get('title') or ''} {post.get('selftext') or ''}".lower()
            if not any(t in hay for t in tokens):
                continue
        out.append(_post_item(post))
        if len(out) >= limit:
            break
    return out


def _post_images(post):
    links = []
    target = str(post.get("url_overridden_by_dest") or post.get("url") or "")
    if re.search(r"\.(jpg|jpeg|png|gif|webp)(\?.*)?$", target, re.I) or post.get("post_hint") == "image":
        if target:
            links.append(target)
    for item in (post.get("media_metadata") or {}).values():
        if isinstance(item, dict):
            links.append((item.get("s") or {}).get("u"))
    for item in (post.get("preview") or {}).get("images") or []:
        if isinstance(item, dict):
            links.append((item.get("source") or {}).get("url"))
    out = []
    seen = set()
    for raw in links:
        u = _html.unescape(str(raw or "")).strip()
        if not u.startswith("http") or u in seen:
            continue
        seen.add(u)
        out.append({"src": u, "caption": ""})
    return out[:10]


def _race(fns, timeout):
    fns = [f for f in fns if f]
    if not fns:
        return None
    ex = ThreadPoolExecutor(max_workers=len(fns))
    try:
        futs = [ex.submit(f) for f in fns]
        try:
            for fut in as_completed(futs, timeout=timeout):
                try:
                    val = fut.result()
                except Exception:
                    val = None
                if val:
                    return val
        except Exception:
            pass
        return None
    finally:
        ex.shutdown(wait=False, cancel_futures=True)


# --- source-specific fetchers (each returns posts/comments or empty) ---
def _direct_thread(pid):
    data = _get_json(f"https://www.reddit.com/comments/{pid}.json", {"raw_json": 1, "limit": 12, "sort": "top"})
    post, comments = _thread(data, pid)
    return (post, comments) if post else None


def _oauth_thread(pid):
    data = _oauth_get("/comments/" + pid, {"limit": 12, "sort": "top"})
    post, comments = _thread(data, pid)
    return (post, comments) if post else None


def _archive_post_one(kind, pid):
    if kind == "arctic":
        data = _get_json(ARCTIC_IDS, {"ids": pid})
    else:
        data = _get_json(PULLPUSH_SUB, {"ids": pid, "size": 1})
    if not isinstance(data, dict) or not isinstance(data.get("data"), list):
        return None
    for item in data["data"]:
        if isinstance(item, dict) and str(item.get("id")).lower() == pid:
            return item
    return None


def _archive_comments_one(kind, pid):
    if kind == "arctic":
        data = _get_json(ARCTIC_TREE, {"link_id": "t3_" + pid, "limit": 12, "start_breadth": 12, "start_depth": 1})
        if not isinstance(data, dict) or not isinstance(data.get("data"), list):
            return []
        nodes = [
            node["data"] for node in data["data"]
            if isinstance(node, dict) and node.get("kind") == "t1" and isinstance(node.get("data"), dict)
        ]
        return _comments(nodes)
    data = _get_json(PULLPUSH_COM, {"link_id": pid, "size": 12, "sort": "desc", "sort_type": "score"})
    if not isinstance(data, dict) or not isinstance(data.get("data"), list):
        return []
    return _comments(data["data"])


def _archive_post(pid):
    return _race([lambda: _archive_post_one("arctic", pid), lambda: _archive_post_one("pullpush", pid)], 7)


def _archive_comments(pid, timeout=4):
    return _race([lambda: _archive_comments_one("arctic", pid), lambda: _archive_comments_one("pullpush", pid)], timeout) or []


def _resolve_share(url):
    if get_post_id(url):
        return url
    try:
        req = Request(url, headers=HEADERS)
        with urlopen(req, timeout=4) as resp:
            final = resp.geturl() or ""
            if get_post_id(final):
                return final
            html_text = resp.read(300000).decode("utf-8", "ignore")
    except Exception:
        return ""
    for pat in (r'property=["\']og:url["\'][^>]*content=["\']([^"\']+)', r'content=["\']([^"\']+)["\'][^>]*property=["\']og:url["\']', r'rel=["\']canonical["\'][^>]*href=["\']([^"\']+)'):
        m = re.search(pat, html_text or "", re.I)
        if m and get_post_id(_html.unescape(m.group(1))):
            return _html.unescape(m.group(1))
    return ""


def _article_data(post, comments, pid):
    date, ts = _iso_and_ts(post)
    base = {
        "source": _permalink(post, pid),
        "source_type": "reddit",
        "title": _clean_text(post.get("title") or ""),
        "date": date,
        "timestamp": ts,
        "author": post.get("author") or "",
        "subreddit": post.get("subreddit") or "",
        "score": post.get("score") or post.get("ups") or 0,
        "num_comments": post.get("num_comments") or 0,
        "permalink": _permalink(post, pid),
    }
    if _removed(post):
        return {**base, "error": "post removed", "removed": True, "description": "", "images": [], "content": [], "comments": []}
    outbound = str(post.get("url_overridden_by_dest") or post.get("url") or "").strip()
    body = post.get("selftext") or ""
    paras = []
    for chunk in re.split(r"\n\s*\n", str(body)):
        t = _clean_text(chunk)
        if len(t) >= 10:
            paras.append(t)
    return {
        **base,
        "description": _clean_text(body)[:400] or outbound[:400],
        "outbound_url": outbound,
        "images": _post_images(post),
        "content": paras[:80],
        "comments": comments or [],
    }


def _fetch_article(pid):
    started = time()
    raced = _race(
        [(lambda: _oauth_thread(pid)) if OAUTH_CONFIGURED else None, lambda: _direct_thread(pid)], 4)
    post = None
    comments = []
    if raced:
        post, comments = raced
    if not post:
        log_post = _archive_post(pid)
        if log_post:
            post = log_post
    if post and not comments and not post.get("num_comments"):
        pass  # No comments exist to fetch.
    elif post and not comments:
        # Grace period for replies when the post itself arrived quickly
        # (bounded so the whole article fetch stays near ~6s worst case).
        budget = max(1.0, 6.0 - (time() - started))
        comments = _archive_comments(pid, timeout=min(4.0, budget))
    if not post:
        return {"source": f"https://www.reddit.com/comments/{pid}", "source_type": "reddit",
                "error": "post unavailable", "title": "", "date": "", "timestamp": None,
                "content": [], "images": [], "comments": []}
    return _article_data(post, comments, pid)


# --- listing/search fetchers ---
def _listing_from(data, needle, n):
    return _items_from_posts(_listing(data), needle, n)


def _posts_from_archive(data, needle, n):
    if not isinstance(data, dict) or not isinstance(data.get("data"), list):
        return []
    return _items_from_posts(data["data"], needle, n)


def _oauth_listing(path, params, needle, n):
    return _listing_from(_oauth_get(path, params) or {}, needle, n)


def _direct_listing(url, params, needle, n):
    return _listing_from(_get_json(url, params) or {}, needle, n)


def _arctic_search(params, needle, n):
    # Arctic Shift currently fails server-side on larger limits; cap at 5
    # so a small/fast result beats a slow failure.
    params = dict(params or {})
    try:
        if int(params.get("limit") or 0) > 5:
            params["limit"] = 5
    except Exception:
        params["limit"] = 5
    return _posts_from_archive(_get_json(ARCTIC_SEARCH, params) or {}, needle, n)


def _pullpush_search(params, needle, n):
    return _posts_from_archive(_get_json(PULLPUSH_SUB, params, timeout=12) or {}, needle, n)


def _arctic_recent_filtered(needle, n):
    # Last-resort: filter the newest archive page client-side.
    rows = _posts_from_archive(_get_json(ARCTIC_SEARCH, {"limit": 5, "sort": "desc"}) or {}, needle, n)
    return rows


def _home_items(n):
    fns = [
        (lambda: _oauth_listing("/hot", {"limit": n}, "", n)) if OAUTH_CONFIGURED else None,
        lambda: _direct_listing(HOT_URL, {"raw_json": 1, "limit": n}, "", n),
        lambda: _arctic_search({"limit": n, "sort": "desc"}, "", n),
        lambda: _pullpush_search({"size": n, "sort": "desc", "sort_type": "created_utc"}, "", n),
    ]
    return _race(fns, 9) or []


def _community_items(name, sort, period, n):
    params = {"limit": n}
    if sort == "top" and period in ("hour", "day", "week", "month", "year", "all"):
        params["t"] = period
    direct_params = dict(params); direct_params["raw_json"] = 1
    fns = [
        (lambda: _oauth_listing(f"/r/{name}/{sort or 'hot'}", params, "", n)) if OAUTH_CONFIGURED else None,
        lambda: _direct_listing(f"https://www.reddit.com/r/{name}/{sort or 'hot'}.json", direct_params, "", n),
        lambda: _arctic_search({"subreddit": name, "limit": n, "sort": "desc"}, "", n),
        lambda: _pullpush_search({"subreddit": name, "size": n, "sort": "desc", "sort_type": "created_utc"}, "", n),
    ]
    return _race(fns, 9) or []


def _search_items(query, n):
    fns = [
        (lambda: _oauth_listing("/search", {"q": query, "limit": n}, "", n)) if OAUTH_CONFIGURED else None,
        lambda: _direct_listing(SEARCH_URL, {"q": query, "limit": n, "raw_json": 1}, "", n),
        lambda: _arctic_search({"title": query, "limit": n, "sort": "desc"}, "", n),
        lambda: _arctic_search({"body": query, "limit": n, "sort": "desc"}, "", n),
        lambda: _pullpush_search({"q": query, "size": n, "sort": "desc", "sort_type": "created_utc"}, "", n),
        lambda: _arctic_recent_filtered(query, n),
    ]
    return _race(fns, 10) or []


def scrape(link=None, query=None, limit=10, offset=0, topic=None):
    source = _clean(link)
    needle = " ".join((query or "").lower().split())
    try: limit = max(1, min(int(limit), 20))
    except Exception: limit = 10
    try: offset = max(0, int(offset))
    except Exception: offset = 0
    q = topic if (topic and not needle) else needle
    key = (source, q, limit, offset)
    now = time()
    with _LOCK:
        c = _CACHE.get(key)
        if c and now - c[0] < CACHE_TTL:
            return c[1]

    path = urlparse(source).path
    community = re.fullmatch(r"/r/([A-Za-z0-9_]{1,32})(?:/(hot|new|top|rising))?/?", path)
    pid = get_post_id(source)
    if not pid and not community and not q and path.strip("/"):
        # Share/short URLs without a visible post id: resolve once via
        # redirects / og:url / canonical, mirroring the reference logic.
        pid = get_post_id(_resolve_share(source))
    if pid:
        data = _fetch_article(pid)
        if not data.get("error"):
            with _LOCK:
                _CACHE[key] = (now, data)
        return data

    n = min(100, offset + limit)
    if community:
        name, sort = community.groups()
        period = ""
        if sort == "top":
            qs = urlparse(source).query
            m = re.search(r"[?&]t=([a-z]+)", qs)
            period = m.group(1) if m else "day"
        items = _community_items(name, sort, period, n)[offset:offset + limit]
    elif q:
        # A query like "r/zelda" or "subreddit:zelda" routes to community search
        m = re.fullmatch(r"(?:r/|subreddit:)([A-Za-z0-9_]{1,32})", q.strip())
        if m:
            items = _community_items(m.group(1), "new", "", n)[offset:offset + limit]
        else:
            items = _search_items(q, n)[offset:offset + limit]
    else:
        items = _home_items(n)[offset:offset + limit]

    data = {"source": source, "query": query or "", "limit": limit, "offset": offset, "count": len(items), "items": items}
    should_cache = True
    if isinstance(data, dict) and data.get("items") is not None and not data.get("items") and not data.get("error"):
        should_cache = False
    if should_cache:
        with _LOCK:
            _CACHE[key] = (now, data)
    return data
