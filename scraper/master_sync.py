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
FANART_KEY = os.environ.get("FANART_KEY", "b207628faa5a1fc82f7dc07575c224f7")

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
SPOTLIGHT_FILE = os.path.join(DATA_DIR, "spotlight.json")

MOVIES_DIR = os.path.join(DATA_DIR, "movies")
SERIES_DIR = os.path.join(DATA_DIR, "series")
TVSHOWS_DIR = os.path.join(DATA_DIR, "tvshows")
KIDS_DIR = os.path.join(DATA_DIR, "kids")
ANIMES_DIR = os.path.join(DATA_DIR, "animes")

SAVE_LOCK = threading.Lock()
_TMDB_MOVIE_CACHE = {}
_TMDB_TV_CACHE = {}

LANG_CODES = ("ta", "hi", "te", "ml", "kn", "en", "ja", "ko", "other")

LANG_LABELS = {
    "ta": "Tamil",
    "hi": "Hindi",
    "te": "Telugu",
    "ml": "Malayalam",
    "kn": "Kannada",
    "en": "English",
    "ja": "Japanese",
    "ko": "Korean",
}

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
TVSHOW_KEYWORDS_RE = re.compile(r"\b(?:master\s*chef|bigg\s*boss|podcast)\b", re.I)


def clean_text(raw):
    s = html.unescape(re.sub(r"<[^>]+>", "", str(raw or "")))
    return re.sub(r"\s+", " ", s).strip()


def clean_str(val):
    return clean_text(val)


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


def norm_lang_code(raw_lang, fallback_blob=""):
    s = str(raw_lang or "").strip().lower()
    if s in LANG_ALIASES:
        return LANG_ALIASES[s]
    if fallback_blob:
        blob = str(fallback_blob).lower()
        for k, code in LANG_ALIASES.items():
            if len(k) > 2 and re.search(rf"\b{re.escape(k)}\b", blob):
                return code
    return "other"


def load_existing_shard_items(folder_dir, prefix):
    items_by_id = {}
    if not os.path.isdir(folder_dir):
        return []
    for code in LANG_CODES:
        fpath = os.path.join(folder_dir, f"{prefix}_{code}.json")
        if not os.path.exists(fpath):
            continue
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                arr = json.load(f)
            if isinstance(arr, list):
                for row in arr:
                    if isinstance(row, dict) and row.get("id"):
                        items_by_id[str(row["id"])] = row
        except Exception:
            pass
    return list(items_by_id.values())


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


def parse_langs_from_text(text, default_lang=""):
    txt = str(text or "")
    m = re.search(r"\[([^\]]+)\]", txt)
    target = m.group(1) if m else txt
    found = []
    patterns = [
        (r"\b(?:Tam|Tamil)\b", "Tamil"),
        (r"\b(?:Hin|Hindi)\b", "Hindi"),
        (r"\b(?:Tel|Telugu)\b", "Telugu"),
        (r"\b(?:Mal|Malayalam)\b", "Malayalam"),
        (r"\b(?:Kan|Kannada)\b", "Kannada"),
        (r"\b(?:Eng|English)\b", "English"),
        (r"\b(?:Kor|Korean)\b", "Korean"),
        (r"\b(?:Jap|Japanese)\b", "Japanese"),
    ]
    for pat, label in patterns:
        if re.search(pat, target, re.I) and label not in found:
            found.append(label)
    if not found and default_lang:
        lbl = LANG_LABELS.get(norm_lang_code(default_lang))
        if lbl:
            found.append(lbl)
    return found


