# -*- coding: utf-8 -*-
import os, re, sys, json, html, time, socket, ssl, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

_old_gai = socket.getaddrinfo
socket.getaddrinfo = lambda *a, **k: [r for r in _old_gai(*a, **k) if r[0] == socket.AF_INET]

_ctx = ssl.create_default_context()
_ctx.check_hostname = False
_ctx.verify_mode = ssl.CERT_NONE

TMDB_KEY = os.environ.get("TMDB_KEY", "051ccf72e026820cb53b8b8531b6a2ba")
FANART_KEY = os.environ.get("FANART_KEY", "b207628faa5a1fc82f7dc07575c224f7")

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STORE_DIR = os.path.join(BASE_DIR, "store")
SOURCES_DIR = os.path.join(STORE_DIR, "_sources")

SOURCE_FILES = ("tvtoon.json",)
SOURCE_RANK = {name.replace(".json", ""): idx for idx, name in enumerate(SOURCE_FILES)}

PACK_DIRS = {
    "movies":  (os.path.join(STORE_DIR, "m_pack"), "m", "versions", "m_spot.json"),
    "series":  (os.path.join(STORE_DIR, "s_pack"), "s", "episodes", "s_spot.json"),
    "tvshows": (os.path.join(STORE_DIR, "b_pack"), "b", "episodes", "b_spot.json"),
    "kids":    (os.path.join(STORE_DIR, "k_pack"), "k", "versions", "k_spot.json"),
    "animes":  (os.path.join(STORE_DIR, "a_pack"), "a", "versions", "a_spot.json"),
    "kdrama":  (os.path.join(STORE_DIR, "d_pack"), "d", "episodes", "d_spot.json"),
}

LANG_CODES = ("ta", "hi", "te", "ml", "kn", "en", "ja", "ko", "z0")
LANG_LABELS = {
    "ta": "Tamil", "hi": "Hindi", "te": "Telugu", "ml": "Malayalam",
    "kn": "Kannada", "en": "English", "ja": "Japanese", "ko": "Korean",
}
LANG_ALIASES = {
    "tamil": "ta", "ta": "ta", "hindi": "hi", "hi": "hi",
    "telugu": "te", "te": "te", "malayalam": "ml", "ml": "ml",
    "kannada": "kn", "kn": "kn", "english": "en", "en": "en",
    "japanese": "ja", "ja": "ja", "korean": "ko", "ko": "ko",
}

OTT_PRIORITY = {
    "BLURAY": 6, "AMZN": 5, "NETFLIX": 5, "NF": 5, "HOTSTAR": 4,
    "DSNP": 4, "ZEE5": 3, "SONYLIV": 3, "SUNXT": 3, "AHA": 3, "JC": 2, "JIO": 2,
}

# Custom 6 Size Buckets:
# - 1-3, 3-8, 8-16, 16-20, 20-25 GB: pick 1 best link per bucket
# - 30GB+ : keep ALL deduped links (4K HDR, DV, 1080p BluRay, etc.)
SIZE_BUCKETS = (
    ("b_1_3",     1.0,  3.0,    False),
    ("b_3_8",     3.0,  8.0,    False),
    ("b_8_16",    8.0,  16.0,   False),
    ("b_16_20",   16.0, 20.0,   False),
    ("b_20_25",   20.0, 25.0,   False),
    ("b_30_plus", 30.0, 9999.0, True),
)

KIDS_RE = re.compile(
    r"\b(?:chhota\s*bheem|motu\s*patlu|doraemon|nobita|shinchan|pokemon|ben\s*10|oggy|peppa\s*pig|"
    r"tom\s*(?:and|&)\s*jerry|toy\s*story|cars|frozen|moana|coco|encanto|minions|despicable\s*me|"
    r"kung\s*fu\s*panda|shrek|lion\s*king|ice\s*age|kids|cartoon)\b",
    re.I
)
ANIME_RE = re.compile(r"\b(?:anime|anilist|myanimelist|crunchyroll)\b", re.I)
TVSHOW_RE = re.compile(r"\b(?:master\s*chef|bigg\s*boss|podcast)\b", re.I)
KDRAMA_RE = re.compile(r"\b(?:k-?drama|korean\s*drama)\b", re.I)

BLURAY_RE = re.compile(r"\b(?:BluRay|Blu-Ray|BRRip|BDRip|Remux)\b", re.I)
LOW_HQ_RE = re.compile(r"(?:\bHQ\b|HQ[-\s]?(?:CAM|RIP|PRINT|LINE|AUDIO|DUB)|\bCAM\b|\bCAMRIP\b|\bHD[-\s]?CAM\b|\bTS\b|\bTELESYNC\b|\bTC\b|\bTELECINE\b|\bPREDVD\b|\bPRE-?DVD\b|\bSCREENER\b|\bSCR\b)", re.I)
CLEAN_HD_RE = re.compile(r"\b(?:1080p|2160p|4K|WEB-?DL|WEBRip|BluRay|Blu-Ray|BRRip|BDRip|Remux|HEVC|x265|H\.?265|AV1)\b", re.I)

_TMDB_MOVIE_CACHE = {}
_TMDB_TV_CACHE = {}
_TMDB_COL_CACHE = {}
_FANART_MOVIE_CACHE = {}


def build_collection_meta(tdoc):
    btc = (tdoc or {}).get("belongs_to_collection")
    if not isinstance(btc, dict) or not btc.get("id"):
        return None
    cid = int(btc["id"])
    cname = clean_str(btc.get("name") or "")
    if not cname and TMDB_KEY:
        c_info = fetch_tmdb_collection(cid)
        cname = clean_str(c_info.get("name") or "")
    if not cname:
        cname = f"Collection {cid}"
    slug = re.sub(r"[^a-z0-9]+", "-", cname.lower()).strip("-") or f"col-{cid}"
    poster = f"https://image.tmdb.org/t/p/original{btc['poster_path']}" if btc.get("poster_path") else ""
    fanart = f"https://image.tmdb.org/t/p/original{btc['backdrop_path']}" if btc.get("backdrop_path") else ""
    out = {"collection_id": cid, "slug": slug, "name": cname}
    if poster:
        out["poster"] = poster
    if fanart:
        out["fanart"] = fanart
    return out


def detect_ott_from_release(release_name, existing_ott=""):
    if existing_ott:
        return existing_ott.upper()
    s = str(release_name or "").upper()
    ott_map = [
        (r"\b(?:NETFLIX|NF)\b", "NETFLIX"),
        (r"\b(?:AMZN|AMAZON|PRIME)\b", "AMZN"),
        (r"\b(?:HOTSTAR|JIOHOTSTAR|DSNP|DISNEY)\b", "HOTSTAR"),
        (r"\b(?:ZEE5|Z5|ZEE)\b", "ZEE5"),
        (r"\b(?:SUNXT|SUN\s*NXT)\b", "SUNXT"),
        (r"\b(?:SONYLIV|SONY)\b", "SONYLIV"),
        (r"\b(?:AHA)\b", "AHA"),
        (r"\b(?:JIO|JC|JIOCINEMA)\b", "JIO"),
        (r"\b(?:BLURAY|BLU-RAY|BRRIP|BDRIP|REMUX)\b", "BLURAY"),
    ]
    for pat, tag in ott_map:
        if re.search(pat, s):
            return tag
    return ""

