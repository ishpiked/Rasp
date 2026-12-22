from html.parser import HTMLParser
import json
from threading import Lock
from time import time
from urllib.parse import urlparse
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

DEFAULT_URL = "https://news.sky.com/"
TIMEOUT = 8
CACHE_TTL = 300
MAX_BYTES = 1500000
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,*/*",
    "Accept-Language": "en-US,en;q=0.9",
}
_CACHE = {}
_LOCK = Lock()

class _P(HTMLParser):
    def __init__(self):
        super().__init__()
        self._skip=0; self._in_a=False; self._href=""; self._a=[]; self._in_h1=False; self._h1=[]
        self._in_p=False; self._p=[]; self._in_title=False; self._title=[]; self._in_fig=False
        self._in_figcap=False; self._figimg=""; self._cap=[]; self._in_jsonld=False; self._ld=[]
        self.title=""; self.h1=""; self.links=[]; self.paragraphs=[]; self.images=[]; self.jsonld=[]
    def handle_starttag(self, tag, attrs):
        a=dict(attrs)
        if tag in ("script","style","noscript","svg"):
            self._skip+=1
            if tag=="script" and "ld+json" in (a.get("type") or "").lower(): self._in_jsonld=True; self._ld=[]
            return
        if tag=="title": self._in_title=True; self._title=[]
        if tag=="h1": self._in_h1=True; self._h1=[]
        if tag=="p": self._in_p=True; self._p=[]
        if tag=="figure": self._in_fig=True; self._figimg=""; self._cap=[]
        if tag=="figcaption": self._in_figcap=True; self._cap=[]
        if tag=="img":
            src=(a.get("src") or a.get("data-src") or "").strip()
            if src.startswith("//"): src="https:"+src
            if src.startswith("http") and not src.lower().endswith(".svg") and self._in_fig and not self._figimg: self._figimg=src
        if tag=="a":
            href=(a.get("href") or "").strip()
            if href.startswith("/"): href="https://news.sky.com"+href
            if href.startswith("https://news.sky.com/"): self._in_a=True; self._href=href; self._a=[]
    def handle_data(self,data):
        if self._in_jsonld: self._ld.append(data)
        if self._skip: return
        t=" ".join(data.split());
        if not t: return
        if self._in_title: self._title.append(t)
        if self._in_h1: self._h1.append(t)
        if self._in_p: self._p.append(t)
        if self._in_figcap: self._cap.append(t)
        if self._in_a: self._a.append(t)
    def handle_endtag(self,tag):
        if tag in ("script","style","noscript","svg"):
            if self._in_jsonld and tag=="script":
                raw="".join(self._ld).strip();
                if raw: self.jsonld.append(raw)
                self._in_jsonld=False; self._ld=[]
            if self._skip: self._skip-=1
            return
        if tag=="title" and self._in_title: self.title=" ".join(self._title).strip(); self._in_title=False
        if tag=="h1" and self._in_h1:
            v=" ".join(self._h1).strip();
            if v and not self.h1: self.h1=v
            self._in_h1=False
        if tag=="p" and self._in_p:
            v=" ".join(self._p).strip();
            if v: self.paragraphs.append(v)
            self._in_p=False
        if tag=="figcaption": self._in_figcap=False
        if tag=="figure" and self._in_fig:
            if self._figimg: self.images.append({"src":self._figimg,"caption":" ".join(self._cap).strip()})
            self._in_fig=False
        if tag=="a" and self._in_a:
            v=" ".join(self._a).strip()
            if v and self._href: self.links.append({"title":v,"url":self._href})
            self._in_a=False

def _clean(url):
    url=(url or "").strip() or DEFAULT_URL
    p=urlparse(url); host=(p.hostname or "").lower()
    if p.scheme not in ("http","https") or not (host=="news.sky.com" or host=="sky.com" or host.endswith(".sky.com")):
        raise ValueError("link must be a sky.com URL")
    return url

def _is_article(url):
    p=urlparse(url).path.strip("/")
    if p.startswith("story/"): return True
    parts=[x for x in p.split("/") if x]
    # sky news articles are often /story/slug-123456 or /section/slug-123456
    if len(parts) >= 2 and any(ch.isdigit() for ch in parts[-1][-8:]): return True
    return False

def _fetch(url):
    req=Request(url, headers=HEADERS)
    with urlopen(req, timeout=TIMEOUT) as resp: return resp.read(MAX_BYTES).decode("utf-8","ignore")

def _jsonld(parser):
    for raw in parser.jsonld:
        try: d=json.loads(raw)
        except: continue
        items=d if isinstance(d,list) else [d]
        for it in items:
            if isinstance(it,dict) and isinstance(it.get("@graph"), list): items = items + it["@graph"]
        for it in items:
            if isinstance(it,dict):
                t=it.get("@type"); types=t if isinstance(t,list) else [t]
                if any(x in types for x in ("NewsArticle","Article","ReportageNewsArticle")): return it
    return {}

def _img_from_ld(ld):
    img=ld.get("image")
    if isinstance(img,str): return [{"src":img,"caption":""}]
    if isinstance(img,dict):
        src=img.get("url") or ""; return [{"src":src,"caption":""}] if src else []
    if isinstance(img,list):
        for it in img:
            if isinstance(it,str): return [{"src":it,"caption":""}]
            if isinstance(it,dict) and it.get("url"): return [{"src":it["url"],"caption":""}]
    return []

def _article(url, parser):
    ld=_jsonld(parser)
    title=ld.get("headline") or parser.h1 or parser.title
    date=ld.get("datePublished") or ld.get("dateModified") or ""
    desc=ld.get("description") or ""
    images=_img_from_ld(ld); seen={i["src"] for i in images}
    for im in parser.images:
        if im["src"] not in seen: images.append(im); seen.add(im["src"])
    paras=[]; seenp=set()
    for t in parser.paragraphs:
        if len(t)<35: continue
        k=t.lower()
        if k in seenp: continue
        seenp.add(k); paras.append(t)
    return {"source":url,"source_type":"sky","title":" ".join(str(title).split()),"date":date,
            "description":" ".join(str(desc).split())[:400],"images":images[:10],"content":paras[:60]}

def _listing(parser, needle, limit, offset):
    seen=set(); items=[]
    for it in parser.links:
        url=it["url"].split("?",1)[0]
        if not _is_article(url): continue
        title=" ".join(it["title"].split()).strip()
        if len(title)<20: continue
        if url in seen: continue
        if needle and needle not in title.lower() and needle not in url.lower(): continue
        seen.add(url); items.append({"title":title,"url":url})
    return items[offset:offset+limit]

def scrape(link=None, query=None, limit=10, offset=0, topic=None):
    source=_clean(link); needle=" ".join((query or "").lower().split()); topic=" ".join((topic or "").lower().split())
    try: limit=max(1,min(int(limit),20))
    except: limit=10
    try: offset=max(0,int(offset))
    except: offset=0
    base=urlparse(source).path.strip("/") in ("",)
    if topic and base: source="https://news.sky.com/"+topic.strip("/")
    key=(source,needle,limit,offset,topic); now=time()
    with _LOCK:
        c=_CACHE.get(key)
        if c and now-c[0] < CACHE_TTL: return c[1]
    try:
        html=_fetch(source)
    except HTTPError as e:
        return {"source":source,"source_type":"sky","error":f"upstream unavailable ({e.code})","status":e.code}
    except URLError as e:
        return {"source":source,"source_type":"sky","error":f"upstream unavailable ({getattr(e,'reason',e)})"}
    p=_P(); p.feed(html)
    if _is_article(source): data=_article(source,p)
    else:
        items=_listing(p,needle,limit,offset)
        data={"source":source,"query":query or "","filter":topic,"limit":limit,"offset":offset,"count":len(items),"items":items}
    with _LOCK: _CACHE[key]=(now,data)
    return data
