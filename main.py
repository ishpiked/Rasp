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

from fastapi import FastAPI
from fastapi.responses import JSONResponse

import bbc
import find
import weather
import wiki

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/{path:path}")
async def read_root(
    path: str = "",
    link: str = "",
    query: str = "",
    search: str = "",
    filter: str = "",
    limit: int = 10,
    offset: int = 0,
):
    parts = [p for p in path.split("/") if p]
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
            return JSONResponse(content={"error": str(exc)}, status_code=400)
        except Exception as exc:
            return JSONResponse(content={"error": str(exc)}, status_code=502)
        return JSONResponse(
            content=data,
            headers={"Cache-Control": "public, s-maxage=300, stale-while-revalidate=3600"},
        )

    if parts and parts[0] == "wiki":
        term = search or query
        if len(parts) >= 3 and parts[1] == "search":
            term = term or parts[2]
        src = link or "https://en.wikipedia.org/wiki/Main_Page"
        try:
            data = await asyncio.to_thread(wiki.scrape, src, term, limit, offset)
        except ValueError as exc:
            return JSONResponse(content={"error": str(exc)}, status_code=400)
        except Exception as exc:
            return JSONResponse(content={"error": str(exc)}, status_code=502)
        return JSONResponse(
            content=data,
            headers={"Cache-Control": "public, s-maxage=300, stale-while-revalidate=3600"},
        )

    if parts and parts[0] == "weather":
        term = search or query
        if len(parts) >= 2 and not term:
            term = parts[1]
        try:
            data = await asyncio.to_thread(weather.scrape, link, term, limit, offset)
        except ValueError as exc:
            return JSONResponse(content={"error": str(exc)}, status_code=400)
        except Exception as exc:
            return JSONResponse(content={"error": str(exc)}, status_code=502)
        return JSONResponse(
            content=data,
            headers={"Cache-Control": "public, s-maxage=300, stale-while-revalidate=3600"},
        )

    if path == "search" or path.startswith("search="):
        term = path.split("=", 1)[1] if path.startswith("search=") else (search or query)
        try:
            data = await asyncio.to_thread(find.search, term, limit, offset)
        except ValueError as exc:
            return JSONResponse(content={"error": str(exc)}, status_code=400)
        except Exception as exc:
            return JSONResponse(content={"error": str(exc)}, status_code=502)
        return JSONResponse(
            content=data,
            headers={"Cache-Control": "public, s-maxage=300, stale-while-revalidate=3600"},
        )

    if path == "link" or path.startswith("link="):
        url = path.split("=", 1)[1] if path.startswith("link=") else (link or search or query)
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
            return JSONResponse(content={"error": str(exc)}, status_code=400)
        except Exception as exc:
            return JSONResponse(content={"error": str(exc)}, status_code=502)
        return JSONResponse(
            content=data,
            headers={"Cache-Control": "public, s-maxage=300, stale-while-revalidate=3600"},
        )

    if path == "":

        return JSONResponse(content={"message": "rasp is working"})

    return JSONResponse(content={"error": "Not found"}, status_code=404)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=8000,
        reload=True,
    )