def parse_audio_info(text):
    s = str(text or "")
    tags = []

    is_atmos = bool(re.search(r"\bAtmos\b", s, re.I))
    m_ch = re.search(r"\b(7\.1|5\.1|2\.0)\b", s)
    ch = m_ch.group(1) if m_ch else ""

    codec = ""
    if re.search(r"\b(?:DDP|DD\+|E-AC-3)\b", s, re.I):
        codec = "E-AC-3"
    elif re.search(r"\bTrueHD\b", s, re.I):
        codec = "TrueHD"
    elif re.search(r"\bDTS-HD\s*MA\b", s, re.I):
        codec = "DTS-HD MA"
    elif re.search(r"\b(?:DD|AC3|AC-3)\b", s, re.I):
        codec = "AC-3"
    elif re.search(r"\bAAC\b", s, re.I):
        codec = "AAC"

    m_br = re.search(r"(\d{2,4})\s*Kbps", s, re.I)
    bitrate = int(m_br.group(1)) if m_br else None

    for t in (ch, codec, "Atmos" if is_atmos else ""):
        if t and t not in tags:
            tags.append(t)

    audio_item = {}
    if codec:
        audio_item["codec"] = codec
    if ch:
        audio_item["channels"] = ch
    if is_atmos:
        audio_item["format"] = "Atmos"
    if bitrate:
        audio_item["bitrate_kbps"] = bitrate

    return tags, ([audio_item] if audio_item else [])


def build_full_kodi_title(clean_name, release_name, year, qualities, audio_tags, avail_langs):
    yr_part = f" ({year})" if year else ""
    base_full = release_name if (release_name and release_name.lower() != clean_name.lower()) else f"{clean_name}{yr_part}"
    if year and str(year) not in base_full:
        base_full = f"{base_full} ({year})"
    parts = [base_full]
    if qualities:
        parts.append(" · ".join(qualities))
    if audio_tags:
        parts.append(" · ".join(audio_tags))
    if avail_langs:
        parts.append(" + ".join(avail_langs))
    return " • ".join(parts)


def classify_movie_bucket(clean_name, release_name, orig_lang, genres):
    g_set = {str(g).strip().lower() for g in (genres or []) if g}
    blob = f"{clean_name} {release_name}".lower()
    if KIDS_KEYWORDS_RE.search(blob) or ("animation" in g_set and "family" in g_set and orig_lang != "ja"):
        return "kids"
    if ANIME_KEYWORDS_RE.search(blob) or (orig_lang == "ja" and "animation" in g_set):
        return "animes"
    return "movies"


def classify_show_bucket(clean_name, raw_title, orig_lang, genres, is_kids=False, cat=""):
    g_set = {str(g).strip().lower() for g in (genres or []) if g}
    blob = f"{clean_name} {raw_title}".lower()
    c_up = str(cat or "").strip().upper()
    if is_kids or c_up == "KIDS" or "kids" in g_set or KIDS_KEYWORDS_RE.search(blob):
        return "kids"
    if c_up == "ANIME" or "anime" in g_set or ANIME_KEYWORDS_RE.search(blob) or (orig_lang == "ja" and "animation" in g_set):
        return "animes"
    if c_up in ("TV", "TVSHOW", "TV SHOW") or any(g in g_set for g in ("reality", "talk", "news", "soap")) or TVSHOW_KEYWORDS_RE.search(blob):
        return "tvshows"
    return "series"


def fetch_tmdb_movie_full(tmdb_id):
    tid = int(tmdb_id or 0)
    if not tid or not TMDB_KEY:
        return {}
    if tid in _TMDB_MOVIE_CACHE:
        return _TMDB_MOVIE_CACHE[tid]
    d = fetch_json(f"https://api.themoviedb.org/3/movie/{tid}?api_key={TMDB_KEY}")
    res = d if (isinstance(d, dict) and d.get("id")) else {}
    _TMDB_MOVIE_CACHE[tid] = res
    return res


def enrich_movie_fanart(tmdb_id, imdb_id):
    out = {}
    lookup_id = imdb_id or (str(tmdb_id) if tmdb_id else "")
    if lookup_id and FANART_KEY:
        fd = fetch_json(f"https://webservice.fanart.tv/v3/movies/{lookup_id}?api_key={FANART_KEY}")
        if isinstance(fd, dict):
            logos = fd.get("hdmovielogo") or fd.get("movielogo") or []
            if isinstance(logos, list) and logos:
                best = sorted(logos, key=lambda x: int(x.get("likes") or 0), reverse=True)[0]
                if best.get("url"):
                    out["clearlogo"] = best["url"]
    return out


