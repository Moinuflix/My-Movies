# -*- coding: utf-8 -*-
import os, re, sys, json, html, time, hashlib, socket, ssl, urllib.parse, urllib.request
from urllib.parse import urljoin
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor

try:
    from patch_version_rules_2 import normalize_and_order_versions
except Exception:
    def normalize_and_order_versions(versions, target_langs=("Tamil", "Hindi"), max_per_codec_res=2, require_target_lang=False):
        return versions or []

_old_gai = socket.getaddrinfo
socket.getaddrinfo = lambda *a, **k: [r for r in _old_gai(*a, **k) if r[0] == socket.AF_INET]

_ctx = ssl.create_default_context()
_ctx.check_hostname = False
_ctx.verify_mode = ssl.CERT_NONE

SITE_BASE = os.environ.get("TVTOON_BASE", "https://v1.tamiltvtoons.sbs").rstrip("/")
STORE_ROOT = os.environ.get("STORE_ROOT", "bin/store_v1")
MISSING_DIR = os.path.join(STORE_ROOT, "_missing")
TMDB_KEY = os.environ.get("TMDB_KEY", "051ccf72e026820cb53b8b8531b6a2ba")
FANART_KEY = os.environ.get("FANART_KEY", "b207628faa5a1fc82f7dc07575c224f7")

TARGET_LANGS = ("Tamil", "Hindi")
MOVIE_ALLOWED_RES = ("720p", "1080p", "4K UHD")
SERIES_ALLOWED_RES = ("1080p", "4K UHD")
NORMAL_KEYS = ("id", "imdb_id", "title", "year", "release_date", "runtime_min", "language")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Referer": SITE_BASE + "/",
}

KIDS_RE = re.compile(
    r"\b(?:chhota\s*bheem|motu\s*patlu|doraemon|nobita|shinchan|pokemon|ben\s*10|oggy|peppa\s*pig|"
    r"tom\s*(?:and|&)\s*jerry|toy\s*story|cars|frozen|moana|coco|encanto|minions|despicable\s*me|"
    r"kung\s*fu\s*panda|shrek|lion\s*king|ice\s*age|kids|cartoon)\b", re.I
)
ANIME_RE = re.compile(r"\b(?:anime|anilist|myanimelist|crunchyroll)\b", re.I)
TVSHOW_RE = re.compile(r"\b(?:master\s*chef|bigg\s*boss|cooku\s*with\s*comali|podcast|reality|talk\s*show)\b", re.I)
PART_RE = re.compile(r"\b(?:part|vol(?:ume)?|chapter)\s*[-:.]?\s*(\d+|i{1,3}|iv|v)\b", re.I)

LANG_LABELS = {
    "ta": "Tamil", "hi": "Hindi", "te": "Telugu", "ml": "Malayalam",
    "kn": "Kannada", "en": "English", "ja": "Japanese", "ko": "Korean",
}
LANG_ALIASES = {
    "tamil": "ta", "tam": "ta", "ta": "ta",
    "hindi": "hi", "hin": "hi", "hi": "hi",
    "telugu": "te", "tel": "te", "te": "te",
    "malayalam": "ml", "mal": "ml", "ml": "ml",
    "kannada": "kn", "kan": "kn", "kn": "kn",
    "english": "en", "eng": "en", "en": "en",
    "japanese": "ja", "jap": "ja", "ja": "ja",
    "korean": "ko", "kor": "ko", "ko": "ko",
}

OTT_PATTERNS = (
    (r"\b(?:NF|NETFLIX)\b", "NF"),
    (r"\b(?:AMZN|AMAZON|PRIME|APTV)\b", "AMZN"),
    (r"\b(?:HOTSTAR|JIOHOTSTAR|HS|DSNP|DISNEY)\b", "HOTSTAR"),
    (r"\b(?:ZEE5|ZEE)\b", "ZEE5"),
    (r"\b(?:SUNXT|SUN\s*NXT)\b", "SUNXT"),
    (r"\b(?:SONYLIV|SONY\s*LIV)\b", "SONYLIV"),
    (r"\bAHA\b", "AHA"),
    (r"\b(?:JC|JIOCINEMA|JIO)\b", "JC"),
    (r"\b(?:JIOHS|JHS)\b", "JIOHS"),
    (r"\b(?:YT|YOUTUBE)\b", "YT"),
    (r"\b(?:APPLE|APPLETV|ATV\+)\b", "APPLE"),
    (r"\b(?:LIONSGATE|LGP)\b", "LIONSGATE"),
    (r"\b(?:MX|MXPLAYER)\b", "MX"),
    (r"\bHOICHOI\b", "HOICHOI"),
    (r"\b(?:EROS|EROSNOW)\b", "EROS"),
    (r"\bVOOT\b", "VOOT"),
    (r"\b(?:ALT|ALTBALAJI)\b", "ALT"),
    (r"\bMUBI\b", "MUBI"),
    (r"\bCRUNCHYROLL\b", "CRUNCHYROLL"),
    (r"\bDISCOVERY\b", "DISCOVERY"),
    (r"\bTUBI\b", "TUBI"),
    (r"\bSHAHID\b", "SHAHID"),
)
BLURAY_RE = re.compile(r"\b(?:BluRay|Blu-Ray|BDRip|BRRip|REMUX)\b", re.I)

def _is_ott_or_bluray(text):
    return bool(parse_ott(text) or BLURAY_RE.search(str(text or "")))

OTT_CODE_RE = re.compile(
    r"\b(?:NF|AMZN|HOTSTAR|ZEE5|SUNXT|SONYLIV|AHA|JC|JIOHS|YT|APPLE|LIONSGATE|MX|HOICHOI|EROS|VOOT|ALT|MUBI|CRUNCHYROLL|DISCOVERY|TUBI|SHAHID)\b",
    re.I,
)

_TMDB_CACHE = {}
_LOGO_CACHE = {}


def clean_str(val):
    s = html.unescape(re.sub(r"<[^>]+>", "", str(val or "")))
    return re.sub(r"\s+", " ", s).strip()


def img_id(path_or_url):
    s = clean_str(path_or_url)
    return s.rstrip("/").split("/")[-1] if s else ""


def norm_lang(raw):
    c = clean_str(raw).lower()
    return LANG_ALIASES.get(c, c if c in LANG_LABELS else "en")


def extract_res_tag(text):
    m = re.search(r"\b(4K UHD|2160p|4K|1080p|720p|480p)\b", str(text or ""), re.I)
    if not m:
        return ""
    tok = m.group(1).upper()
    if tok in ("4K UHD", "2160P", "4K"):
        return "4K UHD"
    return tok.lower()


def extract_rip_tag(text, fallback_otts=()):
    """Prefer explicit OTT tag (e.g. NF, AMZN, HOTSTAR) over generic WEB when available."""
    s = str(text or "")
    ott_hits = parse_ott(s)
    if ott_hits:
        return ott_hits[0]
    if fallback_otts:
        return str(fallback_otts[0]).upper()
    if re.search(r"\b(?:BluRay|Blu-Ray|BDRip|BRRip|REMUX)\b", s, re.I):
        return "BluRay"
    if re.search(r"\b(?:WEB-DL|WEBRip|WEB)\b", s, re.I):
        return "WEB"
    if re.search(r"\b(?:HDRip|HDTV)\b", s, re.I):
        return "HD"
    return "WEB"


