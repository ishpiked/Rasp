# rasp

A minimal FastAPI project served with Uvicorn and deployable on Vercel.

## Endpoints

- `GET /` — health/home response: `{"message":"rasp is working"}`
- `GET /bbc` — scrapes BBC pages and returns JSON.
  - `link` (optional): BBC URL to scrape (default: `https://www.bbc.com/`)
  - `search` (optional): keyword search (uses BBC search results, includes older posts). `query` is also accepted as an alias.
  - `filter` (optional): section feed/filter (e.g. `sport`, `news`, `business`, `technology`, `world`)
  - `limit` (optional): number of results to return (default `10`, max `20`)
  - `offset` (optional): result offset for pagination (default `0`)
- `GET /wiki` — fetches Wikipedia results/articles (JSON).
  - `link` (optional): Wikipedia article URL (default: `https://en.wikipedia.org/wiki/Main_Page`)
  - `search` (optional): search term (uses Wikipedia search API). `query` is also accepted.
  - `limit` (optional): number of results (default `10`, max `20`)
  - `offset` (optional): result offset (default `0`)
- `GET /search` — unified search (mixes BBC + Wikipedia results).
  - `search` (optional): search term. `query` is also accepted.
  - `limit` (optional): number of results (default `10`, max `20`)
  - `offset` (optional): result offset (default `0`)
- `GET /link` — unified link scraper (auto-detects BBC/Wikipedia/Google News).
  - `link` (required): URL to scrape (`bbc.com`, `wikipedia.org`, `news.google.com`)
- `GET /news` — scrapes Google News RSS feed (JSON).
  - `link` (optional): Google News URL (default: `https://news.google.com/home?hl=en-IN&gl=IN&ceid=IN:en`)
  - `search` (optional): search term. `query` is also accepted.
  - `limit` (optional): number of results (default `10`, max `20`)
  - `offset` (optional): result offset (default `0`)

Examples:
- `/bbc?search=china&limit=10&offset=0`
- `/bbc?search=china&filter=news`
- `/bbc?filter=sport` or `/bbc/sport` or `/bbc/search/sport`

### `/bbc` response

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
