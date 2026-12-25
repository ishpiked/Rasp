# rasp

A minimal FastAPI project served with Uvicorn and deployable on Vercel.

## Auth

All endpoints except `/` and `/health` require an API key. Send it only in the `X-API-Key` header.
Set `RASP_API_KEY` in the environment (required; requests fail closed when missing/invalid).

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
  - Stories: `/espn?limit=5` or `/espn/football?limit=5` (send `X-API-Key` header)
  - Scoreboards: `/espn/football/scoreboard`, `/espn/nba/scoreboard`, `/espn/cricket/scores`
  - Match details (score/teams/summary/scorecard/commentary/stats when available): `/espn?link=<match-url>` or `/link=<espn-match-url>`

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
- `GET /ign` - scrapes IGN. Supports `link`, `search`, `filter`/topic, `limit`, `offset`.
- `GET /telegram` - scrapes Telegram blog. Supports `link`, `search`, `limit`, `offset`.
- `GET /hn` - scrapes Hacker News (news.ycombinator.com via its official API). Supports `link`, `search`, `limit`, `offset`.
- `GET /sciencedaily` - scrapes ScienceDaily (RSS). Supports `link`, `search`, `limit`, `offset`.
- `GET /phys` - scrapes Phys.org (RSS). Supports `link`, `search`, `limit`, `offset`.
- `GET /nasa` - scrapes NASA (RSS). Supports `link`, `search`, `limit`, `offset`.
- `GET /quanta` - scrapes Quanta Magazine (RSS). Supports `link`, `search`, `limit`, `offset`.
- `GET /thehackernews` - scrapes The Hacker News (RSS). Supports `link`, `search`, `limit`, `offset`.
- `GET /securityweek` - scrapes SecurityWeek (RSS). Supports `link`, `search`, `limit`, `offset`.
- `GET /krebs` - scrapes KrebsOnSecurity (RSS). Supports `link`, `search`, `limit`, `offset`.
- `GET /conversation` - scrapes The Conversation (Atom). Supports `link`, `search`, `limit`, `offset`.
- `GET /thehill` - scrapes The Hill (RSS). Supports `link`, `search`, `limit`, `offset`.
- `GET /newshour` - scrapes PBS NewsHour (RSS). Supports `link`, `search`, `limit`, `offset`.
- `GET /msf` - scrapes Doctors Without Borders / MSF (RSS). Supports `link`, `search`, `limit`, `offset`.
- `GET /cointelegraph` - scrapes Cointelegraph (RSS). Supports `link`, `search`, `limit`, `offset`.
- `GET /medicalxpress` - scrapes Medical Xpress (RSS). Supports `link`, `search`, `limit`, `offset`.
- `GET /yahoosports` - scrapes Yahoo Sports (RSS). Supports `link`, `search`, `limit`, `offset`.
- `GET /worldbank` - scrapes World Bank News (public search API). Supports `link`, `search`, `limit`, `offset`.
- `GET /owid` - scrapes Our World in Data (Atom). Supports `link`, `search`, `limit`, `offset`.
- `GET /fed` - scrapes Federal Reserve press (RSS). Supports `link`, `search`, `limit`, `offset`.
- `GET /boe` - scrapes Bank of England news (RSS). Supports `link`, `search`, `limit`, `offset`.
- `GET /who` - scrapes WHO news (RSS). Supports `link`, `search`, `limit`, `offset`.
- `GET /geonames` - scrapes GeoNames recent changes (RSS). Supports `link`, `search`, `limit`, `offset`.
- `GET /usgs` - USGS earthquake events (GeoJSON API). Supports `search`, `limit`, `offset`.
- `GET /arxiv` - arXiv paper search (Atom API). Supports `search`, `limit`, `offset`.
- `GET /medlineplus` - MedlinePlus health topics (NLM XML API). Supports `search`, `limit`, `offset`.
- `GET /cisa` - CISA Known Exploited Vulnerabilities catalog (JSON feed). Supports `search`, `limit`, `offset`.
- `GET /bleepingcomputer` - BleepingComputer (RSS). Supports `link`, `search`, `limit`, `offset`.
- `GET /arstechnica` - Ars Technica (RSS). Supports `link`, `search`, `limit`, `offset`.
- `GET /mitnews` - MIT News (RSS). Supports `link`, `search`, `limit`, `offset`.
- `GET /skysports` - Sky Sports (RSS). Supports `link`, `search`, `limit`, `offset`.
- `GET /wiktionary` - Wiktionary search (MediaWiki API JSON). Supports `search`, `limit`, `offset`.
- `GET /gutenberg` - Project Gutenberg books (Gutendex JSON). Supports `search`, `limit`, `offset`.
- `GET /theverge` - scrapes The Verge (RSS/Atom feed). Supports `link`, `search`, `limit`, `offset`.
- `GET /theregister` - scrapes The Register (RSS feed). Supports `link`, `search`, `limit`, `offset`.
- `GET /techradar` - scrapes TechRadar (RSS feed). Supports `link`, `search`, `limit`, `offset`.
- `GET /phoronix` - scrapes Phoronix (RSS feed). Supports `link`, `search`, `limit`, `offset`.
- `GET /androidauthority` - scrapes Android Authority (RSS feed). Supports `link`, `search`, `limit`, `offset`.
- `GET /tomshardware` - scrapes Tom's Hardware (RSS feed). Supports `link`, `search`, `limit`, `offset`.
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