def resolve_art_badge(qualities, raw_blob="", ott_list=()):
    q_set = {str(q).upper() for q in (qualities or [])}
    if any("4K" in q or "2160" in q for q in q_set) or re.search(r"\b(?:4K|2160p)\b", str(raw_blob), re.I):
        return "4K"
    if "1080P" in q_set or re.search(r"\b1080p\b", str(raw_blob), re.I):
        return "HD"
    if re.search(r"\b(?:BluRay|Blu-Ray|BDRip|BRRip|REMUX)\b", str(raw_blob), re.I):
        return "BluRay"
    if "720P" in q_set:
        return "HD"
    if ott_list:
        return str(ott_list[0]).upper()
    return "WEB"


def format_runtime_hr(mins):
    try:
        m = int(mins or 0)
    except Exception:
        m = 0
    if m <= 0:
        return ""
    h, rem = divmod(m, 60)
    if h and rem:
        return f"{h} hr {rem} mins"
    if h:
        return f"{h} hr"
    return f"{rem} mins"


def format_us_date(iso_date):
    s = clean_str(iso_date)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        y, mo, d = s.split("-")
        return f"{mo}/{d}/{y}"
    return s


def extract_tmdb_mpaa(doc, kind):
    if not isinstance(doc, dict):
        return ""
    if kind == "movie":
        rel_dates = ((doc.get("release_dates") or {}).get("results")) or []
        for pref_cc in ("IN", "US", "GB"):
            for row in rel_dates:
                if str(row.get("iso_3166_1") or "").upper() == pref_cc:
                    for item in (row.get("release_dates") or []):
                        cert = clean_str(item.get("certification") or "")
                        if cert:
                            return f"Rated {cert}" if pref_cc == "US" and len(cert) <= 2 else cert
    else:
        ratings = ((doc.get("content_ratings") or {}).get("results")) or []
        for pref_cc in ("IN", "US", "GB"):
            for row in ratings:
                if str(row.get("iso_3166_1") or "").upper() == pref_cc:
                    cert = clean_str(row.get("rating") or "")
                    if cert:
                        return cert
    return ""


def build_hero_bars(doc, kind, year, rel_date, runtime_min, genres_str, ott_list, badge):
    mpaa = extract_tmdb_mpaa(doc, kind)
    primary_genre = clean_str((genres_str or "").split(",")[0])
    rt_txt = format_runtime_hr(runtime_min)
    date_lbl = format_us_date(rel_date) or (str(year) if year else "")
    ott_lbl = ott_list[0] if ott_list else ""

    meta_parts = [x for x in (badge, date_lbl, mpaa, primary_genre, rt_txt, ott_lbl) if x]
    meta_bar = " | ".join(meta_parts)

    vote_avg = doc.get("vote_average") if isinstance(doc, dict) else None
    tmdb_score = round(float(vote_avg), 1) if vote_avg else 0.0
    rel_us = format_us_date(rel_date)
    rating_parts = []
    if tmdb_score > 0:
        rating_parts.append(f"TMDB {tmdb_score}")
    if rel_us:
        rating_parts.append(f"Released {rel_us}")
    ratings_bar = " | ".join(rating_parts)
    return mpaa, tmdb_score, meta_bar, ratings_bar


def detect_part_num(title, raw_title=""):
    for txt in (title, raw_title):
        m = PART_RE.search(str(txt or ""))
        if m:
            tok = m.group(1).upper()
            roman = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5}
            return roman.get(tok, int(tok) if tok.isdigit() else 1)
    return None


def parse_size_gb(text):
    m = re.search(r"(\d+(?:\.\d+)?)\s*(TB|GB|MB)\b", str(text or "").replace(",", "."), re.I)
    if not m:
        return 0.0
    val = float(m.group(1))
    unit = m.group(2).upper()
    if unit == "TB":
        return val * 1024.0
    if unit == "MB":
        return val / 1024.0
    return val


def round_size_gb(gb):
    val = float(gb or 0.0)
    if val <= 0:
        return 0
    return max(1, int(round(val)))


def format_size_rounded(size_text):
    raw = clean_str(size_text)
    if not raw:
        return ""
    m = re.search(r"(\d+(?:\.\d+)?)\s*(TB|GB|MB)\b", raw.replace(",", "."), re.I)
    if not m:
        return raw
    unit = m.group(2).upper()
    if unit == "MB":
        val_mb = float(m.group(1))
        if val_mb < 512.0:
            return f"{int(round(val_mb))} MB"
        return f"{round_size_gb(val_mb / 1024.0)} GB"
    gb = parse_size_gb(raw)
    return f"{round_size_gb(gb)} GB" if gb > 0 else raw


def rewrite_format_rounded_size(fmt_str):
    s = str(fmt_str or "")
    if not s:
        return s
    def _rep(m):
        return format_size_rounded(m.group(0))
    return re.sub(r"\b\d+(?:[.,]\d+)?\s*(?:TB|GB|MB)\b", _rep, s, flags=re.I)


def _source_priority_rank(fmt):
    """OTT rip (NF, AMZN, HOTSTAR, etc.) > BluRay > generic WEB / HD."""
    s = str(fmt or "")
    if parse_ott(s):
        return 3
    if BLURAY_RE.search(s):
        return 2
    if re.search(r"\b(?:WEB-DL|WEBRip|WEB|HD)\b", s, re.I):
        return 1
    return 0


def _movie_version_score(v):
    """v2 priority: Tamil > Hindi -> 4K UHD > 1080p > 720p -> OTT > BluRay > WEB -> Atmos/TrueHD/DTS-HD MA > E-AC-3 > AC-3 > 2.0 -> HEVC > AVC."""
    fmt = str((v or {}).get("format") or "")
    langs = [str(x).lower() for x in ((v or {}).get("languages") or [])]

    if re.search(r"\b(?:Tam|Tamil)\b", fmt, re.I) or "tamil" in langs or "ta" in langs:
        lang_rank = 2
    elif re.search(r"\b(?:Hin|Hindi)\b", fmt, re.I) or "hindi" in langs or "hi" in langs:
        lang_rank = 1
    else:
        lang_rank = 0

    res = extract_res_tag(fmt)
    res_rank = {"4K UHD": 3, "1080p": 2, "720p": 1}.get(res, 0)
    src_rank = _source_priority_rank(fmt)

    if re.search(r"\b(?:Atmos|TrueHD|DTS-HD\s*MA)\b", fmt, re.I):
        aud_rank = 4
    elif re.search(r"\b(?:E-AC-3|DDP|DD\+)\b", fmt, re.I):
        aud_rank = 3
    elif re.search(r"\b(?:AC-3|AC3|DD)\b", fmt, re.I):
        aud_rank = 2
    elif re.search(r"\b2\.0\b", fmt):
        aud_rank = 1
    else:
        aud_rank = 0

    codec_rank = 2 if re.search(r"\b(?:HEVC|x265|H265)\b", fmt, re.I) else (1 if re.search(r"\b(?:AVC|x264|H264)\b", fmt, re.I) else 0)
    return (lang_rank, res_rank, src_rank, aud_rank, codec_rank)


def _episode_version_score(ep):
    fmt = str((ep or {}).get("format") or "")
    res = extract_res_tag(fmt)
    res_rank = {"4K UHD": 2, "1080p": 1}.get(res, 0)
    src_rank = _source_priority_rank(fmt)
    return (res_rank, src_rank)