def clean_str(val):
    s = html.unescape(re.sub(r"<[^>]+>", "", str(val or "")))
    return re.sub(r"\s+", " ", s).strip()


def fetch_json(url, timeout=10):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        raw = urllib.request.urlopen(req, context=_ctx, timeout=timeout).read().decode("utf-8", "ignore")
        return json.loads(raw)
    except Exception:
        return {}


def to_pack_lang_code(orig_lang):
    code = str(orig_lang or "").strip().lower()
    if code in LANG_ALIASES:
        mapped = LANG_ALIASES[code]
        return mapped if mapped in LANG_CODES else "z0"
    return code if code in LANG_CODES else "z0"


def _norm_title_tokens(t):
    s = re.sub(r"[^a-z0-9]+", " ", clean_str(t).lower()).strip()
    return set(s.split())


def _is_tmdb_match_safe(doc_title, doc_date, expected_title, expected_year):
    exp_tokens = _norm_title_tokens(expected_title)
    got_tokens = _norm_title_tokens(doc_title)
    if exp_tokens and got_tokens:
        overlap = len(exp_tokens & got_tokens) / max(1, min(len(exp_tokens), len(got_tokens)))
        if overlap < 0.5 and not (exp_tokens <= got_tokens or got_tokens <= exp_tokens):
            return False
    ey = int(expected_year or 0)
    gy = int(str(doc_date or "")[:4] or 0)
    if ey > 1900 and gy > 1900 and abs(ey - gy) > 2:
        return False
    return True


def fetch_tmdb_movie(tmdb_id, imdb_id="", title="", year=0):
    tid = int(tmdb_id or 0)
    key = f"mv:{tid}:{imdb_id}:{title}:{year}"
    if key in _TMDB_MOVIE_CACHE:
        return _TMDB_MOVIE_CACHE[key]
    doc = {}
    if tid and TMDB_KEY:
        d = fetch_json(f"https://api.themoviedb.org/3/movie/{tid}?api_key={TMDB_KEY}")
        if isinstance(d, dict) and d.get("id"):
            if not (title and not _is_tmdb_match_safe(d.get("title") or d.get("original_title"), d.get("release_date"), title, year)):
                doc = d
    elif imdb_id and TMDB_KEY:
        fnd = fetch_json(f"https://api.themoviedb.org/3/find/{imdb_id}?api_key={TMDB_KEY}&external_source=imdb_id")
        res = (fnd.get("movie_results") or []) if isinstance(fnd, dict) else []
        if res and res[0].get("id"):
            doc = fetch_tmdb_movie(res[0]["id"], title=title, year=year)
    elif title and TMDB_KEY:
        q = urllib.parse.quote(title)
        yr_q = f"&year={int(year)}" if int(year or 0) > 1900 else ""
        srch = fetch_json(f"https://api.themoviedb.org/3/search/movie?api_key={TMDB_KEY}&query={q}{yr_q}")
        for cand in (srch.get("results") or []) if isinstance(srch, dict) else []:
            if cand.get("id") and _is_tmdb_match_safe(cand.get("title") or cand.get("original_title"), cand.get("release_date"), title, year):
                doc = fetch_tmdb_movie(cand["id"], title=title, year=year)
                if doc:
                    break
    _TMDB_MOVIE_CACHE[key] = doc
    return doc


def fetch_tmdb_collection(col_id):
    cid = int(col_id or 0)
    if not cid or not TMDB_KEY:
        return {}
    if cid in _TMDB_COL_CACHE:
        return _TMDB_COL_CACHE[cid]
    d = fetch_json(f"https://api.themoviedb.org/3/collection/{cid}?api_key={TMDB_KEY}")
    res = d if (isinstance(d, dict) and d.get("id")) else {}
    _TMDB_COL_CACHE[cid] = res
    return res


def fetch_tmdb_tv(tmdb_id, imdb_id="", title="", year=0):
    tid = int(tmdb_id or 0)
    key = f"tv:{tid}:{imdb_id}:{title}:{year}"
    if key in _TMDB_TV_CACHE:
        return _TMDB_TV_CACHE[key]
    out = {"doc": {}, "imdb_id": imdb_id, "episodes_map": {}}
    doc = {}
    if tid and TMDB_KEY:
        d = fetch_json(f"https://api.themoviedb.org/3/tv/{tid}?api_key={TMDB_KEY}")
        if isinstance(d, dict) and d.get("id"):
            if not (title and not _is_tmdb_match_safe(d.get("name") or d.get("original_name"), d.get("first_air_date"), title, year)):
                doc = d
    elif imdb_id and TMDB_KEY:
        fnd = fetch_json(f"https://api.themoviedb.org/3/find/{imdb_id}?api_key={TMDB_KEY}&external_source=imdb_id")
        res = (fnd.get("tv_results") or []) if isinstance(fnd, dict) else []
        if res and res[0].get("id"):
            doc = fetch_tmdb_tv(res[0]["id"], title=title, year=year).get("doc") or {}
    elif title and TMDB_KEY:
        q = urllib.parse.quote(title)
        yr_q = f"&first_air_date_year={int(year)}" if int(year or 0) > 1900 else ""
        srch = fetch_json(f"https://api.themoviedb.org/3/search/tv?api_key={TMDB_KEY}&query={q}{yr_q}")
        for cand in (srch.get("results") or []) if isinstance(srch, dict) else []:
            if cand.get("id") and _is_tmdb_match_safe(cand.get("name") or cand.get("original_name"), cand.get("first_air_date"), title, year):
                doc = fetch_tmdb_tv(cand["id"], title=title, year=year).get("doc") or {}
                if doc:
                    break
    if not doc:
        _TMDB_TV_CACHE[key] = out
        return out
    real_tid = int(doc["id"])
    out["doc"] = doc
    if not out["imdb_id"] and TMDB_KEY:
        ext = fetch_json(f"https://api.themoviedb.org/3/tv/{real_tid}/external_ids?api_key={TMDB_KEY}")
        if isinstance(ext, dict) and ext.get("imdb_id"):
            out["imdb_id"] = clean_str(ext["imdb_id"])
    ep_map = {}
    if TMDB_KEY:
        for s in (doc.get("seasons") or []):
            s_num = int(s.get("season_number") or 0)
            if s_num <= 0:
                continue
            sd = fetch_json(f"https://api.themoviedb.org/3/tv/{real_tid}/season/{s_num}?api_key={TMDB_KEY}")
            for ep in (sd.get("episodes") or []):
                e_num = int(ep.get("episode_number") or 0)
                if e_num <= 0:
                    continue
                still = f"https://image.tmdb.org/t/p/original{ep['still_path']}" if ep.get("still_path") else ""
                ep_map[(s_num, e_num)] = {
                    "title": clean_str(ep.get("name")) or f"Episode {e_num:02d}",
                    "thumb": still,
                    "fanart": still,
                }
    out["episodes_map"] = ep_map
    _TMDB_TV_CACHE[key] = out
    return out


