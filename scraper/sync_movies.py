# -*- coding: utf-8 -*-
import os, re, sys, json, html, time, socket, ssl, threading, urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

_old_gai = socket.getaddrinfo
socket.getaddrinfo = lambda *a, **k: [r for r in _old_gai(*a, **k) if r[0] == socket.AF_INET]

_ctx = ssl.create_default_context()
_ctx.check_hostname = False
_ctx.verify_mode = ssl.CERT_NONE

HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Referer": "https://v1.tamiltvtoons.sbs/"
}
SITE_BASE = "https://v1.tamiltvtoons.sbs"
MIRRORS = ["https://new10.gdflix.io", "https://gdflix.dev"]
TMDB_KEY = os.environ.get("TMDB_KEY", "051ccf72e026820cb53b8b8531b6a2ba")
FANART_KEY = os.environ.get("FANART_KEY", "b207628faa5a1fc82f7dc07575c224f7")

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_FILE = os.path.join(BASE_DIR, "data", "movies.json")
SAVE_LOCK = threading.Lock()

SLOT_TITLES = {
    "mobile_720p": "Mobile",
    "firestick_1080p": "FireStick",
    "max_1080p": "1080p Max",
    "pc_tv_4k": "PC/TV 4K"
}

def clean_text(raw):
    s = html.unescape(re.sub(r"<[^>]+>", "", str(raw or "")))
    return re.sub(r"\s+", " ", s).strip()

def fetch_html(url, retries=2, delay=0.0):
    last_err = None
    for i in range(retries + 1):
        try:
            if delay > 0:
                time.sleep(delay)
            req = urllib.request.Request(url, headers=HEADERS)
            return urllib.request.urlopen(req, context=_ctx, timeout=15).read().decode("utf-8", "ignore")
        except Exception as e:
            last_err = e
            if i < retries:
                time.sleep(0.8 * (i + 1))
    raise last_err

def fetch_json(url, timeout=10):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": HEADERS["User-Agent"]})
        raw = urllib.request.urlopen(req, context=_ctx, timeout=timeout).read().decode("utf-8", "ignore")
        return json.loads(raw)
    except Exception:
        return {}

def clean_gdflix_filename(raw_name):
    s = clean_text(raw_name)
    s = re.sub(r"^@[A-Za-z0-9_.-]+\s*[-–—:]\s*", "", s).strip()
    return s

def fetch_clean_name(file_id, delay=0.0):
    fid = str(file_id or "").strip()
    for host in MIRRORS:
        try:
            html_txt = fetch_html(f"{host}/file/{fid}", retries=1, delay=delay)
            m = re.search(r"Name\s*:\s*([^<\n\r]+)", html_txt, re.I)
            if m:
                cleaned = clean_gdflix_filename(m.group(1))
                if cleaned:
                    return cleaned
        except Exception:
            continue
    return ""

def parse_size_gb(text):
    m = re.search(r"([\d.]+)\s*(GB|MB)", str(text or ""), re.I)
    if not m:
        return None
    val = float(m.group(1))
    return round(val if m.group(2).upper() == "GB" else val / 1024.0, 3)

def clean_movie_title(raw_title):
    t = clean_text(raw_title)
    m_yr = re.search(r"\((\d{4})\)", t)
    year = int(m_yr.group(1)) if m_yr else 0
    clean = re.split(r"\(\d{4}\)|\b(?:480p|720p|1080p|2160p|4K|WEB-DL|WEBRip|BluRay|HDRip)\b", t, maxsplit=1, flags=re.I)[0]
    clean = re.sub(r"\s+", " ", clean).strip(" -|:")
    return clean or t, year

def is_series_title_or_url(title_str, url_str):
    t = str(title_str or "")
    u = str(url_str or "")
    if re.search(r"/tv-show/|/series/|/season-", u, re.I):
        return True
    if re.search(r"\bSeason\s*\d+\b|\bS\d{1,2}E\d{1,3}\b", t, re.I):
        return True
    return False