def dedupe_versions_by_size(versions):
    """v2 Movies: allow 720p/1080p/4K UHD (skip 480p); on same rounded GB keep 1 best link (OTT preferred over WEB)."""
    by_fid = {}
    no_fid = []
    for v in (versions or []):
        if not isinstance(v, dict):
            continue
        fmt = rewrite_format_rounded_size(str(v.get("format") or ""))
        res = extract_res_tag(fmt) or "1080p"
        if res not in MOVIE_ALLOWED_RES:
            continue
        vc = dict(v)
        vc["format"] = fmt
        fid = str(vc.get("file_id") or "").strip().lower()
        if fid:
            if fid not in by_fid or _movie_version_score(vc) > _movie_version_score(by_fid[fid]):
                by_fid[fid] = vc
        else:
            no_fid.append(vc)

    candidates = list(by_fid.values()) + no_fid
    best_by_gb = {}
    zero_gb = []
    for vc in candidates:
        r_gb = round_size_gb(parse_size_gb(vc["format"]))
        if r_gb > 0:
            if r_gb not in best_by_gb or _movie_version_score(vc) > _movie_version_score(best_by_gb[r_gb]):
                best_by_gb[r_gb] = vc
        else:
            zero_gb.append(vc)

    ordered = sorted(best_by_gb.values(), key=_movie_version_score, reverse=True) + sorted(zero_gb, key=_movie_version_score, reverse=True)
    kept = []
    for idx, vc in enumerate(ordered, 1):
        res = extract_res_tag(vc["format"]) or "1080p"
        vc["id"] = f"v{idx:03d}"
        slot_base = "4k" if res == "4K UHD" else res.lower()
        vc["slot"] = f"{slot_base}_{idx}"
        kept.append(vc)
    return kept


def dedupe_episodes_by_size(episodes):
    """v2 Series & TV Shows: allow ONLY 1080p and 4K UHD; if same episode+res has OTT and WEB, prefer OTT."""
    kept, seen_fid, best_ep_res = [], set(), {}
    for ep in (episodes or []):
        if not isinstance(ep, dict):
            continue
        fid = str(ep.get("file_id") or "").strip().lower()
        sn = int(ep.get("season") or 1)
        en = int(ep.get("episode") or 1)
        fmt = rewrite_format_rounded_size(str(ep.get("format") or ""))
        res = extract_res_tag(fmt)
        if res not in SERIES_ALLOWED_RES:
            continue
        if fid:
            fkey = (sn, en, fid)
            if fkey in seen_fid:
                continue
            seen_fid.add(fkey)
        ec = dict(ep)
        ec["format"] = fmt
        r_gb = round_size_gb(parse_size_gb(fmt))
        ekey = (sn, en, res, r_gb)
        if ekey not in best_ep_res or _episode_version_score(ec) > _episode_version_score(best_ep_res[ekey]):
            best_ep_res[ekey] = ec

    kept = list(best_ep_res.values())
    kept.sort(
        key=lambda x: (
            int(x.get("season") or 1),
            int(x.get("episode") or 1),
            0 if extract_res_tag(x.get("format")) == "4K UHD" else 1,
            -_source_priority_rank(x.get("format")),
        )
    )
    return kept


def fetch_text(url, timeout=15, retries=3):
    last_err = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            return urllib.request.urlopen(req, context=_ctx, timeout=timeout).read().decode("utf-8", "ignore")
        except Exception as e:
            last_err = e
            if attempt < retries - 1:
                time.sleep(0.8 * (attempt + 1))
    raise last_err


def fetch_json(url, timeout=10):
    try:
        return json.loads(fetch_text(url, timeout=timeout, retries=2))
    except Exception:
        return {}


def extract_title_fallback(page_html, page_url):
    h1 = re.search(r"<h1[^>]*>(.*?)</h1>", page_html, re.I | re.S)
    if h1 and clean_str(h1.group(1)):
        return clean_str(h1.group(1))
    og = re.search(r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)', page_html, re.I)
    if og and clean_str(og.group(1)):
        return clean_str(og.group(1))
    tt = re.search(r"<title[^>]*>(.*?)</title>", page_html, re.I | re.S)
    if tt and clean_str(tt.group(1)):
        return re.sub(r"\s*[-|–]\s*TamilTVToons.*$", "", clean_str(tt.group(1)), flags=re.I).strip()
    slug = page_url.rstrip("/").split("/")[-1]
    return re.sub(r"[-_]+", " ", slug).strip()


def parse_ott(blob):
    found = []
    txt = str(blob or "")
    for pat, tag in OTT_PATTERNS:
        if re.search(pat, txt, re.I) and tag not in found:
            found.append(tag)
    return found


def parse_languages(blob, fallback_lang=""):
    txt = str(blob or "")
    m = re.search(r"\[([^\]]+)\]", txt)
    target = m.group(1) if m else txt
    found = []
    checks = (
        (r"\b(?:Tam|Tamil)\b", "Tamil"),
        (r"\b(?:Hin|Hindi)\b", "Hindi"),
        (r"\b(?:Tel|Telugu)\b", "Telugu"),
        (r"\b(?:Mal|Malayalam)\b", "Malayalam"),
        (r"\b(?:Kan|Kannada)\b", "Kannada"),
        (r"\b(?:Eng|English)\b", "English"),
        (r"\b(?:Kor|Korean)\b", "Korean"),
        (r"\b(?:Jap|Japanese)\b", "Japanese"),
    )
    for pat, lbl in checks:
        if re.search(pat, target, re.I) and lbl not in found:
            found.append(lbl)
    if not found and fallback_lang:
        lbl = LANG_LABELS.get(norm_lang(fallback_lang))
        if lbl:
            found.append(lbl)
    return found


def parse_audio(blob):
    txt = str(blob or "")
    tags = []
    if re.search(r"\b(7\.1|5\.1|2\.0)\b", txt):
        ch = re.search(r"\b(7\.1|5\.1|2\.0)\b", txt).group(1)
        tags.append(ch)
    if re.search(r"\b(?:DDP|DD\+|E-AC-3)\b", txt, re.I):
        tags.append("E-AC-3")
    elif re.search(r"\bTrueHD\b", txt, re.I):
        tags.append("TrueHD")
    elif re.search(r"\bDTS-HD\s*MA\b", txt, re.I):
        tags.append("DTS-HD MA")
    elif re.search(r"\b(?:DD|AC3|AC-3)\b", txt, re.I):
        tags.append("AC-3")
    if re.search(r"\bAtmos\b", txt, re.I):
        tags.append("Atmos")
    out = []
    for t in tags:
        if t not in out:
            out.append(t)
    return out


def pick_links_url(page_html, page_url):
    slug = page_url.rstrip("/").split("/")[-1]
    base_slug = re.sub(r"-in-(?:hindi|tamil|telugu|malayalam|kannada|english)(?:-\d+)?$", "", slug, flags=re.I)
    cands = re.findall(r'href=["\'](https?://links\.tamiltvtoons\.[^"\']+)["\']', page_html, re.I)
    skip = ("movie-collection", "collection-in-this-site", "/category/", "/tag/", "/page/")
    cands = [html.unescape(u.strip()) for u in cands if not any(w in u.lower() for w in skip)]
    for u in cands:
        cs = u.rstrip("/").split("/")[-1].lower()
        if cs == slug.lower() or (base_slug.lower() and base_slug.lower() in cs):
            return u
    return cands[0] if cands else f"https://links.tamiltvtoons.sbs/{base_slug}/"


def _has_target_lang(ver_obj, fallback_langs=()):
    fmt = str((ver_obj or {}).get("format") or "")
    if re.search(r"\b(?:Tam|Tamil|Hin|Hindi)\b", fmt, re.I):
        return True
    v_langs = (ver_obj or {}).get("languages") or fallback_langs or []
    return any(str(lg).strip().lower() in ("tamil", "hindi", "ta", "hi") for lg in v_langs)


def filter_versions_require_tamil_or_hindi(versions, fallback_langs=()):
    kept = []
    for v in (versions or []):
        if isinstance(v, dict) and _has_target_lang(v, fallback_langs=fallback_langs):
            kept.append(v)
    return kept