def fetch_movie_clearlogo(tmdb_id, imdb_id):
    lookup_id = clean_str(imdb_id) or (str(int(tmdb_id)) if int(tmdb_id or 0) > 0 else "")
    if not lookup_id or not FANART_KEY:
        return ""
    if lookup_id in _FANART_MOVIE_CACHE:
        return _FANART_MOVIE_CACHE[lookup_id]
    fd = fetch_json(f"https://webservice.fanart.tv/v3/movies/{lookup_id}?api_key={FANART_KEY}")
    logo = ""
    if isinstance(fd, dict):
        logos = fd.get("hdmovielogo") or fd.get("movielogo") or []
        if isinstance(logos, list) and logos:
            best = sorted(logos, key=lambda x: int(x.get("likes") or 0), reverse=True)[0]
            logo = clean_str(best.get("url") or "")
    _FANART_MOVIE_CACHE[lookup_id] = logo
    return logo


def parse_size_gb(text):
    m = re.search(r"([\d.]+)\s*(GB|MB)", str(text or ""), re.I)
    if not m:
        return None
    val = float(m.group(1))
    return round(val if m.group(2).upper() == "GB" else val / 1024.0, 3)


def parse_langs_from_text(text, fallback_lang=""):
    txt = re.sub(r"\s+", " ", str(text or "")).strip()
    m = re.search(r"\[([^\]]+)\]", txt)
    target = f"{m.group(1)} {txt}" if m else txt
    found = []
    patterns = [
        (r"(?:^|[^a-zA-Z])(?:tam(?:il)?)(?:$|[^a-zA-Z])", "Tamil"),
        (r"(?:^|[^a-zA-Z])(?:hin(?:di)?)(?:$|[^a-zA-Z])", "Hindi"),
        (r"(?:^|[^a-zA-Z])(?:tel(?:ugu)?)(?:$|[^a-zA-Z])", "Telugu"),
        (r"(?:^|[^a-zA-Z])(?:mal(?:ayalam)?)(?:$|[^a-zA-Z])", "Malayalam"),
        (r"(?:^|[^a-zA-Z])(?:kan(?:nada)?)(?:$|[^a-zA-Z])", "Kannada"),
        (r"(?:^|[^a-zA-Z])(?:eng(?:lish)?)(?:$|[^a-zA-Z])", "English"),
        (r"(?:^|[^a-zA-Z])(?:kor(?:ean)?)(?:$|[^a-zA-Z])", "Korean"),
        (r"(?:^|[^a-zA-Z])(?:jap(?:anese)?)(?:$|[^a-zA-Z])", "Japanese"),
    ]
    for pat, label in patterns:
        if re.search(pat, target, re.I) and label not in found:
            found.append(label)
    return found


def has_tamil(langs, raw_desc=""):
    lang_set = {str(x).strip().lower() for x in (langs or []) if x}
    if "tamil" in lang_set:
        return True
    blob = re.sub(r"\s+", " ", str(raw_desc or "")).lower()
    return bool(re.search(r"(?:^|[^a-z])tam(?:il)?(?:$|[^a-z])", blob))


def variant_has_tamil_or_hindi(langs, raw_desc="", fallback_lang=""):
    lang_set = {str(x).strip().lower() for x in (langs or []) if x}
    if "tamil" in lang_set or "hindi" in lang_set:
        return True
    blob = re.sub(r"\s+", " ", f"{raw_desc} {fallback_lang or ''}").lower()
    return bool(re.search(r"(?:^|[^a-z])(?:tam(?:il)?|hin(?:di)?)(?:$|[^a-z])", blob))


def order_languages_tamil_first(langs):
    ordered = []
    for lg in (langs or []):
        if str(lg).strip().lower() == "tamil" and lg not in ordered:
            ordered.append(lg)
    for lg in (langs or []):
        if lg and lg not in ordered:
            ordered.append(lg)
    return ordered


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


def is_variant_allowed(raw_desc, ver_label, res_label, codec_label, has_clean_hd=False):
    # No codec/HDR block drop. Only drop pure low HQ/CAM when clean HD exists.
    blob = f"{raw_desc} {ver_label} {res_label} {codec_label}"
    if LOW_HQ_RE.search(blob) and (has_clean_hd or not CLEAN_HD_RE.search(blob)):
        return False
    return True


def classify_stream_section(raw_desc, ver_label, res_label):
    q_blob = f"{ver_label} {res_label} {raw_desc}".lower()
    if "480" in q_blob or "720" in q_blob:
        return "DROP"
    if BLURAY_RE.search(f"{raw_desc} {ver_label} {res_label}"):
        return "BluRay"
    if "2160" in q_blob or "4k" in q_blob:
        return "4K"
    return "1080p"


def select_curated_movie_versions(raw_entries):
    """
    - Drop 480p & 720p completely (NO codec/HDR block drop)
    - Deduplicate strictly by file_id
    - Tamil-first priority (if any Tamil link exists, drop non-Tamil links); fallback to Hindi
    - If <= 10 links remain: keep ALL deduped links
    - If > 10 links remain: apply 6 SIZE_BUCKETS (1-3, 3-8, 8-16, 16-20, 20-25 = 1 each; 30GB+ = ALL)
    """
    dedup = []
    seen_fids = set()
    for e in (raw_entries or []):
        if not isinstance(e, dict):
            continue
        fid = str(e.get("file_id") or "").strip().lower()
        if not fid or fid in seen_fids:
            continue
        sec = classify_stream_section(e.get("_raw_desc", ""), e.get("version", ""), e.get("resolution", ""))
        if sec == "DROP":
            continue
        seen_fids.add(fid)
        item = dict(e)
        item["section"] = sec
        item["available_languages"] = order_languages_tamil_first(item.get("available_languages"))
        item["_has_ta"] = has_tamil(item["available_languages"], item.get("_raw_desc", ""))
        item["_src_rank"] = SOURCE_RANK.get(str(item.get("_source_site") or "").lower(), -1)
        if item.get("_size_gb") is None:
            item["_size_gb"] = parse_size_gb(item.get("size") or item.get("_raw_desc") or item.get("display_name") or "")
        dedup.append(item)

    if any(x["_has_ta"] for x in dedup):
        pool = [x for x in dedup if x["_has_ta"]]
    else:
        hi_pool = [
            x for x in dedup
            if variant_has_tamil_or_hindi(x.get("available_languages"), raw_desc=x.get("_raw_desc", ""))
        ]
        pool = hi_pool if hi_pool else dedup

    if len(pool) <= 10:
        out = []
        for idx, item in enumerate(pool, start=1):
            clean_v = {k: v for k, v in item.items() if not k.startswith("_")}
            clean_v["slot"] = f"all_{idx}"
            out.append(clean_v)
        return out

    picked = []
    used_fids = set()
    for b_name, lo, hi, keep_all in SIZE_BUCKETS:
        in_b = [
            x for x in pool
            if x.get("_size_gb") is not None
            and (lo <= x["_size_gb"] < hi if not keep_all else x["_size_gb"] >= lo)
        ]
        if not in_b:
            continue
        in_b.sort(key=lambda x: (x.get("_audio_rank", 0), x.get("_src_rank", -1), x.get("_size_gb") or 0.0), reverse=True)
        chosen = in_b if keep_all else in_b[:1]
        for idx, item in enumerate(chosen, start=1):
            fid = str(item.get("file_id") or "").strip().lower()
            if fid in used_fids:
                continue
            used_fids.add(fid)
            clean_v = {k: v for k, v in item.items() if not k.startswith("_")}
            clean_v["bucket"] = b_name
            clean_v["slot"] = f"{b_name}_{idx}"
            picked.append(clean_v)

    return picked