def clean_movie_title(raw_title):
    t = clean_text(raw_title)
    m_yr = re.search(r"\((\d{4})\)", t)
    year = int(m_yr.group(1)) if m_yr else 0
    clean = re.split(
        r"\(\d{4}\)|\b(?:480p|720p|1080p|2160p|4K|WEB-DL|WEBRip|BluRay|HDRip)\b",
        t, maxsplit=1, flags=re.I
    )[0]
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


def parse_movie_entries(links_html):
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
        full_codec = f"{hdr} {codec}".strip()
        entries.append({
            "file_id": fid,
            "qual": qual,
            "codec": full_codec,
            "size": size_str,
            "size_gb": size_gb if size_gb is not None else 999999.0,
            "chunk": chunk
        })
    return entries


def build_movie_versions(entries, clean_name, year, fallback_lang, delay=0.0):
    sorted_entries = sorted(entries, key=lambda e: e["size_gb"])
    versions = []
    seen_fids = set()
    yr_part = f" ({year})" if year else ""

    for idx, item in enumerate(sorted_entries, start=1):
        fid = item["file_id"]
        if not fid or fid in seen_fids:
            continue
        seen_fids.add(fid)

        fetched_nm = fetch_clean_name(fid, delay=delay)
        raw_desc = fetched_nm or item.get("chunk", "")

        qual = item["qual"]
        if qual == "2160P":
            ver_label = "4K UHD"
            res = "2160p"
            slot = f"variant_4k_{idx}"
        elif qual == "1080P":
            ver_label = "1080p"
            res = "1080p"
            slot = f"variant_1080p_{idx}"
        elif qual == "720P":
            ver_label = "720p"
            res = "720p"
            slot = f"variant_720p_{idx}"
        else:
            ver_label = qual.lower()
            res = qual.lower()
            slot = f"variant_{idx}"

        sz = item["size"]
        codec = item["codec"] or "AVC"
        disp = f"{clean_name}{yr_part} [{res}] [{codec}]" + (f" [{sz}].mkv" if sz else ".mkv")
        langs = parse_langs_from_text(raw_desc, default_lang=fallback_lang)
        _, audio_list = parse_audio_info(raw_desc)

        v_obj = {
            "source": "gdflix",
            "slot": slot,
            "version": ver_label,
            "resolution": res,
            "codec": codec,
            "size": sz,
            "file_id": fid,
            "display_name": disp,
            "available_languages": langs,
            "_raw_desc": raw_desc,
        }
        if audio_list:
            v_obj["audio"] = audio_list
        versions.append(v_obj)
    return versions


def discover_movie_urls(max_pages=60, delay=0.0):
    seed_targets = [(0, f"{SITE_BASE}/movie/"), (0.5, f"{SITE_BASE}/movies/")]
    for p in range(2, max_pages + 1):
        seed_targets.append((p, f"{SITE_BASE}/movies/page/{p}/"))
        if p <= 10:
            seed_targets.append((p + 0.2, f"{SITE_BASE}/movie/page/{p}/"))

    page_results = {}

    def fetch_target(order_key, page_url):
        try:
            html_txt = fetch_html(page_url, retries=2, delay=delay)
            found = re.findall(r'href=["\'](https?://v1\.tamiltvtoons\.sbs/movie/[a-z0-9\-]+/?)["\']', html_txt, re.I)
            out = []
            seen = set()
            for u in found:
                nu = u.rstrip("/") + "/"
                if nu not in seen and not is_series_title_or_url("", nu):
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
    print(f"[DISCOVERED MOVIES] {len(urls)} unique URLs")
    return urls


