import os
import sys

# Never create __pycache__ / .pyc files (including at runtime).
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
if not sys.dont_write_bytecode:
    sys.dont_write_bytecode = True
    # Re-exec as __main__ with -B so the interpreter never writes bytecode.
    if __name__ == "__main__":
        os.execv(sys.executable, [sys.executable, "-B", *sys.argv])

import asyncio
import re
import time
from hmac import compare_digest
from urllib.error import HTTPError, URLError

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse

import aljazeera
import ann
import animecorner
import bbc
import cbr
import collider
import comicbook
import deepmind
import dw
import espn
import find
import gamerant
import guardian
import ign
import nme
import openai as openai_news
import reddit
import screenrant
import techcrunch
import telegram
import weather
import wiki

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
_ROUTES = {"ann", "animecorner", "comicbook", "collider", "screenrant", "reddit", 
    "bbc", "wiki", "espn", "aljazeera", "dw", "guardian", "cbr", "gamerant",
    "ign", "nme", "telegram", "deepmind", "openai", "techcrunch", "weather",
    "health", "docs", "redoc", "openapi.json",
}
API_KEY = os.environ.get("RASP_API_KEY", "7050288267")
BLOCKED_TEXT = "eeh hee cheeky boy"
STARTED_AT = time.time()


def _json(content, started, status_code=200, headers=None):
    if isinstance(content, dict):
        content = {**content, "latency_ms": round((time.perf_counter() - started) * 1000, 2)}
    return JSONResponse(content=content, status_code=status_code, headers=headers)


