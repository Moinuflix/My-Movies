# -*- coding: utf-8 -*-
import os, re, sys, json, html, time, socket, ssl, threading, urllib.request
from urllib.parse import urljoin
from concurrent.futures import ThreadPoolExecutor, as_completed

_old_gai = socket.getaddrinfo
socket.getaddrinfo = lambda *a, **k: [r for r in _old_gai(*a, **k) if r[0] == socket.AF_INET]

_ctx = ssl.create_default_context()
_ctx.check_hostname = False
_ctx.verify_mode = ssl.CERT_NONE

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://v1.tamiltvtoons.sbs/"
}
SITE_BASE = "https://v1.tamiltvtoons.sbs"
MIRRORS = ["https://new10.gdflix.io", "https://gdflix.dev"]
TMDB_KEY = os.environ.get("TMDB_KEY", "051ccf72e026820cb53b8b8531b6a2ba")

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
SERIES_DIR = os.path.join(DATA_DIR, "series")
TVSHOWS_DIR = os.path.join(DATA_DIR, "tvshows")
KIDS_DIR = os.path.join(DATA_DIR, "kids")
ANIMES_DIR = os.path.join(DATA_DIR, "animes")

SERIES_OUT = os.path.join(SERIES_DIR, "series.json")
LEGACY_SERIES_OUT = os.path.join(DATA_DIR, "series.json")
SAVE_LOCK = threading.Lock()

LANG_CODES = ("ta", "hi", "te", "ml", "kn", "en", "ja", "ko", "other")

SERIES_LANG_FILES = {code: os.path.join(SERIES_DIR, f"series_{code}.json") for code in LANG_CODES}
TV_LANG_FILES = {code: os.path.join(TVSHOWS_DIR, f"tvshows_{code}.json") for code in LANG_CODES}
KIDS_LANG_FILES = {code: os.path.join(KIDS_DIR, f"kids_{code}.json") for code in LANG_CODES}
ANIMES_LANG_FILES = {code: os.path.join(ANIMES_DIR, f"animes_{code}.json") for code in LANG_CODES}

LANG_ALIASES = {
    "tamil": "ta", "ta": "ta",
    "hindi": "hi", "hi": "hi",
    "telugu": "te", "te": "te",
    "malayalam": "ml", "ml": "ml",
    "kannada": "kn", "kn": "kn",
    "english": "en", "en": "en",
    "japanese": "ja", "ja": "ja",
    "korean": "ko", "ko": "ko",
}

KIDS_KEYWORDS_RE = re.compile(
    r"\b(?:chhota\s*bheem|motu\s*patlu|doraemon|nobita|shinchan|pokemon|ben\s*10|oggy|peppa\s*pig|"
    r"tom\s*(?:and|&)\s*jerry|toy\s*story|cars|frozen|moana|coco|encanto|minions|despicable\s*me|"
    r"kung\s*fu\s*panda|shrek|lion\s*king|ice\s*age|kids|cartoon)\b",
    re.I
)

ANIME_KEYWORDS_RE = re.compile(r"\b(?:anime|anilist|myanimelist|crunchyroll)\b", re.I)


def clean_text(raw):
    s = html.unescape(re.sub(r"<[^>]+>", "", str(raw or "")))
    return re.sub(r"\s+", " ", s).strip()


def clean_gdflix_filename(raw_name):
    s = clean_text(raw_name)
    s = re.sub(r"^@[A-Za-z0-9_.-]+\s*[-–—:]\s*", "", s).strip()
    return s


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


def fetch_clean_name(file_id, delay=0.0):
    fid = str(file_id or "").strip()
    if not fid or "download.php" in fid:
        return ""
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


def detect_lang_code(item):
    raw_lang = str(item.get("orig_lang") or item.get("lang") or "").strip().lower()
    if raw_lang in LANG_ALIASES:
        return LANG_ALIASES[raw_lang]
    blob = f"{item.get('raw_title', '')} {item.get('clean_name', '')}".lower()
    for k, code in LANG_ALIASES.items():
        if len(k) > 2 and re.search(rf"\b{re.escape(k)}\b", blob):
            return code
    return "other"


