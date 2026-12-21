@echo off
set PYTHONDONTWRITEBYTECODE=1
python -B -m uvicorn main:app --reload --host 0.0.0.0 --port 8000
