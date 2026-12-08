# -*- coding: utf-8 -*-
import os, re, sys, json, html, time, socket, ssl, threading, urllib.request
from urllib.parse import urljoin
from concurrent.futures import ThreadPoolExecutor, as_completed

_old_gai = socket.getaddrinfo
socket.getaddrinfo = lambda *a, **k: [r for r in _old_gai(*a, **k) if r[0] == socket.AF_INET]

_ctx = ssl.create_default_context()
_ctx.check_hostname = False
_ctx.verify_mode = ssl.CERT_NONE

SOURCES_CFG = {
    "tvtoon": {
        "base": os.environ.get("TVTOON_BASE", "https://v1.tamiltvtoons.sbs").rstrip("/"),
        "file": "tvtoon.json",
    },
    "site2": {
        "base": os.environ.get("SITE2_BASE", "").rstrip("/"),
        "file": "site2.json",
    },
    "site3": {
        "base": os.environ.get("SITE3_BASE", "").rstrip("/"),
        "file": "site3.json",
    },
}

MIRRORS = ["https://new10.gdflix.io", "https://gdflix.dev"]
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCES_DIR = os.path.join(BASE_DIR, "store", "_sources")
SAVE_LOCK = threading.Lock()


def clean_text(raw):
    s = html.unescape(re.sub(r"<[^>]+>", "", str(raw or "")))
    return re.sub(r"\s+", " ", s).strip()


def clean_gdflix_filename(raw_name):
    s = clean_text(raw_name)
    s = re.sub(r"^@[A-Za-z0-9_.-]+\s*[-–—:]\s*", "", s).strip()
    return s


def make_headers(site_base):
    return {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": site_base + "/",
    }


def fetch_html(url, site_base, retries=2, delay=0.0):
    last_err = None
    for i in range(retries + 1):
        try:
            if delay > 0:
                time.sleep(delay)
            req = urllib.request.Request(url, headers=make_headers(site_base))
            return urllib.request.urlopen(req, context=_ctx, timeout=15).read().decode("utf-8", "ignore")
        except Exception as e:
            last_err = e
            if i < retries:
                time.sleep(0.8 * (i + 1))
    raise last_err


def fetch_clean_name(file_id, site_base, delay=0.0):
    fid = str(file_id or "").strip()
    if not fid or "download.php" in fid:
        return ""
    for host in MIRRORS:
        try:
            html_txt = fetch_html(f"{host}/file/{fid}", site_base, retries=1, delay=delay)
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


def detect_ott_tag(html_txt, raw_title=""):
    blob = f"{raw_title} {clean_text(html_txt[:4000])}".upper()
    for tag in ("AMZN", "SUNXT", "NETFLIX", "NF", "HOTSTAR", "DSNP", "ZEE5", "SONYLIV", "AHA", "JC", "JIO", "BLURA", "BLURAY"):
        if re.search(rf"\b{tag}\b", blob):
            return "BLURAY" if tag == "BLURA" else tag
    return ""


def audio_priority_score(text_blob):
    s = str(text_blob or "").upper()
    if re.search(r"\b(?:7\.1|ATMOS|TRUEHD|DTS-HD)\b", s):
        return 4
    if re.search(r"\b(?:5\.1|DDP5\.1|DD5\.1|E-AC-3|EAC3|AC3|DTS)\b", s):
        return 3
    if re.search(r"\b(?:2\.0|STEREO|AAC)\b", s):
        return 1
    return 2