def classify_show_bucket(item):
    genres = {str(g).strip().lower() for g in (item.get("genres") or []) if g}
    orig_lang = str(item.get("orig_lang") or "").strip().lower()
    blob = f"{item.get('clean_name', '')} {item.get('raw_title', '')}".lower()
    cat = str(item.get("cat") or "").strip().upper()

    if item.get("is_kids") is True or cat == "KIDS" or "kids" in genres or KIDS_KEYWORDS_RE.search(blob):
        return "kids"

    if cat == "ANIME" or "anime" in genres or ANIME_KEYWORDS_RE.search(blob) or (orig_lang == "ja" and "animation" in genres):
        return "animes"

    if cat in ("TV", "TVSHOW", "TV SHOW") or any(g in genres for g in ("reality", "talk", "news", "soap")):
        return "tvshows"

    if re.search(r"\b(master chef|bigg boss|podcast)\b", blob):
        return "tvshows"

    return "series"


def clean_series_title(raw_title):
    t = clean_text(raw_title)
    m_yr = re.search(r"\((\d{4})\)", t)
    year = int(m_yr.group(1)) if m_yr else 0
    clean = re.split(
        r"\(\d{4}\)|\b(?:Season\s*\d+|S\d{1,2}(?:-S?\d{1,2})?|480p|540p|576p|720p|1080p|2160p|4K|WEB-DL|WEBRip)\b",
        t, maxsplit=1, flags=re.I
    )[0]
    clean = re.sub(r"\s+", " ", clean).strip(" -|:")
    return clean or t, year


def pick_best_links_url(page_html, page_url):
    slug = page_url.rstrip("/").split("/")[-1]
    base_slug = re.sub(r"-in-(?:hindi|tamil|telugu|malayalam|kannada|english)(?:-\d+)?$", "", slug, flags=re.I)
    candidates = []
    for m in re.finditer(r'<a[^>]*class=["\'][^"\']*plasma-btn[^"\']*["\'][^>]*href=["\'](https?://links\.tamiltvtoons\.[^"\']+)["\']', page_html, re.I):
        candidates.append(html.unescape(m.group(1).strip()))
    for m in re.finditer(r'href=["\'](https?://links\.tamiltvtoons\.[^"\']+)["\']', page_html, re.I):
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


def format_version_label(chunk):
    q_m = re.search(r"\b(480p|540p|576p|720p|1080p|2160p|4K\s*Lite|4K\s*UHD|4K)\b", chunk, re.I)
    q_raw = q_m.group(1).upper() if q_m else "1080P"
    if "LITE" in q_raw:
        base_ver = "4K Lite"
        q_rank = 3
    elif q_raw in ("2160P", "4K", "4K UHD"):
        base_ver = "4K UHD"
        q_rank = 4
    elif q_raw == "1080P":
        base_ver = "1080p"
        q_rank = 2
    elif q_raw == "720P":
        base_ver = "720p"
        q_rank = 1
    else:
        base_ver = q_raw.lower()
        q_rank = 0

    codec_m = re.search(r"\b(AV1|x265|HEVC|H265|x264|AVC|H264)\b", chunk, re.I)
    codec = codec_m.group(1).upper() if codec_m else ""
    if codec == "X264":
        codec = "x264"
    elif codec == "X265":
        codec = "x265"

    hdr_m = re.search(r"\b(DV|DoVi|HDR10\+|HDR10|HDR|SDR)\b", chunk, re.I)
    hdr = hdr_m.group(1).upper() if hdr_m else ""

    parts = [base_ver]
    if hdr and hdr != "SDR":
        parts.append(hdr)
    if codec:
        parts.append(codec)
    return " ".join(parts), q_rank, codec


def parse_episode_entries(links_html, tmdb_id, clean_name, year, raw_title, ep_meta_map, show_poster, show_fanart):
    raw_entries = []
    seen_fids = set()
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

        version_str, q_rank, codec = format_version_label(chunk)

        s_m = re.search(r"([\d.]+)\s*(GB|MB)", chunk, re.I)
        size_str = f"{s_m.group(1)} {s_m.group(2).upper()}" if s_m else ""
        size_gb = parse_size_gb(size_str) or 0.0

        ep_info = ep_meta_map.get((season_num, ep_num), {})
        ep_title = ep_info.get("title") or f"Episode {ep_num:02d}"
        ep_thumb = ep_info.get("thumb") or show_poster
        ep_fanart = ep_info.get("fanart") or show_fanart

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
            "title": ep_title,
            "new_name": "",
            "plot": raw_title,
            "thumb": ep_thumb,
            "fanart": ep_fanart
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


