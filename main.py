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
import reuters

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/{path:path}")
async def read_root(
    path: str = "",
    link: str = "",
    query: str = "",
    search: str = "",
    limit: int = 10,
    offset: int = 0,
):
    if path == "bbc":
        term = search or query
        src = link or "https://www.bbc.com/"
        try:
            data = await asyncio.to_thread(bbc.scrape, src, term, limit, offset)
        except ValueError as exc:
            return JSONResponse(content={"error": str(exc)}, status_code=400)
        except Exception as exc:
            return JSONResponse(content={"error": str(exc)}, status_code=502)
        return JSONResponse(
            content=data,
            headers={"Cache-Control": "public, s-maxage=300, stale-while-revalidate=3600"},
        )

    if path == "reuters":
        term = search or query
        src = link or "https://www.reuters.com/"
        try:
            data = await asyncio.to_thread(reuters.scrape, src, term, limit, offset)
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
