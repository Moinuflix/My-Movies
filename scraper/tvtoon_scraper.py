# -*- coding: utf-8 -*-
import os, re, sys, json, html, time, socket, ssl, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

_old_gai = socket.getaddrinfo
socket.getaddrinfo = lambda *a, **k: [r for r in _old_gai(*a, **k) if r[0] == socket.AF_INET]

_ctx = ssl.create_default_context()
_ctx.check_hostname = False
_ctx.verify_mode = ssl.CERT_NONE

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STORE_DIR = os.path.join(BASE_DIR, "store")
SOURCES_DIR = os.path.join(STORE_DIR, "_sources")
OUT_JSON = os.path.join(SOURCES_DIR, "tvtoon.json")

START_URLS = (
    "https://v1.tamiltvtoons.sbs/category/movie/",
)
MAX_PAGES = int(os.environ.get("TVTOON_MAX_PAGES", "3"))
WORKERS = int(os.environ.get("TVTOON_WORKERS", "6"))

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Referer": "https://v1.tamiltvtoons.sbs/",
}


def clean_text(val):
    s = html.unescape(re.sub(r"<[^>]+>", " ", str(val or "")))
    return re.sub(r"\s+", " ", s).strip()


def fetch_html(url, referer="", timeout=15, retries=2):
    hdrs = dict(HEADERS)
    if referer:
        hdrs["Referer"] = referer
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=hdrs)
            with urllib.request.urlopen(req, context=_ctx, timeout=timeout) as resp:
                return resp.read().decode("utf-8", errors="ignore")
        except Exception:
            if attempt < retries:
                time.sleep(1.0 * (attempt + 1))
    return ""


def parse_size_text(text):
    m = re.search(r"([\d.]+\s*(?:GB|MB))", str(text or ""), re.I)
    return m.group(1).upper() if m else ""


def detect_resolution(text):
    s = str(text or "").lower()
    if "2160" in s or "4k" in s:
        return "2160p", "4K UHD"
    if "1080" in s:
        return "1080p", "1080p"
    if "720" in s:
        return "720p", "720p"
    if "480" in s:
        return "480p", "480p"
    return "1080p", "1080p"


def detect_codec(text):
    s = str(text or "")
    if re.search(r"\b(?:HEVC|x265|H\.?265)\b", s, re.I):
        return "HEVC"
    if re.search(r"\bAV1\b", s, re.I):
        return "AV1"
    if re.search(r"\b(?:AVC|x264|H\.?264)\b", s, re.I):
        return "AVC"
    return "HEVC"


def extract_file_id(url):
    u = str(url or "").strip()
    m = re.search(r"/(?:file|d)/([A-Za-z0-9_-]{5,})", u)
    if m:
        return m.group(1)
    m2 = re.search(r"[?&]id=([A-Za-z0-9_-]{5,})", u)
    return m2.group(1) if m2 else ""


def extract_movie_links_from_category(cat_html, base_url):
    found, seen = [], set()
    for m in re.finditer(r'href=["\']([^"\']*/movie/[^"\']*/?)["\']', cat_html, re.I):
        href = urllib.parse.urljoin(base_url, html.unescape(m.group(1))).split("#")[0]
        if "/category/" in href:
            continue
        if href not in seen:
            seen.add(href)
            found.append(href)
    return found


def extract_links_page_url(movie_html, movie_url):
    m = re.search(r'href=["\']([^"\']*links\.tamiltvtoons\.sbs/[^"\']*)["\']', movie_html, re.I)
    if m:
        return html.unescape(m.group(1)).strip()
    # Fallback: look for Watch / Download anchor
    m2 = re.search(r'<a\b[^>]*href=["\']([^"\']+)["\'][^>]*>[^<]*(?:watch|download)[^<]*</a>', movie_html, re.I)
    if m2:
        cand = urllib.parse.urljoin(movie_url, html.unescape(m2.group(1)).strip())
        if "links." in cand:
            return cand
    return ""


def extract_tmdb_imdb(page_html):
    tmdb_id, imdb_id = 0, ""
    m_tm = re.search(r"themoviedb\.org/(?:movie|tv)/(\d+)", page_html, re.I)
    if m_tm:
        tmdb_id = int(m_tm.group(1))
    m_im = re.search(r"(tt\d{6,9})", page_html, re.I)
    if m_im:
        imdb_id = m_im.group(1).lower()
    return tmdb_id, imdb_id


