"""On-demand comparison. Never a merge signal by itself."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from http.client import HTTPSConnection
from urllib.parse import urlsplit
from PIL import Image, ImageOps, ImageStat
from .metrapi import photo_urls


def fingerprint(raw):
    with Image.open(BytesIO(raw), formats=("JPEG","PNG","WEBP")) as img:
        if img.width*img.height > 15_000_000 or min(img.size)<64:
            return None
        small=ImageOps.exif_transpose(img).convert("L").resize((17,16))
        if ImageStat.Stat(small).stddev[0] < 12:
            return None
        return sum(1 << (16*y+x) for y in range(16) for x in range(16)
                   if small.getpixel((x,y))>small.getpixel((x+1,y)))


from functools import lru_cache
import time


@lru_cache(maxsize=512)
def cached(url,bucket):
    return fetch(url)


def fetch(url):
    parts=urlsplit(url)
    conn=HTTPSConnection(parts.hostname,timeout=3)
    try:
        conn.request("GET",parts.path+("?"+parts.query if parts.query else ""))
        response=conn.getresponse()
        if response.status==200 and response.getheader("Content-Type","").startswith("image/"):
            raw=response.read(4_000_001)
            if len(raw)<=4_000_000:
                return fingerprint(raw)
    except (OSError,ValueError,Image.DecompressionBombError):
        return None
    finally:
        conn.close()


def compare_photos(a,b,pair=None):
    def urls(p):
        return list(dict.fromkeys(url for pub in p.publications.filter(active=True)
                                  for url in photo_urls(pub.source,pub.snapshot.get("photos"))))[:5]
    left,right=urls(a),urls(b)
    unique=list(dict.fromkeys(left+right))
    with ThreadPoolExecutor(max_workers=4) as pool:
        hashes=dict(zip(unique,pool.map(lambda url:cached(url,int(time.time()//3600)),unique)))
    one={hashes[x] for x in left if hashes[x] is not None}
    two={hashes[x] for x in right if hashes[x] is not None}
    if not one or not two:
        return "Недостаточно доступных фотографий для сравнения."
    available=min(len(one),len(two))
    matches=0
    for distance,x,y in sorted(((x^y).bit_count(),x,y) for x in one for y in two):
        if distance<=20 and x in one and y in two:
            matches+=1
            one.remove(x)
            two.remove(y)
    if pair and "base" in pair.evidence:
        from .duplicates import scored
        info=scored(pair.evidence,{"available":available,"matched":matches})
        if info!=pair.evidence:
            type(pair).objects.filter(pk=pair.pk,revision=pair.revision).update(evidence=info,revision=pair.revision+1)
    return f"Похожих пар фотографий среди первых пяти — {matches}. Общий фасад не доказывает совпадение помещений."