def build_kodi_title(clean_name, release_name, year, qualities, audio_tags, avail_langs, release_date=""):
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
    if release_date:
        parts.append(release_date)
    return " • ".join(parts)


def choose_pack_bucket(kind, clean_name, release_name, orig_lang, genres):
    g_set = {str(g).strip().lower() for g in (genres or []) if g}
    blob = f"{clean_name} {release_name}".lower()
    if KIDS_RE.search(blob) or ("animation" in g_set and "family" in g_set and orig_lang != "ja"):
        return "kids"
    if ANIME_RE.search(blob) or (orig_lang == "ja" and "animation" in g_set):
        return "animes"
    if kind == "show":
        if orig_lang == "ko" or KDRAMA_RE.search(blob):
            return "kdrama"
        if any(g in g_set for g in ("reality", "talk", "news", "soap")) or TVSHOW_RE.search(blob):
            return "tvshows"
        return "series"
    return "movies"


def is_admin_item(rec):
    if not isinstance(rec, dict):
        return False
    src = str(rec.get("source_site") or rec.get("added_by") or "").strip().lower()
    if src in ("admin", "admin.html", "manual", "custom"):
        return True
    s_url = str(rec.get("source_url") or "").strip()
    return not s_url.startswith("http")


def _list_has_tamil(arr):
    for item in (arr or []):
        if isinstance(item, dict) and has_tamil(item.get("available_languages"), item.get("display_name", "")):
            return True
    return False


def _rebalance_merged_versions(vers):
    if not vers:
        return []
    pseudo = []
    for v in vers:
        vc = dict(v)
        vc["_raw_desc"] = v.get("display_name", "")
        vc["_size_gb"] = parse_size_gb(v.get("size") or v.get("display_name", ""))
        v_tags, _ = parse_audio_info(v.get("display_name", ""))
        vc["_audio_rank"] = 3 if any(t in ("5.1", "7.1", "Atmos", "E-AC-3", "DTS-HD MA") for t in v_tags) else 2
        vc["_source_site"] = ""
        pseudo.append(vc)
    return select_curated_movie_versions(pseudo)


def merge_child_arrays(old_arr, new_arr, keys, is_versions=False):
    old_list = [x for x in (old_arr or []) if isinstance(x, dict)]
    new_list = [x for x in (new_arr or []) if isinstance(x, dict)]

    # If incoming has Tamil and existing does NOT, replace old non-Tamil links with new Tamil links
    if _list_has_tamil(new_list) and not _list_has_tamil(old_list):
        combined_sources = (new_list, [])
    else:
        combined_sources = (old_list, new_list)

    out = []
    seen_fids = set()
    seen_sigs = set()
    for arr in combined_sources:
        for item in arr:
            item_langs = item.get("available_languages")
            item_disp = str(item.get("display_name") or item.get("raw_desc") or "")
            if isinstance(item_langs, list) and len(item_langs) > 0:
                if not variant_has_tamil_or_hindi(item_langs):
                    continue
            elif item_disp and re.search(r"\b(?:telugu|malayalam|kannada|korean|japanese)\b", item_disp, re.I):
                if not variant_has_tamil_or_hindi([], raw_desc=item_disp):
                    continue
            fid = str(item.get("file_id") or "").strip().lower()
            if fid:
                if fid in seen_fids:
                    continue
                seen_fids.add(fid)
            else:
                sig = tuple(str(item.get(k) or "").strip().lower() for k in keys)
                if any(sig) and sig in seen_sigs:
                    continue
                if any(sig):
                    seen_sigs.add(sig)
            out.append(item)
    return out


def merge_pack_record(existing_rec, incoming_rec):
    if not isinstance(existing_rec, dict):
        return incoming_rec
    if not isinstance(incoming_rec, dict):
        return existing_rec

    admin_locked = is_admin_item(existing_rec)
    if admin_locked:
        # Admin items are never deleted or overwritten
        merged = dict(existing_rec)
        if "versions" in incoming_rec and isinstance(incoming_rec["versions"], list):
            merged["versions"] = merge_child_arrays(merged.get("versions"), incoming_rec.get("versions"), ("file_id", "slot"), is_versions=False)
        if "episodes" in incoming_rec and isinstance(incoming_rec["episodes"], list):
            merged["episodes"] = merge_child_arrays(merged.get("episodes"), incoming_rec.get("episodes"), ("file_id", "season", "episode", "version"), is_versions=False)
        return merged

    merged = dict(existing_rec)

    for fld in ("tmdb_id", "imdb_id", "ott_tag", "clean_name", "release_name", "year", "release_date", "orig_lang", "collection", "plot", "poster", "fanart", "clearlogo", "kodi_title"):
        ov = merged.get(fld)
        nv = incoming_rec.get(fld)
        if not ov and nv:
            merged[fld] = nv
        elif not admin_locked and fld in ("poster", "fanart", "clearlogo", "plot", "release_date") and nv:
            merged[fld] = nv

    if "versions" in merged or "versions" in incoming_rec:
        merged["versions"] = merge_child_arrays(merged.get("versions"), incoming_rec.get("versions"), ("file_id", "slot"), is_versions=True)

    if "episodes" in merged or "episodes" in incoming_rec:
        merged["episodes"] = merge_child_arrays(merged.get("episodes"), incoming_rec.get("episodes"), ("file_id", "season", "episode", "version"), is_versions=False)

    if "versions" in merged:
        quals, atags, alangs = [], [], []
        for vv in merged["versions"]:
            sec_or_q = vv.get("section") or vv.get("version")
            if sec_or_q and sec_or_q not in quals:
                quals.append(sec_or_q)
            for lg in order_languages_tamil_first(vv.get("available_languages") or []):
                if lg not in alangs:
                    alangs.append(lg)
            for ad in (vv.get("audio") or []):
                for kp in ("channels", "codec", "format"):
                    vp = ad.get(kp)
                    if vp and vp not in atags:
                        atags.append(vp)
        merged["qualities"] = quals
        merged["audio_tags"] = atags
        merged["available_languages"] = alangs
        merged["kodi_title"] = build_kodi_title(
            merged.get("clean_name", ""),
            merged.get("release_name", ""),
            merged.get("year", 0),
            quals,
            atags,
            alangs,
            release_date=merged.get("release_date", ""),
        )
    else:
        for list_fld in ("qualities", "audio_tags", "available_languages", "genres"):
            comb = []
            for arr in (merged.get(list_fld), incoming_rec.get(list_fld)):
                if isinstance(arr, list):
                    for x in arr:
                        if x and x not in comb:
                            comb.append(x)
            if list_fld == "available_languages":
                comb = order_languages_tamil_first(comb)
            if comb:
                merged[list_fld] = comb

    if incoming_rec.get("source_url") and (_list_has_tamil(incoming_rec.get("versions")) or not merged.get("source_url")):
        merged["source_url"] = incoming_rec["source_url"]
        merged["source_site"] = incoming_rec.get("source_site") or merged.get("source_site", "")
    return merged