def extract_title_year(page_html, url):
    title_m = re.search(r"<h1[^>]*>(.*?)</h1>", page_html, re.S | re.I)
    raw_title = clean_text(title_m.group(1)) if title_m else ""
    if not raw_title:
        og = re.search(r'property=["\']og:title["\'][^>]*content=["\']([^"\']+)["\']', page_html, re.I)
        raw_title = clean_text(og.group(1)) if og else ""
    yr = 0
    m_yr = re.search(r"\b(19\d{2}|20\d{2})\b", raw_title + " " + url)
    if m_yr:
        yr = int(m_yr.group(1))
    clean_name = re.sub(r"\s*[\(\[]?(?:19\d{2}|20\d{2})[\)\]]?.*$", "", raw_title).strip()
    clean_name = re.sub(r"\s+(?:in\s+hindi|in\s+tamil|web-?dl|bluray|4k|1080p|720p).*$", "", clean_name, flags=re.I).strip()
    return clean_name or raw_title or "Title", raw_title or clean_name, yr


def extract_variants_from_html(links_html):
    variants = []
    seen_fids = set()

    # 1. Standard anchor tags pointing to gdflix / gdlink / drivehub / filegram / hubcloud
    for m in re.finditer(r'<a\b[^>]*href=["\']([^"\']*(?:gdflix|gdlink|drivehub|filegram|hubcloud)[^"\']*)["\'][^>]*>(.*?)</a>', links_html, re.S | re.I):
        href = html.unescape(m.group(1)).strip()
        anchor_txt = clean_text(m.group(2))
        fid = extract_file_id(href)
        if not fid or fid.lower() in seen_fids:
            continue
        ctx_start = max(0, m.start() - 320)
        ctx_end = min(len(links_html), m.end() + 320)
        ctx_txt = clean_text(links_html[ctx_start:ctx_end])
        blob = f"{anchor_txt} {ctx_txt}".strip()
        res, ver = detect_resolution(blob)
        if res in ("480p", "720p"):
            continue
        seen_fids.add(fid.lower())
        variants.append({
            "source": "gdflix",
            "slot": f"variant_{len(variants) + 1}",
            "version": ver,
            "resolution": res,
            "codec": detect_codec(blob),
            "size": parse_size_text(blob),
            "file_id": fid,
            "url": href,
            "raw_desc": blob[:240],
        })

    # 2. Fallback: raw gdflix URLs embedded inside inline JS/JSON (bypasses WAIT 3s UI timer)
    if not variants:
        for m in re.finditer(r'https?://[a-z0-9.-]*gdflix\.[a-z]+/(?:file|d)/([A-Za-z0-9_-]{5,})', links_html, re.I):
            href = m.group(0).strip()
            fid = m.group(1).strip()
            if fid.lower() in seen_fids:
                continue
            ctx_start = max(0, m.start() - 260)
            ctx_end = min(len(links_html), m.end() + 260)
            ctx_txt = clean_text(links_html[ctx_start:ctx_end])
            res, ver = detect_resolution(ctx_txt)
            if res in ("480p", "720p"):
                continue
            seen_fids.add(fid.lower())
            variants.append({
                "source": "gdflix",
                "slot": f"variant_{len(variants) + 1}",
                "version": ver,
                "resolution": res,
                "codec": detect_codec(ctx_txt),
                "size": parse_size_text(ctx_txt),
                "file_id": fid,
                "url": href,
                "raw_desc": ctx_txt[:240],
            })
    return variants


