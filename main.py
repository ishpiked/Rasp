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
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from hmac import compare_digest
from urllib.error import HTTPError, URLError

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from starlette.exceptions import HTTPException as _StarletteHTTPException

import find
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
from sources.news import aljazeera, bbc, dw, guardian, telegram
from sources.reference import weather, wiki
from sources.sports import espn
from sources.tech import deepmind, techcrunch
from sources.tech import openai as openai_news

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
_ROUTES = {"ann", "animecorner", "comicbook", "collider", "screenrant", 
    "bbc", "wiki", "espn", "aljazeera", "dw", "guardian", "cbr", "gamerant",
    "ign", "nme", "telegram", "deepmind", "openai", "techcrunch", "weather",
    "health", "docs", "redoc", "openapi.json",
}
API_KEY = os.environ.get("RASP_API_KEY", "")
BLOCKED_TEXT = "eeh hee cheeky boy"
STARTED_AT = time.time()
NO_STORE = {"Cache-Control": "private, no-store"}

# Shared bounded executor (no per-request pools) and explicit admission control.
MAX_WORKERS = 8
MAX_PENDING = 32
MAX_QUEUE_WAIT_S = 0.5
EXECUTOR = ThreadPoolExecutor(max_workers=MAX_WORKERS, thread_name_prefix="rasp")
_slots = None
_slots_lock = threading.Lock()
_pending = 0
_pending_lock = threading.Lock()

# Lightweight per-IP rate limit (best-effort per process).
RATE_LIMIT = 120
RATE_WINDOW_S = 60
_rate = {}
_rate_lock = threading.Lock()


class _BusyError(Exception):
    pass


def _get_slots():
    global _slots
    if _slots is None:
        with _slots_lock:
            if _slots is None:
                _slots = asyncio.Semaphore(MAX_WORKERS)
    return _slots


def _client_ip(request: Request) -> str:
    fwd = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    if fwd:
        return fwd[:120]
    client = getattr(request, "client", None)
    host = getattr(client, "host", "") if client else ""
    return (host or "unknown")[:120]