def make_record_dedup_key(pack, rec):
    prefix = "tv" if pack in ("series", "tvshows", "kdrama") else "mv"
    tid = int(rec.get("tmdb_id") or 0)
    if tid > 0:
        return f"{prefix}:{tid}"
    imdb = clean_str(rec.get("imdb_id") or "")
    if imdb:
        return f"{prefix}:{imdb}"
    nm = clean_str(rec.get("clean_name") or rec.get("release_name") or "").lower()
    yr = int(rec.get("year") or 0)
    return f"{prefix}:{nm}:{yr}"


def load_existing_pack_records():
    existing_winners = {}
    for pack, (p_dir, _, _, spot_name) in PACK_DIRS.items():
        if not os.path.isdir(p_dir):
            continue
        for root_dir, _, files in os.walk(p_dir):
            for fn in sorted(files):
                if not fn.endswith(".json") or fn == spot_name or fn == "m_cf.json":
                    continue
                fpath = os.path.join(root_dir, fn)
                try:
                    with open(fpath, "r", encoding="utf-8") as f:
                        arr = json.load(f)
                    if not isinstance(arr, list):
                        continue
                    for idx, row in enumerate(arr):
                        if not isinstance(row, dict):
                            continue
                        r_copy = dict(row)
                        dkey = make_record_dedup_key(pack, r_copy)
                        r_copy["_dedup_key"] = dkey
                        r_copy.setdefault("_audio_score", 2)
                        r_copy.setdefault("_collected_ts", 0)
                        r_copy.setdefault("_seq_idx", idx)
                        if dkey in existing_winners:
                            _, prev_rec = existing_winners[dkey]
                            existing_winners[dkey] = (pack, merge_pack_record(prev_rec, r_copy))
                        else:
                            existing_winners[dkey] = (pack, r_copy)
                except Exception as e:
                    print(f"[WARN] Existing pack read failed {fn}: {e}")
    return existing_winners


def load_all_source_items():
    merged = []
    for fname in SOURCE_FILES:
        fpath = os.path.join(SOURCES_DIR, fname)
        if not os.path.exists(fpath):
            continue
        site_tag = fname.replace(".json", "")
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            arr = loaded.get("items", []) if isinstance(loaded, dict) else (loaded if isinstance(loaded, list) else [])
            for idx, row in enumerate(arr):
                if isinstance(row, dict):
                    r_copy = dict(row)
                    r_copy.setdefault("source_site", site_tag)
                    r_copy["_load_order"] = len(merged) + idx
                    merged.append(r_copy)
        except Exception as e:
            print(f"[WARN] Failed reading {fname}: {e}")
    return merged


def build_movie_record(seed_item, seq_num):
    raw_tmdb = int(seed_item.get("tmdb_id") or 0)
    raw_imdb = clean_str(seed_item.get("imdb_id") or "")
    clean_name = clean_str(seed_item.get("clean_name") or seed_item.get("release_name") or "Title")
    release_name = clean_str(seed_item.get("release_name") or clean_name)
    year = int(seed_item.get("year") or 0)
    scraped_lang = clean_str(seed_item.get("scraped_lang") or "")
    ott_tag = detect_ott_from_release(release_name, seed_item.get("ott_tag") or "")
    source_site = clean_str(seed_item.get("source_site") or "tvtoon")

    tdoc = fetch_tmdb_movie(raw_tmdb, imdb_id=raw_imdb, title=clean_name, year=year)
    tmdb_id = int(tdoc.get("id") or (raw_tmdb if tdoc else 0))
    imdb_id = clean_str(tdoc.get("imdb_id") or (raw_imdb if tdoc else ""))
    release_date = clean_str(tdoc.get("release_date") or seed_item.get("release_date") or "")

    if tdoc.get("title"):
        clean_name = clean_str(tdoc["title"])
    if release_date and len(release_date) >= 4:
        year = int(release_date[:4])

    orig_lang = to_pack_lang_code(tdoc.get("original_language") or scraped_lang)
    genres = [g["name"] for g in (tdoc.get("genres") or []) if g.get("name")]
    pack = choose_pack_bucket("movie", clean_name, release_name, orig_lang, genres)

    poster = f"https://image.tmdb.org/t/p/original{tdoc['poster_path']}" if tdoc.get("poster_path") else ""
    fanart = f"https://image.tmdb.org/t/p/original{tdoc['backdrop_path']}" if tdoc.get("backdrop_path") else ""
    plot = clean_str(tdoc.get("overview") or release_name)
    clearlogo = fetch_movie_clearlogo(tmdb_id, imdb_id)

    yr_part = f" ({year})" if year else ""
    candidate_entries = []
    has_51 = False
    only_20 = False

    for idx, v in enumerate(seed_item.get("variants") or [], start=1):
        if not isinstance(v, dict) or not v.get("file_id"):
            continue
        raw_desc = clean_str(v.get("raw_desc") or v.get("display_name") or "")
        langs = order_languages_tamil_first(parse_langs_from_text(raw_desc, fallback_lang=""))
        if not variant_has_tamil_or_hindi(langs, raw_desc=raw_desc, fallback_lang=""):
            continue
        ver = clean_str(v.get("version") or "1080p")
        res = clean_str(v.get("resolution") or "1080p")
        codec = clean_str(v.get("codec") or "HEVC")
        sz = clean_str(v.get("size") or "")
        sz_gb = parse_size_gb(sz if sz else raw_desc)
        v_tags, audio_list = parse_audio_info(raw_desc)
        audio_rank = 3 if any(t in ("5.1", "7.1", "Atmos", "E-AC-3", "DTS-HD MA") for t in v_tags) else (1 if "2.0" in v_tags else 2)
        if audio_rank == 3:
            has_51 = True
        elif audio_rank == 1:
            only_20 = True

        disp = f"{clean_name}{yr_part} [{res}] [{codec}]" + (f" [{sz}].mkv" if sz else ".mkv")
        v_rec = {
            "source": "gdflix",
            "slot": clean_str(v.get("slot") or f"variant_{idx}"),
            "version": ver,
            "resolution": res,
            "codec": codec,
            "size": sz,
            "file_id": clean_str(v["file_id"]),
            "display_name": disp,
            "available_languages": langs,
            "_raw_desc": raw_desc,
            "_size_gb": sz_gb,
            "_audio_rank": audio_rank,
            "_source_site": source_site,
        }
        if audio_list:
            v_rec["audio"] = audio_list
        candidate_entries.append(v_rec)

    versions = select_curated_movie_versions(candidate_entries)

    qualities, audio_tags, avail_langs = [], [], []
    for vv in versions:
        sec_or_q = vv.get("section") or vv.get("version")
        if sec_or_q and sec_or_q not in qualities:
            qualities.append(sec_or_q)
        for lg in (vv.get("available_languages") or []):
            if lg not in avail_langs:
                avail_langs.append(lg)
        for ad in (vv.get("audio") or []):
            for k_part in ("channels", "codec", "format"):
                val_p = ad.get(k_part)
                if val_p and val_p not in audio_tags:
                    audio_tags.append(val_p)
    avail_langs = order_languages_tamil_first(avail_langs)

    a_score = 4 if has_51 else (1 if only_20 else int(seed_item.get("audio_score") or 2))
    _, prefix_id, _, _ = PACK_DIRS[pack]
    dedup_key = f"mv:{tmdb_id}" if tmdb_id else (f"mv:{imdb_id}" if imdb_id else f"mv:{clean_name.lower()}:{year}")
    col_meta = build_collection_meta(tdoc)

    rec = {
        "id": f"{prefix_id}-{seq_num:04d}",
        "tmdb_id": tmdb_id,
        "imdb_id": imdb_id,
        "ott_tag": ott_tag,
        "media_type": "movie",
        "clean_name": clean_name,
        "release_name": release_name,
        "year": year,
        "release_date": release_date,
        "orig_lang": orig_lang,
        "genres": genres,
        "qualities": qualities,
        "audio_tags": audio_tags,
        "available_languages": avail_langs,
        "kodi_title": build_kodi_title(clean_name, release_name, year, qualities, audio_tags, avail_langs, release_date=release_date),
        "plot": plot,
        "poster": poster,
        "fanart": fanart,
        "source_site": source_site,
        "source_url": clean_str(seed_item.get("source_url") or ""),
        "versions": versions,
        "_dedup_key": dedup_key,
        "_audio_score": a_score,
        "_collected_ts": int(seed_item.get("collected_ts") or 0),
        "_seq_idx": int(seed_item.get("_load_order") or seq_num),
    }
    if col_meta:
        rec["collection"] = col_meta
    if clearlogo:
        rec["clearlogo"] = clearlogo
    return pack, rec