def scrape_movie_page(movie_url):
    movie_html = fetch_html(movie_url)
    if not movie_html or ("404" in movie_html[:400] and "not found" in movie_html.lower()):
        return None

    clean_name, release_name, year = extract_title_year(movie_html, movie_url)
    tmdb_id, imdb_id = extract_tmdb_imdb(movie_html)

    # Hop to links.tamiltvtoons.sbs/... if present
    links_url = extract_links_page_url(movie_html, movie_url)
    variants = []
    if links_url:
        links_html = fetch_html(links_url, referer=movie_url)
        if links_html:
            variants = extract_variants_from_html(links_html)
    if not variants:
        variants = extract_variants_from_html(movie_html)

    if not variants:
        print(f"[SKIP] No 1080p/4K links found: {clean_name} ({year})")
        return None

    print(f"[OK] {clean_name} ({year}) -> {len(variants)} links")
    return {
        "kind": "movie",
        "tmdb_id": tmdb_id,
        "imdb_id": imdb_id,
        "clean_name": clean_name,
        "release_name": release_name,
        "year": year,
        "source_site": "tvtoon",
        "source_url": movie_url,
        "links_url": links_url,
        "collected_ts": int(time.time()),
        "variants": variants,
    }


def load_existing_source():
    if not os.path.exists(OUT_JSON):
        return []
    try:
        with open(OUT_JSON, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return [x for x in (data.get("items") or []) if isinstance(x, dict)]
        if isinstance(data, list):
            return [x for x in data if isinstance(x, dict)]
    except Exception as e:
        print(f"[WARN] Failed reading existing tvtoon.json: {e}")
    return []


def item_key(item):
    tid = int(item.get("tmdb_id") or 0)
    if tid > 0:
        return f"tmdb:{tid}"
    src_url = str(item.get("source_url") or "").strip().lower().rstrip("/")
    if src_url:
        return f"url:{src_url}"
    return f"title:{str(item.get('clean_name') or '').strip().lower()}:{int(item.get('year') or 0)}"


def merge_items(existing, incoming):
    by_key, order = {}, []
    for it in existing:
        k = item_key(it)
        if k not in by_key:
            by_key[k] = dict(it)
            order.append(k)

    added, updated = 0, 0
    for it in incoming:
        k = item_key(it)
        if k not in by_key:
            by_key[k] = dict(it)
            order.append(k)
            added += 1
        else:
            old = by_key[k]
            old_vars = [v for v in (old.get("variants") or []) if isinstance(v, dict)]
            seen_fids = {str(v.get("file_id") or "").strip().lower() for v in old_vars if v.get("file_id")}
            new_added = 0
            for v in (it.get("variants") or []):
                fid = str((v or {}).get("file_id") or "").strip().lower()
                if fid and fid not in seen_fids:
                    seen_fids.add(fid)
                    old_vars.append(v)
                    new_added += 1
            old["variants"] = old_vars
            if not old.get("tmdb_id") and it.get("tmdb_id"):
                old["tmdb_id"] = it["tmdb_id"]
            if not old.get("imdb_id") and it.get("imdb_id"):
                old["imdb_id"] = it["imdb_id"]
            if new_added > 0:
                updated += 1
    return [by_key[k] for k in order], added, updated


def main():
    t0 = time.time()
    max_pages = MAX_PAGES
    for arg in sys.argv[1:]:
        if arg.startswith("--pages="):
            max_pages = max(1, int(arg.split("=", 1)[1]))

    movie_urls, seen_urls = [], set()
    for base in START_URLS:
        for p in range(1, max_pages + 1):
            page_url = base if p == 1 else urllib.parse.urljoin(base, f"page/{p}/")
            html_txt = fetch_html(page_url)
            if not html_txt:
                break
            links = extract_movie_links_from_category(html_txt, page_url)
            new_on_page = 0
            for u in links:
                if u not in seen_urls:
                    seen_urls.add(u)
                    movie_urls.append(u)
                    new_on_page += 1
            print(f"[TVTOON] page={p} found_links={len(links)} new={new_on_page}")
            if new_on_page == 0:
                break

    scraped = []
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futs = {ex.submit(scrape_movie_page, u): u for u in movie_urls}
        for fut in as_completed(futs):
            try:
                rec = fut.result()
                if rec:
                    scraped.append(rec)
            except Exception:
                pass

    existing = load_existing_source()
    merged, added, updated = merge_items(existing, scraped)

    os.makedirs(SOURCES_DIR, exist_ok=True)
    payload = {
        "source": "tvtoon",
        "updated_at": int(time.time()),
        "count": len(merged),
        "items": merged,
    }
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
        f.write("\n")

    print(f"[TVTOON DONE] scraped={len(scraped)} | +{added} new | ~{updated} updated | total={len(merged)} | {round(time.time() - t0, 2)}s")


if __name__ == "__main__":
    main()
