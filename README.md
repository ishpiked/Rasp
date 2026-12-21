# rasp

A minimal FastAPI project served with Uvicorn and deployable on Vercel.

## Endpoints

- `GET /` — health/home response: `{"message":"rasp is working"}`
- `GET /bbc` — scrapes BBC pages and returns JSON.
  - `link` (optional): BBC URL to scrape (default: `https://www.bbc.com/`)
  - `search` (optional): keyword search (uses BBC search results, includes older posts). `query` is also accepted as an alias.
  - `limit` (optional): number of results to return (default `10`, max `20`)
  - `offset` (optional): result offset for pagination (default `0`)
- `GET /reuters` — scrapes Reuters pages and returns JSON (same params as `/bbc`, default `link=https://www.reuters.com/`).

### `/bbc` and `/reuters` response

- **Article page** (e.g. `/news/articles/...`): returns `source`, `query`, `title`, `date`, `timestamp`, `images` (`src`, `caption`), `content`.
- **Listing/search page** (e.g. BBC home): returns `source`, `query`, `limit`, `offset`, `count`, `items` (each item includes `title`, `url`, and `timestamp` when available).

## Local development

Install dependencies:

```bash
pip install -r requirements.txt
```

Run (no `__pycache__` generation):

```bash
python main.py
```

Or use the included launch scripts:

```powershell
.\run.ps1
```

```cmd
run.cmd
```

Server: `http://localhost:8000`

## Deploy to Vercel

This project includes `vercel.json` configured for the Vercel Python runtime.

```bash
vercel
```

## License

[MIT](LICENSE)
