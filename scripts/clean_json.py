"""posters/<category>/links.txt ko jod kar, duplicate hata kar posters/clean-data.json banata hai."""
import base64, io, json, os, re, subprocess, sys, threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urljoin
import requests
from PIL import Image

SRC = Path("posters")
OUT = Path("posters/clean-data.json")
CACHE = Path("posters/.hash-cache.json")
LIMIT = 6  # 256 me se itne bit tak ka fark = same photo (badhaoge to zyada hatega)
# ---- Bina likhawat wali photo ka filter (OCR) ----
MIN_WORDS = 3                                  # itne se kam shabd = faaltu
SKIP_OCR = {"Insta Status", "Video Status"}    # in categories par filter nahi lagega
KEEP = SRC / "keep.txt"                        # yahan ke link kabhi nahi hatenge
REVIEW = SRC / "review.md"                     # hatayi gayi photos
os.environ["OMP_THREAD_LIMIT"] = "1"

def count_words(img):
    """Photo me padhe gaye Hindi/English shabd; OCR na chale to None."""
    try:
        g = img.convert("L")
        if g.width < 1000:
            g = g.resize((1000, round(g.height * 1000 / g.width)), Image.LANCZOS)
        buf = io.BytesIO()
        g.save(buf, "PNG")
        tsv = subprocess.run(["tesseract", "stdin", "stdout", "-l", "hin+eng", "--psm", "11", "tsv"],
                             input=buf.getvalue(), capture_output=True, timeout=60, check=True).stdout.decode()
        n = 0
        for row in tsv.splitlines()[1:]:
            col = row.split("\t")
            if len(col) == 12 and float(col[10]) >= 45 and len(re.findall(r"[A-Za-z\u0904-\u0963]", col[11])) >= 2:
                n += 1
        return n
    except Exception as e:
        print("OCR nahi chala:", e)
        return None

# ---- CLIP: photo dekh kar pehchaan ----
CLIP_MIN = 0.8                                 # quote poster hone ka kam se kam score
BLOCK = SRC / "block.txt"                      # yahan ke link hamesha hatenge
QUOTE = ["a poster with a quote written on it",
         "a greeting card with a Hindi message",
         "a devotional poster with text"]
OTHER = ["a photograph of a person without any text",
         "an advertisement for a product or shop",
         "a screenshot of a phone app",
         "a wallpaper or scenery without any text",
         "a screenshot from a video of a person singing or dancing",
         "a selfie or casual photo of a woman or man"]
VER = 2                                        # filter badlo to number badhao, sab photos dobara jaanchi jayengi
_clip, _lock = None, threading.Lock()

def load_clip():
    global _clip
    from transformers import CLIPModel, CLIPProcessor
    name = "openai/clip-vit-base-patch32"
    _clip = (CLIPModel.from_pretrained(name).eval(), CLIPProcessor.from_pretrained(name))

def clip_score(img):
    """0 se 1: photo quote poster jaisi kitni hai."""
    try:
        import torch
        model, proc = _clip
        with _lock, torch.no_grad():
            x = proc(text=QUOTE + OTHER, images=img.convert("RGB"), return_tensors="pt", padding=True)
            prob = model(**x).logits_per_image.softmax(1)[0]
        return round(float(prob[:len(QUOTE)].sum()), 3)
    except Exception as e:
        print("CLIP nahi chala:", e)
        return None

VIDEO = (".mp4", ".webm", ".mov", ".m3u8")

def url_of(item):
    return item if isinstance(item, str) else item.get("url", "")

def best_sizes(items):
    """Instagram/Facebook ki ek hi file ke kai size hon to sabse bada link rakho."""
    def key(url):
        path = url.split("?")[0]
        return path.split("/")[-1] if ("fbcdn.net" in path or "cdninstagram.com" in path) else url

    def width(url):
        stp = re.search(r"[?&]stp=([^&]+)", url)
        size = re.search(r"[sp](\d+)x\d+", stp[1]) if stp else None
        return int(size[1]) if size else 100000  # size na likha ho = poora size

    best = {}
    for _, url in items:
        k = key(url)
        if k not in best or width(url) > width(best[k]):
            best[k] = url
    seen, out = set(), []
    for cat, url in items:
        k = key(url)
        if k not in seen:
            seen.add(k)
            out.append((cat, best[k]))
    return out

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
                raw = (SRC / url.lstrip("/")).read_bytes()
        img = Image.open(io.BytesIO(raw))
        area = img.width * img.height
        px = img.convert("L").resize((17, 16), Image.LANCZOS).tobytes()
        bits = 0
        for y in range(16):
            for x in range(16):
                bits = (bits << 1) | (px[y * 17 + x] > px[y * 17 + x + 1])
        return [format(bits, "x"), area, count_words(img), clip_score(img), VER]
    except Exception:
        return None

def main():
    items = []
    for f in sorted(SRC.glob("*/links.txt")):
        for line in f.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                items.append((f.parent.name, line))
    if not items:
        sys.exit("Koi link nahi mila, clean-data.json waisi hi rahegi")

    # Pinterest ke chhote size (236x, 474x, 150x150) ko bade 736x se badlo
    items = [(c, re.sub(r"(//i\.pinimg\.com/)(150x150|236x|474x)/", r"\g<1>736x/", u)) for c, u in items]
    items = best_sizes(items)

    cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    todo = list({u for _, u in items if len(cache.get(u, [])) < 5 or cache[u][4] != VER})
    if todo:
        load_clip()  # model na aaye to yahin ruk jayega
    print(f"{len(todo)} nayi photos jaanchni hain", flush=True)
    with ThreadPoolExecutor(4) as pool:
        for n, (url, fp) in enumerate(zip(todo, pool.map(fingerprint, todo)), 1):
            if n % 100 == 0:
                print(f"{n}/{len(todo)} ho gayi", flush=True)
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

    def listed(path):
        if not path.exists():
            return set()
        return {l.strip() for l in path.read_text(encoding="utf-8-sig").splitlines() if l.strip()}

    keep, block = listed(KEEP), listed(BLOCK)
    out, junk, doubt = {}, [], []
    for cat, item, _ in kept:
        fp = cache.get(item, [])
        words = fp[2] if len(fp) > 2 else None
        score = fp[3] if len(fp) > 3 else None
        if item in block:
            junk.append((cat, item))
            continue
        if cat not in SKIP_OCR and item not in keep and words is not None and score is not None:
            no_text, not_poster = words < MIN_WORDS, score < CLIP_MIN
            if no_text or not_poster:      # ek bhi test fail to hatao
                junk.append((cat, item))
                continue
        out.setdefault(cat, []).append(item)

    def block_md(rows):
        return "".join(f'### {c}\n<img src="{u}" width="160">\n\n```\n{u}\n```\n\n' for c, u in rows if not u.startswith("data:"))

    REVIEW.write_text(f"# Hatayi gayi photos: {len(junk)}\n\nSahi photo ka link posters/keep.txt me daalo.\n\n" + block_md(junk)
                      + f"# Shak wali (site par hain): {len(doubt)}\n\nFaaltu photo ka link posters/block.txt me daalo.\n\n" + block_md(doubt),
                      encoding="utf-8")
    print(f"Hatayi: {len(junk)}, shak wali: {len(doubt)}")
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    CACHE.write_text(json.dumps({u: cache[u] for u in seen_urls if u in cache}))
    print(f"Kul {len(items)}, hataye {removed}, bache {len(kept)}, jaanch nahi ho payi {unread}")

if __name__ == "__main__":
    main()
