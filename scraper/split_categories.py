# -*- coding: utf-8 -*-
import os, re, json, html, time, socket, ssl, urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

_old_gai = socket.getaddrinfo
socket.getaddrinfo = lambda *a, **k: [r for r in _old_gai(*a, **k) if r[0] == socket.AF_INET]

_ctx = ssl.create_default_context()
_ctx.check_hostname = False
_ctx.verify_mode = ssl.CERT_NONE

TMDB_KEY = os.environ.get("TMDB_KEY", "051ccf72e026820cb53b8b8531b6a2ba")
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
MOVIES_DIR = os.path.join(DATA_DIR, "movies")
MOVIES_FILE = os.path.join(MOVIES_DIR, "movies.json")
LEGACY_MOVIES_FILE = os.path.join(DATA_DIR, "movies.json")
INDEX_FILE = os.path.join(MOVIES_DIR, "movies_index.json")

LANG_FILE_MAP = {
    "en": "movies_en.json",
    "hi": "movies_hi.json",
    "ta": "movies_ta.json",
    "te": "movies_te.json",
    "ml": "movies_ml.json",
    "kn": "movies_kn.json",
    "ko": "movies_ko.json",
    "ja": "movies_ja.json",
}

LANG_LABELS = {
    "en": "English",
    "hi": "Hindi",
    "ta": "Tamil",
    "te": "Telugu",
    "ml": "Malayalam",
    "kn": "Kannada",
    "ko": "Korean",
    "ja": "Japanese",
}

_TMDB_CACHE = {}


def clean_str(val):
    s = html.unescape(re.sub(r"<[^>]+>", "", str(val or "")))
    return re.sub(r"\s+", " ", s).strip()


def fetch_tmdb_movie(tmdb_id):
    tid = int(tmdb_id or 0)
    if not tid or not TMDB_KEY:
        return {}
    if tid in _TMDB_CACHE:
        return _TMDB_CACHE[tid]
    try:
        url = f"https://api.themoviedb.org/3/movie/{tid}?api_key={TMDB_KEY}"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        data = json.loads(urllib.request.urlopen(req, context=_ctx, timeout=10).read().decode("utf-8", "ignore"))
        if isinstance(data, dict) and data.get("id"):
            _TMDB_CACHE[tid] = data
            return data
    except Exception:
        pass
    _TMDB_CACHE[tid] = {}
    return {}


def resolve_orig_lang(movie, tmdb_doc):
    # Strictly use TMDb original_language first so dubbed movies stay in their original language file
    t_lang = str(tmdb_doc.get("original_language") or "").strip().lower()
    if t_lang:
        return t_lang if t_lang in LANG_FILE_MAP else "other"

    m_orig = str(movie.get("orig_lang") or "").strip().lower()
    if m_orig:
        return m_orig if m_orig in LANG_FILE_MAP else "other"

    m_lang = str(movie.get("lang") or "").strip().lower()
    if m_lang:
        return m_lang if m_lang in LANG_FILE_MAP else "other"

    return "other"


def parse_langs_from_text(text):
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


