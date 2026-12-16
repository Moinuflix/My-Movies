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

KIDS_RE = re.compile(
    r"\b(?:chhota\s*bheem|motu\s*patlu|doraemon|nobita|shinchan|pokemon|ben\s*10|oggy|peppa\s*pig|"
    r"tom\s*(?:and|&)\s*jerry|toy\s*story|cars|frozen|moana|coco|encanto|minions|despicable\s*me|"
    r"kung\s*fu\s*panda|shrek|lion\s*king|ice\s*age|kids|cartoon)\b",
    re.I
)
ANIME_RE = re.compile(r"\b(?:anime|anilist|myanimelist|crunchyroll)\b", re.I)
TVSHOW_RE = re.compile(r"\b(?:master\s*chef|bigg\s*boss|podcast)\b", re.I)
KDRAMA_RE = re.compile(r"\b(?:k-?drama|korean\s*drama)\b", re.I)

_TMDB_MOVIE_CACHE = {}
_TMDB_TV_CACHE = {}
_TMDB_COL_CACHE = {}
_FANART_MOVIE_CACHE = {}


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


def fetch_tmdb_movie(tmdb_id, imdb_id="", title="", year=0):
    tid = int(tmdb_id or 0)
    key = f"mv:{tid}:{imdb_id}:{title}:{year}"
    if key in _TMDB_MOVIE_CACHE:
        return _TMDB_MOVIE_CACHE[key]

    doc = {}
    if tid and TMDB_KEY:
        d = fetch_json(f"https://api.themoviedb.org/3/movie/{tid}?api_key={TMDB_KEY}")
        if isinstance(d, dict) and d.get("id"):
            doc = d
    elif imdb_id and TMDB_KEY:
        fnd = fetch_json(f"https://api.themoviedb.org/3/find/{imdb_id}?api_key={TMDB_KEY}&external_source=imdb_id")
        res = (fnd.get("movie_results") or []) if isinstance(fnd, dict) else []
        if res and res[0].get("id"):
            doc = fetch_tmdb_movie(res[0]["id"])
    elif title and TMDB_KEY:
        q = urllib.parse.quote(title)
        yr_q = f"&year={int(year)}" if int(year or 0) > 1900 else ""
        srch = fetch_json(f"https://api.themoviedb.org/3/search/movie?api_key={TMDB_KEY}&query={q}{yr_q}")
        res = (srch.get("results") or []) if isinstance(srch, dict) else []
        if res and res[0].get("id"):
            doc = fetch_tmdb_movie(res[0]["id"])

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
            doc = d
    elif imdb_id and TMDB_KEY:
        fnd = fetch_json(f"https://api.themoviedb.org/3/find/{imdb_id}?api_key={TMDB_KEY}&external_source=imdb_id")
        res = (fnd.get("tv_results") or []) if isinstance(fnd, dict) else []
        if res and res[0].get("id"):
            doc = fetch_tmdb_tv(res[0]["id"]).get("doc") or {}
    elif title and TMDB_KEY:
        q = urllib.parse.quote(title)
        yr_q = f"&first_air_date_year={int(year)}" if int(year or 0) > 1900 else ""
        srch = fetch_json(f"https://api.themoviedb.org/3/search/tv?api_key={TMDB_KEY}&query={q}{yr_q}")
        res = (srch.get("results") or []) if isinstance(srch, dict) else []
        if res and res[0].get("id"):
            doc = fetch_tmdb_tv(res[0]["id"]).get("doc") or {}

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


def parse_langs_from_text(text, fallback_lang=""):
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
    if not found and fallback_lang:
        lbl = LANG_LABELS.get(to_pack_lang_code(fallback_lang))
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


def build_kodi_title(clean_name, release_name, year, qualities, audio_tags, avail_langs):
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


def winner_rank_tuple(rec):
    a_score = int(rec.get("_audio_score") or 2)
    yr = int(rec.get("year") or 0)
    ts = int(rec.get("_collected_ts") or 0)
    ott = str(rec.get("ott_tag") or "").upper()
    ott_rank = OTT_PRIORITY.get(ott, 1 if ott else 0)
    seq_idx = int(rec.get("_seq_idx") or 0)
    return (a_score, yr, ott_rank, ts, seq_idx)