def fetch_tmdb_meta(kind, tmdb_id, imdb_id, title, year):
    tid = int(tmdb_id or 0)
    ck = f"{kind}:{tid}:{imdb_id}:{title}:{year}"
    if ck in _TMDB_CACHE:
        return _TMDB_CACHE[ck]

    doc, ep_map, real_imdb = {}, {}, clean_str(imdb_id)
    if TMDB_KEY:
        ep_type = "tv" if kind == "show" else "movie"
        append_q = "release_dates" if kind == "movie" else "content_ratings"
        if tid:
            doc = fetch_json(f"https://api.themoviedb.org/3/{ep_type}/{tid}?api_key={TMDB_KEY}&append_to_response={append_q}")
        elif real_imdb:
            fnd = fetch_json(f"https://api.themoviedb.org/3/find/{real_imdb}?api_key={TMDB_KEY}&external_source=imdb_id")
            arr = (fnd.get(f"{ep_type}_results") or []) if isinstance(fnd, dict) else []
            if arr and arr[0].get("id"):
                tid = int(arr[0]["id"])
                doc = fetch_json(f"https://api.themoviedb.org/3/{ep_type}/{tid}?api_key={TMDB_KEY}&append_to_response={append_q}")
        elif title:
            q = urllib.parse.quote(title)
            yr_q = (f"&first_air_date_year={year}" if kind == "show" else f"&year={year}") if year > 1900 else ""
            srch = fetch_json(f"https://api.themoviedb.org/3/search/{ep_type}?api_key={TMDB_KEY}&query={q}{yr_q}")
            arr = (srch.get("results") or []) if isinstance(srch, dict) else []
            if arr and arr[0].get("id"):
                tid = int(arr[0]["id"])
                doc = fetch_json(f"https://api.themoviedb.org/3/{ep_type}/{tid}?api_key={TMDB_KEY}&append_to_response={append_q}")

        if isinstance(doc, dict) and doc.get("id"):
            tid = int(doc["id"])
            if not real_imdb:
                if doc.get("imdb_id"):
                    real_imdb = clean_str(doc["imdb_id"])
                elif kind == "show":
                    ext = fetch_json(f"https://api.themoviedb.org/3/tv/{tid}/external_ids?api_key={TMDB_KEY}")
                    real_imdb = clean_str(ext.get("imdb_id") or "")
            if kind == "show":
                for s in (doc.get("seasons") or []):
                    sn = int(s.get("season_number") or 0)
                    if sn <= 0:
                        continue
                    sd = fetch_json(f"https://api.themoviedb.org/3/tv/{tid}/season/{sn}?api_key={TMDB_KEY}")
                    for ep in (sd.get("episodes") or []):
                        en = int(ep.get("episode_number") or 0)
                        if en > 0:
                            ep_map[(sn, en)] = {
                                "title": clean_str(ep.get("name")) or f"Episode {en:02d}",
                                "fanart": img_id(ep.get("still_path") or ""),
                            }
        else:
            doc = {}

    res = {"doc": doc, "tmdb_id": tid, "imdb_id": real_imdb, "ep_map": ep_map}
    _TMDB_CACHE[ck] = res
    return res


def fetch_logo_id(kind, tmdb_id, imdb_id):
    lookup = clean_str(imdb_id) or (str(int(tmdb_id)) if int(tmdb_id or 0) > 0 else "")
    ck = f"{kind}:{lookup}:{tmdb_id}"
    if ck in _LOGO_CACHE:
        return _LOGO_CACHE[ck]

    logo = ""
    if lookup and FANART_KEY:
        ep = "tv" if kind == "show" else "movies"
        fd = fetch_json(f"https://webservice.fanart.tv/v3/{ep}/{lookup}?api_key={FANART_KEY}")
        if isinstance(fd, dict):
            keys = ("hdtvlogo", "clearlogo") if kind == "show" else ("hdmovielogo", "movielogo")
            for k in keys:
                arr = fd.get(k) or []
                if arr:
                    best = sorted(arr, key=lambda x: int(x.get("likes") or 0), reverse=True)[0]
                    logo = img_id(best.get("url") or "")
                    if logo:
                        break

    if not logo and int(tmdb_id or 0) > 0 and TMDB_KEY:
        ep_type = "tv" if kind == "show" else "movie"
        imgs = fetch_json(f"https://api.themoviedb.org/3/{ep_type}/{int(tmdb_id)}/images?api_key={TMDB_KEY}&include_image_language=en,ta,hi,null")
        logos = (imgs.get("logos") or []) if isinstance(imgs, dict) else []
        if logos:
            best = sorted(logos, key=lambda x: (1 if x.get("iso_639_1") in ("en", "ta", "hi") else 0, int(x.get("width") or 0)), reverse=True)[0]
            logo = img_id(best.get("file_path") or "")

    _LOGO_CACHE[ck] = logo
    return logo


def fetch_4k_landscape_id(kind, tmdb_id, fallback_fanart=""):
    """Pick highest-resolution (4K / 3840x2160) backdrop/landscape image ID from TMDB."""
    tid = int(tmdb_id or 0)
    if not tid or not TMDB_KEY:
        return fallback_fanart
    ep_type = "tv" if kind == "show" else "movie"
    imgs = fetch_json(f"https://api.themoviedb.org/3/{ep_type}/{tid}/images?api_key={TMDB_KEY}&include_image_language=null,en,ta,hi")
    bds = (imgs.get("backdrops") or []) if isinstance(imgs, dict) else []
    if not bds:
        return fallback_fanart
    best = sorted(
        bds,
        key=lambda x: (
            1 if int(x.get("width") or 0) >= 3840 else (1 if int(x.get("width") or 0) >= 1920 else 0),
            1 if not x.get("iso_639_1") else 0,
            int(x.get("width") or 0),
            float(x.get("vote_average") or 0.0),
        ),
        reverse=True,
    )[0]
    return img_id(best.get("file_path") or "") or fallback_fanart


def extract_studio_info(doc):
    if not isinstance(doc, dict):
        return "", ""
    companies = doc.get("production_companies") or []
    for c in companies:
        if isinstance(c, dict) and c.get("name"):
            return clean_str(c["name"]), img_id(c.get("logo_path") or "")
    return "", ""


def detect_pack_and_subtype(kind, title, rel_name, orig_lang, genres):
    """Strict non-overlap priority: k_pack -> a_pack -> d_pack -> b_pack -> s_pack / m_pack."""
    g_set = {g.lower() for g in genres}
    blob = f"{title} {rel_name}".lower()
    is_tv = (kind == "show") and (bool(TVSHOW_RE.search(blob)) or any(g in g_set for g in ("reality", "talk", "news", "soap")))
    subtype = "tvshows" if is_tv else ("series" if kind == "show" else "movies")
    if KIDS_RE.search(blob) or "kids" in g_set or ("animation" in g_set and "family" in g_set and orig_lang != "ja"):
        return "k_pack", subtype
    if ANIME_RE.search(blob) or (orig_lang == "ja" and "animation" in g_set):
        return "a_pack", subtype
    if orig_lang == "ko":
        return "d_pack", subtype
    return ("b_pack", "tvshows") if subtype == "tvshows" else (("s_pack", "series") if subtype == "series" else ("m_pack", "movies"))


def make_prefix(pack, subtype):
    if pack in ("m_pack", "s_pack", "b_pack"):
        return pack[0]
    return {"k_pack": "k", "a_pack": "a", "d_pack": "d"}[pack] + {"movies": "m", "series": "s", "tvshows": "b"}[subtype]