def pick_best_links_url(movie_html, movie_url):
    slug = movie_url.rstrip("/").split("/")[-1]
    base_slug = re.sub(r"-in-(?:hindi|tamil|telugu|malayalam|kannada|english)(?:-\d+)?$", "", slug, flags=re.I)
    candidates = []
    for m in re.finditer(r'<a[^>]*class=["\'][^"\']*plasma-btn[^"\']*["\'][^>]*href=["\'](https?://links\.tamiltvtoons\.[^"\']+)["\']', movie_html, re.I):
        candidates.append(html.unescape(m.group(1).strip()))
    for m in re.finditer(r'href=["\'](https?://links\.tamiltvtoons\.[^"\']+)["\']', movie_html, re.I):
        candidates.append(html.unescape(m.group(1).strip()))

    skip_words = ("movie-collection", "collection-in-this-site", "/category/", "/tag/", "/page/")
    filtered = [c for c in candidates if not any(w in c.lower() for w in skip_words)]
    for c in filtered:
        c_slug = c.rstrip("/").split("/")[-1].lower()
        if c_slug == slug.lower() or c_slug == base_slug.lower() or (base_slug.lower() and base_slug.lower() in c_slug):
            return c
    if filtered:
        return filtered[0]
    return f"https://links.tamiltvtoons.sbs/{base_slug}/"

def parse_entries(links_html):
    entries = []
    seen = set()
    pattern = re.compile(
        r'(?:data-url|href)=["\'](https?://[^"\']*(?:gdlink|gdflix)[^"\']*/file/([A-Za-z0-9]+))["\']',
        re.I
    )
    for m in pattern.finditer(links_html):
        fid = m.group(2).strip()
        if fid in seen:
            continue
        seen.add(fid)

        chunk = clean_text(links_html[max(0, m.start() - 750):min(len(links_html), m.end() + 250)])

        q_m = re.search(r"\b(480p|720p|1080p|2160p|4K)\b", chunk, re.I)
        qual = q_m.group(1).upper() if q_m else "UNKNOWN"
        if qual == "4K":
            qual = "2160P"

        s_m = re.search(r"([\d.]+)\s*(GB|MB)", chunk, re.I)
        size_str = f"{s_m.group(1)} {s_m.group(2).upper()}" if s_m else ""
        size_gb = parse_size_gb(size_str)

        is_av1 = bool(re.search(r"\bAV1\b", chunk, re.I))
        codec = "AV1" if is_av1 else ("HEVC" if re.search(r"\b(?:HEVC|x265|H265)\b", chunk, re.I) else ("AVC" if re.search(r"\b(?:AVC|x264|H264)\b", chunk, re.I) else ""))
        hdr = "DV" if re.search(r"\b(?:DV|DoVi)\b", chunk, re.I) else ("HDR" if re.search(r"\bHDR\b", chunk, re.I) else ("SDR" if re.search(r"\bSDR\b", chunk, re.I) else ""))

        entries.append({
            "file_id": fid,
            "qual": qual,
            "codec": codec,
            "hdr": hdr,
            "is_av1": is_av1,
            "size": size_str,
            "size_gb": size_gb
        })
    return entries

def select_best_4(entries):
    valid = [e for e in entries if not e.get("is_av1")]
    selected = []
    used = set()

    def push(slot_name, ver_label, item):
        if not item or item["file_id"] in used:
            return
        used.add(item["file_id"])
        prefix = SLOT_TITLES.get(slot_name, slot_name)
        sz = item["size"]
        lbl = f"{prefix} • {ver_label}" + (f" ({sz})" if sz else "")
        selected.append({
            "slot": slot_name,
            "label": lbl.strip(),
            "version": ver_label,
            "size": sz,
            "file_id": item["file_id"],
            "display_name": ""
        })

    c_720 = [e for e in valid if e["qual"] == "720P" and (e["size_gb"] is None or e["size_gb"] <= 5.0)]
    if c_720:
        push("mobile_720p", f"720p {c_720[-1]['codec']}".strip(), c_720[-1])
    else:
        c_1080_mob = [e for e in valid if e["qual"] == "1080P" and e["size_gb"] is not None and e["size_gb"] <= 3.0]
        if c_1080_mob:
            c_1080_mob.sort(key=lambda x: x["size_gb"])
            push("mobile_720p", f"1080p {c_1080_mob[-1]['codec']}".strip(), c_1080_mob[-1])

    c_1080_15 = [e for e in valid if e["qual"] == "1080P" and e["size_gb"] is not None and e["size_gb"] <= 15.0 and e["file_id"] not in used]
    if c_1080_15:
        c_1080_15.sort(key=lambda x: x["size_gb"])
        push("firestick_1080p", f"1080p {c_1080_15[-1]['codec']}".strip(), c_1080_15[-1])

    c_1080_25 = [e for e in valid if e["qual"] == "1080P" and e["size_gb"] is not None and e["size_gb"] <= 25.0 and e["file_id"] not in used]
    if c_1080_25:
        c_1080_25.sort(key=lambda x: x["size_gb"])
        push("max_1080p", f"1080p {c_1080_25[-1]['codec']}".strip(), c_1080_25[-1])

    c_4k_25 = [e for e in valid if e["qual"] == "2160P" and e["size_gb"] is not None and e["size_gb"] <= 25.0 and e["file_id"] not in used]
    if c_4k_25:
        c_4k_25.sort(key=lambda x: x["size_gb"])
        push("pc_tv_4k", f"4K UHD {c_4k_25[-1]['hdr']} {c_4k_25[-1]['codec']}".strip(), c_4k_25[-1])

    return selected

