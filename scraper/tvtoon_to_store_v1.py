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


def dedupe_versions_by_size(versions):
    """Keep all resolutions including 480p; dedupe by file_id and rounded resolution+GB."""
    kept, seen_fids, seen_res_size = [], set(), set()
    for v in (versions or []):
        if not isinstance(v, dict):
            continue
        fid = str(v.get("file_id") or "").strip().lower()
        if fid and fid in seen_fids:
            continue
        fmt = rewrite_format_rounded_size(str(v.get("format") or ""))
        qm = re.search(r"\b(4K UHD|2160p|1080p|720p|480p)\b", fmt, re.I)
        res = qm.group(1).upper() if qm else "UNK"
        if res == "480P":
            continue
        gb = parse_size_gb(fmt)
        r_gb = round_size_gb(gb)
        size_key = f"{res}:{r_gb}" if r_gb > 0 else f"{res}:fid:{fid}"
        if r_gb > 0 and size_key in seen_res_size:
            continue
        if fid:
            seen_fids.add(fid)
        if r_gb > 0:
            seen_res_size.add(size_key)
        vc = dict(v)
        vc["format"] = fmt
        vc["id"] = f"v{len(kept)+1:03d}"
        slot_base = "4k" if "4K" in res or "2160" in res else res.lower()
        vc["slot"] = f"{slot_base}_{len(kept)+1}"
        kept.append(vc)
    return kept


def dedupe_episodes_by_size(episodes):
    """Keep all resolutions including 480p; dedupe by season+episode+resolution+rounded GB."""
    kept, seen = [], set()
    for ep in (episodes or []):
        if not isinstance(ep, dict):
            continue
        fid = str(ep.get("file_id") or "").strip().lower()
        sn = int(ep.get("season") or 1)
        en = int(ep.get("episode") or 1)
        fmt = rewrite_format_rounded_size(str(ep.get("format") or ""))
        qm = re.search(r"\b(4K UHD|2160p|1080p|720p|480p)\b", fmt, re.I)
        res = qm.group(1).upper() if qm else "UNK"
        if res == "480P":
            continue
        r_gb = round_size_gb(parse_size_gb(fmt))
        key = (sn, en, res, r_gb) if r_gb > 0 else (sn, en, res, fid)
        if key in seen:
            continue
        seen.add(key)
        ec = dict(ep)
        ec["format"] = fmt
        kept.append(ec)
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
        if tid:
            doc = fetch_json(f"https://api.themoviedb.org/3/{ep_type}/{tid}?api_key={TMDB_KEY}")
        elif real_imdb:
            fnd = fetch_json(f"https://api.themoviedb.org/3/find/{real_imdb}?api_key={TMDB_KEY}&external_source=imdb_id")
            arr = (fnd.get(f"{ep_type}_results") or []) if isinstance(fnd, dict) else []
            if arr and arr[0].get("id"):
                tid = int(arr[0]["id"])
                doc = fetch_json(f"https://api.themoviedb.org/3/{ep_type}/{tid}?api_key={TMDB_KEY}")
        elif title:
            q = urllib.parse.quote(title)
            yr_q = (f"&first_air_date_year={year}" if kind == "show" else f"&year={year}") if year > 1900 else ""
            srch = fetch_json(f"https://api.themoviedb.org/3/search/{ep_type}?api_key={TMDB_KEY}&query={q}{yr_q}")
            arr = (srch.get("results") or []) if isinstance(srch, dict) else []
            if arr and arr[0].get("id"):
                tid = int(arr[0]["id"])
                doc = fetch_json(f"https://api.themoviedb.org/3/{ep_type}/{tid}?api_key={TMDB_KEY}")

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
    if not lookup or not FANART_KEY:
        return ""
    ck = f"{kind}:{lookup}"
    if ck in _LOGO_CACHE:
        return _LOGO_CACHE[ck]
    ep = "tv" if kind == "show" else "movies"
    fd = fetch_json(f"https://webservice.fanart.tv/v3/{ep}/{lookup}?api_key={FANART_KEY}")
    logo = ""
    if isinstance(fd, dict):
        keys = ("hdtvlogo", "clearlogo") if kind == "show" else ("hdmovielogo", "movielogo")
        for k in keys:
            arr = fd.get(k) or []
            if arr:
                best = sorted(arr, key=lambda x: int(x.get("likes") or 0), reverse=True)[0]
                logo = img_id(best.get("url") or "")
                if logo:
                    break
    _LOGO_CACHE[ck] = logo
    return logo