def build_show_record(seed_item, seq_num):
    raw_tmdb = int(seed_item.get("tmdb_id") or 0)
    raw_imdb = clean_str(seed_item.get("imdb_id") or "")
    clean_name = clean_str(seed_item.get("clean_name") or seed_item.get("release_name") or "Show")
    release_name = clean_str(seed_item.get("release_name") or clean_name)
    year = int(seed_item.get("year") or 0)
    scraped_lang = clean_str(seed_item.get("scraped_lang") or "")
    ott_tag = detect_ott_from_release(release_name, seed_item.get("ott_tag") or "")

    tv_pack = fetch_tmdb_tv(raw_tmdb, imdb_id=raw_imdb, title=clean_name, year=year)
    tdoc = tv_pack.get("doc") or {}
    ep_map = tv_pack.get("episodes_map") or {}
    tmdb_id = int(tdoc.get("id") or (raw_tmdb if tdoc else 0))
    imdb_id = clean_str(tv_pack.get("imdb_id") or (raw_imdb if tdoc else ""))
    release_date = clean_str(tdoc.get("first_air_date") or seed_item.get("release_date") or "")

    if tdoc.get("name"):
        clean_name = clean_str(tdoc["name"])
    if release_date and len(release_date) >= 4:
        year = int(release_date[:4])

    orig_lang = to_pack_lang_code(tdoc.get("original_language") or scraped_lang)
    genres = [g["name"] for g in (tdoc.get("genres") or []) if g.get("name")]
    pack = choose_pack_bucket("show", clean_name, release_name, orig_lang, genres)

    poster = f"https://image.tmdb.org/t/p/original{tdoc['poster_path']}" if tdoc.get("poster_path") else ""
    fanart = f"https://image.tmdb.org/t/p/original{tdoc['backdrop_path']}" if tdoc.get("backdrop_path") else ""
    plot = clean_str(tdoc.get("overview") or release_name)

    episodes, quals = [], []
    seen_ep_fids = set()
    for ep in (seed_item.get("episodes") or []):
        if not isinstance(ep, dict) or not ep.get("file_id"):
            continue
        fid = clean_str(ep["file_id"])
        if fid.lower() in seen_ep_fids:
            continue
        ep_blob = f"{ep.get('new_name', '')} {ep.get('version', '')} {ep.get('codec', '')}"
        if not is_variant_allowed(ep_blob, ep.get("version", ""), "", ep.get("codec", ""), has_clean_hd=True):
            continue
        ver = clean_str(ep.get("version") or "1080p")
        if classify_stream_section(ep_blob, ver, "") == "DROP":
            continue
        seen_ep_fids.add(fid.lower())
        s_num = int(ep.get("season") or 1)
        e_num = int(ep.get("episode") or 0)
        if ver and ver not in quals:
            quals.append(ver)
        meta_ep = ep_map.get((s_num, e_num), {})
        episodes.append({
            "file_id": fid,
            "source": "gdflix",
            "tmdb_id": tmdb_id,
            "season": s_num,
            "episode": e_num,
            "version": ver,
            "codec": clean_str(ep.get("codec") or ""),
            "size": clean_str(ep.get("size") or ""),
            "title": meta_ep.get("title") or clean_str(ep.get("title") or f"Episode {e_num:02d}"),
            "new_name": clean_str(ep.get("new_name") or ""),
            "plot": clean_str(ep.get("plot") or release_name),
            "thumb": meta_ep.get("thumb") or poster,
            "fanart": meta_ep.get("fanart") or fanart,
        })

    _, prefix_id, _, _ = PACK_DIRS[pack]
    dedup_key = f"tv:{tmdb_id}" if tmdb_id else (f"tv:{imdb_id}" if imdb_id else f"tv:{clean_name.lower()}:{year}")

    rec = {
        "id": f"{prefix_id}-{seq_num:04d}",
        "tmdb_id": tmdb_id,
        "imdb_id": imdb_id,
        "ott_tag": ott_tag,
        "media_type": "episode",
        "clean_name": clean_name,
        "release_name": release_name,
        "year": year,
        "release_date": release_date,
        "orig_lang": orig_lang,
        "genres": genres,
        "qualities": quals,
        "kodi_title": f"{clean_name} ({year}) • {len(episodes)} Episodes" if year else f"{clean_name} • {len(episodes)} Episodes",
        "plot": plot,
        "poster": poster,
        "fanart": fanart,
        "source_site": clean_str(seed_item.get("source_site") or "tvtoon"),
        "source_url": clean_str(seed_item.get("source_url") or ""),
        "episodes": episodes,
        "_dedup_key": dedup_key,
        "_audio_score": int(seed_item.get("audio_score") or 2),
        "_collected_ts": int(seed_item.get("collected_ts") or 0),
        "_seq_idx": int(seed_item.get("_load_order") or seq_num),
    }
    return pack, rec


