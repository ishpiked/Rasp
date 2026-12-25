import json, re
import xml.etree.ElementTree as ET
from threading import Lock
from time import time
from urllib.parse import urlparse
import guard

DEFAULT_URL = "https://thehackernews.com/"
RSS_URL = "https://feeds.feedburner.com/TheHackersNews"
TIMEOUT = 10
CACHE_TTL = 300
MAX_BYTES = 800000
HEADERS = {"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36","Accept":"text/html,application/xml,application/rss+xml,application/atom+xml,*/*"}
_CACHE={}; _LOCK=Lock()

def _clean(url):
    url=(url or "").strip() or DEFAULT_URL
    p=urlparse(url); host=(p.hostname or "").lower()
    if p.scheme not in ("http","https") or not (host=="thehackernews.com" or host.endswith(".thehackernews.com")):
        raise ValueError("link must be a thehackernews.com URL")
    return url

def _fetch(url, max_bytes=MAX_BYTES):
    return guard.fetch_text(url, headers=HEADERS, timeout=TIMEOUT, max_bytes=max_bytes, allowed_hosts={'thehackernews.com', 'feeds.feedburner.com'})

def _parse_feed(xml):
    xml = (xml or "").lstrip("\ufeff").strip()
    try:
        return ET.fromstring(xml)
    except Exception:
        for tag in ('</item>', '</entry>'):
            i = xml.rfind(tag)
            if i != -1:
                frag = xml[:i+len(tag)]
                for root_close in ('</channel></rss>', '</feed>', '</rss>'):
                    try:
                        return ET.fromstring(frag + root_close)
                    except Exception:
                        pass
        raise

def _rss_items(needle, limit, offset):
    try:
        xml=_fetch(RSS_URL, 2000000)
        root=_parse_feed(xml)
    except Exception:
        return [], 0
    items=[]
    for item in root.findall('.//item'):
        title=(item.findtext('title') or '').strip()
        link=(item.findtext('link') or '').strip()
        desc=re.sub('<[^>]+>',' ', (item.findtext('description') or item.findtext('{http://purl.org/rss/1.0/modules/content/}encoded') or ''))
        desc=' '.join(desc.split()).strip()
        date=(item.findtext('pubDate') or item.findtext('{http://purl.org/dc/elements/1.1/}date') or '').strip()
        if needle and needle not in title.lower() and needle not in desc.lower() and needle not in link.lower():
            continue
        items.append({'title':title,'url':link,'date':date,'description':desc[:300]})
    if not items:
        ns={'a':'http://www.w3.org/2005/Atom'}
        for entry in root.findall('.//a:entry', ns) + root.findall('.//entry'):
            title=(entry.findtext('a:title', default='', namespaces=ns) or entry.findtext('title') or '').strip()
            link_el = entry.find("a:link[@rel='alternate']", ns)
            if link_el is None:
                link_el = entry.find('a:link', ns)
            if link_el is None:
                link_el = entry.find('link')
            link = (link_el.get('href') if link_el is not None and link_el.get('href') else (entry.findtext('link') or '')).strip()
            desc = (entry.findtext('a:summary', default='', namespaces=ns) or entry.findtext('summary') or entry.findtext('a:content', default='', namespaces=ns) or entry.findtext('content') or '')
            desc = ' '.join(re.sub('<[^>]+>',' ', desc).split()).strip()
            date = (entry.findtext('a:updated', default='', namespaces=ns) or entry.findtext('updated') or entry.findtext('a:published', default='', namespaces=ns) or entry.findtext('published') or '').strip()
            if needle and needle not in title.lower() and needle not in desc.lower() and needle not in link.lower():
                continue
            items.append({'title':title,'url':link,'date':date,'description':desc[:300]})
    return items[offset:offset+limit], len(items)

def scrape(link=None, query=None, limit=10, offset=0, topic=None):
    source=_clean(link); needle=" ".join((query or "").lower().split())
    try:
        limit=max(1,min(int(limit),20))
    except: limit=10
    try:
        offset=max(0,int(offset))
    except: offset=0
    key=(source,needle,limit,offset); now=time()
    with _LOCK:
        c=_CACHE.get(key)
        if c and now-c[0] < CACHE_TTL: return c[1]
    items,total=_rss_items(needle,limit,offset)
    data={"source":source,"query":query or "","limit":limit,"offset":offset,"count":len(items),"items":items}
    with _LOCK:
        guard.cache_put(_CACHE, key, (now, data), 256)
    return data