def pick_best_links_url(page_html, page_url, site_base):
    slug = page_url.rstrip("/").split("/")[-1]
    base_slug = re.sub(r"-in-(?:hindi|tamil|telugu|malayalam|kannada|english)(?:-\d+)?$", "", slug, flags=re.I)
    candidates = []
    for m in re.finditer(r'<a[^>]*class=["\'][^"\']*plasma-btn[^"\']*["\'][^>]*href=["\'](https?://[^"\']+)["\']', page_html, re.I):
        candidates.append(html.unescape(m.group(1).strip()))
    for m in re.finditer(r'href=["\'](https?://links\.[^"\']+)["\']', page_html, re.I):
        candidates.append(html.unescape(m.group(1).strip()))
    skip_words = ("movie-collection", "collection-in-this-site", "/category/", "/tag/", "/page/")
    filtered = [c for c in candidates if "links." in c.lower() and not any(w in c.lower() for w in skip_words)]
    for c in filtered:
        c_slug = c.rstrip("/").split("/")[-1].lower()
        if c_slug == slug.lower() or c_slug == base_slug.lower() or (base_slug.lower() and base_slug.lower() in c_slug):
            return c
    if filtered:
        return filtered[0]
    host = re.sub(r"^https?://(?:v\d+\.)?", "https://links.", site_base)
    return f"{host}/{base_slug}/"


def clean_title_and_year(raw_title):
    t = clean_text(raw_title)
    m_yr = re.search(r"\((\d{4})\)", t)
    year = int(m_yr.group(1)) if m_yr else 0
    clean = re.split(
        r"\(\d{4}\)|\b(?:Season\s*\d+|S\d{1,2}(?:-S?\d{1,2})?|480p|540p|576p|720p|1080p|2160p|4K|WEB-DL|WEBRip|BluRay|HDRip)\b",
        t, maxsplit=1, flags=re.I
    )[0]
    clean = re.sub(r"\s+", " ", clean).strip(" -|:")
    return clean or t, year


def is_series_url_or_title(title_str, url_str):
    t = str(title_str or "")
    u = str(url_str or "")
    if re.search(r"/tv-show/|/series/|/season-", u, re.I):
        return True
    if re.search(r"\bSeason\s*\d+\b|\bS\d{1,2}E\d{1,3}\b", t, re.I):
        return True
    return False


def discover_movie_urls(site_base, max_pages=516, delay=0.0):
    seed_targets = [(0, f"{site_base}/"), (0.2, f"{site_base}/movie/"), (0.5, f"{site_base}/movies/")]
    for p in range(2, max_pages + 1):
        seed_targets.append((p, f"{site_base}/page/{p}/"))
        seed_targets.append((p + 0.3, f"{site_base}/movies/page/{p}/"))

    page_results = {}
    escaped_base = re.escape(site_base)

    def fetch_target(order_key, page_url):
        try:
            html_txt = fetch_html(page_url, site_base, retries=2, delay=delay)
            found = re.findall(rf'href=["\']({escaped_base}/movie/[a-z0-9\-]+/?)["\']', html_txt, re.I)
            out, seen = [], set()
            for u in found:
                nu = u.rstrip("/") + "/"
                if nu not in seen and not is_series_url_or_title("", nu):
                    seen.add(nu)
                    out.append(nu)
            return order_key, out
        except Exception:
            return order_key, []

    with ThreadPoolExecutor(max_workers=10) as ex:
        futs = [ex.submit(fetch_target, k, u) for k, u in seed_targets]
        for fut in as_completed(futs):
            k, u_list = fut.result()
            page_results[k] = u_list

    urls, seen = [], set()
    for k in sorted(page_results.keys()):
        for u in page_results[k]:
            if u not in seen:
                seen.add(u)
                urls.append(u)
    print(f"[DISCOVER MOVIES] {len(urls)} URLs (up to {max_pages} pages)")
    return urls