def _allow_request(ip: str) -> bool:
    now = time.time()
    window = int(now // RATE_WINDOW_S)
    with _rate_lock:
        # Bound memory: drop stale windows.
        if len(_rate) > 4096:
            stale = [k for k, v in _rate.items() if v[0] != window]
            for k in stale:
                _rate.pop(k, None)
            if len(_rate) > 4096:
                _rate.clear()
        key = (ip, window)
        cur = _rate.get(key)
        if cur is None:
            _rate[key] = (window, 1)
            return True
        if cur[1] >= RATE_LIMIT:
            return False
        _rate[key] = (window, cur[1] + 1)
        return True


async def _run_blocking(fn, *args):
    global _pending
    with _pending_lock:
        if _pending >= MAX_PENDING:
            raise _BusyError()
        _pending += 1
    sem = _get_slots()
    acquired = False
    try:
        await asyncio.wait_for(sem.acquire(), timeout=MAX_QUEUE_WAIT_S)
        acquired = True
    except asyncio.TimeoutError:
        with _pending_lock:
            _pending -= 1
        raise _BusyError()
    except BaseException:
        with _pending_lock:
            _pending -= 1
        raise
    with _pending_lock:
        _pending -= 1

    loop = asyncio.get_running_loop()
    fut = loop.run_in_executor(EXECUTOR, fn, *args)

    def _release(_fut=None):
        try:
            sem.release()
        except Exception:
            pass

    try:
        return await asyncio.shield(fut)
    finally:
        # If request was cancelled, keep capacity reserved until the worker finishes.
        if fut.done():
            _release()
        else:
            fut.add_done_callback(_release)


def _json(content, started, status_code=200, headers=None):
    # Every error/fallback response is the blocked text, never error JSON.
    if isinstance(content, dict) and content.get("error"):
        return PlainTextResponse(BLOCKED_TEXT, status_code=status_code, headers=NO_STORE)
    if isinstance(content, dict):
        content = {**content, "latency_ms": round((time.perf_counter() - started) * 1000, 2)}
    merged = dict(NO_STORE)
    if headers:
        for k, v in headers.items():
            if k.lower() == "cache-control":
                continue
            merged[k] = v
    return JSONResponse(content=content, status_code=status_code, headers=merged)


@app.exception_handler(_StarletteHTTPException)
async def _http_exception_handler(request, exc):
    return PlainTextResponse(BLOCKED_TEXT, status_code=exc.status_code, headers=NO_STORE)


@app.exception_handler(RequestValidationError)
async def _validation_exception_handler(request, exc):
    return PlainTextResponse(BLOCKED_TEXT, status_code=422, headers=NO_STORE)


@app.exception_handler(_BusyError)
async def _busy_handler(request, exc):
    return JSONResponse(content={"error": "server busy"}, status_code=429, headers={**NO_STORE, "Retry-After": "1"})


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
):
    started = time.perf_counter()
    ip = _client_ip(request)
    if not _allow_request(ip):
        return JSONResponse(
            content={"error": "rate limit exceeded", "latency_ms": round((time.perf_counter() - started) * 1000, 2)},
            status_code=429,
            headers={**NO_STORE, "Retry-After": str(RATE_WINDOW_S)},
        )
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
            return JSONResponse(content={"message": "ok", "latency_ms": ms, "uptime_s": uptime_s}, headers=NO_STORE)
        return _json({"message": "rasp is working"}, started)

    if head in ("docs", "redoc", "openapi.json"):
        return PlainTextResponse(BLOCKED_TEXT, status_code=403, headers=NO_STORE)

    given = request.headers.get("x-api-key")
    if not isinstance(given, str):
        given = ""
    try:
        authorized = bool(API_KEY) and compare_digest(given, API_KEY)
    except (TypeError, ValueError):
        authorized = False
    if not authorized:
        return PlainTextResponse(BLOCKED_TEXT, status_code=401, headers=NO_STORE)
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
            data = await _run_blocking(bbc.scrape, src, term, limit, offset, topic)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "wiki":
        term = search or query
        if len(parts) >= 3 and parts[1] == "search":
            term = term or parts[2]
        src = link or "https://en.wikipedia.org/wiki/Main_Page"
        try:
            data = await _run_blocking(wiki.scrape, src, term, limit, offset)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started)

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
            data = await _run_blocking(espn.scrape, src, term, limit, offset, topic)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "aljazeera":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://www.aljazeera.com/"
        try:
            data = await _run_blocking(aljazeera.scrape, src, term, limit, offset, topic)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "dw":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://www.dw.com/en/"
        try:
            data = await _run_blocking(dw.scrape, src, term, limit, offset, topic)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "guardian":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://www.theguardian.com/"
        try:
            data = await _run_blocking(guardian.scrape, src, term, limit, offset, topic)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "cbr":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://www.cbr.com/"
        try:
            data = await _run_blocking(cbr.scrape, src, term, limit, offset, topic)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "gamerant":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://gamerant.com/"
        try:
            data = await _run_blocking(gamerant.scrape, src, term, limit, offset, topic)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "nme":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://www.nme.com/"
        try:
            data = await _run_blocking(nme.scrape, src, term, limit, offset, topic)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "ign":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://www.ign.com/"
        try:
            data = await _run_blocking(ign.scrape, src, term, limit, offset, topic)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "telegram":
        term = search or query
        src = link or "https://telegram.org/blog"
        try:
            data = await _run_blocking(telegram.scrape, src, term, limit, offset)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "deepmind":
        term = search or query
        src = link or "https://deepmind.google/blog/"
        try:
            data = await _run_blocking(deepmind.scrape, src, term, limit, offset)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "openai":
        term = search or query
        src = link or "https://openai.com/news/"
        try:
            data = await _run_blocking(openai_news.scrape, src, term, limit, offset)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "techcrunch":
        term = search or query
        src = link or "https://techcrunch.com/"
        try:
            data = await _run_blocking(techcrunch.scrape, src, term, limit, offset)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "ann":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://www.animenewsnetwork.com/"
        try:
            data = await _run_blocking(ann.scrape, src, term, limit, offset, topic)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "animecorner":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://animecorner.me/"
        try:
            data = await _run_blocking(animecorner.scrape, src, term, limit, offset, topic)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "comicbook":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://comicbook.com/"
        try:
            data = await _run_blocking(comicbook.scrape, src, term, limit, offset, topic)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "collider":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://collider.com/"
        try:
            data = await _run_blocking(collider.scrape, src, term, limit, offset, topic)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "screenrant":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://screenrant.com/"
        try:
            data = await _run_blocking(screenrant.scrape, src, term, limit, offset, topic)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "weather":
        term = search or query
        if len(parts) >= 2 and not term:
            term = parts[1]
        try:
            data = await _run_blocking(weather.scrape, link, term, limit, offset)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started)

    if path == "search" or path.startswith("search="):
        term = path.split("=", 1)[1] if path.startswith("search=") else (search or query)
        try:
            data = await _run_blocking(find.search, term, limit, offset)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started)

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
            data = await _run_blocking(find.link, url)
        except ValueError as exc:
            return _json({"error": str(exc)}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": f"upstream unavailable ({exc.code})", "status": exc.code}, started, status_code=200)
        except URLError as exc:
            return _json({"error": f"upstream unavailable ({getattr(exc, 'reason', exc)})"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception as exc:
            return _json({"error": str(exc)}, started, status_code=502)
        return _json(data, started)

    return _json({"error": "Not found"}, started, status_code=404)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=8000,
        reload=True,
    )