def enrich_tv_metadata(tmdb_id):
    meta = {"episodes_map": {}}
    if not tmdb_id or not TMDB_KEY:
        return meta
    d = fetch_json(f"https://api.themoviedb.org/3/tv/{tmdb_id}?api_key={TMDB_KEY}")
    if not isinstance(d, dict) or not d.get("id"):
        return meta

    if d.get("name"):
        meta["clean_name"] = clean_text(d["name"])
        meta["title"] = meta["clean_name"]
    if d.get("first_air_date") and len(d["first_air_date"]) >= 4:
        meta["year"] = int(d["first_air_date"][:4])
    if d.get("original_language"):
        meta["orig_lang"] = d["original_language"].lower()
    if d.get("genres"):
        meta["genres"] = [g["name"] for g in d["genres"] if g.get("name")]
    if d.get("overview"):
        meta["plot"] = clean_text(d["overview"])
    if d.get("poster_path"):
        meta["poster"] = f"https://image.tmdb.org/t/p/original{d['poster_path']}"
        meta["poster_source"] = "TMDb TV"
    if d.get("backdrop_path"):
        meta["fanart"] = f"https://image.tmdb.org/t/p/original{d['backdrop_path']}"
        meta["fanart_source"] = "TMDb TV"

    ext = fetch_json(f"https://api.themoviedb.org/3/tv/{tmdb_id}/external_ids?api_key={TMDB_KEY}")
    if isinstance(ext, dict) and ext.get("imdb_id"):
        meta["imdb_id"] = ext["imdb_id"]

    for s in (d.get("seasons") or []):
        s_num = int(s.get("season_number") or 0)
        if s_num <= 0:
            continue
        sd = fetch_json(f"https://api.themoviedb.org/3/tv/{tmdb_id}/season/{s_num}?api_key={TMDB_KEY}")
        for ep in (sd.get("episodes") or []):
            e_num = int(ep.get("episode_number") or 0)
            if e_num <= 0:
                continue
            still = f"https://image.tmdb.org/t/p/original{ep['still_path']}" if ep.get("still_path") else ""
            meta["episodes_map"][(s_num, e_num)] = {
                "title": clean_text(ep.get("name")) or f"Episode {e_num:02d}",
                "thumb": still,
                "fanart": still
            }
    return meta


def discover_series_urls(max_pages=40, delay=0.0):
    seed_targets = [
        (0, f"{SITE_BASE}/series/"),
        (0.5, f"{SITE_BASE}/"),
    ]
    for p in range(2, max_pages + 1):
        seed_targets.append((p, f"{SITE_BASE}/series/page/{p}/"))

    page_results = {}

    def fetch_target(order_key, page_url):
        try:
            html_txt = fetch_html(page_url, retries=2, delay=delay)
            found = re.findall(r'href=["\']((?:https?://[^"\']*tamiltvtoons[^"\']*)?/(?:series|tv-show)/[A-Za-z0-9\-]+/?)["\']', html_txt, re.I)
            out = []
            seen = set()
            for raw_u in found:
                full_u = urljoin(SITE_BASE + "/", html.unescape(raw_u.strip()))
                nu = re.sub(r"^https?://[^/]+", SITE_BASE, full_u).rstrip("/") + "/"
                if nu not in seen:
                    seen.add(nu)
                    out.append(nu)
            return order_key, out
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
    print(f"[DISCOVERED] {len(urls)} unique series/TV URLs across /series/ & /")
    return urls


