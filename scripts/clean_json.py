"""posters/image-data.json se duplicate photos hata kar posters/clean-data.json banata hai."""
import base64, io, json, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urljoin
import requests
from PIL import Image

SRC = Path("posters/image-data.json")
OUT = Path("posters/clean-data.json")
CACHE = Path("posters/.hash-cache.json")
LIMIT = 6  # 256 me se itne bit tak ka fark = same photo (badhaoge to zyada hatega)
VIDEO = (".mp4", ".webm", ".mov", ".m3u8")

def url_of(item):
    return item if isinstance(item, str) else item.get("url", "")

def fingerprint(url):
    """[hash, area] lautata hai; photo na khule ya video ho to None."""
    if url.split("?")[0].lower().endswith(VIDEO):
        return None
    try:
        if url.startswith("data:"):
            raw = base64.b64decode(url.split(",", 1)[1])
        else:
            full = url if url.startswith("http") else None
            if full:
                r = requests.get(full, timeout=20, headers={"User-Agent": "Mozilla/5.0"})
                r.raise_for_status()
                raw = r.content
            else:
                raw = (SRC.parent / url.lstrip("/")).read_bytes()
        img = Image.open(io.BytesIO(raw))
        area = img.width * img.height
        px = img.convert("L").resize((17, 16), Image.LANCZOS).tobytes()
        bits = 0
        for y in range(16):
            for x in range(16):
                bits = (bits << 1) | (px[y * 17 + x] > px[y * 17 + x + 1])
        return [format(bits, "x"), area]
    except Exception:
        return None

def main():
    data = json.loads(SRC.read_text(encoding="utf-8"))  # galat JSON ho to yahin ruk jayega
    if isinstance(data, list):
        items = [(None, i) for i in data]
    else:
        items = [(c, i) for c, lst in data.items() if isinstance(lst, list) for i in lst]

    cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    todo = list({url_of(i) for _, i in items} - set(cache))
    with ThreadPoolExecutor(8) as pool:
        for url, fp in zip(todo, pool.map(fingerprint, todo)):
            if fp:
                cache[url] = fp

    kept, seen_urls, removed, unread = [], set(), 0, 0
    for cat, item in items:
        url = url_of(item)
        if url in seen_urls:
            removed += 1
            continue
        seen_urls.add(url)
        fp = cache.get(url)
        if not fp:
            unread += 1  # na khulne wala link hataya nahi jata
            kept.append([cat, item, None])
            continue
        h, area = int(fp[0], 16), fp[1]
        for k in kept:
            if k[2] and bin(h ^ k[2][0]).count("1") <= LIMIT:
                removed += 1
                if area > k[2][1]:  # badi size wali rakho
                    k[1], k[2] = item, (h, area)
                break
        else:
            kept.append([cat, item, (h, area)])

    if isinstance(data, list):
        out = [k[1] for k in kept]
    else:
        out = {}
        for cat, item, _ in kept:
            out.setdefault(cat, []).append(item)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    CACHE.write_text(json.dumps({u: cache[u] for u in seen_urls if u in cache}))
    print(f"Kul {len(items)}, hataye {removed}, bache {len(kept)}, jaanch nahi ho payi {unread}")

if __name__ == "__main__":
    main()