def is_admin_item(rec):
    if not isinstance(rec, dict):
        return False
    src = str(rec.get("source_site") or rec.get("added_by") or "").strip().lower()
    if src in ("admin", "admin.html", "manual", "custom"):
        return True
    s_url = str(rec.get("source_url") or "").strip()
    return not s_url.startswith("http")


def merge_child_arrays(old_arr, new_arr, keys):
    out = []
    seen = set()
    for arr in (old_arr or [], new_arr or []):
        if not isinstance(arr, list):
            continue
        for item in arr:
            if not isinstance(item, dict):
                continue
            sig = tuple(str(item.get(k) or "").strip().lower() for k in keys)
            if any(sig) and sig in seen:
                continue
            if any(sig):
                seen.add(sig)
            out.append(item)
    return out


def merge_pack_record(existing_rec, incoming_rec):
    if not isinstance(existing_rec, dict):
        return incoming_rec
    if not isinstance(incoming_rec, dict):
        return existing_rec

    admin_locked = is_admin_item(existing_rec)
    merged = dict(existing_rec)

    for fld in ("tmdb_id", "imdb_id", "ott_tag", "clean_name", "release_name", "year", "orig_lang", "plot", "poster", "fanart", "clearlogo", "kodi_title"):
        ov = merged.get(fld)
        nv = incoming_rec.get(fld)
        if not ov and nv:
            merged[fld] = nv
        elif not admin_locked and fld in ("poster", "fanart", "clearlogo", "plot", "kodi_title") and nv:
            merged[fld] = nv

    for list_fld in ("qualities", "audio_tags", "available_languages"):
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

    if not merged.get("source_url") and incoming_rec.get("source_url"):
        merged["source_url"] = incoming_rec["source_url"]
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
    for pack, (p_dir, prefix, _, spot_name) in PACK_DIRS.items():
        if not os.path.isdir(p_dir):
            continue
        for fn in sorted(os.listdir(p_dir)):
            if not fn.endswith(".json") or fn == spot_name or fn == "m_cf.json":
                continue
            fpath = os.path.join(p_dir, fn)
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
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            arr = loaded.get("items", []) if isinstance(loaded, dict) else (loaded if isinstance(loaded, list) else [])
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
    tmdb_id = int(tdoc.get("id") or raw_tmdb or 0)
    imdb_id = clean_str(tdoc.get("imdb_id") or raw_imdb)

    if tdoc.get("title"):
        clean_name = clean_str(tdoc["title"])
    if tdoc.get("release_date") and len(str(tdoc["release_date"])) >= 4:
        year = int(str(tdoc["release_date"])[:4])

    orig_lang = to_pack_lang_code(tdoc.get("original_language") or scraped_lang)
    genres = [g["name"] for g in (tdoc.get("genres") or []) if g.get("name")]
    pack = choose_pack_bucket("movie", clean_name, release_name, orig_lang, genres)

    poster = f"https://image.tmdb.org/t/p/original{tdoc['poster_path']}" if tdoc.get("poster_path") else ""
    fanart = f"https://image.tmdb.org/t/p/original{tdoc['backdrop_path']}" if tdoc.get("backdrop_path") else ""
    plot = clean_str(tdoc.get("overview") or release_name)
    clearlogo = fetch_movie_clearlogo(tmdb_id, imdb_id)

    yr_part = f" ({year})" if year else ""
    qualities, audio_tags, avail_langs, versions = [], [], [], []
    has_51 = False
    only_20 = False

    for idx, v in enumerate(seed_item.get("variants") or [], start=1):
        if not isinstance(v, dict) or not v.get("file_id"):
            continue
        raw_desc = clean_str(v.get("raw_desc") or v.get("display_name") or "")
        ver = clean_str(v.get("version") or "1080p")
        res = clean_str(v.get("resolution") or "1080p")
        codec = clean_str(v.get("codec") or "AVC")
        sz = clean_str(v.get("size") or "")
        slot = clean_str(v.get("slot") or f"variant_{idx}")

        langs = parse_langs_from_text(raw_desc, fallback_lang=scraped_lang)
        v_tags, audio_list = parse_audio_info(raw_desc)
        if any(t in ("5.1", "7.1", "Atmos", "E-AC-3", "DTS-HD MA") for t in v_tags):
            has_51 = True
        elif "2.0" in v_tags:
            only_20 = True

        if ver and ver not in qualities:
            qualities.append(ver)
        for t in v_tags:
            if t not in audio_tags:
                audio_tags.append(t)
        for lg in langs:
            if lg not in avail_langs:
                avail_langs.append(lg)

        disp = f"{clean_name}{yr_part} [{res}] [{codec}]" + (f" [{sz}].mkv" if sz else ".mkv")
        v_rec = {
            "source": "gdflix",
            "slot": slot,
            "version": ver,
            "resolution": res,
            "codec": codec,
            "size": sz,
            "file_id": clean_str(v["file_id"]),
            "display_name": disp,
            "available_languages": langs,
        }
        if audio_list:
            v_rec["audio"] = audio_list
        versions.append(v_rec)

    a_score = 4 if has_51 else (1 if only_20 else int(seed_item.get("audio_score") or 2))
    _, prefix_id, _, _ = PACK_DIRS[pack]
    dedup_key = f"mv:{tmdb_id}" if tmdb_id else (f"mv:{imdb_id}" if imdb_id else f"mv:{clean_name.lower()}:{year}")

    rec = {
        "id": f"{prefix_id}-{seq_num:04d}",
        "tmdb_id": tmdb_id,
        "imdb_id": imdb_id,
        "ott_tag": ott_tag,
        "media_type": "movie",
        "clean_name": clean_name,
        "release_name": release_name,
        "year": year,
        "orig_lang": orig_lang,
        "qualities": qualities,
        "audio_tags": audio_tags,
        "available_languages": avail_langs,
        "kodi_title": build_kodi_title(clean_name, release_name, year, qualities, audio_tags, avail_langs),
        "plot": plot,
        "poster": poster,
        "fanart": fanart,
        "source_site": clean_str(seed_item.get("source_site") or "tvtoon"),
        "source_url": clean_str(seed_item.get("source_url") or ""),
        "versions": versions,
        "_dedup_key": dedup_key,
        "_audio_score": a_score,
        "_collected_ts": int(seed_item.get("collected_ts") or 0),
        "_seq_idx": int(seed_item.get("_load_order") or seq_num),
    }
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
    tmdb_id = int(tdoc.get("id") or raw_tmdb or 0)
    imdb_id = clean_str(tv_pack.get("imdb_id") or raw_imdb)

    if tdoc.get("name"):
        clean_name = clean_str(tdoc["name"])
    if tdoc.get("first_air_date") and len(str(tdoc["first_air_date"])) >= 4:
        year = int(str(tdoc["first_air_date"])[:4])

    orig_lang = to_pack_lang_code(tdoc.get("original_language") or scraped_lang)
    genres = [g["name"] for g in (tdoc.get("genres") or []) if g.get("name")]
    pack = choose_pack_bucket("show", clean_name, release_name, orig_lang, genres)

    poster = f"https://image.tmdb.org/t/p/original{tdoc['poster_path']}" if tdoc.get("poster_path") else ""
    fanart = f"https://image.tmdb.org/t/p/original{tdoc['backdrop_path']}" if tdoc.get("backdrop_path") else ""
    plot = clean_str(tdoc.get("overview") or release_name)

    episodes, quals = [], []
    for ep in (seed_item.get("episodes") or []):
        if not isinstance(ep, dict) or not ep.get("file_id"):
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
        "orig_lang": orig_lang,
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
        key=lambda x: (int(x.get("year") or 0), int(x.get("_collected_ts") or 0), int(x.get("_seq_idx") or 0)),
        reverse=True,
    )
    recent_added = list(reversed(all_items))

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