def process_one_movie(movie_url, seq_num, delay=0.0):
    m_html = fetch_html(movie_url, delay=delay)
    h1_m = re.search(r"<h1[^>]*>(.*?)</h1>", m_html, re.I | re.S)
    raw_t = clean_text(h1_m.group(1)) if h1_m else movie_url.rstrip("/").split("/")[-1]
    if is_series_title_or_url(raw_t, movie_url):
        raise ValueError("Skipped series card in movies listing")

    clean_name, year = clean_movie_title(raw_t)
    m_tmdb = re.search(r"themoviedb\.org/movie/(\d+)", m_html, re.I) or re.search(r'data-tmdb=["\']?(\d+)', m_html, re.I)
    tmdb_id = int(m_tmdb.group(1)) if m_tmdb else 0

    m_imdb = re.search(r"imdb\.com/title/(tt\d+)", m_html, re.I)
    imdb_id = m_imdb.group(1) if m_imdb else ""

    m_lang = re.search(r"LANGUAGE\s*</span>\s*<[^>]+>([A-Za-z]{2,15})", m_html, re.I)
    scraped_lang = m_lang.group(1).strip().lower() if m_lang else "ta"

    tdoc = fetch_tmdb_movie_full(tmdb_id)
    if tdoc.get("title"):
        clean_name = clean_text(tdoc["title"])
    if not year and tdoc.get("release_date"):
        year = int(str(tdoc["release_date"])[:4] or 0)
    if not imdb_id and tdoc.get("imdb_id"):
        imdb_id = clean_text(tdoc["imdb_id"])

    orig_lang = norm_lang_code(tdoc.get("original_language") or scraped_lang, fallback_blob=raw_t)
    genres = [g["name"] for g in (tdoc.get("genres") or []) if g.get("name")]
    bucket = classify_movie_bucket(clean_name, raw_t, orig_lang, genres)

    links_url = pick_best_links_url(m_html, movie_url)
    l_html = fetch_html(links_url, delay=delay)
    entries = parse_movie_entries(l_html)
    raw_versions = build_movie_versions(entries, clean_name, year, fallback_lang=scraped_lang, delay=delay)

    qualities = []
    audio_tags = []
    avail_langs = []
    clean_versions = []

    for vv in raw_versions:
        raw_desc = vv.pop("_raw_desc", "")
        q = vv.get("version")
        if q and q not in qualities:
            qualities.append(q)
        v_tags, _ = parse_audio_info(raw_desc + " " + vv.get("display_name", ""))
        for t in v_tags:
            if t not in audio_tags:
                audio_tags.append(t)
        for lg in (vv.get("available_languages") or []):
            if lg not in avail_langs:
                avail_langs.append(lg)
        clean_versions.append(vv)

    kodi_title = build_full_kodi_title(clean_name, raw_t, year, qualities, audio_tags, avail_langs)
    poster = clean_str((f"https://image.tmdb.org/t/p/original{tdoc['poster_path']}" if tdoc.get("poster_path") else ""))
    fanart = clean_str((f"https://image.tmdb.org/t/p/original{tdoc['backdrop_path']}" if tdoc.get("backdrop_path") else ""))
    plot = clean_str(tdoc.get("overview") or raw_t)
    fanart_extra = enrich_movie_fanart(tmdb_id, imdb_id)

    prefix_id = {"movies": "mv", "kids": "kd", "animes": "an"}.get(bucket, "mv")
    rec = {
        "id": f"{prefix_id}-{seq_num:04d}",
        "tmdb_id": tmdb_id,
        "imdb_id": imdb_id,
        "cat": "KIDS" if bucket == "kids" else ("ANIME" if bucket == "animes" else "MOVIE"),
        "media_type": "movie",
        "is_kids": bucket == "kids",
        "clean_name": clean_name,
        "release_name": raw_t,
        "year": year,
        "orig_lang": orig_lang,
        "qualities": qualities,
        "audio_tags": audio_tags,
        "available_languages": avail_langs,
        "kodi_title": kodi_title,
        "plot": plot,
        "poster": poster,
        "fanart": fanart,
        "source_url": movie_url,
        "versions": clean_versions,
    }
    if fanart_extra.get("clearlogo"):
        rec["clearlogo"] = fanart_extra["clearlogo"]
    return bucket, rec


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