def enrich_metadata(tmdb_id, imdb_id):
    meta = {}
    if tmdb_id and TMDB_KEY:
        d = fetch_json(f"https://api.themoviedb.org/3/movie/{tmdb_id}?api_key={TMDB_KEY}")
        if isinstance(d, dict) and d.get("id"):
            if d.get("poster_path"):
                meta["poster"] = f"https://image.tmdb.org/t/p/original{d['poster_path']}"
            if d.get("backdrop_path"):
                meta["fanart"] = f"https://image.tmdb.org/t/p/original{d['backdrop_path']}"
            if d.get("overview"):
                meta["plot"] = clean_text(d["overview"])
            if d.get("vote_average"):
                meta["rating"] = round(float(d["vote_average"]), 1)
            if not imdb_id and d.get("imdb_id"):
                imdb_id = d["imdb_id"]

    lookup_id = imdb_id or (str(tmdb_id) if tmdb_id else "")
    if lookup_id and FANART_KEY:
        fd = fetch_json(f"https://webservice.fanart.tv/v3/movies/{lookup_id}?api_key={FANART_KEY}")
        if isinstance(fd, dict):
            logos = fd.get("hdmovielogo") or fd.get("movielogo") or []
            if isinstance(logos, list) and logos:
                best_logo = sorted(logos, key=lambda x: int(x.get("likes") or 0), reverse=True)[0]
                if best_logo.get("url"):
                    meta["clearlogo"] = best_logo["url"]
            if not meta.get("poster"):
                posters = fd.get("movieposter") or []
                if isinstance(posters, list) and posters:
                    best_p = sorted(posters, key=lambda x: int(x.get("likes") or 0), reverse=True)[0]
                    if best_p.get("url"):
                        meta["poster"] = best_p["url"]
            if not meta.get("fanart"):
                bgs = fd.get("moviebackground") or []
                if isinstance(bgs, list) and bgs:
                    best_b = sorted(bgs, key=lambda x: int(x.get("likes") or 0), reverse=True)[0]
                    if best_b.get("url"):
                        meta["fanart"] = best_b["url"]

    return meta, imdb_id

def extract_movie_links_from_html(html_txt):
    found = re.findall(r'href=["\'](https?://v1\.tamiltvtoons\.sbs/movie/[a-z0-9\-]+/?)["\']', html_txt, re.I)
    out = []
    seen = set()
    for u in found:
        nu = u.rstrip("/") + "/"
        if nu not in seen and not is_series_title_or_url("", nu):
            seen.add(nu)
            out.append(nu)
    return out

def discover_movie_urls(max_pages=60, delay=0.0):
    seed_targets = [
        (0, f"{SITE_BASE}/movie/"),
        (0.5, f"{SITE_BASE}/movies/"),
    ]
    for p in range(2, max_pages + 1):
        seed_targets.append((p, f"{SITE_BASE}/movies/page/{p}/"))
        if p <= 10:
            seed_targets.append((p + 0.2, f"{SITE_BASE}/movie/page/{p}/"))

    page_results = {}

    def fetch_target(order_key, page_url):
        try:
            html_txt = fetch_html(page_url, retries=2, delay=delay)
            return order_key, extract_movie_links_from_html(html_txt)
        except Exception:
            return order_key, []

    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = [ex.submit(fetch_target, k, u) for k, u in seed_targets]
        for fut in as_completed(futs):
            k, u_list = fut.result()
            page_results[k] = u_list

    urls = []
    seen = set()
    for k in sorted(page_results.keys()):
        for u in page_results[k]:
            if u not in seen:
                seen.add(u)
                urls.append(u)
    print(f"[DISCOVERED] {len(urls)} unique movie URLs across /movie/ & /movies/ (up to {max_pages} pages)")
    return urls

