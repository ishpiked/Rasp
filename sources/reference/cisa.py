import json
from threading import Lock
from time import time
from urllib.parse import urlparse
import guard

FEED = "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"
TIMEOUT = 12
CACHE_TTL = 600
HEADERS = {"User-Agent": "rasp/1.0", "Accept": "application/json"}
_CACHE = {}
_LOCK = Lock()


def _clean(url):
    url = (url or "").strip()
    if not url:
        return "https://www.cisa.gov/known-exploited-vulnerabilities-catalog"
    p = urlparse(url)
    host = (p.hostname or "").lower()
    if p.scheme not in ("http", "https") or not (host == "cisa.gov" or host.endswith(".cisa.gov")):
        raise ValueError("link must be a cisa.gov URL")
    return url


def scrape(link=None, query=None, limit=10, offset=0, topic=None):
    source = _clean(link)
    needle = " ".join((query or "").lower().split())
    try:
        limit = max(1, min(int(limit), 20))
    except Exception:
        limit = 10
    try:
        offset = max(0, int(offset))
    except Exception:
        offset = 0
    key = (source, needle, limit, offset)
    now = time()
    with _LOCK:
        c = _CACHE.get(key)
        if c and now - c[0] < CACHE_TTL:
            return c[1]

    data = guard.fetch_json(FEED, headers=HEADERS, timeout=TIMEOUT, max_bytes=4000000, allowed_hosts={"cisa.gov"})
    vulns = data.get("vulnerabilities") or [] if isinstance(data, dict) else []
    items = []
    for v in vulns:
        if not isinstance(v, dict):
            continue
        cve = (v.get("cveID") or "").strip()
        name = (v.get("vulnerabilityName") or "").strip()
        vendor = (v.get("vendorProject") or "").strip()
        product = (v.get("product") or "").strip()
        date = (v.get("dateAdded") or "").strip()
        desc = " ".join((v.get("shortDescription") or "").split()).strip()
        title = ((cve + " - " + name) if cve and name else (name or cve)).strip()
        hay = " ".join([cve, name, vendor, product, desc]).lower()
        if needle and needle not in hay:
            continue
        url = "https://nvd.nist.gov/vuln/detail/" + cve if cve else "https://www.cisa.gov/known-exploited-vulnerabilities-catalog"
        items.append({"title": title, "url": url, "date": date, "vendor": vendor, "product": product, "description": desc[:400]})
    page = items[offset:offset + limit]
    out = {"source": source, "query": query or "", "limit": limit, "offset": offset, "count": len(page), "items": page}
    with _LOCK:
        guard.cache_put(_CACHE, key, (now, out), 256)
    return out