def discover_show_urls(site_base, max_pages=516, delay=0.0):
    seed_targets = [(0, f"{site_base}/series/"), (0.5, f"{site_base}/")]
    for p in range(2, max_pages + 1):
        seed_targets.append((p, f"{site_base}/page/{p}/"))
        seed_targets.append((p + 0.3, f"{site_base}/series/page/{p}/"))

    page_results = {}

    def fetch_target(order_key, page_url):
        try:
            html_txt = fetch_html(page_url, site_base, retries=2, delay=delay)
            found = re.findall(r'href=["\']((?:https?://[^"\']+)?/(?:series|tv-show)/[A-Za-z0-9\-]+/?)["\']', html_txt, re.I)
            out, seen = [], set()
            for raw_u in found:
                full_u = urljoin(site_base + "/", html.unescape(raw_u.strip()))
                nu = re.sub(r"^https?://[^/]+", site_base, full_u).rstrip("/") + "/"
                if nu not in seen:
                    seen.add(nu)
                    out.append(nu)
            return order_key, out
        except Exception:
            return order_key, []

    with ThreadPoolExecutor(max_workers=10) as ex:
        futs = [ex.submit(fetch_target, k, u) for k, u in seed_targets]
        for fut in as_completed(futs):
            k, u_list = fut.result()
            page_results[k] = u_list

    urls, seen = [], set()
    for k in sorted(page_results.keys()):
        for u in page_results[k]:
            if u not in seen:
                seen.add(u)
                urls.append(u)
    print(f"[DISCOVER SHOWS] {len(urls)} URLs (up to {max_pages} pages)")
    return urls


def parse_movie_variants(links_html, clean_name, year, site_base, delay=0.0):
    entries, seen = [], set()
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
        qual = q_m.group(1).upper() if q_m else "1080P"
        if qual == "4K":
            qual = "2160P"
        s_m = re.search(r"([\d.]+)\s*(GB|MB)", chunk, re.I)
        size_str = f"{s_m.group(1)} {s_m.group(2).upper()}" if s_m else ""
        size_gb = parse_size_gb(size_str)
        codec = "AV1" if re.search(r"\bAV1\b", chunk, re.I) else (
            "HEVC" if re.search(r"\b(?:HEVC|x265|H265)\b", chunk, re.I) else (
                "AVC" if re.search(r"\b(?:AVC|x264|H264)\b", chunk, re.I) else "AVC"
            )
        )
        hdr = "DV" if re.search(r"\b(?:DV|DoVi)\b", chunk, re.I) else ("HDR" if re.search(r"\bHDR\b", chunk, re.I) else "")
        entries.append({
            "file_id": fid,
            "qual": qual,
            "codec": f"{hdr} {codec}".strip(),
            "size": size_str,
            "size_gb": size_gb if size_gb is not None else 999999.0,
            "chunk": chunk,
        })

    entries.sort(key=lambda e: e["size_gb"])
    yr_part = f" ({year})" if year else ""
    out = []
    for idx, item in enumerate(entries, start=1):
        fid = item["file_id"]
        fetched_nm = fetch_clean_name(fid, site_base, delay=delay)
        raw_desc = fetched_nm or item.get("chunk", "")
        qual = item["qual"]
        if qual == "2160P":
            ver_label, res, slot = "4K UHD", "2160p", f"variant_4k_{idx}"
        elif qual == "1080P":
            ver_label, res, slot = "1080p", "1080p", f"variant_1080p_{idx}"
        elif qual == "720P":
            ver_label, res, slot = "720p", "720p", f"variant_720p_{idx}"
        else:
            ver_label, res, slot = qual.lower(), qual.lower(), f"variant_{idx}"

        sz = item["size"]
        codec = item["codec"] or "AVC"
        disp = f"{clean_name}{yr_part} [{res}] [{codec}]" + (f" [{sz}].mkv" if sz else ".mkv")
        out.append({
            "source": "gdflix",
            "slot": slot,
            "version": ver_label,
            "resolution": res,
            "codec": codec,
            "size": sz,
            "file_id": fid,
            "display_name": disp,
            "raw_desc": raw_desc,
        })
    return out