def process_one(series_url, delay=0.0):
    s_html = fetch_html(series_url, delay=delay)
    h1_m = re.search(r"<h1[^>]*>(.*?)</h1>", s_html, re.I | re.S)
    raw_t = clean_text(h1_m.group(1)) if h1_m else series_url.rstrip("/").split("/")[-1]
    clean_name, year = clean_series_title(raw_t)

    m_tmdb = re.search(r"themoviedb\.org/tv/(\d+)", s_html, re.I) or re.search(r'data-tmdb=["\']?(\d+)', s_html, re.I)
    tmdb_id = int(m_tmdb.group(1)) if m_tmdb else 0

    meta = enrich_tv_metadata(tmdb_id)
    ep_meta_map = meta.pop("episodes_map", {})
    clean_name = meta.get("clean_name") or clean_name
    year = meta.get("year") or year
    show_poster = meta.get("poster", "")
    show_fanart = meta.get("fanart", "")

    links_url = pick_best_links_url(s_html, series_url)
    l_html = fetch_html(links_url, delay=delay)
    episodes = parse_episode_entries(l_html, tmdb_id, clean_name, year, raw_t, ep_meta_map, show_poster, show_fanart)

    for ep in episodes:
        fetched_nm = fetch_clean_name(ep["file_id"], delay=delay)
        if fetched_nm:
            ep["new_name"] = fetched_nm
        else:
            sz_part = f" [{ep['size']}]" if ep.get("size") else ""
            ep["new_name"] = f"{clean_name} ({year}) S{ep['season']:02d}E{ep['episode']:02d} [{ep['version']}]{sz_part}.mkv"

    slug = re.sub(r"[^a-z0-9]+", "_", clean_name.lower()).strip("_")
    sid = f"tmdb_{tmdb_id}" if tmdb_id else f"gd_{slug}_{year}"

    rec = {
        "id": sid,
        "tmdb_id": tmdb_id,
        "cat": "SERIES",
        "media_type": "episode",
        "is_kids": False,
        "clean_name": clean_name,
        "title": clean_name,
        "raw_title": raw_t,
        "year": year,
        "orig_lang": meta.get("orig_lang", ""),
        "genres": meta.get("genres", []),
        "plot": meta.get("plot", raw_t),
        "poster": show_poster,
        "fanart": show_fanart,
        "series_url": series_url,
        "links_url": links_url,
        "episodes": episodes,
    }
    if meta.get("imdb_id"):
        rec["imdb_id"] = meta["imdb_id"]
    if meta.get("poster_source"):
        rec["poster_source"] = meta["poster_source"]
    if meta.get("fanart_source"):
        rec["fanart_source"] = meta["fanart_source"]

    bucket = classify_show_bucket(rec)
    if bucket == "kids":
        rec["cat"] = "KIDS"
        rec["is_kids"] = True
    elif bucket == "animes":
        rec["cat"] = "ANIME"
    elif bucket == "tvshows":
        rec["cat"] = "TVSHOW"
    return rec


def clean_episodes_list(eps):
    out = []
    for ep in (eps or []):
        if not isinstance(ep, dict):
            continue
        nep = dict(ep)
        if nep.get("new_name"):
            nep["new_name"] = clean_gdflix_filename(nep["new_name"])
        out.append(nep)
    return out


def dump_compact_episodes(items):
    lines = ["["]
    for i, item in enumerate(items):
        item_copy = dict(item)
        eps = item_copy.pop("episodes", [])
        body = json.dumps(item_copy, ensure_ascii=False, indent=2)
        closing_idx = body.rfind("}")
        if closing_idx != -1:
            prefix = body[:closing_idx].rstrip()
            if not prefix.endswith("{"):
                prefix += ","
            ep_lines = []
            for ei, ep in enumerate(eps):
                ep_one_line = json.dumps(ep, ensure_ascii=False, separators=(",", ": "))
                comma = "," if ei < len(eps) - 1 else ""
                ep_lines.append(f"    {ep_one_line}{comma}")
            ep_block = '  "episodes": [\n' + "\n".join(ep_lines) + "\n  ]"
            entry_str = f"{prefix}\n{ep_block}\n}}"
        else:
            entry_str = json.dumps(item, ensure_ascii=False, indent=2)
        if i < len(items) - 1:
            entry_str += ","
        lines.append(entry_str)
    lines.append("]")
    return "\n".join(lines) + "\n"