def format_episode_version(chunk):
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

        version_str, q_rank, codec = format_episode_version(chunk)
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
    tid = int(tmdb_id or 0)
    meta = {"episodes_map": {}}
    if not tid or not TMDB_KEY:
        return meta
    if tid in _TMDB_TV_CACHE:
        cached = _TMDB_TV_CACHE[tid]
        return {k: (dict(v) if isinstance(v, dict) else v) for k, v in cached.items()}

    d = fetch_json(f"https://api.themoviedb.org/3/tv/{tid}?api_key={TMDB_KEY}")
    if not isinstance(d, dict) or not d.get("id"):
        _TMDB_TV_CACHE[tid] = meta
        return {"episodes_map": {}}

    if d.get("name"):
        meta["clean_name"] = clean_text(d["name"])
    if d.get("first_air_date") and len(d["first_air_date"]) >= 4:
        meta["year"] = int(d["first_air_date"][:4])
    if d.get("original_language"):
        meta["orig_lang"] = str(d["original_language"]).lower()
    if d.get("genres"):
        meta["genres"] = [g["name"] for g in d["genres"] if g.get("name")]
    if d.get("overview"):
        meta["plot"] = clean_text(d["overview"])
    if d.get("poster_path"):
        meta["poster"] = f"https://image.tmdb.org/t/p/original{d['poster_path']}"
    if d.get("backdrop_path"):
        meta["fanart"] = f"https://image.tmdb.org/t/p/original{d['backdrop_path']}"

    ext = fetch_json(f"https://api.themoviedb.org/3/tv/{tid}/external_ids?api_key={TMDB_KEY}")
    if isinstance(ext, dict) and ext.get("imdb_id"):
        meta["imdb_id"] = ext["imdb_id"]

    for s in (d.get("seasons") or []):
        s_num = int(s.get("season_number") or 0)
        if s_num <= 0:
            continue
        sd = fetch_json(f"https://api.themoviedb.org/3/tv/{tid}/season/{s_num}?api_key={TMDB_KEY}")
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

    _TMDB_TV_CACHE[tid] = {k: (dict(v) if isinstance(v, dict) else v) for k, v in meta.items()}
    return meta


def discover_series_urls(max_pages=40, delay=0.0):
    seed_targets = [(0, f"{SITE_BASE}/series/"), (0.5, f"{SITE_BASE}/")]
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
    print(f"[DISCOVERED SHOWS] {len(urls)} unique URLs")
    return urls


def process_one_show(series_url, seq_num, delay=0.0):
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
    orig_lang = norm_lang_code(meta.get("orig_lang"), fallback_blob=raw_t)
    genres = meta.get("genres", [])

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

    bucket = classify_show_bucket(clean_name, raw_t, orig_lang, genres)
    prefix_id = {"kids": "kd", "animes": "an", "tvshows": "tv", "series": "sr"}.get(bucket, "sr")
    ep_quals = []
    for e in episodes:
        ev = e.get("version")
        if ev and ev not in ep_quals:
            ep_quals.append(ev)

    rec = {
        "id": f"{prefix_id}-{seq_num:04d}",
        "tmdb_id": tmdb_id,
        "imdb_id": clean_str(meta.get("imdb_id") or ""),
        "cat": "KIDS" if bucket == "kids" else ("ANIME" if bucket == "animes" else ("TVSHOW" if bucket == "tvshows" else "SERIES")),
        "media_type": "episode",
        "is_kids": bucket == "kids",
        "clean_name": clean_name,
        "release_name": raw_t,
        "year": year,
        "orig_lang": orig_lang,
        "qualities": ep_quals,
        "kodi_title": f"{clean_name} ({year}) • {len(episodes)} Episodes" if year else f"{clean_name} • {len(episodes)} Episodes",
        "plot": meta.get("plot", raw_t),
        "poster": show_poster,
        "fanart": show_fanart,
        "source_url": series_url,
        "episodes": episodes,
    }
    return bucket, rec


def dump_compact_children(items, child_key):
    lines = ["["]
    for i, item in enumerate(items):
        item_copy = dict(item)
        children = item_copy.pop(child_key, [])
        body = json.dumps(item_copy, ensure_ascii=False, indent=2)
        closing_idx = body.rfind("}")
        if closing_idx != -1:
            prefix = body[:closing_idx].rstrip()
            if not prefix.endswith("{"):
                prefix += ","
            c_lines = []
            for ci, ch in enumerate(children):
                ch_one_line = json.dumps(ch, ensure_ascii=False, separators=(",", ": "))
                comma = "," if ci < len(children) - 1 else ""
                c_lines.append(f"    {ch_one_line}{comma}")
            c_block = f'  "{child_key}": [\n' + "\n".join(c_lines) + "\n  ]"
            entry_str = f"{prefix}\n{c_block}\n}}"
        else:
            entry_str = json.dumps(item, ensure_ascii=False, indent=2)
        if i < len(items) - 1:
            entry_str += ","
        lines.append(entry_str)
    lines.append("]")
    return "\n".join(lines) + "\n"