@app.get("/{path:path}")
async def read_root(
    request: Request,
    path: str = "",
    link: str = "",
    query: str = "",
    search: str = "",
    filter: str = "",
    limit: str = "10",
    offset: str = "0",
    key: str = "",
):
    started = time.perf_counter()
    # Support params embedded in path when '?' was omitted (e.g. /search=china&limit=1&key=...)
    if "&" in path:
        raw = path
        path, _, extra = raw.partition("&")
        for chunk in extra.split("&"):
            if "=" not in chunk:
                continue
            k, v = chunk.split("=", 1)
            k = k.lower()
            if k == "limit":
                try:
                    limit = int(v)
                except Exception:
                    pass
            elif k == "offset":
                try:
                    offset = int(v)
                except Exception:
                    pass
            elif k in ("key", "api_key"):
                key = key or v
            elif k in ("search", "query", "q") and not search and not query:
                search = v
            elif k == "link" and not link:
                link = v
            elif k == "filter" and not filter:
                filter = v

    # Tolerate invalid limit/offset instead of FastAPI 422s.
    try:
        limit = int(limit)
    except Exception:
        limit = 10
    try:
        offset = int(offset)
    except Exception:
        offset = 0

    # Case-insensitive search=/link= prefixes (term itself keeps its case).
    _pl = path.lower()
    if _pl.startswith("search="):
        path = "search=" + path[len("search="):]
    elif _pl.startswith("link="):
        path = "link=" + path[len("link="):]
    elif _pl in ("search", "link"):
        path = _pl

    parts = [p for p in path.split("/") if p]
    # Case-insensitive endpoint segment (e.g. /BBC, /IGN); query-like
    # segments such as "search=..." are left untouched.
    if parts and parts[0].lower() in _ROUTES:
        parts[0] = parts[0].lower()
    head = parts[0].lower() if parts else ""

    if head in ("", "health"):
        if head == "health":
            ms = round((time.perf_counter() - started) * 1000, 2)
            uptime_s = round(time.time() - STARTED_AT, 2)
            return JSONResponse(content={"message": "ok", "latency_ms": ms, "uptime_s": uptime_s})
        return _json({"message": "rasp is working"}, started)

    if head in ("docs", "redoc", "openapi.json"):
        return PlainTextResponse(BLOCKED_TEXT, status_code=403)

    given = key or request.query_params.get("api_key") or request.headers.get("x-api-key") or ""
    if not API_KEY or not compare_digest(given, API_KEY):
        return PlainTextResponse(BLOCKED_TEXT, status_code=403)
    if parts and parts[0] == "bbc":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            # supports /bbc/sports
            topic = topic or parts[1]
        src = link or "https://www.bbc.com/"
        try:
            data = await asyncio.to_thread(bbc.scrape, src, term, limit, offset, topic)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started, headers={"Cache-Control": "public, s-maxage=300, stale-while-revalidate=3600"})

    if parts and parts[0] == "wiki":
        term = search or query
        if len(parts) >= 3 and parts[1] == "search":
            term = term or parts[2]
        src = link or "https://en.wikipedia.org/wiki/Main_Page"
        try:
            data = await asyncio.to_thread(wiki.scrape, src, term, limit, offset)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started, headers={"Cache-Control": "public, s-maxage=300, stale-while-revalidate=3600"})

    if parts and parts[0] == "espn":
        term = search or query
        topic = filter
        src = link or "https://www.espn.in/"
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) >= 3 and parts[1] != "search":
            topic = topic or parts[1]
            extra = "/".join(parts[1:])
            src = link or f"https://www.espn.in/{extra}"
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        try:
            data = await asyncio.to_thread(espn.scrape, src, term, limit, offset, topic)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started, headers={"Cache-Control": "public, s-maxage=300, stale-while-revalidate=3600"})

    if parts and parts[0] == "aljazeera":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://www.aljazeera.com/"
        try:
            data = await asyncio.to_thread(aljazeera.scrape, src, term, limit, offset, topic)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started, headers={"Cache-Control": "public, s-maxage=300, stale-while-revalidate=3600"})

    if parts and parts[0] == "dw":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://www.dw.com/en/"
        try:
            data = await asyncio.to_thread(dw.scrape, src, term, limit, offset, topic)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started, headers={"Cache-Control": "public, s-maxage=300, stale-while-revalidate=3600"})

    if parts and parts[0] == "guardian":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://www.theguardian.com/"
        try:
            data = await asyncio.to_thread(guardian.scrape, src, term, limit, offset, topic)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started, headers={"Cache-Control": "public, s-maxage=300, stale-while-revalidate=3600"})

    if parts and parts[0] == "cbr":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://www.cbr.com/"
        try:
            data = await asyncio.to_thread(cbr.scrape, src, term, limit, offset, topic)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started, headers={"Cache-Control": "public, s-maxage=300, stale-while-revalidate=3600"})

    if parts and parts[0] == "gamerant":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://gamerant.com/"
        try:
            data = await asyncio.to_thread(gamerant.scrape, src, term, limit, offset, topic)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started, headers={"Cache-Control": "public, s-maxage=300, stale-while-revalidate=3600"})

    if parts and parts[0] == "nme":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://www.nme.com/"
        try:
            data = await asyncio.to_thread(nme.scrape, src, term, limit, offset, topic)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started, headers={"Cache-Control": "public, s-maxage=300, stale-while-revalidate=3600"})

    if parts and parts[0] == "ign":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://www.ign.com/"
        try:
            data = await asyncio.to_thread(ign.scrape, src, term, limit, offset, topic)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started, headers={"Cache-Control": "public, s-maxage=300, stale-while-revalidate=3600"})

    if parts and parts[0] == "telegram":
        term = search or query
        src = link or "https://telegram.org/blog"
        try:
            data = await asyncio.to_thread(telegram.scrape, src, term, limit, offset)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started, headers={"Cache-Control": "public, s-maxage=300, stale-while-revalidate=3600"})

    if parts and parts[0] == "deepmind":
        term = search or query
        src = link or "https://deepmind.google/blog/"
        try:
            data = await asyncio.to_thread(deepmind.scrape, src, term, limit, offset)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started, headers={"Cache-Control": "public, s-maxage=300, stale-while-revalidate=3600"})

    if parts and parts[0] == "openai":
        term = search or query
        src = link or "https://openai.com/news/"
        try:
            data = await asyncio.to_thread(openai_news.scrape, src, term, limit, offset)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started, headers={"Cache-Control": "public, s-maxage=300, stale-while-revalidate=3600"})

    if parts and parts[0] == "techcrunch":
        term = search or query
        src = link or "https://techcrunch.com/"
        try:
            data = await asyncio.to_thread(techcrunch.scrape, src, term, limit, offset)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started, headers={"Cache-Control": "public, s-maxage=300, stale-while-revalidate=3600"})

    if parts and parts[0] == "ann":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://www.animenewsnetwork.com/"
        try:
            data = await asyncio.to_thread(ann.scrape, src, term, limit, offset, topic)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started, headers={"Cache-Control": "public, s-maxage=300, stale-while-revalidate=3600"})

    if parts and parts[0] == "animecorner":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://animecorner.me/"
        try:
            data = await asyncio.to_thread(animecorner.scrape, src, term, limit, offset, topic)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started, headers={"Cache-Control": "public, s-maxage=300, stale-while-revalidate=3600"})

    if parts and parts[0] == "comicbook":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://comicbook.com/"
        try:
            data = await asyncio.to_thread(comicbook.scrape, src, term, limit, offset, topic)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started, headers={"Cache-Control": "public, s-maxage=300, stale-while-revalidate=3600"})

    if parts and parts[0] == "collider":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://collider.com/"
        try:
            data = await asyncio.to_thread(collider.scrape, src, term, limit, offset, topic)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started, headers={"Cache-Control": "public, s-maxage=300, stale-while-revalidate=3600"})

    if parts and parts[0] == "screenrant":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://screenrant.com/"
        try:
            data = await asyncio.to_thread(screenrant.scrape, src, term, limit, offset, topic)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started, headers={"Cache-Control": "public, s-maxage=300, stale-while-revalidate=3600"})

    if parts and parts[0] == "reddit":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://www.reddit.com/"
        try:
            data = await asyncio.to_thread(reddit.scrape, src, term, limit, offset, topic)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started, headers={"Cache-Control": "public, s-maxage=300, stale-while-revalidate=3600"})

    if parts and parts[0] == "weather":
        term = search or query
        if len(parts) >= 2 and not term:
            term = parts[1]
        try:
            data = await asyncio.to_thread(weather.scrape, link, term, limit, offset)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started, headers={"Cache-Control": "public, s-maxage=300, stale-while-revalidate=3600"})

    if path == "search" or path.startswith("search="):
        term = path.split("=", 1)[1] if path.startswith("search=") else (search or query)
        try:
            data = await asyncio.to_thread(find.search, term, limit, offset)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started, headers={"Cache-Control": "public, s-maxage=300, stale-while-revalidate=3600"})

    if path == "link" or path.startswith("link="):
        url = path.split("=", 1)[1] if path.startswith("link=") else (link or search or query)
        _scheme = re.match(r"^([a-zA-Z][a-zA-Z0-9+.\-]*):", url or "")
        if _scheme and _scheme.group(1).lower() not in ("http", "https"):
            return _json({"error": "unsupported link scheme"}, started, status_code=400)
        if url.startswith("https:/") and not url.startswith("https://"):
            url = "https://" + url[len("https:/"):]
        elif url.startswith("http:/") and not url.startswith("http://"):
            url = "http://" + url[len("http:/"):]
        elif url.startswith("//"):
            url = "https:" + url
        elif url and not url.startswith(("http://", "https://")):
            url = "https://" + url.lstrip("/")
        try:
            data = await asyncio.to_thread(find.link, url)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started, headers={"Cache-Control": "public, s-maxage=300, stale-while-revalidate=3600"})

    return _json({"error": "Not found"}, started, status_code=404)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=8000,
        reload=True,
    )