def write_split_outputs(all_items):
    os.makedirs(SERIES_DIR, exist_ok=True)
    os.makedirs(TVSHOWS_DIR, exist_ok=True)
    os.makedirs(KIDS_DIR, exist_ok=True)
    os.makedirs(ANIMES_DIR, exist_ok=True)

    with open(SERIES_OUT, "w", encoding="utf-8") as f:
        f.write(dump_compact_episodes(all_items))

    buckets_by_folder = {
        "series": {k: [] for k in SERIES_LANG_FILES},
        "tvshows": {k: [] for k in TV_LANG_FILES},
        "kids": {k: [] for k in KIDS_LANG_FILES},
        "animes": {k: [] for k in ANIMES_LANG_FILES},
    }

    for item in all_items:
        lang_code = detect_lang_code(item)
        bucket = classify_show_bucket(item)
        rec = dict(item)
        rec.setdefault("media_type", "episode")
        if bucket == "kids":
            rec["cat"] = "KIDS"
            rec["is_kids"] = True
        elif bucket == "animes":
            rec["cat"] = "ANIME"
        elif bucket == "tvshows":
            rec["cat"] = "TVSHOW"
        buckets_by_folder[bucket][lang_code].append(rec)

    file_maps = {
        "series": SERIES_LANG_FILES,
        "tvshows": TV_LANG_FILES,
        "kids": KIDS_LANG_FILES,
        "animes": ANIMES_LANG_FILES,
    }

    for folder_name, fmap in file_maps.items():
        for code, path in fmap.items():
            with open(path, "w", encoding="utf-8") as f:
                f.write(dump_compact_episodes(buckets_by_folder[folder_name][code]))
            print(f"[SPLIT_{folder_name.upper()}] data/{folder_name}/{os.path.basename(path)}: {len(buckets_by_folder[folder_name][code])} items")


def main():
    t_start = time.time()
    max_new = 0
    workers = 8
    delay = 0.2
    for arg in sys.argv[1:]:
        if arg.startswith("--limit="):
            max_new = int(arg.split("=", 1)[1])
        elif arg.startswith("--workers="):
            workers = max(1, int(arg.split("=", 1)[1]))
        elif arg.startswith("--delay="):
            delay = max(0.0, float(arg.split("=", 1)[1]))

    existing = []
    source_existing = SERIES_OUT if os.path.exists(SERIES_OUT) else LEGACY_SERIES_OUT
    if os.path.exists(source_existing):
        with open(source_existing, "r", encoding="utf-8") as f:
            existing = json.load(f)

    by_id = {}
    known_urls = set()
    for item in existing:
        if isinstance(item, dict) and item.get("id"):
            clean_it = dict(item)
            clean_it["episodes"] = clean_episodes_list(clean_it.get("episodes"))
            by_id[clean_it["id"]] = clean_it
            if clean_it.get("series_url"):
                known_urls.add(clean_it["series_url"].rstrip("/") + "/")

    all_urls = discover_series_urls(max_pages=40, delay=delay)
    pending_urls = [u for u in all_urls if u not in known_urls]
    if max_new > 0:
        pending_urls = pending_urls[:max_new]

    print(f"[START] Already saved: {len(by_id)} | Pending: {len(pending_urls)} | Workers: {workers}")
    added = 0
    done_cnt = 0

    with ThreadPoolExecutor(max_workers=workers) as ex:
        fut_map = {ex.submit(process_one, u, delay): u for u in pending_urls}
        for fut in as_completed(fut_map):
            u = fut_map[fut]
            done_cnt += 1
            try:
                rec = fut.result()
                if not rec.get("episodes"):
                    print(f"[{done_cnt}/{len(pending_urls)}] [SKIP_EMPTY] {u}")
                    continue
                with SAVE_LOCK:
                    by_id = {rec["id"]: rec, **{k: v for k, v in by_id.items() if k != rec["id"]}}
                    added += 1
                print(f"[{done_cnt}/{len(pending_urls)}] [SAVED #{added}] {rec['clean_name']} ({rec['year']}) | Eps: {len(rec['episodes'])}")
            except Exception as e:
                print(f"[{done_cnt}/{len(pending_urls)}] [ERR] {u}: {e}")

    write_split_outputs(list(by_id.values()))
    elapsed = round(time.time() - t_start, 2)
    print(f"Done in {elapsed}s. Total shows: {len(by_id)}, Added this run: {added}")


if __name__ == "__main__":
    main()
