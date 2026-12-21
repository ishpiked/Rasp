# rasp

A minimal FastAPI project served with Uvicorn.

## Endpoint

- `GET /` — returns `{"message": "rasp is working"}`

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