def save_json(items):
    with SAVE_LOCK:
        os.makedirs(os.path.dirname(OUT_FILE), exist_ok=True)
        with open(OUT_FILE, "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False, indent=2)

def process_one(movie_url, delay=0.0):
    m_html = fetch_html(movie_url, delay=delay)
    h1_m = re.search(r"<h1[^>]*>(.*?)</h1>", m_html, re.I | re.S)
    raw_t = h1_m.group(1) if h1_m else movie_url.rstrip("/").split("/")[-1]
    if is_series_title_or_url(clean_text(raw_t), movie_url):
        raise ValueError("Skipped series card found on movie listing")

    clean_name, year = clean_movie_title(raw_t)

    m_tmdb = re.search(r"themoviedb\.org/movie/(\d+)", m_html, re.I) or re.search(r'data-tmdb=["\']?(\d+)', m_html, re.I)
    tmdb_id = int(m_tmdb.group(1)) if m_tmdb else 0

    m_imdb = re.search(r"imdb\.com/title/(tt\d+)", m_html, re.I)
    imdb_id = m_imdb.group(1) if m_imdb else ""

    m_lang = re.search(r"LANGUAGE\s*</span>\s*<[^>]+>([A-Za-z]{2,15})", m_html, re.I)
    lang = m_lang.group(1).strip().lower()[:2] if m_lang else "ta"

    links_url = pick_best_links_url(m_html, movie_url)
    l_html = fetch_html(links_url, delay=delay)
    entries = parse_entries(l_html)
    best_4 = select_best_4(entries)
    for v in best_4:
        v["display_name"] = fetch_clean_name(v["file_id"], delay=delay)

    meta, imdb_id = enrich_metadata(tmdb_id, imdb_id)

    slug = re.sub(r"[^a-z0-9]+", "_", clean_name.lower()).strip("_")
    mid = f"mv_{tmdb_id}" if tmdb_id else f"mv_{slug}_{year}"

    rec = {
        "id": mid,
        "tmdb_id": tmdb_id,
        "imdb_id": imdb_id,
        "cat": "MOVIE",
        "clean_name": clean_name,
        "year": year,
        "lang": lang,
        "movie_url": movie_url,
        "links_url": links_url,
        "variants": best_4
    }
    rec.update(meta)
    return rec

def normalize_existing_item(m):
    if not isinstance(m, dict):
        return None
    item = dict(m)
    if item.get("clean_name"):
        item["clean_name"] = clean_text(item["clean_name"])
    if item.get("plot"):
        item["plot"] = clean_text(item["plot"])
    cleaned_vars = []
    for v in (item.get("variants") or []):
        if isinstance(v, dict):
            nv = dict(v)
            if nv.get("display_name"):
                nv["display_name"] = clean_gdflix_filename(nv["display_name"])
            cleaned_vars.append(nv)
    item["variants"] = cleaned_vars
    return item

def main():
    t_start = time.time()
    max_new = 0
    workers = 12
    delay = 0.0
    for arg in sys.argv[1:]:
        if arg.startswith("--limit="):
            max_new = int(arg.split("=", 1)[1])
        elif arg.startswith("--workers="):
            workers = max(1, int(arg.split("=", 1)[1]))
        elif arg.startswith("--delay="):
            delay = max(0.0, float(arg.split("=", 1)[1]))

    existing = []
    if os.path.exists(OUT_FILE):
        with open(OUT_FILE, "r", encoding="utf-8") as f:
            existing = json.load(f)

    by_id = {}
    known_urls = set()
    for m in existing:
        norm = normalize_existing_item(m)
        if norm and norm.get("id"):
            by_id[norm["id"]] = norm
            if norm.get("movie_url"):
                known_urls.add(norm["movie_url"].rstrip("/") + "/")

    all_urls = discover_movie_urls(max_pages=60, delay=delay)
    pending_urls = [u for u in all_urls if u not in known_urls]
    if max_new > 0:
        pending_urls = pending_urls[:max_new]

    print(f"[START] Already saved: {len(by_id)} | Pending: {len(pending_urls)} | Workers: {workers} | Delay: {delay}s")
    added = 0
    done_cnt = 0

    with ThreadPoolExecutor(max_workers=workers) as ex:
        fut_map = {ex.submit(process_one, u, delay): u for u in pending_urls}
        for fut in as_completed(fut_map):
            u = fut_map[fut]
            done_cnt += 1
            try:
                rec = fut.result()
                with SAVE_LOCK:
                    by_id[rec["id"]] = rec
                    added += 1
                    current_list = list(by_id.values())
                save_json(current_list)
                print(f"[{done_cnt}/{len(pending_urls)}] [SAVED #{added}] {rec['clean_name']} ({rec['year']}) | TMDB: {rec['tmdb_id']}")
            except Exception as e:
                print(f"[{done_cnt}/{len(pending_urls)}] [ERR] {u}: {e}")

    save_json(list(by_id.values()))
    elapsed = round(time.time() - t_start, 2)
    print(f"Done in {elapsed}s. Total movies: {len(by_id)}, Added this run: {added}")

if __name__ == "__main__":
    main()