def parse_show_episodes(links_html, tmdb_id, clean_name, year, raw_title, site_base, delay=0.0):
    raw_entries, seen_fids = [], set()
    pattern = re.compile(
        r'(?:data-url|href)=["\'](https?://[^"\']*(?:gdlink|gdflix)[^"\']*/file/([A-Za-z0-9?=&_-]+))["\']',
        re.I
    )
    for m in pattern.finditer(links_html):
        fid = m.group(2).strip()
        if not fid or fid in seen_fids:
            continue
        seen_fids.add(fid)
        chunk = clean_text(links_html[max(0, m.start() - 750):min(len(links_html), m.end() + 260)])

        se_m = re.search(r"\bS(\d{1,2})E(\d{1,3})\b", chunk, re.I)
        if not se_m:
            s_only = re.search(r"\bSeason\s*(\d{1,2})\b", chunk, re.I)
            e_only = re.search(r"\b(?:Episode|Ep|E)\s*(\d{1,3})\b", chunk, re.I)
            season_num = int(s_only.group(1)) if s_only else 1
            ep_num = int(e_only.group(1)) if e_only else 0
        else:
            season_num = int(se_m.group(1))
            ep_num = int(se_m.group(2))

        if ep_num <= 0:
            continue

        q_m = re.search(r"\b(480p|540p|576p|720p|1080p|2160p|4K\s*Lite|4K\s*UHD|4K)\b", chunk, re.I)
        q_raw = q_m.group(1).upper() if q_m else "1080P"
        if "LITE" in q_raw:
            base_ver, q_rank = "4K Lite", 3
        elif q_raw in ("2160P", "4K", "4K UHD"):
            base_ver, q_rank = "4K UHD", 4
        elif q_raw == "1080P":
            base_ver, q_rank = "1080p", 2
        elif q_raw == "720P":
            base_ver, q_rank = "720p", 1
        else:
            base_ver, q_rank = q_raw.lower(), 0

        codec_m = re.search(r"\b(AV1|x265|HEVC|H265|x264|AVC|H264)\b", chunk, re.I)
        codec = codec_m.group(1).upper() if codec_m else ""
        if codec == "X264":
            codec = "x264"
        elif codec == "X265":
            codec = "x265"

        hdr_m = re.search(r"\b(DV|DoVi|HDR10\+|HDR10|HDR|SDR)\b", chunk, re.I)
        hdr = hdr_m.group(1).upper() if hdr_m else ""
        version_str = " ".join([p for p in (base_ver, hdr if hdr != "SDR" else "", codec) if p])

        s_m = re.search(r"([\d.]+)\s*(GB|MB)", chunk, re.I)
        size_str = f"{s_m.group(1)} {s_m.group(2).upper()}" if s_m else ""
        size_gb = parse_size_gb(size_str) or 0.0

        fetched_nm = fetch_clean_name(fid, site_base, delay=delay)
        sz_part = f" [{size_str}]" if size_str else ""
        new_nm = fetched_nm or f"{clean_name} ({year}) S{season_num:02d}E{ep_num:02d} [{version_str}]{sz_part}.mkv"

        raw_entries.append({
            "file_id": fid,
            "source": "gdflix",
            "tmdb_id": tmdb_id,
            "season": season_num,
            "episode": ep_num,
            "version": version_str,
            "codec": codec,
            "size": size_str,
            "size_gb": size_gb,
            "q_rank": q_rank,
            "title": f"Episode {ep_num:02d}",
            "new_name": new_nm,
            "plot": raw_title,
            "thumb": "",
            "fanart": "",
        })

    grouped = {}
    for e in raw_entries:
        grouped.setdefault((e["season"], e["episode"]), []).append(e)

    final_episodes = []
    for key in sorted(grouped.keys()):
        items = grouped[key]
        items.sort(key=lambda x: (-x["q_rank"], -x["size_gb"]))
        for item in items:
            item.pop("q_rank", None)
            item.pop("size_gb", None)
            final_episodes.append(item)
    return final_episodes


