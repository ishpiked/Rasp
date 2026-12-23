# rasp

A minimal FastAPI project served with Uvicorn and deployable on Vercel.

## Auth

All endpoints except `/` and `/health` require an API key. Pass it as `?key=YOUR_KEY` (or `x-api-key` header).
Set your key with the `RASP_API_KEY` environment variable.

## Endpoints

- `GET /` - health/home response: `{"message":"rasp is working"}`
- `GET /health` - health check (JSON).
- `GET /bbc` - scrapes BBC pages and returns JSON.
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
- `GET /search=<query>` — unified search (mixes BBC + Wikipedia results). Supports `limit` and `offset`.
- `GET /link=<url>` — unified link scraper (auto-detects BBC/Wikipedia, or extracts generic pages). Use a scheme-less URL to avoid edge slash normalization (e.g. `/link=en.wikipedia.org/wiki/Von_Plotho`); `https://` is added automatically.
- `GET /espn` - scrapes ESPN (espn.in) stories, scoreboards, and matches. Supports `link`, `search`, `filter`/topic, `limit`, `offset`.
  - Stories: `/espn?limit=5&key=YOUR_KEY` or `/espn/football?limit=5&key=YOUR_KEY`
  - Scoreboards: `/espn/football/scoreboard?key=YOUR_KEY`, `/espn/nba/scoreboard?key=YOUR_KEY`, `/espn/cricket/scores?key=YOUR_KEY`
  - Match details (score/teams/summary/scorecard/commentary/stats when available): `/espn?link=<match-url>&key=YOUR_KEY` or `/link=<espn-match-url>&key=YOUR_KEY`

- `GET /aljazeera` - scrapes Al Jazeera. Supports `link`, `search`, `filter`/topic, `limit`, `offset`.
- `GET /dw` - scrapes DW (dw.com/en). Supports `link`, `search`, `filter`/topic, `limit`, `offset`.
- `GET /guardian` - scrapes The Guardian. Supports `link`, `search`, `filter`/topic, `limit`, `offset`.
- `GET /cbr` - scrapes CBR. Supports `link`, `search`, `filter`/topic, `limit`, `offset`.
- `GET /gamerant` - scrapes GameRant. Supports `link`, `search`, `filter`/topic, `limit`, `offset`.
- `GET /nme` - scrapes NME. Supports `link`, `search`, `filter`/topic, `limit`, `offset`.
- `GET /ann` - scrapes Anime News Network. Supports `link`, `search`, `filter`/topic, `limit`, `offset`.
- `GET /animecorner` - scrapes Anime Corner. Supports `link`, `search`, `filter`/topic, `limit`, `offset`.
- `GET /comicbook` - scrapes ComicBook. Supports `link`, `search`, `filter`/topic, `limit`, `offset`.
- `GET /collider` - scrapes Collider. Supports `link`, `search`, `filter`/topic, `limit`, `offset`.
- `GET /screenrant` - scrapes ScreenRant. Supports `link`, `search`, `filter`/topic, `limit`, `offset`.
- `GET /reddit` - scrapes Reddit posts/comments (with timestamps) and search. Supports `link` (post/community), `search`, `filter`/topic, `limit`, `offset`. Optional OAuth via `RASP_REDDIT_CLIENT_ID`/`RASP_REDDIT_CLIENT_SECRET`/`RASP_REDDIT_USER_AGENT`.
- `GET /ign` - scrapes IGN. Supports `link`, `search`, `filter`/topic, `limit`, `offset`.
- `GET /telegram` - scrapes Telegram blog. Supports `link`, `search`, `limit`, `offset`.
- `GET /deepmind` - scrapes DeepMind blog (RSS). Supports `link`, `search`, `limit`, `offset`.
- `GET /openai` - scrapes OpenAI news (RSS). Supports `link`, `search`, `limit`, `offset`.
- `GET /techcrunch` - scrapes TechCrunch (RSS). Supports `link`, `search`, `limit`, `offset`.
- `GET /weather?search=<location>` - weather forecast via Open-Meteo (global). Also accepts `/weather/<location>`.

Examples:
- `/bbc?search=china&limit=10&offset=0`
- `/bbc?search=china&filter=news`
- `/bbc?filter=sport` or `/bbc/sport` or `/bbc/search/sport`
- `/search=von plotho&limit=5`
- `/link=en.wikipedia.org/wiki/Von_Plotho`
- `/weather?search=Bhagalpur`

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
