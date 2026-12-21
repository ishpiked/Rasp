# rasp

A minimal FastAPI project served with Uvicorn and deployable on Vercel.

## Endpoints

- `GET /` — health/home response: `{"message":"rasp is working"}`
- `GET /bbc` — scrapes BBC pages and returns JSON.
  - `link` (optional): BBC URL to scrape (default: `https://www.bbc.com/`)
  - `search` (optional): keyword filter (matches title/URL). `query` is also accepted as an alias.

### `/bbc` response

- **Article page** (e.g. `/news/articles/...`): returns `source`, `query`, `title`, `date`, `timestamp`, `images` (`src`, `caption`), `content`.
- **Listing/search page** (e.g. BBC home): returns `source`, `query`, `count`, `items` (each item includes `title`, `url`, and `timestamp` when available).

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