def normalize_version_entry(movie, idx, v):
    clean_name = clean_str(movie.get("clean_name") or movie.get("title") or "Movie")
    year = int(movie.get("year") or 0)
    disp = clean_str(v.get("display_name") or "")
    slot = clean_str(v.get("slot") or f"slot_{idx + 1}")
    size_str = clean_str(v.get("size") or "")

    if re.search(r"\b(?:2160p|4K|UHD)\b", disp + " " + str(v.get("version") or ""), re.I):
        ver = "4K UHD"
        res = "2160p"
    elif re.search(r"\b1080p\b", disp + " " + str(v.get("version") or ""), re.I):
        ver = "1080p Max" if slot == "max_1080p" else "1080p"
        res = "1080p"
    elif re.search(r"\b720p\b", disp + " " + str(v.get("version") or ""), re.I):
        ver = "720p"
        res = "720p"
    else:
        ver = clean_str(v.get("version") or "1080p")
        res = "1080p"

    codec_parts = []
    if re.search(r"\b(?:DV|DoVi)\b", disp + " " + str(v.get("version") or ""), re.I):
        codec_parts.append("DV")
    elif re.search(r"\bHDR\b", disp + " " + str(v.get("version") or ""), re.I):
        codec_parts.append("HDR")

    if re.search(r"\b(?:HEVC|x265|H265)\b", disp + " " + str(v.get("version") or ""), re.I):
        codec_parts.append("HEVC")
    elif re.search(r"\b(?:AVC|x264|H264)\b", disp + " " + str(v.get("version") or ""), re.I):
        codec_parts.append("AVC")
    else:
        raw_c = clean_str(v.get("codec") or "")
        if raw_c:
            codec_parts.append(raw_c)

    codec = " ".join(codec_parts).strip() or "AVC"
    yr_part = f" ({year})" if year else ""
    clean_disp = f"{clean_name}{yr_part} [{res}] [{codec}]" + (f" [{size_str}].mkv" if size_str else ".mkv")

    langs = parse_langs_from_text(disp)
    if not langs and movie.get("lang"):
        lbl = LANG_LABELS.get(str(movie.get("lang")).lower())
        if lbl:
            langs = [lbl]

    _, audio_list = parse_audio_info(disp)

    out_v = {
        "source": "gdflix",
        "slot": slot,
        "version": ver,
        "resolution": res,
        "codec": codec,
        "size": size_str,
        "file_id": clean_str(v.get("file_id") or ""),
        "display_name": clean_disp,
        "available_languages": langs,
    }
    if audio_list:
        out_v["audio"] = audio_list
    return out_v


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


def build_category_record(movie, seq_num, tmdb_doc):
    clean_name = clean_str(movie.get("clean_name") or movie.get("title") or "Movie")
    release_name = clean_str(movie.get("release_name") or movie.get("raw_title") or clean_name)
    year = int(movie.get("year") or tmdb_doc.get("release_date", "")[:4] or 0)

    orig_lang = resolve_orig_lang(movie, tmdb_doc)

    raw_vars = movie.get("variants") if isinstance(movie.get("variants"), list) else (
        movie.get("versions") if isinstance(movie.get("versions"), list) else []
    )
    versions = [normalize_version_entry(movie, i, v) for i, v in enumerate(raw_vars) if isinstance(v, dict) and v.get("file_id")]

    qualities = []
    audio_tags = []
    avail_langs = []

    for idx_v, vv in enumerate(versions):
        q = vv.get("version")
        if q and q not in qualities:
            qualities.append(q)
        raw_disp = ""
        if idx_v < len(raw_vars) and isinstance(raw_vars[idx_v], dict):
            raw_disp = raw_vars[idx_v].get("display_name") or raw_vars[idx_v].get("new_name") or ""
        v_tags, _ = parse_audio_info(raw_disp + " " + vv.get("display_name", ""))
        for t in v_tags:
            if t not in audio_tags:
                audio_tags.append(t)
        for lg in (vv.get("available_languages") or []):
            if lg not in avail_langs:
                avail_langs.append(lg)

    kodi_title = build_full_kodi_title(clean_name, release_name, year, qualities, audio_tags, avail_langs)

    plot = clean_str(tmdb_doc.get("overview") or movie.get("plot") or "")
    poster = clean_str((f"https://image.tmdb.org/t/p/original{tmdb_doc['poster_path']}" if tmdb_doc.get("poster_path") else "") or movie.get("poster") or "")
    fanart = clean_str((f"https://image.tmdb.org/t/p/original{tmdb_doc['backdrop_path']}" if tmdb_doc.get("backdrop_path") else "") or movie.get("fanart") or "")

    rec = {
        "id": f"mv-{seq_num:04d}",
        "tmdb_id": int(movie.get("tmdb_id") or 0),
        "imdb_id": clean_str(tmdb_doc.get("imdb_id") or movie.get("imdb_id") or ""),
        "clean_name": clean_name,
        "release_name": release_name,
        "year": year,
        "orig_lang": orig_lang,
        "qualities": qualities,
        "audio_tags": audio_tags,
        "available_languages": avail_langs,
        "kodi_title": kodi_title,
        "plot": plot,
        "poster": poster,
        "fanart": fanart,
    }
    if movie.get("clearlogo"):
        rec["clearlogo"] = clean_str(movie["clearlogo"])
    rec["versions"] = versions
    return rec


