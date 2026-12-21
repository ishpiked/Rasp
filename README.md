# rasp

A minimal FastAPI project served with Uvicorn.

## Endpoint

- `GET /bbc` — scrapes a BBC page and returns extracted story links as JSON (`source`, `query`, `count`, `items`).
  - `link` (optional): BBC URL to scrape (default: `https://www.bbc.com/`)
  - `search` (optional): filter results by keyword (matches title/URL). `query` is also accepted as an alias.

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

The server runs at `http://localhost:8000`.

## Deploy to Vercel

This project includes a `vercel.json` configured for the Vercel Python runtime.

```bash
vercel
```

## License

[MIT](LICENSE)
