from urllib.parse import urlparse

import bbc
import news
import wiki


def _is_bbc(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "bbc.com" or host.endswith(".bbc.com")


def _is_wiki(url):
    host = (urlparse(url).hostname or "").lower()
    return host.endswith("wikipedia.org")


def _is_news(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "news.google.com"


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

    items = []
    if q:
        b = bbc.scrape("https://www.bbc.com/", q, max(5, limit // 2), offset)
        w = wiki.scrape("https://en.wikipedia.org/wiki/Main_Page", q, max(5, limit // 2), offset)
        bitems = [{"source": "bbc", **it} for it in b.get("items", [])]
        witems = [{"source": "wiki", **it} for it in w.get("items", [])]
        # Mix top/relevant results from both sources.
        while len(items) < limit and (bitems or witems):
            if bitems:
                items.append(bitems.pop(0))
            if len(items) >= limit:
                break
            if witems:
                items.append(witems.pop(0))
    else:
        b = bbc.scrape("https://www.bbc.com/", "", limit, offset)
        items = [{"source": "bbc", **it} for it in b.get("items", [])][:limit]

    return {
        "query": q,
        "limit": limit,
        "offset": offset,
        "count": len(items),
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
    if _is_news(target):
        data = news.scrape(target, "", 10, 0)
        data["source_type"] = "news"
        return data
    raise ValueError("unsupported link (supported: bbc.com, wikipedia.org, news.google.com)")
