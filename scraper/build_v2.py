# -*- coding: utf-8 -*-
import os, re, sys, json, html, time, socket, ssl, hashlib, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

_old_gai = socket.getaddrinfo
socket.getaddrinfo = lambda *a, **k: [r for r in _old_gai(*a, **k) if r[0] == socket.AF_INET]

_ctx = ssl.create_default_context()
_ctx.check_hostname = False
_ctx.verify_mode = ssl.CERT_NONE

TMDB_KEY = os.environ.get("TMDB_KEY", "051ccf72e026820cb53b8b8531b6a2ba")
FANART_KEY = os.environ.get("FANART_KEY", "b207628faa5a1fc82f7dc07575c224f7")

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRAPER_DIR = os.path.dirname(os.path.abspath(__file__))
DATA1_DIR = os.path.join(SCRAPER_DIR, "data_1")
STORE_DIR = os.path.join(SCRAPER_DIR, "store_v2")
SOURCES_DIR = os.path.join(BASE_DIR, "store", "_sources")
SYNC_INDEX_PATH = os.path.join(STORE_DIR, "sync_index.json")

SOURCE_FILES = ("tvtoon.json", "site2.json", "site3.json")

PACK_DIRS = {
    "movies":  (os.path.join(STORE_DIR, "m_pack"), "m", "versions", "m_spot.json"),
    "series":  (os.path.join(STORE_DIR, "s_pack"), "s", "episodes", "s_spot.json"),
    "tvshows": (os.path.join(STORE_DIR, "b_pack"), "b", "episodes", "b_spot.json"),
    "kids":    (os.path.join(STORE_DIR, "k_pack"), "k", "versions", "k_spot.json"),
    "animes":  (os.path.join(STORE_DIR, "a_pack"), "a", "versions", "a_spot.json"),
    "kdrama":  (os.path.join(STORE_DIR, "d_pack"), "d", "episodes", "d_spot.json"),
}

LANG_CODES = ("ta", "hi", "te", "ml", "kn", "en", "ja", "ko", "z0")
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

KIDS_RE = re.compile(
    r"\b(?:chhota\s*bheem|motu\s*patlu|doraemon|nobita|shinchan|pokemon|ben\s*10|oggy|peppa\s*pig|"
    r"tom\s*(?:and|&)\s*jerry|toy\s*story|cars|frozen|moana|coco|encanto|minions|despicable\s*me|"
    r"kung\s*fu\s*panda|shrek|lion\s*king|ice\s*age|kids|cartoon)\b",
    re.I
)
ANIME_RE = re.compile(r"\b(?:anime|anilist|myanimelist|crunchyroll)\b", re.I)
TVSHOW_RE = re.compile(r"\b(?:master\s*chef|bigg\s*boss|podcast)\b", re.I)
KDRAMA_RE = re.compile(r"\b(?:k-?drama|korean\s*drama)\b", re.I)

BLOCKED_CODEC_RE = re.compile(r"\b(?:AVC|x264|H\.?264)\b", re.I)
BLOCKED_HDR_RE = re.compile(r"\b(?:HDR10\+|HDR10|DV|DoVi|Dolby\s*Vision)\b", re.I)
BLURAY_RE = re.compile(r"\b(?:BluRay|Blu-Ray|BRRip|BDRip|Remux)\b", re.I)
LOW_HQ_RE = re.compile(r"(?:\bHQ\b|HQ[-\s]?(?:CAM|RIP|PRINT|LINE|AUDIO|DUB)|\bCAM\b|\bCAMRIP\b|\bHD[-\s]?CAM\b|\bTS\b|\bTELESYNC\b|\bTC\b|\bTELECINE\b|\bPREDVD\b|\bPRE-?DVD\b|\bSCREENER\b|\bSCR\b)", re.I)
CLEAN_HD_RE = re.compile(r"\b(?:1080p|2160p|4K|WEB-?DL|WEBRip|BluRay|Blu-Ray|BRRip|BDRip|Remux|HEVC|x265|H\.?265|AV1)\b", re.I)

_TMDB_MOVIE_CACHE = {}
_TMDB_TV_CACHE = {}
_TMDB_COL_CACHE = {}
_FANART_MOVIE_CACHE = {}
_SYNC_FILES_META = {}


def _img_id(val):
    s = str(val or "").strip()
    return s.rstrip("/").split("/")[-1] if s else ""


def _record_sync_file(abs_path, item_count):
    try:
        rel_path = os.path.relpath(abs_path, STORE_DIR).replace("\\", "/")
        with open(abs_path, "rb") as f:
            sha8 = hashlib.sha256(f.read()).hexdigest()[:8]
        _SYNC_FILES_META[rel_path] = {
            "count": int(item_count),
            "hash": sha8,
            "updated_at": int(time.time()),
        }
    except Exception as e:
        print(f"[WARN] Sync index failed for {abs_path}: {e}")


