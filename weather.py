import json
from threading import Lock
from time import time
from urllib.parse import quote_plus
from urllib.request import Request, urlopen

TIMEOUT = 8
CACHE_TTL = 300
HEADERS = {"User-Agent": "rasp/1.0", "Accept": "application/json"}
CODES = {
    0: "Clear sky", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Fog", 48: "Depositing rime fog", 51: "Light drizzle", 53: "Moderate drizzle",
    55: "Dense drizzle", 61: "Slight rain", 63: "Moderate rain", 65: "Heavy rain",
    71: "Slight snow", 73: "Moderate snow", 75: "Heavy snow", 80: "Rain showers",
    81: "Moderate rain showers", 82: "Violent rain showers", 95: "Thunderstorm",
}

_CACHE = {}
_LOCK = Lock()


def _fetch(url):
    req = Request(url, headers=HEADERS)
    with urlopen(req, timeout=TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8", errors="ignore"))


def _code(v):
    try:
        v = int(v)
    except Exception:
        return str(v)
    return CODES.get(v, f"Weather code {v}")


def scrape(link=None, query=None, limit=10, offset=0):
    name = " ".join((query or "").split())
    if not name:
        name = "New York"
    key = ("weather", name.lower())
    now = time()
    with _LOCK:
        cached = _CACHE.get(key)
        if cached and now - cached[0] < CACHE_TTL:
            return cached[1]

    geo = _fetch(
        "https://geocoding-api.open-meteo.com/v1/search?count=1&language=en&format=json&name="
        + quote_plus(name)
    )
    results = geo.get("results") or []
    if not results:
        data = {"query": name, "error": "Location not found", "source": "https://open-meteo.com/"}
        with _LOCK:
            _CACHE[key] = (now, data)
        return data

    place = results[0]
    lat = place.get("latitude")
    lon = place.get("longitude")
    forecast = _fetch(
        "https://api.open-meteo.com/v1/forecast"
        f"?latitude={lat}&longitude={lon}"
        "&current=temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m"
        "&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"
        "&timezone=auto&forecast_days=5"
    )

    current = forecast.get("current") or {}
    daily = forecast.get("daily") or {}
    days = []
    times = daily.get("time") or []
    for i, day in enumerate(times):
        days.append({
            "date": day,
            "condition": _code((daily.get("weather_code") or [None])[i] if i < len(daily.get("weather_code") or []) else None),
            "temp_max": (daily.get("temperature_2m_max") or [None])[i] if i < len(daily.get("temperature_2m_max") or []) else None,
            "temp_min": (daily.get("temperature_2m_min") or [None])[i] if i < len(daily.get("temperature_2m_min") or []) else None,
            "precipitation_probability_max": (daily.get("precipitation_probability_max") or [None])[i] if i < len(daily.get("precipitation_probability_max") or []) else None,
        })

    data = {
        "source": "https://open-meteo.com/",
        "query": name,
        "location": {
            "name": place.get("name"),
            "country": place.get("country"),
            "admin1": place.get("admin1"),
            "latitude": lat,
            "longitude": lon,
            "timezone": forecast.get("timezone") or place.get("timezone"),
        },
        "current": {
            "time": current.get("time"),
            "temperature_c": current.get("temperature_2m"),
            "apparent_temperature_c": current.get("apparent_temperature"),
            "humidity_percent": current.get("relative_humidity_2m"),
            "wind_speed_kmh": current.get("wind_speed_10m"),
            "condition": _code(current.get("weather_code")),
        },
        "daily": days,
    }
    with _LOCK:
        _CACHE[key] = (now, data)
    return data