def detect_pack_and_subtype(kind, title, rel_name, orig_lang, genres):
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

    versions, quals = [], []
    for m, fid in gd_hits:
        chunk = clean_str(lh[max(0, m.start() - 600):min(len(lh), m.end() + 200)])
        qm = re.search(r"\b(480p|720p|1080p|2160p|4K)\b", chunk, re.I)
        ver = "4K UHD" if (qm and qm.group(1).upper() in ("2160P", "4K")) else (qm.group(1).lower() if qm else "1080p")
        if ver == "480p":
            continue
        if ver not in quals:
            quals.append(ver)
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
            "format": " | ".join([x for x in (ver, codec, sz, audio_txt, lang_txt) if x]),
            "file_id": fid,
        })

    ordered_versions = normalize_and_order_versions(
        versions,
        target_langs=TARGET_LANGS,
        max_per_codec_res=2,
        require_target_lang=True,
    )
    filtered_versions = filter_versions_require_tamil_or_hindi(ordered_versions, fallback_langs=root_langs)
    final_versions = dedupe_versions_by_size(filtered_versions)
    if not final_versions:
        print(f"[SKIP] movie no Tamil/Hindi -> {item_id} | {title} | langs={root_langs}")
        return None

    col = doc.get("belongs_to_collection")
    rec = {
        "id": item_id,
        "imdb_id": imdb_id,
        "title": title,
        "year": year,
        "release_date": rel_date,
        "runtime_min": doc.get("runtime") or None,
        "language": orig_lang,
        "ott": ott_list,
        "genres": ", ".join(genres),
        "qualities": quals,
        "languages": root_langs,
        "audio": root_audio,
        "plot": clean_str(doc.get("overview") or raw_t),
        "art": {
            "poster": img_id(doc.get("poster_path") or ""),
            "fanart": img_id(doc.get("backdrop_path") or ""),
            "logo": fetch_logo_id("movie", tid, imdb_id),
        },
        "collection": {
            "id": f"col_{col['id']}",
            "poster": img_id(col.get("poster_path") or ""),
            "fanart": img_id(col.get("backdrop_path") or ""),
        } if isinstance(col, dict) and col.get("id") else None,
        "versions": final_versions,
    }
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
    fanart = img_id(doc.get("backdrop_path") or "")

    header_blob = f"{raw_t} {clean_str(lh[:2000])}"
    ott_list = parse_ott(header_blob)
    root_audio = parse_audio(header_blob) or ["5.1", "E-AC-3"]
    root_langs = parse_languages(raw_t, fallback_lang=orig_lang)

    if not any(lg in TARGET_LANGS for lg in root_langs):
        print(f"[SKIP] series no Tamil/Hindi -> {item_id} | {title} | langs={root_langs}")
        return None

    episodes, quals, s_counts = [], [], {}
    for m, fid in gd_hits:
        chunk = clean_str(lh[max(0, m.start() - 600):min(len(lh), m.end() + 200)])
        se = re.search(r"\bS(\d{1,2})E(\d{1,3})\b", chunk, re.I)
        sn, en = (int(se.group(1)), int(se.group(2))) if se else (1, len(episodes) + 1)
        qm = re.search(r"\b(480p|720p|1080p|2160p|4K)\b", chunk, re.I)
        ver = "4K UHD" if (qm and qm.group(1).upper() in ("2160P", "4K")) else (qm.group(1).lower() if qm else "1080p")
        if ver == "480p":
            continue
        if ver not in quals:
            quals.append(ver)
        sm = re.search(r"([\d.]+)\s*(GB|MB)", chunk, re.I)
        sz = format_size_rounded(f"{sm.group(1)} {sm.group(2).upper()}") if sm else ""
        ep_info = ep_map.get((sn, en), {})
        episodes.append({
            "id": f"s{sn:02d}e{en:02d}", "source": "gdflix", "season": sn, "episode": en,
            "title": ep_info.get("title") or f"Episode {en:02d}",
            "format": " | ".join([x for x in (ver, "HEVC", sz, " ".join(root_audio), " + ".join(root_langs)) if x]),
            "fanart": ep_info.get("fanart") or fanart, "file_id": fid,
        })
        s_counts[sn] = s_counts.get(sn, 0) + 1

    episodes = dedupe_episodes_by_size(episodes)
    run_times = doc.get("episode_run_time") or []
    rec = {
        "id": item_id,
        "imdb_id": imdb_id,
        "title": title,
        "year": year,
        "release_date": rel_date,
        "runtime_min": run_times[0] if run_times else None,
        "language": orig_lang,
        "ott": ott_list,
        "genres": ", ".join(genres),
        "qualities": quals,
        "languages": root_langs,
        "audio": root_audio,
        "plot": clean_str(doc.get("overview") or raw_t),
        "art": {
            "poster": poster,
            "fanart": fanart,
            "logo": fetch_logo_id("show", tid, imdb_id),
        },
        "seasons": [{"season": s, "title": f"Season {s}", "episodes_count": c, "poster": poster} for s, c in sorted(s_counts.items())],
        "episodes": episodes,
    }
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
            max_per_codec_res=2,
            require_target_lang=True,
        )
        filtered = filter_versions_require_tamil_or_hindi(
            ordered,
            fallback_langs=merged.get("languages") or (),
        )
        merged["versions"] = dedupe_versions_by_size(filtered)
    if "episodes" in prev or "episodes" in curr:
        by_ep = {}
        for ep in (prev.get("episodes") or []):
            if isinstance(ep, dict):
                by_ep[(ep.get("season"), ep.get("episode"), ep.get("file_id"))] = ep
        for ep in (curr.get("episodes") or []):
            if isinstance(ep, dict):
                by_ep[(ep.get("season"), ep.get("episode"), ep.get("file_id"))] = ep
        merged["episodes"] = dedupe_episodes_by_size(list(by_ep.values()))
    return merged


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
        "m_pack": {"movies": []}, "s_pack": {"series": []}, "b_pack": {"tvshows": []},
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
        for it in buckets[pack][sub]:
            by_ly.setdefault((it["language"], it["year"]), []).append(it)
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
        spot_fp = os.path.join(STORE_ROOT, pack, f"{pack[0]}_spot.json")
        if buckets[pack][sub] or not os.path.exists(spot_fp):
            write_json(spot_fp, buckets[pack][sub][:5])
        cf_fp = os.path.join(STORE_ROOT, pack, f"{pack[0]}_cf.json")
        if not os.path.exists(cf_fp):
            write_json(cf_fp, [])

    if buckets["b_pack"]["tvshows"]:
        b_path = os.path.join(STORE_ROOT, "b_pack", "tvshows.json")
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
        write_json(os.path.join(STORE_ROOT, "b_pack", "b_spot.json"), buckets["b_pack"]["tvshows"][:5])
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
                spot_pool.extend(merged_list[:2])
        spot_fp = os.path.join(STORE_ROOT, pack, f"{pack[0]}_spot.json")
        if spot_pool or not os.path.exists(spot_fp):
            write_json(spot_fp, spot_pool[:5])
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
            kind = "collection" if fn.endswith("_cf.json") else ("spotlight" if fn.endswith("_spot.json") else "shard")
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
