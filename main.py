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
from urllib.parse import parse_qsl, unquote_to_bytes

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
from sources.news import aljazeera, bbc, dw, guardian, hn, telegram, sciencedaily, phys, nasa, quanta, thehackernews, securityweek, krebs, conversation, thehill, newshour, msf, cointelegraph, medicalxpress, mitnews
from sources.reference import weather, wiki, worldbank, owid, fed, boe, who, geonames, usgs, arxiv, medlineplus, cisa, wiktionary, gutenberg
from sources.sports import espn, yahoosports, skysports
from sources.tech import deepmind, techcrunch, theverge, theregister, techradar, phoronix, androidauthority, tomshardware, bleepingcomputer, arstechnica
from sources.tech import openai as openai_news

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, debug=False)
_ROUTES = {"ann", "animecorner", "comicbook", "collider", "screenrant", 
    "bbc", "wiki", "espn", "aljazeera", "dw", "guardian", "cbr", "gamerant",
    "ign", "nme", "telegram", "hn", "sciencedaily", "phys", "nasa", "quanta", "deepmind", "openai", "techcrunch",
    "thehackernews", "securityweek", "krebs", "conversation", "thehill", "newshour", "msf", "cointelegraph", "medicalxpress",
    "yahoosports", "worldbank", "owid", "fed", "boe", "who", "geonames",
    "usgs", "arxiv", "medlineplus", "cisa", "bleepingcomputer", "arstechnica", "mitnews", "skysports", "wiktionary", "gutenberg",
    "theverge", "theregister", "techradar", "phoronix", "androidauthority", "tomshardware", "weather",
    "health", "docs", "redoc", "openapi.json",
}
API_KEY = os.environ.get("RASP_API_KEY", "")
BLOCKED_TEXT = "eeh hee cheeky boy"
STARTED_AT = time.time()
NO_STORE = {"Cache-Control": "private, no-store"}

# Input limits (reject oversized/malformed input before any work).
MAX_PATH_LEN = 2048
MAX_QUERY_LEN = 500
MAX_URL_LEN = 2048
MAX_FILTER_LEN = 100
MAX_PARAM_NAME_LEN = 32
MAX_LIMIT = 100
MAX_OFFSET = 1000
MAX_QUERY_STRING_LEN = 4096
ALLOWED_QUERY_PARAMS = {"link", "query", "search", "filter", "limit", "offset"}
ALLOWED_PATH_PARAMS = {"limit", "offset", "search", "query", "q", "link", "filter"}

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


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _validate_pct_encoding(raw: str) -> None:
    i = 0
    b = bytearray()
    while i < len(raw):
        c = raw[i]
        if c == "%":
            if i + 2 >= len(raw):
                raise ValueError("malformed url encoding")
            hx = raw[i + 1:i + 3]
            if not all(ch in "0123456789abcdefABCDEF" for ch in hx):
                raise ValueError("malformed url encoding")
            b.append(int(hx, 16))
            i += 3
        else:
            b.extend(c.encode("utf-8"))
            i += 1
    try:
        b.decode("utf-8")
    except Exception:
        raise ValueError("malformed url encoding")


def _validate_text(name: str, value: str, max_len: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"invalid {name}")
    if len(value) > max_len:
        raise ValueError(f"{name} too long")
    if _has_control_chars(value):
        raise ValueError(f"invalid {name}")
    return value


def _parse_int_param(name: str, raw, *, minimum: int, maximum: int, default: int) -> int:
    if raw is None:
        return default
    if not isinstance(raw, str):
        raw = str(raw)
    raw = raw.strip()
    if raw == "":
        raise ValueError(f"invalid {name}")
    if len(raw) > 16 or not re.fullmatch(r"[0-9]+", raw):
        raise ValueError(f"invalid {name}")
    val = int(raw, 10)
    if val < minimum or val > maximum:
        raise ValueError(f"invalid {name}")
    return val


def _decode_component(value: str) -> str:
    try:
        return unquote_to_bytes(value).decode("utf-8")
    except Exception:
        raise ValueError("malformed url encoding")