def discover_urls(section, start_page=1, end_page=2):
    urls, seen = [], set()
    pg = max(1, int(start_page))
    while True:
        if end_page > 0 and pg > end_page:
            break
        candidates = (
            [f"{SITE_BASE}/{section}/"]
            if pg == 1
            else [
                f"{SITE_BASE}/{section}/page/{pg}/",
                f"{SITE_BASE}/page/{pg}/",
                f"{SITE_BASE}/{section}/?paged={pg}",
            ]
        )
        pat = (
            r'href=["\']((?:https?://[^"\']*tamiltvtoons[^"\']*)?/(?:series|tv-show)/[A-Za-z0-9\-]+/?)["\']'
            if section == "series"
            else r'href=["\'](https?://v1\.tamiltvtoons\.sbs/movie/[a-z0-9\-]+/?)["\']'
        )
        page_found = 0
        for u in candidates:
            try:
                h = fetch_text(u)
                for m in re.findall(pat, h, re.I):
                    nu = re.sub(r"^https?://[^/]+", SITE_BASE, urljoin(SITE_BASE + "/", html.unescape(m.strip()))).rstrip("/") + "/"
                    if nu not in seen:
                        seen.add(nu)
                        urls.append(nu)
                        page_found += 1
                if page_found > 0:
                    break
            except Exception:
                pass
        if end_page == 0 and page_found == 0:
            break
        pg += 1
    return urls


def extract_gd_file_ids(links_html):
    out, seen = [], set()
    txt = str(links_html or "")
    for m in re.finditer(r'(?:data-url|href)=["\'](https?://[^"\']*(?:gdlink|gdflix)[^"\']*/(?:file/|download\.php\?id=)([A-Za-z0-9?=&_-]+))["\']', txt, re.I):
        fid = m.group(2).strip()
        if fid and fid not in seen:
            seen.add(fid)
            out.append((m, fid))
    return out


def scrape_movie(url, idx):
    mh = fetch_text(url)
    raw_t = extract_title_fallback(mh, url)
    lh = fetch_text(pick_links_url(mh, url))
    gd_hits = extract_gd_file_ids(lh)
    if not gd_hits:
        print(f"[SKIP] movie no gd links -> {raw_t} ({url})")
        return None

    yr_m = re.search(r"\((\d{4})\)", raw_t)
    raw_yr = int(yr_m.group(1)) if yr_m else 0
    clean_t = re.split(r"\(\d{4}\)|\b(?:Season\s*\d+|S\d{1,2}|480p|720p|1080p|2160p|4K|WEB-DL|BluRay)\b", raw_t, maxsplit=1, flags=re.I)[0].strip(" -|:") or raw_t

    tm = re.search(r"themoviedb\.org/movie/(\d+)", mh, re.I)
    im = re.search(r"imdb\.com/title/(tt\d+)", mh, re.I)
    meta = fetch_tmdb_meta("movie", int(tm.group(1)) if tm else 0, im.group(1) if im else "", clean_t, raw_yr)
    doc, tid, imdb_id = meta["doc"], meta["tmdb_id"] or idx, meta["imdb_id"]

    title = clean_str(doc.get("title") or clean_t)
    rel_date = clean_str(doc.get("release_date") or "")
    year = int(rel_date[:4]) if len(rel_date) >= 4 else (raw_yr or 2026)
    orig_lang = norm_lang(doc.get("original_language") or "en")
    genres = [clean_str(g.get("name")) for g in (doc.get("genres") or []) if g.get("name")]
    pack, subtype = detect_pack_and_subtype("movie", title, raw_t, orig_lang, genres)
    item_id = f"{make_prefix(pack, subtype)}-{tid}"

    header_blob = f"{raw_t} {clean_str(lh[:2000])}"
    ott_list = parse_ott(header_blob)
    root_audio = parse_audio(header_blob)
    root_langs = parse_languages(raw_t, fallback_lang=orig_lang)

    versions = []
    for m, fid in gd_hits:
        chunk = clean_str(lh[max(0, m.start() - 600):min(len(lh), m.end() + 200)])
        ver = extract_res_tag(chunk) or "1080p"
        if ver not in MOVIE_ALLOWED_RES:
            continue
        chunk_otts = parse_ott(chunk)
        for ot in chunk_otts:
            if ot not in ott_list:
                ott_list.append(ot)
        rip = chunk_otts[0] if chunk_otts else ("BluRay" if BLURAY_RE.search(chunk) else "WEB")
        sm = re.search(r"([\d.]+)\s*(GB|MB)", chunk, re.I)
        sz = format_size_rounded(f"{sm.group(1)} {sm.group(2).upper()}") if sm else ""
        codec = "HEVC" if re.search(r"\b(?:HEVC|x265|H265)\b", chunk, re.I) else "AVC"

        v_langs = parse_languages(chunk, fallback_lang="") or root_langs
        for lg in v_langs:
            if lg not in root_langs:
                root_langs.append(lg)
        v_audio = parse_audio(chunk) or root_audio
        for au in v_audio:
            if au not in root_audio:
                root_audio.append(au)

        audio_txt = " ".join(v_audio) if v_audio else "E-AC-3 5.1"
        lang_txt = " + ".join(v_langs) if v_langs else LANG_LABELS.get(orig_lang, "English")
        slot_base = "4k" if ver == "4K UHD" else ver.lower()
        versions.append({
            "id": f"v{len(versions)+1:03d}",
            "source": "gdflix",
            "slot": f"{slot_base}_{len(versions)+1}",
            "format": " | ".join([x for x in (ver, rip, codec, sz, audio_txt, lang_txt) if x]),
            "file_id": fid,
        })

    ordered_versions = normalize_and_order_versions(
        versions,
        target_langs=TARGET_LANGS,
        max_per_codec_res=4,
        require_target_lang=True,
    )
    filtered_versions = filter_versions_require_tamil_or_hindi(ordered_versions, fallback_langs=root_langs)
    final_versions = dedupe_versions_by_size(filtered_versions)
    if not final_versions:
        print(f"[SKIP] movie no Tamil/Hindi -> {item_id} | {title} | langs={root_langs}")
        return None

    quals = []
    for v in final_versions:
        r = extract_res_tag(v.get("format"))
        if r and r not in quals:
            quals.append(r)

    col = doc.get("belongs_to_collection")
    part_num = detect_part_num(title, raw_t)
    col_obj = None
    if isinstance(col, dict) and col.get("id"):
        col_obj = {
            "id": f"col_{col['id']}",
            "name": clean_str(col.get("name") or ""),
            "poster": img_id(col.get("poster_path") or ""),
            "fanart": img_id(col.get("backdrop_path") or ""),
        }
        if part_num is not None:
            col_obj["part"] = part_num

    genres_str = ", ".join(genres)
    badge = resolve_art_badge(quals, header_blob, ott_list=ott_list)
    mpaa, tmdb_score, meta_bar, ratings_bar = build_hero_bars(
        doc, "movie", year, rel_date, doc.get("runtime"), genres_str, ott_list, badge
    )
    base_fanart = img_id(doc.get("backdrop_path") or "")
    hq_fanart = fetch_4k_landscape_id("movie", tid, fallback_fanart=base_fanart)
    studio_name, studio_logo = extract_studio_info(doc)

    rec = {
        "id": item_id,
        "imdb_id": imdb_id,
        "title": title,
        "year": year,
        "release_date": rel_date,
        "runtime_min": doc.get("runtime") or None,
        "language": orig_lang,
        "ott": ott_list,
        "studio": studio_name,
        "genres": genres_str,
        "qualities": quals,
        "languages": root_langs,
        "audio": root_audio,
        "meta_bar": meta_bar,
        "ratings_bar": ratings_bar,
        "plot": clean_str(doc.get("overview") or raw_t),
        "art": {
            "badge": badge,
            "poster": img_id(doc.get("poster_path") or ""),
            "fanart": hq_fanart,
            "landscape": hq_fanart,
            "logo": fetch_logo_id("movie", tid, imdb_id),
            "studio_logo": studio_logo,
        },
        "collection": col_obj,
        "versions": final_versions,
    }
    if mpaa:
        rec["mpaa"] = mpaa
    if tmdb_score > 0:
        rec["rating"] = tmdb_score
    if part_num is not None:
        rec["part"] = part_num
    return pack, subtype, rec