def build_category_spotlight(new_items, all_items, limit=8, new_slots=5, recent_slots=3):
    out = []
    seen_ids = set()

    def make_spot_entry(item, tag):
        return {
            "id": item.get("id", ""),
            "spotlight_tag": tag,
            "media_type": item.get("media_type", "movie"),
            "clean_name": item.get("clean_name", ""),
            "release_name": item.get("release_name", ""),
            "year": item.get("year", 0),
            "orig_lang": item.get("orig_lang", "other"),
            "kodi_title": item.get("kodi_title", ""),
            "poster": item.get("poster", ""),
            "fanart": item.get("fanart", ""),
        }

    for it in reversed(new_items):
        if len(out) >= min(limit, new_slots):
            break
        iid = str(it.get("id") or "")
        if iid and iid not in seen_ids:
            seen_ids.add(iid)
            out.append(make_spot_entry(it, "NEW"))

    for it in reversed(all_items):
        if len(out) >= limit:
            break
        iid = str(it.get("id") or "")
        if iid and iid not in seen_ids:
            seen_ids.add(iid)
            tag = "NEW" if len(out) < new_slots else "RECENTLY ADDED"
            out.append(make_spot_entry(it, tag))

    return out[:limit]


def update_spotlight_file(cat_updates):
    os.makedirs(DATA_DIR, exist_ok=True)
    existing = {}
    if os.path.exists(SPOTLIGHT_FILE):
        try:
            with open(SPOTLIGHT_FILE, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict) and isinstance(loaded.get("categories"), dict):
                existing = loaded["categories"]
        except Exception:
            existing = {}

    cats_out = {
        "movies": existing.get("movies", []),
        "series": existing.get("series", []),
        "tvshows": existing.get("tvshows", []),
        "kids": existing.get("kids", []),
        "animes": existing.get("animes", []),
    }
    for k, v in (cat_updates or {}).items():
        if k in cats_out:
            cats_out[k] = v[:8]

    payload = {
        "updated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "per_category_limit": 8,
        "new_slots": 5,
        "recent_slots": 3,
        "categories": cats_out,
    }
    with open(SPOTLIGHT_FILE, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print("[SPOTLIGHT] Updated data/spotlight.json (8 items max per category: 5 NEW + 3 RECENTLY ADDED)")


def write_folder_shards(folder_dir, prefix, items, child_key):
    os.makedirs(folder_dir, exist_ok=True)
    buckets = {code: [] for code in LANG_CODES}
    for it in items:
        code = norm_lang_code(it.get("orig_lang"), fallback_blob=f"{it.get('clean_name', '')} {it.get('release_name', '')}")
        buckets[code].append(it)

    for code in LANG_CODES:
        fpath = os.path.join(folder_dir, f"{prefix}_{code}.json")
        with open(fpath, "w", encoding="utf-8") as f:
            f.write(dump_compact_children(buckets[code], child_key))
        print(f"[{prefix.upper()}] data/{prefix}/{os.path.basename(fpath)}: {len(buckets[code])} items")


def main():
    t0 = time.time()
    max_new = 0
    workers = 8
    delay = 0.1
    mode = "all"

    for arg in sys.argv[1:]:
        if arg.startswith("--limit="):
            max_new = int(arg.split("=", 1)[1])
        elif arg.startswith("--workers="):
            workers = max(1, int(arg.split("=", 1)[1]))
        elif arg.startswith("--delay="):
            delay = max(0.0, float(arg.split("=", 1)[1]))
        elif arg.startswith("--mode="):
            m_val = arg.split("=", 1)[1].strip().lower()
            if m_val in ("all", "movies", "shows"):
                mode = m_val

    existing_movies = load_existing_shard_items(MOVIES_DIR, "movies")
    existing_series = load_existing_shard_items(SERIES_DIR, "series")
    existing_tv = load_existing_shard_items(TVSHOWS_DIR, "tvshows")
    existing_kids = load_existing_shard_items(KIDS_DIR, "kids")
    existing_animes = load_existing_shard_items(ANIMES_DIR, "animes")

    by_bucket = {
        "movies": {str(x["id"]): x for x in existing_movies if x.get("id")},
        "series": {str(x["id"]): x for x in existing_series if x.get("id")},
        "tvshows": {str(x["id"]): x for x in existing_tv if x.get("id")},
        "kids": {str(x["id"]): x for x in existing_kids if x.get("id")},
        "animes": {str(x["id"]): x for x in existing_animes if x.get("id")},
    }

    known_urls = set()
    for d in by_bucket.values():
        for rec in d.values():
            u = str(rec.get("source_url") or rec.get("movie_url") or rec.get("series_url") or "").rstrip("/") + "/"
            if u != "/":
                known_urls.add(u)

    new_added_by_bucket = {"movies": [], "series": [], "tvshows": [], "kids": [], "animes": []}
    seq_counter = sum(len(d) for d in by_bucket.values())

    if mode in ("all", "movies"):
        m_urls = [u for u in discover_movie_urls(max_pages=60, delay=delay) if u not in known_urls]
        if max_new > 0:
            m_urls = m_urls[:max_new]
        print(f"[MASTER MOVIES] Pending: {len(m_urls)} | Workers: {workers}")
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = {}
            for u in m_urls:
                seq_counter += 1
                futs[ex.submit(process_one_movie, u, seq_counter, delay)] = u
            for fut in as_completed(futs):
                u = futs[fut]
                try:
                    bkt, rec = fut.result()
                    with SAVE_LOCK:
                        by_bucket[bkt][rec["id"]] = rec
                        new_added_by_bucket[bkt].append(rec)
                    print(f"[MOVIE -> {bkt}] {rec['clean_name']} ({rec['year']}) [{rec['orig_lang']}]")
                except Exception as e:
                    print(f"[MOVIE ERR] {u}: {e}")

    if mode in ("all", "shows"):
        s_urls = [u for u in discover_series_urls(max_pages=40, delay=delay) if u not in known_urls]
        if max_new > 0:
            s_urls = s_urls[:max_new]
        print(f"[MASTER SHOWS] Pending: {len(s_urls)} | Workers: {workers}")
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = {}
            for u in s_urls:
                seq_counter += 1
                futs[ex.submit(process_one_show, u, seq_counter, delay)] = u
            for fut in as_completed(futs):
                u = futs[fut]
                try:
                    bkt, rec = fut.result()
                    if not rec.get("episodes"):
                        print(f"[SHOW SKIP EMPTY] {u}")
                        continue
                    with SAVE_LOCK:
                        by_bucket[bkt][rec["id"]] = rec
                        new_added_by_bucket[bkt].append(rec)
                    print(f"[SHOW -> {bkt}] {rec['clean_name']} ({rec['year']}) [{rec['orig_lang']}] Eps:{len(rec['episodes'])}")
                except Exception as e:
                    print(f"[SHOW ERR] {u}: {e}")

    write_folder_shards(MOVIES_DIR, "movies", list(by_bucket["movies"].values()), "versions")
    write_folder_shards(SERIES_DIR, "series", list(by_bucket["series"].values()), "episodes")
    write_folder_shards(TVSHOWS_DIR, "tvshows", list(by_bucket["tvshows"].values()), "episodes")

    kids_all = list(by_bucket["kids"].values())
    animes_all = list(by_bucket["animes"].values())
    write_folder_shards(KIDS_DIR, "kids", kids_all, "versions")
    write_folder_shards(ANIMES_DIR, "animes", animes_all, "versions")

    spot_updates = {}
    for bkt in ("movies", "series", "tvshows", "kids", "animes"):
        all_b = list(by_bucket[bkt].values())
        spot_updates[bkt] = build_category_spotlight(new_added_by_bucket[bkt], all_b, limit=8, new_slots=5, recent_slots=3)

    update_spotlight_file(spot_updates)
    print(f"[MASTER DONE] Completed in {round(time.time() - t0, 2)}s")


if __name__ == "__main__":
    main()