def _validate_query_string(request: Request) -> dict:
    raw_qs = request.scope.get("query_string") or b""
    if not isinstance(raw_qs, (bytes, bytearray)):
        raw_qs = b""
    if len(raw_qs) > MAX_QUERY_STRING_LEN:
        raise ValueError("query string too long")
    try:
        raw_qs_text = raw_qs.decode("utf-8", "strict")
    except Exception:
        raise ValueError("invalid query string")
    if not raw_qs_text:
        return {}
    _validate_pct_encoding(raw_qs_text)
    if _has_control_chars(raw_qs_text):
        raise ValueError("invalid query string")

    seen = {}
    for k, v in parse_qsl(raw_qs_text, keep_blank_values=True, strict_parsing=False):
        if len(k) > MAX_PARAM_NAME_LEN:
            raise ValueError("parameter name too long")
        if _has_control_chars(k) or _has_control_chars(v):
            raise ValueError("invalid parameter")
        kl = k.lower()
        if kl not in ALLOWED_QUERY_PARAMS:
            raise ValueError("unsupported parameter")
        # Endpoint-specific value length limits.
        max_v = MAX_QUERY_LEN
        if kl == "link":
            max_v = MAX_URL_LEN
        elif kl == "filter":
            max_v = MAX_FILTER_LEN
        elif kl in ("limit", "offset"):
            max_v = 16
        if len(v) > max_v:
            raise ValueError("parameter too long")
        if kl in seen and seen[kl] != v:
            raise ValueError("duplicate parameter")
        seen[kl] = v

    qv = seen.get("query")
    sv = seen.get("search")
    if qv is not None and sv is not None and qv != sv:
        raise ValueError("conflicting parameters")

    if "link" in seen:
        _validate_text("link", seen["link"], MAX_URL_LEN)
    if "query" in seen:
        _validate_text("query", seen["query"], MAX_QUERY_LEN)
    if "search" in seen:
        _validate_text("search", seen["search"], MAX_QUERY_LEN)
    if "filter" in seen:
        _validate_text("filter", seen["filter"], MAX_FILTER_LEN)
    if "limit" in seen:
        _parse_int_param("limit", seen["limit"], minimum=1, maximum=MAX_LIMIT, default=10)
    if "offset" in seen:
        _parse_int_param("offset", seen["offset"], minimum=0, maximum=MAX_OFFSET, default=0)
    return seen


def _get_slots():
    global _slots
    if _slots is None:
        with _slots_lock:
            if _slots is None:
                _slots = asyncio.Semaphore(MAX_WORKERS)
    return _slots


def _client_ip(request: Request) -> str:
    # Prefer platform-set single-IP headers; do not trust raw XFF (client-spoofable).
    for name in ("x-real-ip", "x-vercel-forwarded-for"):
        val = (request.headers.get(name) or "").strip()
        if val:
            return val.split(",")[0].strip()[:120]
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