def scrape_show(url, idx):
    sh = fetch_text(url)
    raw_t = extract_title_fallback(sh, url)
    lh = fetch_text(pick_links_url(sh, url))
    gd_hits = extract_gd_file_ids(lh)
    if not gd_hits:
        print(f"[SKIP] series no gd links -> {raw_t} ({url})")
        return None

    yr_m = re.search(r"\((\d{4})\)", raw_t)
    raw_yr = int(yr_m.group(1)) if yr_m else 0
    clean_t = re.split(r"\(\d{4}\)|\b(?:Season\s*\d+|S\d{1,2}|480p|720p|1080p|2160p|4K)\b", raw_t, maxsplit=1, flags=re.I)[0].strip(" -|:") or raw_t

    tm = re.search(r"themoviedb\.org/tv/(\d+)", sh, re.I)
    meta = fetch_tmdb_meta("show", int(tm.group(1)) if tm else 0, "", clean_t, raw_yr)
    doc, tid, imdb_id, ep_map = meta["doc"], meta["tmdb_id"] or idx, meta["imdb_id"], meta["ep_map"]

    title = clean_str(doc.get("name") or clean_t)
    rel_date = clean_str(doc.get("first_air_date") or "")
    year = int(rel_date[:4]) if len(rel_date) >= 4 else (raw_yr or 2026)
    orig_lang = norm_lang(doc.get("original_language") or "en")
    genres = [clean_str(g.get("name")) for g in (doc.get("genres") or []) if g.get("name")]
    pack, subtype = detect_pack_and_subtype("show", title, raw_t, orig_lang, genres)
    item_id = f"{make_prefix(pack, subtype)}-{tid}"

    poster = img_id(doc.get("poster_path") or "")
    base_fanart = img_id(doc.get("backdrop_path") or "")
    fanart = fetch_4k_landscape_id("show", tid, fallback_fanart=base_fanart)

    header_blob = f"{raw_t} {clean_str(lh[:2000])}"
    ott_list = parse_ott(header_blob)
    root_audio = parse_audio(header_blob) or ["5.1", "E-AC-3"]
    root_langs = parse_languages(raw_t, fallback_lang=orig_lang)

    if not any(lg in TARGET_LANGS for lg in root_langs):
        print(f"[SKIP] series no Tamil/Hindi -> {item_id} | {title} | langs={root_langs}")
        return None

    episodes, quals = [], []
    for m, fid in gd_hits:
        chunk = clean_str(lh[max(0, m.start() - 1500):min(len(lh), m.end() + 500)])
        se = re.search(r"\bS(\d{1,2})E(\d{1,3})\b", chunk, re.I)
        sn, en = (int(se.group(1)), int(se.group(2))) if se else (1, len(episodes) + 1)
        ver = extract_res_tag(chunk)
        if ver not in SERIES_ALLOWED_RES:
            continue
        if ver not in quals:
            quals.append(ver)
        chunk_otts = parse_ott(chunk)
        for ot in chunk_otts:
            if ot not in ott_list:
                ott_list.append(ot)
        rip = chunk_otts[0] if chunk_otts else ("BluRay" if BLURAY_RE.search(chunk) else "WEB")
        sm = re.search(r"([\d.]+)\s*(GB|MB)", chunk, re.I)
        sz = format_size_rounded(f"{sm.group(1)} {sm.group(2).upper()}") if sm else ""
        codec = "HEVC" if re.search(r"\b(?:HEVC|x265|H265)\b", chunk, re.I) else "AVC"
        ep_langs = parse_languages(chunk, fallback_lang="") or root_langs
        ep_audio = parse_audio(chunk) or root_audio
        ep_info = ep_map.get((sn, en), {})
        episodes.append({
            "id": f"s{sn:02d}e{en:02d}",
            "source": "gdflix",
            "season": sn,
            "episode": en,
            "title": ep_info.get("title") or f"Episode {en:02d}",
            "format": " | ".join([x for x in (ver, rip, codec, sz, " ".join(ep_audio), " + ".join(ep_langs)) if x]),
            "fanart": ep_info.get("fanart") or fanart,
            "file_id": fid,
        })

    episodes = dedupe_episodes_by_size(episodes)
    if not episodes:
        print(f"[SKIP] series no 1080p/4K links -> {item_id} | {title}")
        return None

    s_counts = {}
    for ep in episodes:
        sn = int(ep.get("season") or 1)
        s_counts[sn] = s_counts.get(sn, 0) + 1

    run_times = doc.get("episode_run_time") or []
    rt_val = run_times[0] if run_times else None
    genres_str = ", ".join(genres)
    badge = resolve_art_badge(quals, header_blob, ott_list=ott_list)
    mpaa, tmdb_score, meta_bar, ratings_bar = build_hero_bars(
        doc, "show", year, rel_date, rt_val, genres_str, ott_list, badge
    )
    studio_name, studio_logo = extract_studio_info(doc)

    rec = {
        "id": item_id,
        "imdb_id": imdb_id,
        "title": title,
        "year": year,
        "release_date": rel_date,
        "runtime_min": rt_val,
        "language": orig_lang,
        "ott": ott_list,
        "studio": studio_name,
        "genres": genres_str,
        "qualities": quals,
        "languages": root_langs,
        "audio": root_audio,
        "meta_bar": meta_bar,
        "ratings_bar": ratings_bar,
        "plot": clean_str(doc.get("overview") or raw_t),
        "art": {
            "badge": badge,
            "poster": poster,
            "fanart": fanart,
            "landscape": fanart,
            "logo": fetch_logo_id("show", tid, imdb_id),
            "studio_logo": studio_logo,
        },
        "seasons": [{"season": s, "title": f"Season {s}", "episodes_count": c, "poster": poster} for s, c in sorted(s_counts.items())],
        "episodes": episodes,
    }
    if mpaa:
        rec["mpaa"] = mpaa
    if tmdb_score > 0:
        rec["rating"] = tmdb_score
    return pack, subtype, rec