def write_sync_index():
    os.makedirs(STORE_DIR, exist_ok=True)
    old_ver = 0
    if os.path.exists(SYNC_INDEX_PATH):
        try:
            with open(SYNC_INDEX_PATH, "r", encoding="utf-8") as f:
                old_data = json.load(f)
                old_ver = int(old_data.get("version") or 0)
        except Exception:
            old_ver = 0

    payload = {
        "version": old_ver + 1,
        "updated_at": int(time.time()),
        "total_files": len(_SYNC_FILES_META),
        "total_items": sum(v["count"] for v in _SYNC_FILES_META.values()),
        "files": dict(sorted(_SYNC_FILES_META.items())),
    }
    with open(SYNC_INDEX_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(f"[SYNC INDEX] Wrote sync_index.json (v{payload['version']} | {payload['total_files']} files | {payload['total_items']} items)")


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
    poster = _img_id(btc.get("poster_path") or "")
    fanart = _img_id(btc.get("backdrop_path") or "")
    out = {
        "collection_id": cid,
        "slug": slug,
        "name": cname,
    }
    if poster:
        out["poster"] = poster
    if fanart:
        out["fanart"] = fanart
    return out


def clean_str(val):
    s = html.unescape(re.sub(r"<[^>]+>", "", str(val or "")))
    return re.sub(r"\s+", " ", s).strip()


def fetch_json(url, timeout=5):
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
            if title and not _is_tmdb_match_safe(d.get("title") or d.get("original_title"), d.get("release_date"), title, year):
                doc = {}
            else:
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
        res = (srch.get("results") or []) if isinstance(srch, dict) else []
        for cand in res:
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
            if title and not _is_tmdb_match_safe(d.get("name") or d.get("original_name"), d.get("first_air_date"), title, year):
                doc = {}
            else:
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
        res = (srch.get("results") or []) if isinstance(srch, dict) else []
        for cand in res:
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
                still = _img_id(ep.get("still_path") or "")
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
            logo = _img_id(best.get("url") or "")
    _FANART_MOVIE_CACHE[lookup_id] = logo
    return logo


def parse_size_gb(text):
    m = re.search(r"([\d.]+)\s*(GB|MB)", str(text or ""), re.I)
    if not m:
        return None
    val = float(m.group(1))
    return round(val if m.group(2).upper() == "GB" else val / 1024.0, 3)


def format_size_rounded(sz_str, sz_gb=None):
    if sz_gb is None and sz_str:
        sz_gb = parse_size_gb(sz_str)
    if sz_gb is None:
        return sz_str or ""
    if sz_gb >= 1.0:
        return f"{int(round(sz_gb))} GB"
    return f"{int(round(sz_gb * 1024))} MB"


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


def variant_has_tamil_or_hindi(langs, raw_desc="", fallback_lang=""):
    lang_set = {str(x).strip().lower() for x in (langs or []) if x}
    if "tamil" in lang_set or "hindi" in lang_set:
        return True
    blob = re.sub(r"\s+", " ", f"{raw_desc} {fallback_lang or ''}").lower()
    if re.search(r"(?:^|[^a-z])(?:tam(?:il)?|hin(?:di)?)(?:$|[^a-z])", blob):
        return True
    return False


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
    blob = f"{raw_desc} {ver_label} {res_label} {codec_label}"
    if BLOCKED_CODEC_RE.search(blob):
        return False
    if BLOCKED_HDR_RE.search(blob):
        return False
    if LOW_HQ_RE.search(blob) and (has_clean_hd or not CLEAN_HD_RE.search(blob)):
        return False
    return True


def classify_stream_section(raw_desc, ver_label, res_label):
    blob = f"{raw_desc} {ver_label} {res_label}"
    if BLURAY_RE.search(blob):
        return "BluRay"
    q_blob = f"{ver_label} {res_label} {raw_desc}".lower()
    if "2160" in q_blob or "4k" in q_blob:
        return "4K"
    if "480" in q_blob:
        return "480p"
    if "720" in q_blob:
        return "720p"
    return "1080p"


def select_curated_movie_versions(raw_entries):
    dedup_entries = []
    seen_fids = set()
    for e in raw_entries:
        fid = str(e.get("file_id") or "").strip().lower()
        if fid and fid in seen_fids:
            continue
        if fid:
            seen_fids.add(fid)
        sec = classify_stream_section(e.get("_raw_desc", ""), e.get("version", ""), e.get("resolution", ""))
        if sec in ("480p", "720p"):
            continue
        e_copy = dict(e)
        e_copy["section"] = sec
        dedup_entries.append(e_copy)

    picked_1080 = sorted([x for x in dedup_entries if x["section"] == "1080p"], key=lambda x: (x["_size_gb"] if x["_size_gb"] is not None else 999.0))
    picked_4k = sorted([x for x in dedup_entries if x["section"] == "4K"], key=lambda x: (x["_size_gb"] if x["_size_gb"] is not None else 999.0))
    picked_bluray = sorted([x for x in dedup_entries if x["section"] == "BluRay"], key=lambda x: (x["_size_gb"] if x["_size_gb"] is not None else 999.0))

    final_list = []
    for group_name, grp in (("1080p", picked_1080), ("4K", picked_4k), ("BluRay", picked_bluray)):
        for idx, item in enumerate(grp, start=1):
            clean_v = {k: v for k, v in item.items() if not k.startswith("_")}
            clean_v["section"] = group_name
            clean_v["slot"] = f"{group_name.lower()}_{idx}"
            final_list.append(clean_v)

    return final_list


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
    src = str(rec.get("source_site") or rec.get("site") or rec.get("added_by") or "").strip().lower()
    return src in ("admin", "admin.html", "manual", "custom")


def merge_child_arrays(old_arr, new_arr, keys):
    out = []
    seen_fids = set()
    seen_sigs = set()
    for arr in (old_arr or [], new_arr or []):
        if not isinstance(arr, list):
            continue
        for item in arr:
            if not isinstance(item, dict):
                continue
            item_langs = item.get("available_languages")
            item_disp = str(item.get("display_name") or item.get("raw_desc") or item.get("format") or "")
            if isinstance(item_langs, list) and len(item_langs) > 0:
                if not variant_has_tamil_or_hindi(item_langs, raw_desc="", fallback_lang=""):
                    continue
            elif item_disp and re.search(r"\b(?:telugu|malayalam|kannada|korean|japanese)\b", item_disp, re.I):
                if not variant_has_tamil_or_hindi([], raw_desc=item_disp, fallback_lang=""):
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
    merged = dict(existing_rec)

    for fld in ("tmdb_id", "imdb_id", "ott_tag", "clean_name", "title", "release_name", "year", "release_date", "runtime_min", "orig_lang", "language", "collection", "plot", "poster", "fanart", "clearlogo", "logo"):
        ov = merged.get(fld)
        nv = incoming_rec.get(fld)
        if not ov and nv:
            merged[fld] = nv
        elif not admin_locked and fld in ("poster", "fanart", "clearlogo", "logo", "plot", "release_date", "runtime_min") and nv:
            merged[fld] = nv

    for list_fld in ("qualities", "audio_tags", "audio", "available_languages", "languages", "genres", "ott"):
        comb = []
        for arr in (merged.get(list_fld), incoming_rec.get(list_fld)):
            if isinstance(arr, list):
                for x in arr:
                    if x and x not in comb:
                        comb.append(x)
        if comb:
            merged[list_fld] = comb

    if "versions" in merged or "versions" in incoming_rec:
        merged["versions"] = merge_child_arrays(merged.get("versions"), incoming_rec.get("versions"), ("file_id", "slot"))
    if "episodes" in merged or "episodes" in incoming_rec:
        merged["episodes"] = merge_child_arrays(merged.get("episodes"), incoming_rec.get("episodes"), ("file_id", "season", "episode", "version"))

    return merged


def extract_tmdb_from_id(raw_id):
    m = re.search(r"(\d+)$", str(raw_id or ""))
    return int(m.group(1)) if m else 0


def make_record_dedup_key(pack, rec):
    prefix = "tv" if pack in ("series", "tvshows", "kdrama") else "mv"
    tid = int(rec.get("tmdb_id") or extract_tmdb_from_id(rec.get("id")))
    if tid > 0:
        return f"{prefix}:{tid}"
    imdb = clean_str(rec.get("imdb_id") or "")
    if imdb:
        return f"{prefix}:{imdb}"
    nm = clean_str(rec.get("clean_name") or rec.get("title") or rec.get("release_name") or "").lower()
    yr = int(rec.get("year") or 0)
    return f"{prefix}:{nm}:{yr}"


def load_existing_pack_records():
    existing_winners = {}
    for pack, (p_dir, _, _, spot_name) in PACK_DIRS.items():
        if not os.path.isdir(p_dir):
            continue
        for root_dir, _, files in os.walk(p_dir):
            for fn in sorted(files):
                if not fn.endswith(".json") or fn in (spot_name, "m_cf.json", "sync_index.json"):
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
                        if not r_copy.get("tmdb_id"):
                            r_copy["tmdb_id"] = extract_tmdb_from_id(r_copy.get("id"))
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
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            arr = loaded.get("items", []) if isinstance(loaded, dict) else (loaded if isinstance(loaded, list) else [])
            print(f"[SOURCE] Loaded {fname}: {len(arr)} raw items")
            for idx, row in enumerate(arr):
                if isinstance(row, dict):
                    r_copy = dict(row)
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
    ott_tag = clean_str(seed_item.get("ott_tag") or "").upper()

    tdoc = fetch_tmdb_movie(raw_tmdb, imdb_id=raw_imdb, title=clean_name, year=year)
    tmdb_id = int(tdoc.get("id") or (raw_tmdb if tdoc else 0))
    imdb_id = clean_str(tdoc.get("imdb_id") or (raw_imdb if tdoc else ""))
    release_date = clean_str(tdoc.get("release_date") or seed_item.get("release_date") or "")
    runtime_min = int(tdoc["runtime"]) if tdoc.get("runtime") else (seed_item.get("runtime_min") or None)

    if tdoc.get("title"):
        clean_name = clean_str(tdoc["title"])
    if release_date and len(release_date) >= 4:
        year = int(release_date[:4])

    orig_lang = to_pack_lang_code(tdoc.get("original_language") or scraped_lang)
    genres = [g["name"] for g in (tdoc.get("genres") or []) if g.get("name")]
    pack = choose_pack_bucket("movie", clean_name, release_name, orig_lang, genres)

    poster = _img_id(tdoc.get("poster_path") or "")
    fanart = _img_id(tdoc.get("backdrop_path") or "") or poster
    plot = clean_str(tdoc.get("overview") or release_name)
    clearlogo = fetch_movie_clearlogo(tmdb_id, imdb_id)

    candidate_entries = []
    has_51 = False
    only_20 = False

    for idx, v in enumerate(seed_item.get("variants") or [], start=1):
        if not isinstance(v, dict) or not v.get("file_id"):
            continue
        raw_desc = clean_str(v.get("raw_desc") or v.get("display_name") or "")
        langs = parse_langs_from_text(raw_desc, fallback_lang="")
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

        v_rec = {
            "source": "gdflix",
            "slot": clean_str(v.get("slot") or f"variant_{idx}"),
            "version": ver,
            "resolution": res,
            "codec": codec,
            "size": format_size_rounded(sz, sz_gb),
            "file_id": clean_str(v["file_id"]),
            "available_languages": langs,
            "_raw_desc": raw_desc,
            "_size_gb": sz_gb,
            "_audio_rank": audio_rank,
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

    a_score = 4 if has_51 else (1 if only_20 else int(seed_item.get("audio_score") or 2))
    _, prefix_id, _, _ = PACK_DIRS[pack]
    dedup_key = f"mv:{tmdb_id}" if tmdb_id else (f"mv:{imdb_id}" if imdb_id else f"mv:{clean_name.lower()}:{year}")

    col_meta = build_collection_meta(tdoc)

    rec = {
        "id": f"{prefix_id}-{tmdb_id}" if tmdb_id else f"{prefix_id}-{seq_num:04d}",
        "tmdb_id": tmdb_id,
        "imdb_id": imdb_id,
        "ott_tag": ott_tag,
        "media_type": "movie",
        "clean_name": clean_name,
        "release_name": release_name,
        "year": year,
        "release_date": release_date,
        "runtime_min": runtime_min,
        "orig_lang": orig_lang,
        "genres": genres,
        "qualities": qualities,
        "audio_tags": audio_tags,
        "available_languages": avail_langs,
        "plot": plot,
        "poster": poster,
        "fanart": fanart,
        "source_site": clean_str(seed_item.get("source_site") or "tvtoon"),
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
    ott_tag = clean_str(seed_item.get("ott_tag") or "").upper()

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

    poster = _img_id(tdoc.get("poster_path") or "")
    fanart = _img_id(tdoc.get("backdrop_path") or "")
    if not fanart and ep_map:
        for _, em in sorted(ep_map.items()):
            if em.get("fanart") or em.get("thumb"):
                fanart = _img_id(em.get("fanart") or em.get("thumb"))
                break
    if not fanart:
        fanart = poster
    plot = clean_str(tdoc.get("overview") or release_name)

    episodes, quals = [], []
    for ep in (seed_item.get("episodes") or []):
        if not isinstance(ep, dict) or not ep.get("file_id"):
            continue
        ep_blob = f"{ep.get('new_name', '')} {ep.get('version', '')} {ep.get('codec', '')}"
        if not is_variant_allowed(ep_blob, ep.get("version", ""), "", ep.get("codec", ""), has_clean_hd=True):
            continue
        s_num = int(ep.get("season") or 1)
        e_num = int(ep.get("episode") or 0)
        ver = clean_str(ep.get("version") or "1080p")
        if ver and ver not in quals:
            quals.append(ver)
        meta_ep = ep_map.get((s_num, e_num), {})
        episodes.append({
            "file_id": clean_str(ep["file_id"]),
            "source": "gdflix",
            "season": s_num,
            "episode": e_num,
            "version": ver,
            "codec": clean_str(ep.get("codec") or ""),
            "size": clean_str(ep.get("size") or ""),
            "title": meta_ep.get("title") or clean_str(ep.get("title") or f"Episode {e_num:02d}"),
        })

    _, prefix_id, _, _ = PACK_DIRS[pack]
    dedup_key = f"tv:{tmdb_id}" if tmdb_id else (f"tv:{imdb_id}" if imdb_id else f"tv:{clean_name.lower()}:{year}")

    rec = {
        "id": f"{prefix_id}-{tmdb_id}" if tmdb_id else f"{prefix_id}-{seq_num:04d}",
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
        "plot": plot,
        "poster": poster,
        "fanart": fanart,
        "source_site": clean_str(seed_item.get("source_site") or "tvtoon"),
        "episodes": episodes,
        "_dedup_key": dedup_key,
        "_audio_score": int(seed_item.get("audio_score") or 2),
        "_collected_ts": int(seed_item.get("collected_ts") or 0),
        "_seq_idx": int(seed_item.get("_load_order") or seq_num),
    }
    return pack, rec


def to_v2_clean_record(rec, pack):
    is_show = pack in ("series", "tvshows", "kdrama") or rec.get("media_type") == "episode"
    tid = int(rec.get("tmdb_id") or extract_tmdb_from_id(rec.get("id")))
    prefix = "s" if is_show else "m"
    out_id = f"{prefix}-{tid}" if tid > 0 else str(rec.get("id") or "")

    col = rec.get("collection")
    clean_col = None
    if isinstance(col, dict) and col.get("collection_id"):
        clean_col = {
            "id": f"col_{int(col['collection_id'])}",
            "poster": _img_id(col.get("poster")),
            "fanart": _img_id(col.get("fanart")),
        }

    ott_val = rec.get("ott")
    if not isinstance(ott_val, list):
        ott_tag = clean_str(rec.get("ott_tag") or "").upper()
        ott_val = [ott_tag] if ott_tag else []

    out = {
        "id": out_id,
        "imdb_id": rec.get("imdb_id") or "",
        "title": rec.get("clean_name") or rec.get("title") or "",
        "year": int(rec.get("year") or 0),
        "release_date": rec.get("release_date") or "",
        "language": rec.get("orig_lang") or rec.get("language") or "z0",
        "ott": ott_val,
        "genres": ", ".join(rec["genres"]) if isinstance(rec.get("genres"), list) else (rec.get("genres") or ""),
        "qualities": rec.get("qualities") or [],
        "languages": rec.get("available_languages") or rec.get("languages") or [],
        "audio": rec.get("audio_tags") or rec.get("audio") or [],
        "plot": rec.get("plot") or "",
        "poster": _img_id(rec.get("poster")),
        "fanart": _img_id(rec.get("fanart")),
        "logo": _img_id(rec.get("clearlogo") or rec.get("logo")),
        "site": rec.get("source_site") or rec.get("site") or "tvtoon",
    }

    if not is_show:
        out["runtime_min"] = rec.get("runtime_min") if rec.get("runtime_min") else None
        out["collection"] = clean_col
        vers = []
        for idx, v in enumerate(rec.get("versions") or [], start=1):
            if not isinstance(v, dict) or not v.get("file_id"):
                continue
            aud_parts = []
            for ad in (v.get("audio") or []):
                for k in ("codec", "channels", "format"):
                    if ad.get(k) and ad[k] not in aud_parts:
                        aud_parts.append(str(ad[k]))
            fmt = v.get("format") or " | ".join([
                x for x in (
                    v.get("resolution") or v.get("version") or "1080p",
                    v.get("codec") or "HEVC",
                    v.get("size") or "",
                    " ".join(aud_parts),
                    " + ".join(v.get("available_languages") or []),
                ) if x
            ])
            vers.append({
                "id": f"v{idx:03d}",
                "source": v.get("source") or "gdflix",
                "slot": v.get("slot") or f"v_{idx}",
                "format": fmt,
                "file_id": v["file_id"],
            })
        out["versions"] = vers
    else:
        eps = []
        for ep in (rec.get("episodes") or []):
            if not isinstance(ep, dict) or not ep.get("file_id"):
                continue
            s_num = int(ep.get("season") or 1)
            e_num = int(ep.get("episode") or 0)
            fmt = ep.get("format") or " | ".join([
                x for x in (ep.get("version") or "1080p", ep.get("codec") or "", ep.get("size") or "") if x
            ])
            eps.append({
                "id": f"s{s_num:02d}e{e_num:02d}",
                "source": ep.get("source") or "gdflix",
                "season": s_num,
                "episode": e_num,
                "title": ep.get("title") or f"Episode {e_num:02d}",
                "format": fmt,
                "file_id": ep["file_id"],
            })
        out["episodes"] = eps

    return out


def backfill_missing_metadata(winners):
    print(f"[BACKFILL] Checking {len(winners)} records for missing TMDb/Fanart metadata...")
    for _, (pack, rec) in winners.items():
        tid = int(rec.get("tmdb_id") or extract_tmdb_from_id(rec.get("id")))
        if not tid or not TMDB_KEY:
            continue
        title = rec.get("clean_name") or rec.get("title") or rec.get("release_name") or ""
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
                    rec["poster"] = _img_id(tdoc["poster_path"])
                if not rec.get("fanart"):
                    fan = _img_id(tdoc.get("backdrop_path") or "")
                    ep_map = tv_pack.get("episodes_map") or {}
                    if not fan and ep_map:
                        for _, em in sorted(ep_map.items()):
                            if em.get("fanart") or em.get("thumb"):
                                fan = _img_id(em.get("fanart") or em.get("thumb"))
                                break
                    if not fan:
                        fan = _img_id(rec.get("poster") or tdoc.get("poster_path") or "")
                    if fan:
                        rec["fanart"] = fan
                if not rec.get("plot") and tdoc.get("overview"):
                    rec["plot"] = clean_str(tdoc["overview"])
        else:
            if not rec.get("poster") or not rec.get("fanart") or not rec.get("plot") or not rec.get("imdb_id") or not rec.get("clearlogo") or not rec.get("release_date") or not rec.get("runtime_min"):
                tdoc = fetch_tmdb_movie(tid, title=title, year=yr)
                if not rec.get("imdb_id") and tdoc.get("imdb_id"):
                    rec["imdb_id"] = clean_str(tdoc["imdb_id"])
                if not rec.get("release_date") and tdoc.get("release_date"):
                    rec["release_date"] = clean_str(tdoc["release_date"])
                if not rec.get("runtime_min") and tdoc.get("runtime"):
                    rec["runtime_min"] = int(tdoc["runtime"])
                if not rec.get("poster") and tdoc.get("poster_path"):
                    rec["poster"] = _img_id(tdoc["poster_path"])
                if not rec.get("fanart") and tdoc.get("backdrop_path"):
                    rec["fanart"] = _img_id(tdoc["backdrop_path"])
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


def build_pack_spotlight(all_items, limit=12, fresh_slots=6, recent_slots=6):
    out, seen = [], set()
    newest_first = sorted(
        all_items,
        key=lambda x: (str(x.get("release_date") or ""), int(x.get("year") or 0), int(x.get("_seq_idx") or 0)),
        reverse=True,
    )
    recent_added = sorted(all_items, key=lambda x: int(x.get("_seq_idx") or 0), reverse=True)

    def make_spot_card(it, tag):
        tid = int(it.get("tmdb_id") or extract_tmdb_from_id(it.get("id")))
        prefix = "s" if it.get("media_type") == "episode" else "m"
        return {
            "id": f"{prefix}-{tid}" if tid > 0 else it.get("id", ""),
            "imdb_id": it.get("imdb_id", ""),
            "spotlight_tag": tag,
            "title": it.get("clean_name") or it.get("title") or "",
            "year": it.get("year", 0),
            "release_date": it.get("release_date", ""),
            "language": it.get("orig_lang") or it.get("language") or "z0",
            "poster": _img_id(it.get("poster")),
            "fanart": _img_id(it.get("fanart")),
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
        tid = int(mv.get("tmdb_id") or extract_tmdb_from_id(mv.get("id")))
        if not tid:
            continue
        tdoc = fetch_tmdb_movie(tid, title=mv.get("clean_name", ""), year=int(mv.get("year") or 0))
        btc = tdoc.get("belongs_to_collection")
        if not isinstance(btc, dict) or not btc.get("id"):
            continue
        cid = int(btc["id"])
        col_groups.setdefault(cid, []).append(mv)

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
        poster = _img_id(c_info.get("poster_path") or "")
        fanart = _img_id(c_info.get("backdrop_path") or "")

        movie_ids = []
        for mv in sorted(matched, key=lambda x: str(x.get("release_date") or x.get("year") or "")):
            mtid = int(mv.get("tmdb_id") or extract_tmdb_from_id(mv.get("id")))
            mid = f"m-{mtid}" if mtid else str(mv.get("id") or "")
            if mid and mid not in movie_ids:
                movie_ids.append(mid)
            if not poster and mv.get("poster"):
                poster = _img_id(mv["poster"])
            if not fanart and mv.get("fanart"):
                fanart = _img_id(mv["fanart"])

        collections_out.append({
            "id": f"col_{cid}",
            "slug": slug,
            "title": title,
            "poster": poster,
            "fanart": fanart,
            "movie_ids": movie_ids,
        })

    m_dir = PACK_DIRS["movies"][0]
    os.makedirs(m_dir, exist_ok=True)
    cf_path = os.path.join(m_dir, "m_cf.json")
    with open(cf_path, "w", encoding="utf-8") as f:
        json.dump(collections_out, f, ensure_ascii=False, indent=2)
        f.write("\n")
    _record_sync_file(cf_path, len(collections_out))
    print(f"[COLLECTIONS] Built m_cf.json ({len(collections_out)} strict TMDb collections)")


GDFLIX_ID_RE = re.compile(r"(?:gdflix|gdrex|ddflix|new\d+\.gdflix)\.[a-z0-9.-]+/(?:file|pack)/([A-Za-z0-9_-]+)", re.I)
YEAR_RE = re.compile(r"[([.]?((?:19|20)\d{2})[)\].]?")
RES_RE = re.compile(r"\b(2160p|4K|1080p|720p|480p)\b", re.I)
CODEC_RE = re.compile(r"\b(HEVC|x265|H\.?265|AV1|x264|H\.?264|AVC)\b", re.I)
SIZE_RE = re.compile(r"\[?(\d+(?:\.\d+)?)\s*(GB|MB|GiB|MiB)\]?", re.I)


def extract_title_year_from_filename(fname):
    s = clean_str(fname)
    s_no_br = re.sub(r"\[[^\]]*\]", " ", s)
    m_yr = YEAR_RE.search(s_no_br)
    year = int(m_yr.group(1)) if m_yr else 0
    if m_yr:
        raw_title = s_no_br[:m_yr.start()]
    else:
        raw_title = re.split(r"\b(?:2160p|1080p|720p|480p|4K|WEB-?DL|WEBRip|BluRay|Blu-Ray|REMUX|S\d{1,2})\b", s_no_br, maxsplit=1, flags=re.I)[0]
    clean_title = re.sub(r"[._]+", " ", raw_title)
    clean_title = re.sub(r"^[\W_]+|[\W_]+$", "", clean_title)
    clean_title = re.sub(r"\s+", " ", clean_title).strip()
    return clean_title or "Untitled", year


def parse_tg_post_to_data1(post):
    if not isinstance(post, dict):
        return []
    raw_txt = str(post.get("raw_text") or "")
    audio_tracks = post.get("audio_tracks") or []
    post_lang_blob = " ".join([raw_txt] + [str(a) for a in audio_tracks if isinstance(a, str)])

    post_langs = parse_langs_from_text(post_lang_blob, fallback_lang="")
    has_post_ta_hi = variant_has_tamil_or_hindi(post_langs, raw_desc=post_lang_blob, fallback_lang="")

    entries = []
    files = post.get("files") or []
    all_links = post.get("all_links") or []

    gd_urls = []
    for lk in all_links:
        if isinstance(lk, dict):
            u = str(lk.get("url") or "").strip()
            if "gdflix" in u.lower() or "gdrex" in u.lower() or "ddflix" in u.lower():
                gd_urls.append(u)

    for frow in files:
        if not isinstance(frow, dict):
            continue
        fname = clean_str(frow.get("filename") or "")
        durl = str(frow.get("download_url") or "").strip()
        if not fname:
            continue
        f_langs = parse_langs_from_text(f"{fname} {post_lang_blob}", fallback_lang="")
        if not variant_has_tamil_or_hindi(f_langs, raw_desc=f"{fname} {post_lang_blob}", fallback_lang=""):
            continue

        chosen_url = durl if ("gdflix" in durl.lower() or "gdrex" in durl.lower()) else ""
        if not chosen_url and gd_urls:
            chosen_url = gd_urls.pop(0)
        if not chosen_url:
            continue

        m_gd = GDFLIX_ID_RE.search(chosen_url)
        fid = m_gd.group(1) if m_gd else chosen_url.rstrip("/").split("/")[-1]
        if not fid:
            continue

        title, yr = extract_title_year_from_filename(fname)
        m_res = RES_RE.search(f"{frow.get('resolution') or ''} {fname}")
        res = m_res.group(1).upper() if m_res and m_res.group(1).lower() == "4k" else (m_res.group(1) if m_res else "1080p")
        m_cd = CODEC_RE.search(fname)
        codec = m_cd.group(1).upper() if m_cd else "HEVC"
        m_sz = SIZE_RE.search(fname)
        size_str = f"{m_sz.group(1)} {m_sz.group(2).upper()}" if m_sz else ""

        entries.append({
            "clean_name": title,
            "release_name": fname,
            "year": yr,
            "scraped_lang": "ta" if "Tamil" in f_langs else "hi",
            "source_site": "telegram_json",
            "tg_msg_id": post.get("id"),
            "tg_date": post.get("date") or "",
            "variants": [{
                "source": "gdflix",
                "file_id": fid,
                "version": res,
                "resolution": res,
                "codec": codec,
                "size": size_str,
                "raw_desc": f"{fname} | {post_lang_blob[:240]}",
                "available_languages": f_langs,
            }],
        })

    if not entries and has_post_ta_hi:
        for u in gd_urls:
            if "/pack/" in u.lower():
                continue
            m_gd = GDFLIX_ID_RE.search(u)
            if not m_gd:
                continue
            fid = m_gd.group(1)
            first_line = next((ln.strip() for ln in raw_txt.splitlines() if ln.strip() and not ln.strip().startswith("http")), "")
            title, yr = extract_title_year_from_filename(first_line or fid)
            m_res = RES_RE.search(raw_txt)
            res = m_res.group(1) if m_res else "1080p"
            m_cd = CODEC_RE.search(raw_txt)
            codec = m_cd.group(1).upper() if m_cd else "HEVC"
            entries.append({
                "clean_name": title,
                "release_name": first_line or title,
                "year": yr,
                "scraped_lang": "ta" if "Tamil" in post_langs else "hi",
                "source_site": "telegram_json",
                "tg_msg_id": post.get("id"),
                "tg_date": post.get("date") or "",
                "variants": [{
                    "source": "gdflix",
                    "file_id": fid,
                    "version": res,
                    "resolution": res,
                    "codec": codec,
                    "size": "",
                    "raw_desc": f"{first_line} | {post_lang_blob[:240]}",
                    "available_languages": post_langs,
                }],
            })

    return entries


def prepare_data_1(raw_source_items, tg_input_path=None):
    os.makedirs(DATA1_DIR, exist_ok=True)
    tvtoon_out = os.path.join(DATA1_DIR, "tvtoon_data.json")
    with open(tvtoon_out, "w", encoding="utf-8") as f:
        json.dump({"source": "tvtoon", "count": len(raw_source_items), "items": raw_source_items}, f, ensure_ascii=False, indent=2)

    tg_items = []
    cand_paths = [p for p in (tg_input_path, os.path.join(DATA1_DIR, "tg_raw_upload.json"), os.path.join(BASE_DIR, "Movies_&_Music___Community.json")) if p and os.path.exists(p)]
    for cp in cand_paths[:1]:
        try:
            with open(cp, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            posts = loaded.get("items", []) if isinstance(loaded, dict) else (loaded if isinstance(loaded, list) else [])
            for p in posts:
                tg_items.extend(parse_tg_post_to_data1(p))
            break
        except Exception as e:
            print(f"[WARN] TG JSON parse failed ({cp}): {e}")

    tg_out = os.path.join(DATA1_DIR, "tg_data.json")
    with open(tg_out, "w", encoding="utf-8") as f:
        json.dump({"source": "telegram_json", "count": len(tg_items), "items": tg_items}, f, ensure_ascii=False, indent=2)

    print(f"[DATA-1] Wrote tvtoon_data.json ({len(raw_source_items)} items) & tg_data.json ({len(tg_items)} TA/HI GDFlix items)")
    return raw_source_items + tg_items


def write_flat_3json_pack_v2(pack, p_dir, spot_name, items):
    """Write flat JSON files (movies.json, series.json, tvshows.json) with no language/year folders."""
    os.makedirs(p_dir, exist_ok=True)
    spot_rows = build_pack_spotlight(items, limit=12, fresh_slots=6, recent_slots=6)
    spot_path = os.path.join(p_dir, spot_name)
    with open(spot_path, "w", encoding="utf-8") as f:
        json.dump(spot_rows, f, ensure_ascii=False, indent=2)
        f.write("\n")
    _record_sync_file(spot_path, len(spot_rows))

    p_movies, p_series, p_tvshows = [], [], []
    for rec in items:
        clean = to_v2_clean_record(rec, pack)
        if rec.get("media_type") == "episode" or rec.get("episodes"):
            g_str = str(clean.get("genres") or "").lower()
            if pack == "tvshows" or any(x in g_str for x in ("reality", "talk", "news", "soap")):
                p_tvshows.append(clean)
            else:
                p_series.append(clean)
        else:
            p_movies.append(clean)

    file_specs = (
        ("movies.json", p_movies, "versions"),
        ("series.json", p_series, "episodes"),
        ("tvshows.json", p_tvshows, "episodes"),
    )
    for fname, arr, ckey in file_specs:
        if not arr and pack == "tvshows" and fname != "tvshows.json":
            continue
        out_path = os.path.join(p_dir, fname)
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(dump_compact_children(arr, ckey))
        _record_sync_file(out_path, len(arr))

    print(f"[V2 FLAT {pack}] movies={len(p_movies)} | series={len(p_series)} | tvshows={len(p_tvshows)} | {spot_name}={len(spot_rows)}")


def write_year_sharded_pack_v2(pack, p_dir, prefix, child_key, spot_name, items):
    os.makedirs(p_dir, exist_ok=True)
    items.sort(key=lambda x: (str(x.get("release_date") or ""), int(x.get("year") or 0), int(x.get("_seq_idx") or 0)))

    # Flat 3-JSON packs: kids, animes, kdrama, tvshows (no ko/ja/ta/hi sub-folder clutter)
    if pack in ("kids", "animes", "kdrama", "tvshows"):
        write_flat_3json_pack_v2(pack, p_dir, spot_name, items)
        return

    spot_rows = build_pack_spotlight(items, limit=12, fresh_slots=6, recent_slots=6)
    spot_path = os.path.join(p_dir, spot_name)
    with open(spot_path, "w", encoding="utf-8") as f:
        json.dump(spot_rows, f, ensure_ascii=False, indent=2)
        f.write("\n")
    _record_sync_file(spot_path, len(spot_rows))

    lang_year_map = {lc: {} for lc in LANG_CODES}
    for rec in items:
        clean_rec = to_v2_clean_record(rec, pack)
        lc = to_pack_lang_code(clean_rec.get("language"))
        yr = int(clean_rec.get("year") or 0)
        yr_key = str(yr) if 1900 <= yr <= 2100 else "other"
        lang_year_map[lc].setdefault(yr_key, []).append(clean_rec)

    file_count = 0
    for lc in LANG_CODES:
        yr_buckets = lang_year_map[lc]
        if not yr_buckets:
            continue
        lang_dir = os.path.join(p_dir, lc)
        os.makedirs(lang_dir, exist_ok=True)
        for yr_key, rows in sorted(yr_buckets.items()):
            out_path = os.path.join(lang_dir, f"{yr_key}.json")
            with open(out_path, "w", encoding="utf-8") as f:
                f.write(dump_compact_children(rows, child_key))
            _record_sync_file(out_path, len(rows))
            file_count += 1

    print(f"[V2 BUILD {pack}] total={len(items)} | {spot_name}={len(spot_rows)} | year_files={file_count}")



def seed_has_valid_links(row):
    if not isinstance(row, dict):
        return False
    if row.get("kind") == "show":
        for ep in (row.get("episodes") or []):
            if isinstance(ep, dict) and ep.get("file_id"):
                ep_blob = f"{ep.get('new_name', '')} {ep.get('version', '')} {ep.get('codec', '')}"
                if is_variant_allowed(ep_blob, ep.get("version", ""), "", ep.get("codec", ""), has_clean_hd=True):
                    return True
        return False
    else:
        for v in (row.get("variants") or []):
            if isinstance(v, dict) and v.get("file_id"):
                raw_desc = clean_str(v.get("raw_desc") or v.get("display_name") or "")
                langs = parse_langs_from_text(raw_desc, fallback_lang="")
                if variant_has_tamil_or_hindi(langs, raw_desc=raw_desc, fallback_lang=""):
                    sec = classify_stream_section(raw_desc, v.get("version", ""), v.get("resolution", ""))
                    if sec not in ("480p", "720p"):
                        return True
        return False


def is_already_complete_in_winners(row, winners):
    kind = "show" if row.get("kind") == "show" else "movie"
    prefix = "tv" if kind == "show" else "mv"
    tid = int(row.get("tmdb_id") or 0)
    imdb = clean_str(row.get("imdb_id") or "")
    nm = clean_str(row.get("clean_name") or row.get("release_name") or "").lower()
    yr = int(row.get("year") or 0)
    keys = []
    if tid > 0:
        keys.append(f"{prefix}:{tid}")
    if imdb:
        keys.append(f"{prefix}:{imdb}")
    if nm:
        keys.append(f"{prefix}:{nm}:{yr}")
    for k in keys:
        if k in winners:
            _, ex_rec = winners[k]
            if ex_rec.get("poster") and ex_rec.get("fanart") and ex_rec.get("plot"):
                return ex_rec
    return None



def step1_collect_tmdb_ids(rows, workers=10):
    """Step 1: Resolve and attach tmdb_id for all valid rows first."""
    print(f"[STEP 1 - IDS] Resolving TMDb IDs for {len(rows)} items...", flush=True)

    def _resolve_one(row):
        kind = "show" if row.get("kind") == "show" else "movie"
        raw_tmdb = int(row.get("tmdb_id") or extract_tmdb_from_id(row.get("id")) or 0)
        raw_imdb = clean_str(row.get("imdb_id") or "")
        title = clean_str(row.get("clean_name") or row.get("title") or row.get("release_name") or "")
        yr = int(row.get("year") or 0)

        if raw_tmdb > 0:
            return row, raw_tmdb
        if kind == "show":
            pack = fetch_tmdb_tv(0, imdb_id=raw_imdb, title=title, year=yr)
            tid = int((pack.get("doc") or {}).get("id") or 0)
        else:
            doc = fetch_tmdb_movie(0, imdb_id=raw_imdb, title=title, year=yr)
            tid = int(doc.get("id") or 0)
        if tid > 0:
            row["tmdb_id"] = tid
        return row, tid

    resolved = 0
    done = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        futs = [ex.submit(_resolve_one, r) for r in rows]
        for fut in as_completed(futs):
            done += 1
            try:
                _, tid = fut.result()
                if tid > 0:
                    resolved += 1
            except Exception:
                pass
            if done % 50 == 0 or done == len(futs):
                print(f"[STEP 1 - IDS] Progress: {done}/{len(futs)} (matched={resolved})", flush=True)
    return rows


def step2_enrich_from_tmdb_ids(rows, workers=10):
    """Step 2: Using resolved TMDb IDs, fetch full metadata & fill missing poster/fanart/logo."""
    print(f"[STEP 2 - META] Enriching {len(rows)} items using TMDb IDs...", flush=True)

    def _enrich_one(row):
        tid = int(row.get("tmdb_id") or 0)
        if tid <= 0 or not TMDB_KEY:
            return
        kind = "show" if row.get("kind") == "show" else "movie"
        title = clean_str(row.get("clean_name") or row.get("title") or row.get("release_name") or "")
        yr = int(row.get("year") or 0)
        if kind == "show":
            tv_pack = fetch_tmdb_tv(tid, imdb_id=clean_str(row.get("imdb_id") or ""), title=title, year=yr)
            doc = tv_pack.get("doc") or {}
            ep_map = tv_pack.get("episodes_map") or {}
            if doc:
                if not row.get("imdb_id") and tv_pack.get("imdb_id"):
                    row["imdb_id"] = clean_str(tv_pack["imdb_id"])
                if not row.get("release_date") and doc.get("first_air_date"):
                    row["release_date"] = clean_str(doc["first_air_date"])
                if not row.get("poster") and doc.get("poster_path"):
                    row["poster"] = _img_id(doc.get("poster_path"))
                # Series & TV Shows fanart fallback chain: backdrop -> first episode still -> poster
                fan = _img_id(doc.get("backdrop_path") or "")
                if not fan and ep_map:
                    for _, em in sorted(ep_map.items()):
                        if em.get("fanart") or em.get("thumb"):
                            fan = _img_id(em.get("fanart") or em.get("thumb"))
                            break
                if not fan:
                    fan = _img_id(row.get("poster") or doc.get("poster_path") or "")
                if fan and not row.get("fanart"):
                    row["fanart"] = fan
        else:
            doc = fetch_tmdb_movie(tid, imdb_id=clean_str(row.get("imdb_id") or ""), title=title, year=yr)
            if doc:
                if not row.get("imdb_id") and doc.get("imdb_id"):
                    row["imdb_id"] = clean_str(doc["imdb_id"])
                if not row.get("release_date") and doc.get("release_date"):
                    row["release_date"] = clean_str(doc["release_date"])
                if not row.get("runtime_min") and doc.get("runtime"):
                    row["runtime_min"] = int(doc["runtime"])
                if not row.get("poster") and doc.get("poster_path"):
                    row["poster"] = _img_id(doc.get("poster_path"))
                if not row.get("fanart"):
                    fan = _img_id(doc.get("backdrop_path") or doc.get("poster_path") or "")
                    if fan:
                        row["fanart"] = fan
                if not row.get("clearlogo"):
                    logo = fetch_movie_clearlogo(tid, row.get("imdb_id", ""))
                    if logo:
                        row["clearlogo"] = logo

    done = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        futs = [ex.submit(_enrich_one, r) for r in rows]
        for fut in as_completed(futs):
            done += 1
            try:
                fut.result()
            except Exception:
                pass
            if done % 50 == 0 or done == len(futs):
                print(f"[STEP 2 - META] Progress: {done}/{len(futs)}", flush=True)


def main():
    t0 = time.time()
    workers = 10
    backfill = False
    tg_file = None
    for arg in sys.argv[1:]:
        if arg.startswith("--workers="):
            workers = max(1, int(arg.split("=", 1)[1]))
        elif arg in ("--backfill", "--full"):
            backfill = True
        elif arg.startswith("--tg-json="):
            tg_file = arg.split("=", 1)[1]

    print("=" * 56)
    print(f"[START] Vault Build V2 | workers={workers} | backfill={backfill}")
    print(f"[PATHS] sources={SOURCES_DIR} -> out={STORE_DIR}")
    print("=" * 56)

    winners = load_existing_pack_records()
    existing_count = len(winners)
    print(f"[EXISTING] Loaded {existing_count} existing records from store_v2")

    tvtoon_items = load_all_source_items()
    combined_data1 = prepare_data_1(tvtoon_items, tg_input_path=tg_file)

    valid_rows = []
    skipped_nolink = 0
    for row in combined_data1:
        if seed_has_valid_links(row):
            valid_rows.append(row)
        else:
            skipped_nolink += 1
    print(f"[FILTER] Valid link items={len(valid_rows)} | Skipped 0-link items={skipped_nolink}", flush=True)

    need_tmdb_rows = []
    skipped_existing_tmdb = 0
    for row in valid_rows:
        if is_already_complete_in_winners(row, winners):
            skipped_existing_tmdb += 1
        else:
            need_tmdb_rows.append(row)
    print(f"[FILTER] Already in store (skip TMDb)={skipped_existing_tmdb} | Need TMDb fetch={len(need_tmdb_rows)}", flush=True)

    if TMDB_KEY and need_tmdb_rows:
        step1_collect_tmdb_ids(need_tmdb_rows, workers=workers)
        step2_enrich_from_tmdb_ids(need_tmdb_rows, workers=workers)

    seq_start = existing_count
    added_cnt, updated_cnt, skipped_empty_rec = 0, 0, 0
    for idx, row in enumerate(valid_rows, start=1):
        seq = seq_start + idx
        ex_rec = is_already_complete_in_winners(row, winners)
        if ex_rec:
            # Fast link-only merge without re-fetching TMDb
            dkey = ex_rec["_dedup_key"]
            old_pack, old_rec = winners[dkey]
            if row.get("kind") == "show":
                fast_eps = []
                for ep in (row.get("episodes") or []):
                    if not isinstance(ep, dict) or not ep.get("file_id"):
                        continue
                    s_num = int(ep.get("season") or 1)
                    e_num = int(ep.get("episode") or 0)
                    fast_eps.append({
                        "file_id": clean_str(ep["file_id"]),
                        "source": "gdflix",
                        "season": s_num,
                        "episode": e_num,
                        "version": clean_str(ep.get("version") or "1080p"),
                        "codec": clean_str(ep.get("codec") or ""),
                        "size": clean_str(ep.get("size") or ""),
                        "title": clean_str(ep.get("title") or f"Episode {e_num:02d}"),
                    })
                if not fast_eps:
                    skipped_empty_rec += 1
                    continue
                merged = merge_pack_record(old_rec, {"episodes": fast_eps})
            else:
                cand = []
                for v_idx, v in enumerate(row.get("variants") or [], start=1):
                    if not isinstance(v, dict) or not v.get("file_id"):
                        continue
                    raw_desc = clean_str(v.get("raw_desc") or v.get("display_name") or "")
                    langs = parse_langs_from_text(raw_desc, fallback_lang="")
                    if not variant_has_tamil_or_hindi(langs, raw_desc=raw_desc, fallback_lang=""):
                        continue
                    sz = clean_str(v.get("size") or "")
                    sz_gb = parse_size_gb(sz if sz else raw_desc)
                    v_tags, audio_list = parse_audio_info(raw_desc)
                    v_rec = {
                        "source": "gdflix",
                        "slot": clean_str(v.get("slot") or f"variant_{v_idx}"),
                        "version": clean_str(v.get("version") or "1080p"),
                        "resolution": clean_str(v.get("resolution") or "1080p"),
                        "codec": clean_str(v.get("codec") or "HEVC"),
                        "size": format_size_rounded(sz, sz_gb),
                        "file_id": clean_str(v["file_id"]),
                        "available_languages": langs,
                        "_raw_desc": raw_desc,
                        "_size_gb": sz_gb,
                        "_audio_rank": 3 if any(t in ("5.1", "7.1", "Atmos", "E-AC-3", "DTS-HD MA") for t in v_tags) else 2,
                    }
                    if audio_list:
                        v_rec["audio"] = audio_list
                    cand.append(v_rec)
                curated = select_curated_movie_versions(cand)
                if not curated:
                    skipped_empty_rec += 1
                    continue
                merged = merge_pack_record(old_rec, {"versions": curated})
            winners[dkey] = (old_pack, merged)
            updated_cnt += 1
            continue

        if row.get("kind") == "show":
            pack, rec = build_show_record(row, seq)
            if not rec.get("episodes"):
                skipped_empty_rec += 1
                continue
        else:
            pack, rec = build_movie_record(row, seq)
            if not rec.get("versions"):
                skipped_empty_rec += 1
                continue

        dkey = rec["_dedup_key"]
        if dkey in winners:
            old_pack, old_rec = winners[dkey]
            merged = merge_pack_record(old_rec, rec)
            winners[dkey] = (old_pack if is_admin_item(old_rec) else pack, merged)
            updated_cnt += 1
        else:
            winners[dkey] = (pack, rec)
            added_cnt += 1

    print(f"[MERGE] +{added_cnt} new | ~{updated_cnt} merged | total={len(winners)}")

    if backfill:
        backfill_missing_metadata(winners)

    grouped = {k: [] for k in PACK_DIRS}
    seen_per_pack = {k: set() for k in PACK_DIRS}
    for _, (pack, rec) in winners.items():
        has_links = bool(rec.get("episodes")) if (pack in ("series", "tvshows", "kdrama") or rec.get("media_type") == "episode") else bool(rec.get("versions"))
        if not has_links:
            continue
        dkey = rec.get("_dedup_key") or make_record_dedup_key(pack, rec)
        if dkey in seen_per_pack[pack]:
            continue
        seen_per_pack[pack].add(dkey)
        grouped[pack].append(rec)

    for pack, (p_dir, prefix, child_key, spot_name) in PACK_DIRS.items():
        write_year_sharded_pack_v2(pack, p_dir, prefix, child_key, spot_name, grouped[pack])

    build_strict_collections(grouped["movies"], workers=workers)
    write_sync_index()
    print("=" * 56)
    print(f"[V2 PIPELINE DONE] {round(time.time() - t0, 2)}s -> {STORE_DIR}")
    print("=" * 56)


if __name__ == "__main__":
    main()