def backfill_missing_metadata(winners):
    for _, (pack, rec) in winners.items():
        tid = int(rec.get("tmdb_id") or 0)
        if not tid or not TMDB_KEY:
            continue
        title = rec.get("clean_name") or rec.get("release_name") or ""
        yr = int(rec.get("year") or 0)
        if pack in ("series", "tvshows", "kdrama"):
            if not rec.get("poster") or not rec.get("fanart") or not rec.get("plot") or not rec.get("imdb_id") or not rec.get("release_date"):
                tv_pack = fetch_tmdb_tv(tid, title=title, year=yr)
                tdoc = tv_pack.get("doc") or {}
                if not rec.get("imdb_id") and tv_pack.get("imdb_id"):
                    rec["imdb_id"] = clean_str(tv_pack["imdb_id"])
                if not rec.get("release_date") and tdoc.get("first_air_date"):
                    rec["release_date"] = clean_str(tdoc["first_air_date"])
                if not rec.get("poster") and tdoc.get("poster_path"):
                    rec["poster"] = f"https://image.tmdb.org/t/p/original{tdoc['poster_path']}"
                if not rec.get("fanart") and tdoc.get("backdrop_path"):
                    rec["fanart"] = f"https://image.tmdb.org/t/p/original{tdoc['backdrop_path']}"
                if not rec.get("plot") and tdoc.get("overview"):
                    rec["plot"] = clean_str(tdoc["overview"])
        else:
            if not rec.get("poster") or not rec.get("fanart") or not rec.get("plot") or not rec.get("imdb_id") or not rec.get("clearlogo") or not rec.get("release_date"):
                tdoc = fetch_tmdb_movie(tid, title=title, year=yr)
                if not rec.get("imdb_id") and tdoc.get("imdb_id"):
                    rec["imdb_id"] = clean_str(tdoc["imdb_id"])
                if not rec.get("release_date") and tdoc.get("release_date"):
                    rec["release_date"] = clean_str(tdoc["release_date"])
                if not rec.get("poster") and tdoc.get("poster_path"):
                    rec["poster"] = f"https://image.tmdb.org/t/p/original{tdoc['poster_path']}"
                if not rec.get("fanart") and tdoc.get("backdrop_path"):
                    rec["fanart"] = f"https://image.tmdb.org/t/p/original{tdoc['backdrop_path']}"
                if not rec.get("genres") and tdoc.get("genres"):
                    rec["genres"] = [g["name"] for g in tdoc["genres"] if isinstance(g, dict) and g.get("name")]
                if not rec.get("collection"):
                    cm = build_collection_meta(tdoc)
                    if cm:
                        rec["collection"] = cm
                if not rec.get("plot") and tdoc.get("overview"):
                    rec["plot"] = clean_str(tdoc["overview"])
                if not rec.get("clearlogo"):
                    logo = fetch_movie_clearlogo(tid, rec.get("imdb_id", ""))
                    if logo:
                        rec["clearlogo"] = logo


def dump_compact_children(items, child_key):
    lines = ["["]
    for i, item in enumerate(items):
        item_copy = dict(item)
        children = item_copy.pop(child_key, [])
        for img_k in ("poster", "fanart"):
            iv = str(item_copy.get(img_k) or "")
            if iv.startswith("http"):
                item_copy[img_k] = iv.rstrip("/").split("/")[-1]
        if isinstance(item_copy.get("genres"), list):
            item_copy["genres"] = [", ".join(str(g) for g in item_copy["genres"] if g)]
        body = json.dumps(item_copy, ensure_ascii=False, indent=2)
        closing_idx = body.rfind("}")
        if closing_idx != -1:
            prefix = body[:closing_idx].rstrip()
            if not prefix.endswith("{"):
                prefix += ","
            c_lines = []
            for ci, ch in enumerate(children):
                ch_one_line = json.dumps(ch, ensure_ascii=False, separators=(",", ":"))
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


def build_pack_spotlight(all_items, limit=12, fresh_slots=6, recent_slots=6):
    out, seen = [], set()
    newest_first = sorted(
        all_items,
        key=lambda x: (str(x.get("release_date") or ""), int(x.get("year") or 0), int(x.get("_seq_idx") or 0)),
        reverse=True,
    )
    recent_added = sorted(all_items, key=lambda x: int(x.get("_seq_idx") or 0), reverse=True)

    def make_spot_card(it, tag):
        return {
            "id": it.get("id", ""),
            "tmdb_id": int(it.get("tmdb_id") or 0),
            "imdb_id": it.get("imdb_id", ""),
            "spotlight_tag": tag,
            "media_type": it.get("media_type", "movie"),
            "clean_name": it.get("clean_name", ""),
            "release_name": it.get("release_name", ""),
            "year": it.get("year", 0),
            "release_date": it.get("release_date", ""),
            "orig_lang": it.get("orig_lang", "z0"),
            "ott_tag": it.get("ott_tag", ""),
            "kodi_title": it.get("kodi_title", ""),
            "poster": it.get("poster", ""),
            "fanart": it.get("fanart", ""),
        }

    for it in newest_first:
        if len(out) >= min(limit, fresh_slots):
            break
        key = str(it.get("id") or it.get("tmdb_id") or it.get("clean_name") or "")
        if key and key not in seen:
            seen.add(key)
            out.append(make_spot_card(it, "NEW"))

    for it in recent_added:
        if len(out) >= limit:
            break
        key = str(it.get("id") or it.get("tmdb_id") or it.get("clean_name") or "")
        if key and key not in seen:
            seen.add(key)
            out.append(make_spot_card(it, "RECENTLY ADDED"))
    return out[:limit]