@app.exception_handler(Exception)
async def _unhandled_exception_handler(request, exc):
    return PlainTextResponse(BLOCKED_TEXT, status_code=500, headers=NO_STORE)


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

    # Centralized input validation (reject oversized/malformed before any work).
    try:
        raw_path_bytes = request.scope.get("raw_path") or b""
        if isinstance(raw_path_bytes, str):
            raw_path_bytes = raw_path_bytes.encode("latin-1", "strict")
        if len(raw_path_bytes) > MAX_PATH_LEN:
            raise ValueError("path too long")
        try:
            raw_path_text = raw_path_bytes.decode("utf-8", "strict")
        except Exception:
            raise ValueError("malformed url encoding")
        _validate_text("path", raw_path_text, MAX_PATH_LEN)
        _validate_pct_encoding(raw_path_text)
        decoded_path = _decode_component(raw_path_text)
        if _has_control_chars(decoded_path) or "\\" in decoded_path:
            raise ValueError("invalid path")

        seen = _validate_query_string(request)

        # Validate decoded FastAPI params (length/control chars) before use.
        _validate_text("link", link, MAX_URL_LEN)
        _validate_text("query", query, MAX_QUERY_LEN)
        _validate_text("search", search, MAX_QUERY_LEN)
        _validate_text("filter", filter, MAX_FILTER_LEN)

        # Resolve numeric params (query string takes precedence when present).
        limit = _parse_int_param("limit", seen.get("limit", limit), minimum=1, maximum=MAX_LIMIT, default=10)
        offset = _parse_int_param("offset", seen.get("offset", offset), minimum=0, maximum=MAX_OFFSET, default=0)
    except ValueError:
        return _json({"error": "bad request"}, started, status_code=400)

    # Support params embedded in path when '?' was omitted (e.g. /search=china&limit=1&key=...)
    # Don't split link= paths: '&' may be part of the target URL.
    if "&" in path and not path.lower().startswith("link="):
        raw = path
        path, _, extra = raw.partition("&")
        seen_path = {}
        for chunk in extra.split("&"):
            if not chunk or "=" not in chunk:
                return _json({"error": "bad request"}, started, status_code=400)
            k, v = chunk.split("=", 1)
            kl = k.lower()
            if kl not in ALLOWED_PATH_PARAMS:
                return _json({"error": "bad request"}, started, status_code=400)
            if kl in seen_path and seen_path[kl] != v:
                return _json({"error": "bad request"}, started, status_code=400)
            seen_path[kl] = v
            if len(k) > MAX_PARAM_NAME_LEN:
                return _json({"error": "bad request"}, started, status_code=400)
            max_v = MAX_QUERY_LEN
            if kl == "link":
                max_v = MAX_URL_LEN
            elif kl == "filter":
                max_v = MAX_FILTER_LEN
            elif kl in ("limit", "offset"):
                max_v = 16
            if len(v) > max_v:
                return _json({"error": "bad request"}, started, status_code=400)
            try:
                _validate_pct_encoding(v)
                dv = _decode_component(v)
            except ValueError:
                return _json({"error": "bad request"}, started, status_code=400)
            if _has_control_chars(dv):
                return _json({"error": "bad request"}, started, status_code=400)
            if kl == "limit":
                try:
                    limit = _parse_int_param("limit", dv, minimum=1, maximum=MAX_LIMIT, default=10)
                except ValueError:
                    return _json({"error": "bad request"}, started, status_code=400)
            elif kl == "offset":
                try:
                    offset = _parse_int_param("offset", dv, minimum=0, maximum=MAX_OFFSET, default=0)
                except ValueError:
                    return _json({"error": "bad request"}, started, status_code=400)
            elif kl in ("search", "query", "q"):
                if len(dv) > MAX_QUERY_LEN:
                    return _json({"error": "bad request"}, started, status_code=400)
                if kl in ("search", "q"):
                    if not search:
                        search = dv
                else:
                    if not query:
                        query = dv
            elif kl == "link" and not link:
                if len(dv) > MAX_URL_LEN:
                    return _json({"error": "bad request"}, started, status_code=400)
                link = dv
            elif kl == "filter" and not filter:
                if len(dv) > MAX_FILTER_LEN:
                    return _json({"error": "bad request"}, started, status_code=400)
                filter = dv

        path_search = path.split("=", 1)[1] if path.startswith("search=") else None
        if search and query and search != query:
            return _json({"error": "bad request"}, started, status_code=400)
        if path_search and query and path_search != query:
            return _json({"error": "bad request"}, started, status_code=400)

    # Final path validation after embedded-param stripping.
    try:
        _validate_text("path", path, MAX_PATH_LEN)
        _validate_pct_encoding(path)
        decoded_path = _decode_component(path)
        if _has_control_chars(decoded_path) or "\\" in decoded_path:
            raise ValueError("invalid path")
    except ValueError:
        return _json({"error": "bad request"}, started, status_code=400)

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

    # Endpoint-specific path shape validation (before auth/dispatch/work).
    if len(parts) > 20:
        return _json({"error": "bad request"}, started, status_code=400)
    for seg in parts:
        if len(seg) > 512 or _has_control_chars(seg):
            return _json({"error": "bad request"}, started, status_code=400)
    if head and head not in _ROUTES and not head.startswith("search=") and not head.startswith("link=") and head not in ("search", "link"):
        # unknown endpoint -> 404 (existing behavior)
        pass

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
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "wiki":
        term = search or query
        if len(parts) >= 3 and parts[1] == "search":
            term = term or parts[2]
        src = link or "https://en.wikipedia.org/wiki/Main_Page"
        try:
            data = await _run_blocking(wiki.scrape, src, term, limit, offset)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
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
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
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
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "hn":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://hacker-news.firebaseio.com/"
        try:
            data = await _run_blocking(hn.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "sciencedaily":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://www.sciencedaily.com/"
        try:
            data = await _run_blocking(sciencedaily.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "phys":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://phys.org/"
        try:
            data = await _run_blocking(phys.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "nasa":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://www.nasa.gov/"
        try:
            data = await _run_blocking(nasa.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "quanta":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://www.quantamagazine.org/"
        try:
            data = await _run_blocking(quanta.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "thehackernews":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://thehackernews.com/"
        try:
            data = await _run_blocking(thehackernews.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "securityweek":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://www.securityweek.com/"
        try:
            data = await _run_blocking(securityweek.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "krebs":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://krebsonsecurity.com/"
        try:
            data = await _run_blocking(krebs.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "conversation":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://theconversation.com/global"
        try:
            data = await _run_blocking(conversation.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "thehill":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://thehill.com/"
        try:
            data = await _run_blocking(thehill.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "newshour":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://www.pbs.org/newshour/"
        try:
            data = await _run_blocking(newshour.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "msf":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://www.doctorswithoutborders.org/"
        try:
            data = await _run_blocking(msf.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "cointelegraph":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://cointelegraph.com/"
        try:
            data = await _run_blocking(cointelegraph.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "medicalxpress":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://medicalxpress.com/"
        try:
            data = await _run_blocking(medicalxpress.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "yahoosports":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://sports.yahoo.com/"
        try:
            data = await _run_blocking(yahoosports.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "worldbank":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://www.worldbank.org/"
        try:
            data = await _run_blocking(worldbank.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "owid":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://ourworldindata.org/"
        try:
            data = await _run_blocking(owid.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "fed":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://www.federalreserve.gov/"
        try:
            data = await _run_blocking(fed.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "boe":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://www.bankofengland.co.uk/news"
        try:
            data = await _run_blocking(boe.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "who":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://www.who.int/"
        try:
            data = await _run_blocking(who.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "geonames":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://www.geonames.org/"
        try:
            data = await _run_blocking(geonames.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "usgs":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://earthquake.usgs.gov/"
        try:
            data = await _run_blocking(usgs.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "arxiv":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://arxiv.org/"
        try:
            data = await _run_blocking(arxiv.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "medlineplus":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://medlineplus.gov/"
        try:
            data = await _run_blocking(medlineplus.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "cisa":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://www.cisa.gov/known-exploited-vulnerabilities-catalog"
        try:
            data = await _run_blocking(cisa.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "bleepingcomputer":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://www.bleepingcomputer.com/"
        try:
            data = await _run_blocking(bleepingcomputer.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "arstechnica":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://arstechnica.com/"
        try:
            data = await _run_blocking(arstechnica.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "mitnews":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://news.mit.edu/"
        try:
            data = await _run_blocking(mitnews.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "skysports":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://www.skysports.com/"
        try:
            data = await _run_blocking(skysports.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "wiktionary":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://en.wiktionary.org/"
        try:
            data = await _run_blocking(wiktionary.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "gutenberg":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://www.gutenberg.org/"
        try:
            data = await _run_blocking(gutenberg.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "theverge":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://www.theverge.com/"
        try:
            data = await _run_blocking(theverge.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "theregister":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://theregister.com/"
        try:
            data = await _run_blocking(theregister.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "techradar":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://www.techradar.com/"
        try:
            data = await _run_blocking(techradar.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "phoronix":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://www.phoronix.com/"
        try:
            data = await _run_blocking(phoronix.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "androidauthority":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://www.androidauthority.com/"
        try:
            data = await _run_blocking(androidauthority.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "tomshardware":
        term = search or query
        topic = filter
        if len(parts) >= 3 and parts[1] == "search":
            topic = topic or parts[2]
        elif len(parts) == 2 and parts[1] != "":
            topic = topic or parts[1]
        src = link or "https://www.tomshardware.com/"
        try:
            data = await _run_blocking(tomshardware.scrape, src, term, limit, offset, topic)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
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
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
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
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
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
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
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
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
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
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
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
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "telegram":
        term = search or query
        src = link or "https://telegram.org/blog"
        try:
            data = await _run_blocking(telegram.scrape, src, term, limit, offset)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "deepmind":
        term = search or query
        src = link or "https://deepmind.google/blog/"
        try:
            data = await _run_blocking(deepmind.scrape, src, term, limit, offset)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "openai":
        term = search or query
        src = link or "https://openai.com/news/"
        try:
            data = await _run_blocking(openai_news.scrape, src, term, limit, offset)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "techcrunch":
        term = search or query
        src = link or "https://techcrunch.com/"
        try:
            data = await _run_blocking(techcrunch.scrape, src, term, limit, offset)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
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
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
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
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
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
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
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
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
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
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if parts and parts[0] == "weather":
        term = search or query
        if len(parts) >= 2 and not term:
            term = parts[1]
        try:
            data = await _run_blocking(weather.scrape, link, term, limit, offset)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if path == "search" or path.startswith("search="):
        term = path.split("=", 1)[1] if path.startswith("search=") else (search or query)
        term = term.strip()
        if len(term) > MAX_QUERY_LEN or _has_control_chars(term):
            return _json({"error": "bad request"}, started, status_code=400)
        try:
            data = await _run_blocking(find.search, term, limit, offset)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
        return _json(data, started)

    if path == "link" or path.startswith("link="):
        url = path.split("=", 1)[1] if path.startswith("link=") else (link or search or query)
        url = (url or "").strip()
        if len(url) > MAX_URL_LEN or _has_control_chars(url):
            return _json({"error": "bad request"}, started, status_code=400)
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
        if len(url) > MAX_URL_LEN or _has_control_chars(url):
            return _json({"error": "bad request"}, started, status_code=400)
        try:
            data = await _run_blocking(find.link, url)
        except ValueError:
            return _json({"error": "bad request"}, started, status_code=400)
        except HTTPError as exc:
            return _json({"error": "upstream unavailable", "status": exc.code}, started, status_code=200)
        except URLError:
            return _json({"error": "upstream unavailable"}, started, status_code=200)
        except _BusyError:
            raise
        except Exception:
            return _json({"error": "internal error"}, started, status_code=502)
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