def build_strict_collections(movie_items):
    col_groups = {}
    for mv in movie_items or []:
        tid = int(mv.get("tmdb_id") or 0)
        if not tid:
            continue
        tdoc = fetch_tmdb_movie(tid)
        btc = tdoc.get("belongs_to_collection")
        if not isinstance(btc, dict) or not btc.get("id"):
            continue
        cid = int(btc["id"])
        col_groups.setdefault(cid, []).append(mv)

    collections_out = []
    for cid in sorted(col_groups.keys()):
        matched = col_groups[cid]
        if len(matched) < 2:
            continue
        c_info = fetch_tmdb_collection(cid)
        title = clean_str(c_info.get("name") or f"Collection {cid}")
        slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or f"col-{cid}"
        poster = f"https://image.tmdb.org/t/p/original{c_info['poster_path']}" if c_info.get("poster_path") else ""
        fanart = f"https://image.tmdb.org/t/p/original{c_info['backdrop_path']}" if c_info.get("backdrop_path") else ""

        tmdb_ids, movie_ids = [], []
        for mv in sorted(matched, key=lambda x: int(x.get("year") or 0)):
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
            "collection_id": cid,
            "slug": slug,
            "title": title,
            "poster": poster,
            "fanart": fanart,
            "tmdb_ids": tmdb_ids,
            "movie_ids": movie_ids,
        })

    m_dir = PACK_DIRS["movies"][0]
    os.makedirs(m_dir, exist_ok=True)
    cf_path = os.path.join(m_dir, "m_cf.json")
    with open(cf_path, "w", encoding="utf-8") as f:
        json.dump(collections_out, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(f"[COLLECTIONS] Built m_cf.json ({len(collections_out)} strict TMDb collections)")


def main():
    t0 = time.time()
    workers = 10
    for arg in sys.argv[1:]:
        if arg.startswith("--workers="):
            workers = max(1, int(arg.split("=", 1)[1]))

    winners = load_existing_pack_records()
    existing_count = len(winners)

    raw_items = load_all_source_items()
    if not raw_items and not winners:
        print("[BUILD] No items found in store/_sources/*.json or existing packs")
        return

    if TMDB_KEY and raw_items:
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = []
            for row in raw_items:
                if row.get("kind") == "show":
                    futs.append(ex.submit(fetch_tmdb_tv, row.get("tmdb_id"), row.get("imdb_id", ""), row.get("clean_name", ""), row.get("year", 0)))
                else:
                    futs.append(ex.submit(fetch_tmdb_movie, row.get("tmdb_id"), row.get("imdb_id", ""), row.get("clean_name", ""), row.get("year", 0)))
            for fut in as_completed(futs):
                try:
                    fut.result()
                except Exception:
                    pass

    seq_start = existing_count
    for idx, row in enumerate(raw_items, start=1):
        seq = seq_start + idx
        if row.get("kind") == "show":
            if not row.get("episodes"):
                continue
            pack, rec = build_show_record(row, seq)
        else:
            pack, rec = build_movie_record(row, seq)

        dkey = rec["_dedup_key"]
        if dkey in winners:
            old_pack, old_rec = winners[dkey]
            merged = merge_pack_record(old_rec, rec)
            if winner_rank_tuple(rec) > winner_rank_tuple(old_rec) and not is_admin_item(old_rec):
                merged = merge_pack_record(rec, old_rec)
            winners[dkey] = (old_pack if is_admin_item(old_rec) else pack, merged)
        else:
            winners[dkey] = (pack, rec)

    grouped = {k: [] for k in PACK_DIRS}
    for _, (pack, rec) in winners.items():
        grouped[pack].append(rec)

    for pack, (p_dir, prefix, child_key, spot_name) in PACK_DIRS.items():
        os.makedirs(p_dir, exist_ok=True)
        grouped[pack].sort(key=lambda x: int(x.get("_seq_idx") or 0))
        spot_rows = build_pack_spotlight(grouped[pack], limit=12, fresh_slots=6, recent_slots=6)

        spot_path = os.path.join(p_dir, spot_name)
        with open(spot_path, "w", encoding="utf-8") as f:
            json.dump(spot_rows, f, ensure_ascii=False, indent=2)
            f.write("\n")

        lang_buckets = {lc: [] for lc in LANG_CODES}
        for rec in grouped[pack]:
            clean_rec = {k: v for k, v in rec.items() if not k.startswith("_")}
            lc = to_pack_lang_code(clean_rec.get("orig_lang"))
            lang_buckets[lc].append(clean_rec)

        for lc in LANG_CODES:
            fpath = os.path.join(p_dir, f"{prefix}_{lc}.json")
            with open(fpath, "w", encoding="utf-8") as f:
                f.write(dump_compact_children(lang_buckets[lc], child_key))

        print(f"[BUILD {pack}] total={len(grouped[pack])} | {spot_name}={len(spot_rows)}")

    build_strict_collections(grouped["movies"])
    print(f"[BUILD DONE] Completed in {round(time.time() - t0, 2)}s (hub_feed.json removed)")


if __name__ == "__main__":
    main()