def dump_movies_compact_versions(items):
    lines = ["["]
    for i, item in enumerate(items):
        item_copy = dict(item)
        vers = item_copy.pop("versions", [])
        body = json.dumps(item_copy, ensure_ascii=False, indent=2)
        closing_idx = body.rfind("}")
        if closing_idx != -1:
            prefix = body[:closing_idx].rstrip()
            if not prefix.endswith("{"):
                prefix += ","
            ver_lines = []
            for vi, v in enumerate(vers):
                v_one_line = json.dumps(v, ensure_ascii=False, separators=(",", ": "))
                comma = "," if vi < len(vers) - 1 else ""
                ver_lines.append(f"    {v_one_line}{comma}")
            ver_block = '  "versions": [\n' + "\n".join(ver_lines) + "\n  ]"
            entry_str = f"{prefix}\n{ver_block}\n}}"
        else:
            entry_str = json.dumps(item, ensure_ascii=False, indent=2)

        if i < len(items) - 1:
            entry_str += ","
        lines.append(entry_str)
    lines.append("]")
    return "\n".join(lines) + "\n"


def main():
    t0 = time.time()
    src_file = MOVIES_FILE if os.path.exists(MOVIES_FILE) else LEGACY_MOVIES_FILE
    if not os.path.exists(src_file):
        print("[SPLIT] movies.json not found in data/movies/ or data/, skipping split.")
        return

    with open(src_file, "r", encoding="utf-8") as f:
        movies = json.load(f)

    if not isinstance(movies, list):
        print("[SPLIT] Invalid movies.json list.")
        return

    unique_tmdbs = sorted({int(m.get("tmdb_id") or 0) for m in movies if int(m.get("tmdb_id") or 0) > 0})
    with ThreadPoolExecutor(max_workers=10) as ex:
        futs = [ex.submit(fetch_tmdb_movie, tid) for tid in unique_tmdbs]
        for _ in as_completed(futs):
            pass

    buckets = {code: [] for code in LANG_FILE_MAP}
    buckets["other"] = []

    for idx, m in enumerate(movies, start=1):
        if not isinstance(m, dict):
            continue
        tid = int(m.get("tmdb_id") or 0)
        tdoc = _TMDB_CACHE.get(tid, {}) if tid else {}
        item = build_category_record(m, idx, tdoc)
        lang_key = item["orig_lang"] if item["orig_lang"] in buckets else "other"
        buckets[lang_key].append(item)

    os.makedirs(MOVIES_DIR, exist_ok=True)
    index_summary = {
        "total_movies": len(movies),
        "updated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "categories": {}
    }

    for code, items in buckets.items():
        fname = LANG_FILE_MAP.get(code, "movies_other.json")
        fpath = os.path.join(MOVIES_DIR, fname)
        with open(fpath, "w", encoding="utf-8") as f:
            f.write(dump_movies_compact_versions(items))
        index_summary["categories"][code] = {"file": f"data/movies/{fname}", "count": len(items)}
        print(f"[SPLIT] data/movies/{fname}: {len(items)} movies")

    with open(INDEX_FILE, "w", encoding="utf-8") as f:
        json.dump(index_summary, f, ensure_ascii=False, indent=2)

    print(f"[SPLIT DONE] Rebuilt all category files & data/movies/movies_index.json in {round(time.time() - t0, 2)}s")


if __name__ == "__main__":
    main()