def build_strict_collections(movie_items, workers=8):
    col_groups = {}
    for mv in movie_items or []:
        tid = int(mv.get("tmdb_id") or 0)
        if not tid:
            continue
        tdoc = fetch_tmdb_movie(tid, title=mv.get("clean_name", ""), year=int(mv.get("year") or 0))
        btc = tdoc.get("belongs_to_collection")
        if not isinstance(btc, dict) or not btc.get("id"):
            continue
        col_groups.setdefault(int(btc["id"]), []).append(mv)

    valid_cids = [cid for cid, grp in sorted(col_groups.items()) if len(grp) >= 2]
    col_meta = {}
    if valid_cids and TMDB_KEY:
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = {ex.submit(fetch_tmdb_collection, cid): cid for cid in valid_cids}
            for fut in as_completed(futs):
                cid = futs[fut]
                try:
                    col_meta[cid] = fut.result() or {}
                except Exception:
                    col_meta[cid] = {}

    collections_out = []
    for cid in valid_cids:
        matched = col_groups[cid]
        c_info = col_meta.get(cid) or {}
        title = clean_str(c_info.get("name") or f"Collection {cid}")
        slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or f"col-{cid}"
        poster = f"https://image.tmdb.org/t/p/original{c_info['poster_path']}" if c_info.get("poster_path") else ""
        fanart = f"https://image.tmdb.org/t/p/original{c_info['backdrop_path']}" if c_info.get("backdrop_path") else ""
        tmdb_ids, movie_ids = [], []
        for mv in sorted(matched, key=lambda x: str(x.get("release_date") or x.get("year") or "")):
            mtid = int(mv.get("tmdb_id") or 0)
            mid = str(mv.get("id") or "")
            if mtid and mtid not in tmdb_ids:
                tmdb_ids.append(mtid)
            if mid and mid not in movie_ids:
                movie_ids.append(mid)
            if not poster and mv.get("poster"):
                poster = mv["poster"]
            if not fanart and mv.get("fanart"):
                fanart = mv["fanart"]
        collections_out.append({
            "collection_id": cid, "slug": slug, "title": title,
            "poster": poster, "fanart": fanart,
            "tmdb_ids": tmdb_ids, "movie_ids": movie_ids,
        })

    m_dir = PACK_DIRS["movies"][0]
    os.makedirs(m_dir, exist_ok=True)
    with open(os.path.join(m_dir, "m_cf.json"), "w", encoding="utf-8") as f:
        json.dump(collections_out, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(f"[COLLECTIONS] Built m_cf.json ({len(collections_out)} strict TMDb collections)")


def write_year_sharded_pack(pack, p_dir, prefix, child_key, spot_name, items):
    os.makedirs(p_dir, exist_ok=True)
    items.sort(key=lambda x: (str(x.get("release_date") or ""), int(x.get("year") or 0), int(x.get("_seq_idx") or 0)))

    spot_rows = build_pack_spotlight(items, limit=12, fresh_slots=6, recent_slots=6)
    with open(os.path.join(p_dir, spot_name), "w", encoding="utf-8") as f:
        json.dump(spot_rows, f, ensure_ascii=False, indent=2)
        f.write("\n")

    lang_year_map = {lc: {} for lc in LANG_CODES}
    for rec in items:
        clean_rec = {k: v for k, v in rec.items() if not k.startswith("_")}
        lc = to_pack_lang_code(clean_rec.get("orig_lang"))
        yr = int(clean_rec.get("year") or 0)
        yr_key = str(yr) if 1900 <= yr <= 2100 else "other"
        lang_year_map[lc].setdefault(yr_key, []).append(clean_rec)

    file_count = 0
    for lc in LANG_CODES:
        lang_dir = os.path.join(p_dir, lc)
        os.makedirs(lang_dir, exist_ok=True)
        for yr_key, rows in sorted(lang_year_map[lc].items()):
            out_path = os.path.join(lang_dir, f"{yr_key}.json")
            with open(out_path, "w", encoding="utf-8") as f:
                f.write(dump_compact_children(rows, child_key))
            sz_mb = os.path.getsize(out_path) / (1024 * 1024)
            if sz_mb > 2.0:
                print(f"[SIZE WARN] {lc}/{yr_key}.json is {sz_mb:.2f} MB (>2 MB target)")
            file_count += 1
    print(f"[BUILD {pack}] total={len(items)} | {spot_name}={len(spot_rows)} | year_files={file_count}")


def main():
    t0 = time.time()
    workers = 10
    backfill = False
    for arg in sys.argv[1:]:
        if arg.startswith("--workers="):
            workers = max(1, int(arg.split("=", 1)[1]))
        elif arg in ("--backfill", "--full"):
            backfill = True

    winners = load_existing_pack_records()
    existing_count = len(winners)
    raw_items = load_all_source_items()
    if not raw_items and not winners:
        print("[BUILD] No items found in store/_sources/*.json or existing packs")
        return

    if TMDB_KEY and raw_items:
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = [
                ex.submit(fetch_tmdb_tv, r.get("tmdb_id"), r.get("imdb_id", ""), r.get("clean_name", ""), r.get("year", 0))
                if r.get("kind") == "show" else
                ex.submit(fetch_tmdb_movie, r.get("tmdb_id"), r.get("imdb_id", ""), r.get("clean_name", ""), r.get("year", 0))
                for r in raw_items
            ]
            for fut in as_completed(futs):
                try:
                    fut.result()
                except Exception:
                    pass

    # --- STATUS COUNTERS START ---
    existing_keys = set(winners.keys())
    new_movies = 0
    updated_movies = 0
    admin_locked_cnt = 0
    # -----------------------------

    for idx, row in enumerate(raw_items, start=1):
        seq = existing_count + idx
        if row.get("kind") == "show":
            if not row.get("episodes"):
                continue
            pack, rec = build_show_record(row, seq)
        else:
            pack, rec = build_movie_record(row, seq)

        dkey = rec["_dedup_key"]
        if dkey in winners:
            old_pack, old_rec = winners[dkey]
            if is_admin_item(old_rec):
                admin_locked_cnt += 1
            else:
                updated_movies += 1
            merged = merge_pack_record(old_rec, rec)
            winners[dkey] = (old_pack if is_admin_item(old_rec) else pack, merged)
        else:
            new_movies += 1
            existing_keys.add(dkey)
            winners[dkey] = (pack, rec)

    if backfill:
        backfill_missing_metadata(winners)

    grouped = {k: [] for k in PACK_DIRS}
    seen_per_pack = {k: set() for k in PACK_DIRS}
    for _, (pack, rec) in winners.items():
        dkey = rec.get("_dedup_key") or make_record_dedup_key(pack, rec)
        if dkey in seen_per_pack[pack]:
            continue
        seen_per_pack[pack].add(dkey)
        grouped[pack].append(rec)

    # --- PER-MOVIE LINK LOG & TOTAL LINKS ---
    total_links = 0
    for pack_name, recs in grouped.items():
        for rec in recs:
            v_cnt = len(rec.get("versions") or [])
            e_cnt = len(rec.get("episodes") or [])
            total_links += v_cnt + e_cnt
            if pack_name == "movies" and rec.get("source_site") == "tvtoon":
                print(f"[MOVIE] {rec.get('clean_name')} ({rec.get('year')}) tmdb={rec.get('tmdb_id')} links={v_cnt}")
    # ----------------------------------------

    for pack, (p_dir, prefix, child_key, spot_name) in PACK_DIRS.items():
        write_year_sharded_pack(pack, p_dir, prefix, child_key, spot_name, grouped[pack])

    build_strict_collections(grouped["movies"], workers=workers)
    print(f"[STATUS] +{new_movies} new | ~{updated_movies} updated | admin_locked={admin_locked_cnt} | total_links={total_links}")
    print(f"[BUILD V8 DONE] Completed in {round(time.time() - t0, 2)}s (6 buckets + 30GB+ ALL + no HDR/codec block + TA-first)")


if __name__ == "__main__":
    main()