def collect_one_movie(movie_url, source_name, site_base, delay=0.0):
    m_html = fetch_html(movie_url, site_base, delay=delay)
    h1_m = re.search(r"<h1[^>]*>(.*?)</h1>", m_html, re.I | re.S)
    raw_t = clean_text(h1_m.group(1)) if h1_m else movie_url.rstrip("/").split("/")[-1]
    if is_series_url_or_title(raw_t, movie_url):
        raise ValueError("Skipped series card in movies listing")

    clean_name, year = clean_title_and_year(raw_t)
    m_tmdb = re.search(r"themoviedb\.org/movie/(\d+)", m_html, re.I) or re.search(r'data-tmdb=["\']?(\d+)', m_html, re.I)
    tmdb_id = int(m_tmdb.group(1)) if m_tmdb else 0

    m_imdb = re.search(r"imdb\.com/title/(tt\d+)", m_html, re.I)
    imdb_id = m_imdb.group(1) if m_imdb else ""

    m_lang = re.search(r"LANGUAGE\s*</span>\s*<[^>]+>([A-Za-z]{2,15})", m_html, re.I)
    scraped_lang = m_lang.group(1).strip().lower() if m_lang else ""
    ott_tag = detect_ott_tag(m_html, raw_t)

    links_url = pick_best_links_url(m_html, movie_url, site_base)
    l_html = fetch_html(links_url, site_base, delay=delay)
    variants = parse_movie_variants(l_html, clean_name, year, site_base, delay=delay)

    audio_blob = " ".join([raw_t] + [v.get("raw_desc", "") for v in variants])
    audio_score = audio_priority_score(audio_blob)

    slug = re.sub(r"[^a-z0-9]+", "_", movie_url.rstrip("/").split("/")[-1].lower()).strip("_")
    rec_key = f"{source_name}_mv_{slug}"

    return {
        "id": rec_key,
        "source_site": source_name,
        "kind": "movie",
        "tmdb_id": tmdb_id,
        "imdb_id": imdb_id,
        "ott_tag": ott_tag,
        "audio_score": audio_score,
        "scraped_lang": scraped_lang,
        "clean_name": clean_name,
        "release_name": raw_t,
        "year": year,
        "source_url": movie_url.rstrip("/") + "/",
        "links_url": links_url,
        "collected_ts": int(time.time()),
        "variants": variants,
    }


def collect_one_show(series_url, source_name, site_base, delay=0.0):
    s_html = fetch_html(series_url, site_base, delay=delay)
    h1_m = re.search(r"<h1[^>]*>(.*?)</h1>", s_html, re.I | re.S)
    raw_t = clean_text(h1_m.group(1)) if h1_m else series_url.rstrip("/").split("/")[-1]
    clean_name, year = clean_title_and_year(raw_t)

    m_tmdb = re.search(r"themoviedb\.org/tv/(\d+)", s_html, re.I) or re.search(r'data-tmdb=["\']?(\d+)', s_html, re.I)
    tmdb_id = int(m_tmdb.group(1)) if m_tmdb else 0

    m_imdb = re.search(r"imdb\.com/title/(tt\d+)", s_html, re.I)
    imdb_id = m_imdb.group(1) if m_imdb else ""

    m_lang = re.search(r"LANGUAGE\s*</span>\s*<[^>]+>([A-Za-z]{2,15})", s_html, re.I)
    scraped_lang = m_lang.group(1).strip().lower() if m_lang else ""
    ott_tag = detect_ott_tag(s_html, raw_t)

    links_url = pick_best_links_url(s_html, series_url, site_base)
    l_html = fetch_html(links_url, site_base, delay=delay)
    episodes = parse_show_episodes(l_html, tmdb_id, clean_name, year, raw_t, site_base, delay=delay)

    audio_blob = " ".join([raw_t] + [e.get("new_name", "") for e in episodes[:10]])
    audio_score = audio_priority_score(audio_blob)

    slug = re.sub(r"[^a-z0-9]+", "_", series_url.rstrip("/").split("/")[-1].lower()).strip("_")
    rec_key = f"{source_name}_tv_{slug}"

    return {
        "id": rec_key,
        "source_site": source_name,
        "kind": "show",
        "tmdb_id": tmdb_id,
        "imdb_id": imdb_id,
        "ott_tag": ott_tag,
        "audio_score": audio_score,
        "scraped_lang": scraped_lang,
        "clean_name": clean_name,
        "release_name": raw_t,
        "year": year,
        "source_url": series_url.rstrip("/") + "/",
        "links_url": links_url,
        "collected_ts": int(time.time()),
        "episodes": episodes,
    }