def merge_item_versions(prev, curr):
    merged = dict(prev)
    merged.update({k: v for k, v in curr.items() if v not in (None, [], "")})
    if "versions" in prev or "versions" in curr:
        by_fid = {}
        for v in (prev.get("versions") or []):
            if isinstance(v, dict) and v.get("file_id"):
                by_fid[v["file_id"]] = v
        for v in (curr.get("versions") or []):
            if isinstance(v, dict) and v.get("file_id"):
                by_fid[v["file_id"]] = v
        ordered = normalize_and_order_versions(
            list(by_fid.values()),
            target_langs=TARGET_LANGS,
            max_per_codec_res=4,
            require_target_lang=True,
        )
        filtered = filter_versions_require_tamil_or_hindi(
            ordered,
            fallback_langs=merged.get("languages") or (),
        )
        merged["versions"] = dedupe_versions_by_size(filtered)
        quals = []
        for v in merged["versions"]:
            r = extract_res_tag(v.get("format"))
            if r and r not in quals:
                quals.append(r)
        if quals:
            merged["qualities"] = quals
            if isinstance(merged.get("art"), dict):
                merged["art"]["badge"] = resolve_art_badge(quals, ott_list=merged.get("ott") or ())

    if "episodes" in prev or "episodes" in curr:
        by_ep = {}
        for ep in (prev.get("episodes") or []):
            if isinstance(ep, dict):
                by_ep[(ep.get("season"), ep.get("episode"), ep.get("file_id"), ep.get("format"))] = ep
        for ep in (curr.get("episodes") or []):
            if isinstance(ep, dict):
                by_ep[(ep.get("season"), ep.get("episode"), ep.get("file_id"), ep.get("format"))] = ep
        merged["episodes"] = dedupe_episodes_by_size(list(by_ep.values()))
        quals = []
        s_counts = {}
        for ep in merged["episodes"]:
            r = extract_res_tag(ep.get("format"))
            if r and r not in quals:
                quals.append(r)
            sn = int(ep.get("season") or 1)
            s_counts[sn] = s_counts.get(sn, 0) + 1
        if quals:
            merged["qualities"] = quals
            if isinstance(merged.get("art"), dict):
                merged["art"]["badge"] = resolve_art_badge(quals, ott_list=merged.get("ott") or ())
        if s_counts:
            poster = ((merged.get("art") or {}).get("poster")) or ""
            merged["seasons"] = [{"season": s, "title": f"Season {s}", "episodes_count": c, "poster": poster} for s, c in sorted(s_counts.items())]
    return merged


def build_lang_collections(lang_items):
    """Build per-language collection.json entries from belongs_to_collection / multi-part movies."""
    cols = {}
    for it in (lang_items or []):
        if not isinstance(it, dict):
            continue
        col = it.get("collection")
        if not isinstance(col, dict) or not col.get("id"):
            continue
        cid = col["id"]
        entry = cols.setdefault(cid, {
            "id": cid,
            "name": col.get("name") or "",
            "poster": col.get("poster") or "",
            "fanart": col.get("fanart") or "",
            "items": [],
        })
        if not entry["name"] and col.get("name"):
            entry["name"] = col["name"]
        if not entry["poster"] and col.get("poster"):
            entry["poster"] = col["poster"]
        if not entry["fanart"] and col.get("fanart"):
            entry["fanart"] = col["fanart"]
        if not any(x.get("id") == it["id"] for x in entry["items"]):
            row = {
                "id": it["id"],
                "title": it.get("title") or "",
                "year": it.get("year") or 0,
                "poster": ((it.get("art") or {}).get("poster")) or "",
            }
            if it.get("part") is not None:
                row["part"] = it["part"]
            entry["items"].append(row)
    for entry in cols.values():
        entry["items"].sort(key=lambda x: (x.get("part") if x.get("part") is not None else 999, x.get("year") or 0))
    return list(cols.values())


def dump_compact_list(items, child_key):
    lines = ["["]
    for i, item in enumerate(items):
        ic = dict(item)
        children = ic.pop(child_key, [])
        body_lines = ["  {"]
        for k in NORMAL_KEYS:
            if k in ic:
                v = ic.pop(k)
                body_lines.append(f'    "{k}": {json.dumps(v, ensure_ascii=False)},')
        for k, v in ic.items():
            body_lines.append(f'    "{k}": {json.dumps(v, ensure_ascii=False, separators=(",", ":"))},')
        c_lines = [
            f'      {json.dumps(ch, ensure_ascii=False, separators=(",", ":"))}{"," if j < len(children) - 1 else ""}'
            for j, ch in enumerate(children)
        ]
        body_lines.append(f'    "{child_key}": [')
        body_lines.extend(c_lines)
        body_lines.append("    ]")
        body_lines.append("  }" + ("," if i < len(items) - 1 else ""))
        lines.append("\n".join(body_lines))
    lines.append("]")
    return "\n".join(lines) + "\n"