def save_source_file(out_path, source_name, items):
    with SAVE_LOCK:
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        payload = {
            "source": source_name,
            "updated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "total": len(items),
            "items": items,
        }
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
            f.write("\n")


def main():
    t0 = time.time()
    source_name = "tvtoon"
    max_new = 0
    max_pages = 516
    workers = 8
    delay = 0.1

    for arg in sys.argv[1:]:
        if arg.startswith("--source="):
            source_name = arg.split("=", 1)[1].strip().lower()
        elif arg.startswith("--limit="):
            max_new = int(arg.split("=", 1)[1])
        elif arg.startswith("--max-pages="):
            max_pages = max(1, int(arg.split("=", 1)[1]))
        elif arg.startswith("--workers="):
            workers = max(1, int(arg.split("=", 1)[1]))
        elif arg.startswith("--delay="):
            delay = max(0.0, float(arg.split("=", 1)[1]))

    cfg = SOURCES_CFG.get(source_name)
    if not cfg or not cfg.get("base"):
        print(f"[SKIP] Source '{source_name}' has no base URL configured.")
        return

    site_base = cfg["base"]
    out_path = os.path.join(SOURCES_DIR, cfg["file"])

    existing_items = []
    if os.path.exists(out_path):
        try:
            with open(out_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            existing_items = loaded.get("items", []) if isinstance(loaded, dict) else (loaded if isinstance(loaded, list) else [])
        except Exception:
            existing_items = []

    by_url = {}
    for it in existing_items:
        if isinstance(it, dict) and it.get("source_url"):
            by_url[str(it["source_url"]).rstrip("/") + "/"] = it

    added = 0

    m_urls = [u for u in discover_movie_urls(site_base, max_pages=max_pages, delay=delay) if u not in by_url]
    if max_new > 0:
        m_urls = m_urls[:max_new]
    print(f"[{source_name.upper()} MOVIES] Pending: {len(m_urls)} | Pages: {max_pages} | Workers: {workers}")
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(collect_one_movie, u, source_name, site_base, delay): u for u in m_urls}
        for fut in as_completed(futs):
            u = futs[fut]
            try:
                rec = fut.result()
                with SAVE_LOCK:
                    by_url[rec["source_url"]] = rec
                    added += 1
                print(f"[+{added}] {rec['clean_name']} ({rec['year']}) | OTT:{rec['ott_tag']} | AudioScore:{rec['audio_score']}")
            except Exception as e:
                print(f"[MOVIE ERR] {u}: {e}")

    s_urls = [u for u in discover_show_urls(site_base, max_pages=max_pages, delay=delay) if u not in by_url]
    if max_new > 0:
        s_urls = s_urls[:max_new]
    print(f"[{source_name.upper()} SHOWS] Pending: {len(s_urls)} | Pages: {max_pages} | Workers: {workers}")
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(collect_one_show, u, source_name, site_base, delay): u for u in s_urls}
        for fut in as_completed(futs):
            u = futs[fut]
            try:
                rec = fut.result()
                if not rec.get("episodes"):
                    continue
                with SAVE_LOCK:
                    by_url[rec["source_url"]] = rec
                    added += 1
                print(f"[+{added}] {rec['clean_name']} ({rec['year']}) | OTT:{rec['ott_tag']} | Eps:{len(rec['episodes'])}")
            except Exception as e:
                print(f"[SHOW ERR] {u}: {e}")

    final_items = list(by_url.values())
    save_source_file(out_path, source_name, final_items)
    print(f"[{source_name.upper()} DONE] Total={len(final_items)} Added={added} Time={round(time.time() - t0, 2)}s")


if __name__ == "__main__":
    main()