def append_missing_json(kind, records, child_key):
    if not records:
        return
    os.makedirs(MISSING_DIR, exist_ok=True)
    fn = "missing_movies.json" if kind == "movies" else "missing_series.json"
    fp = os.path.join(MISSING_DIR, fn)
    existing = load_json_safe(fp, [])
    if not isinstance(existing, list):
        existing = []
    by_id = {x["id"]: x for x in existing if isinstance(x, dict) and x.get("id")}
    for rec in records:
        rid = rec.get("id")
        if not rid:
            continue
        by_id[rid] = merge_item_versions(by_id[rid], rec) if rid in by_id else rec
    tmp = fp + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(dump_compact_list(list(by_id.values()), child_key))
    os.replace(tmp, fp)


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def load_json_safe(path, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 256), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    limit = 0
    mode = "all"
    start_page = 1
    end_page = 2
    for a in sys.argv[1:]:
        if a.startswith("--limit="):
            limit = max(0, int(a.split("=", 1)[1]))
        elif a.startswith("--mode="):
            mode = a.split("=", 1)[1].strip().lower()
        elif a.startswith("--pages="):
            end_page = max(1, int(a.split("=", 1)[1]))
        elif a.startswith("--start-page="):
            start_page = max(1, int(a.split("=", 1)[1]))
        elif a.startswith("--end-page="):
            end_page = max(0, int(a.split("=", 1)[1]))

    raw_m = discover_urls("movies", start_page=start_page, end_page=end_page) if mode in ("all", "movies") else []
    raw_s = discover_urls("series", start_page=start_page, end_page=end_page) if mode in ("all", "shows", "series") else []
    m_urls = raw_m if limit == 0 else raw_m[:limit]
    s_urls = raw_s if limit == 0 else raw_s[:limit]
    print(f"[START] mode={mode} pages={start_page}..{end_page} movies={len(m_urls)} series={len(s_urls)} store={STORE_ROOT}")

    buckets = {
        "m_pack": {"movies": []},
        "s_pack": {"series": []},
        "b_pack": {"tvshows": []},
        "k_pack": {"movies": [], "series": [], "tvshows": []},
        "a_pack": {"movies": [], "series": [], "tvshows": []},
        "d_pack": {"movies": [], "series": [], "tvshows": []},
    }
    seen_ids = set()
    ok_cnt = 0
    skip_cnt = 0
    err_cnt = 0
    missing_movies = []
    missing_series = []

    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = [(ex.submit(scrape_movie, u, i), u) for i, u in enumerate(m_urls, 1)]
        futs += [(ex.submit(scrape_show, u, 10000 + i), u) for i, u in enumerate(s_urls, 1)]
        for fut, u in futs:
            try:
                res = fut.result()
                if not res:
                    skip_cnt += 1
                    continue
                pack, sub, rec = res
                if rec["id"] in seen_ids or (limit > 0 and len(buckets[pack][sub]) >= limit):
                    skip_cnt += 1
                    continue
                seen_ids.add(rec["id"])
                buckets[pack][sub].append(rec)
                ok_cnt += 1
                v_cnt = len(rec.get("versions") or rec.get("episodes") or [])
                print(f"[OK] {pack}/{sub} -> {rec['id']} | {rec['title']} ({rec['year']}) | v={v_cnt} | ott={rec['ott']} | langs={rec['languages']}")
            except Exception as e:
                err_cnt += 1
                print(f"[ERR] {u}: {e}")

    for pack, sub, ckey in (("m_pack", "movies", "versions"), ("s_pack", "series", "episodes")):
        by_ly = {}
        by_lang_all = {}
        for it in buckets[pack][sub]:
            by_ly.setdefault((it["language"], it["year"]), []).append(it)
            by_lang_all.setdefault(it["language"], []).append(it)

        for (lg, yr), arr in by_ly.items():
            fp = os.path.join(STORE_ROOT, pack, lg, f"{yr}.json")
            existing = load_json_safe(fp, [])
            if not isinstance(existing, list):
                existing = []
            by_id = {x["id"]: x for x in existing if isinstance(x, dict) and x.get("id")}
            for it in arr:
                if it["id"] not in by_id:
                    if ckey == "versions":
                        missing_movies.append(it)
                    else:
                        missing_series.append(it)
                    by_id[it["id"]] = it
                else:
                    by_id[it["id"]] = merge_item_versions(by_id[it["id"]], it)
            os.makedirs(os.path.dirname(fp), exist_ok=True)
            tmp = fp + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(dump_compact_list(list(by_id.values()), ckey))
            os.replace(tmp, fp)

        for lg, lg_items in by_lang_all.items():
            lang_dir = os.path.join(STORE_ROOT, pack, lg)
            spot_fp = os.path.join(lang_dir, "spotlight.json")
            write_json(spot_fp, lg_items[:10])
            if pack == "m_pack":
                all_lang_records = []
                if os.path.isdir(lang_dir):
                    for fn in sorted(os.listdir(lang_dir)):
                        if re.fullmatch(r"\d{4}\.json", fn):
                            yr_rows = load_json_safe(os.path.join(lang_dir, fn), [])
                            if isinstance(yr_rows, list):
                                all_lang_records.extend(yr_rows)
                col_fp = os.path.join(lang_dir, "collection.json")
                write_json(col_fp, build_lang_collections(all_lang_records or lg_items))

        cf_fp = os.path.join(STORE_ROOT, pack, f"{pack[0]}_cf.json")
        if not os.path.exists(cf_fp):
            write_json(cf_fp, [])

    b_path = os.path.join(STORE_ROOT, "b_pack", "tvshows.json")
    if buckets["b_pack"]["tvshows"]:
        existing = load_json_safe(b_path, [])
        if not isinstance(existing, list):
            existing = []
        by_id = {x["id"]: x for x in existing if isinstance(x, dict) and x.get("id")}
        for it in buckets["b_pack"]["tvshows"]:
            if it["id"] not in by_id:
                missing_series.append(it)
                by_id[it["id"]] = it
            else:
                by_id[it["id"]] = merge_item_versions(by_id[it["id"]], it)
        os.makedirs(os.path.dirname(b_path), exist_ok=True)
        tmp = b_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(dump_compact_list(list(by_id.values()), "episodes"))
        os.replace(tmp, b_path)
        write_json(os.path.join(STORE_ROOT, "b_pack", "b_spot.json"), buckets["b_pack"]["tvshows"][:10])
    elif not os.path.exists(b_path):
        write_json(b_path, [])
    if not os.path.exists(os.path.join(STORE_ROOT, "b_pack", "b_spot.json")):
        write_json(os.path.join(STORE_ROOT, "b_pack", "b_spot.json"), [])
    if not os.path.exists(os.path.join(STORE_ROOT, "b_pack", "b_cf.json")):
        write_json(os.path.join(STORE_ROOT, "b_pack", "b_cf.json"), [])

    pack_split_files = {
        "k_pack": ("kids_movies.json", "kids_series.json", "kids_tvshows.json"),
        "a_pack": ("animes_movies.json", "animes_series.json", "animes_tvshows.json"),
        "d_pack": ("kdrama_movies.json", "kdrama_series.json", "kdrama_tvshows.json"),
    }
    for pack, (m_fn, s_fn, b_fn) in pack_split_files.items():
        sub_map = (("movies", m_fn, "versions"), ("series", s_fn, "episodes"), ("tvshows", b_fn, "episodes"))
        spot_pool = []
        for sub, fn, ckey in sub_map:
            arr = buckets[pack][sub]
            fp = os.path.join(STORE_ROOT, pack, fn)
            if arr:
                existing = load_json_safe(fp, [])
                if not isinstance(existing, list):
                    existing = []
                by_id = {x["id"]: x for x in existing if isinstance(x, dict) and x.get("id")}
                for it in arr:
                    if it["id"] not in by_id:
                        if ckey == "versions":
                            missing_movies.append(it)
                        else:
                            missing_series.append(it)
                        by_id[it["id"]] = it
                    else:
                        by_id[it["id"]] = merge_item_versions(by_id[it["id"]], it)
                merged_list = list(by_id.values())
                os.makedirs(os.path.dirname(fp), exist_ok=True)
                tmp = fp + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    f.write(dump_compact_list(merged_list, ckey))
                os.replace(tmp, fp)
                spot_pool.extend(merged_list[:4])
            elif not os.path.exists(fp):
                write_json(fp, [])
        spot_fp = os.path.join(STORE_ROOT, pack, f"{pack[0]}_spot.json")
        if spot_pool or not os.path.exists(spot_fp):
            write_json(spot_fp, spot_pool[:10])
        cf_fp = os.path.join(STORE_ROOT, pack, f"{pack[0]}_cf.json")
        if not os.path.exists(cf_fp):
            write_json(cf_fp, [])

    append_missing_json("movies", missing_movies, "versions")
    append_missing_json("series", missing_series, "episodes")
    print(f"[MISSING] movies={len(missing_movies)} series={len(missing_series)} dir={MISSING_DIR}")

    shards, meta = {}, []
    for root, _, files in os.walk(STORE_ROOT):
        for fn in sorted(files):
            if not fn.endswith(".json") or fn in ("sync_index.json", "index_meta.json"):
                continue
            fp = os.path.join(root, fn)
            rel = os.path.relpath(fp, STORE_ROOT).replace("\\", "/")
            if rel.startswith("_missing/"):
                continue
            pack = rel.split("/")[0]
            if fn.endswith("_cf.json") or fn == "collection.json":
                kind = "collection"
            elif fn.endswith("_spot.json") or fn == "spotlight.json":
                kind = "spotlight"
            else:
                kind = "shard"
            data = load_json_safe(fp, None)
            if data is None:
                print(f"[WARN] invalid json skipped -> {rel}")
                continue
            cnt = len(data) if isinstance(data, list) else sum(len(v) for v in data.values() if isinstance(v, list))
            shards[rel] = {"pack": pack, "kind": kind, "sha256": sha256_file(fp), "bytes": os.path.getsize(fp), "count": cnt}
            if kind == "shard":
                rows = data if isinstance(data, list) else [x for v in data.values() if isinstance(v, list) for x in v]
                for it in rows:
                    if not isinstance(it, dict) or not it.get("id"):
                        continue
                    title_val = it.get("title") or it.get("name")
                    if not title_val:
                        continue
                    art = it.get("art") or {}
                    meta.append({
                        "id": it["id"],
                        "pack": pack,
                        "title": title_val,
                        "year": it.get("year") or 0,
                        "lang": it.get("language") or "",
                        "ott": it.get("ott") or [],
                        "poster": art.get("poster") or it.get("poster", ""),
                        "shard": rel,
                    })

    ts = datetime.now(timezone.utc).isoformat()
    write_json(os.path.join(STORE_ROOT, "sync_index.json"), {"schema_version": 2, "store_root": STORE_ROOT, "generated_at": ts, "total_shards": len(shards), "total_items": len(meta), "shards": shards})
    write_json(os.path.join(STORE_ROOT, "index_meta.json"), {"schema_version": 2, "generated_at": ts, "total_items": len(meta), "items": meta})
    print(f"[DONE] ok={ok_cnt} skip={skip_cnt} err={err_cnt} shards={len(shards)} meta_items={len(meta)}")


if __name__ == "__main__":
    main()
