# -*- coding: utf-8 -*-
import difflib
import html
import json
import os
import re
import ssl
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

STORE_ROOT = os.environ.get("STORE_ROOT", "bin/store_v1")
TMDB_KEY = os.environ.get("TMDB_KEY", "")
FANART_KEY = os.environ.get("FANART_KEY", "")
LIMIT = max(0, int(os.environ.get("LIMIT", "0") or "0"))
DEDUPE_ONLY = os.environ.get("DEDUPE_ONLY", "0").strip().lower() in ("1", "true", "yes")

_ctx = ssl.create_default_context()
_ctx.check_hostname = False
_ctx.verify_mode = ssl.CERT_NONE

_TMDB_CACHE = {}
_LOGO_CACHE = {}
_4K_BD_CACHE = {}
_API_DIAG = {"ok": 0, "err_401": 0, "err_429": 0, "err_other": 0, "samples": []}

NOISE_RE = re.compile(
    r"\b(?:hq|uncut|extended|director'?s?\s*cut|theatrical|unrated|remastered|"
    r"480p|720p|1080p|2160p|4k|uhd|web-?dl|webrip|bluray|hdrip|dvdrip|"
    r"tamil|hindi|telugu|malayalam|kannada|english|dubbed|dual\s*audio|multi\s*audio)\b",
    re.I,
)
PART_STRIP_RE = re.compile(r"\b(?:part|vol(?:ume)?|chapter)\s*[-:.]?\s*(\d+|i{1,3}|iv|v)\b", re.I)

ROMAN_TO_NUM = {"i": "1", "ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6"}
NUM_TO_ROMAN = {v: k for k, v in ROMAN_TO_NUM.items()}


def clean_str(val):
    s = html.unescape(re.sub(r"<[^>]+>", "", str(val or "")))
    return re.sub(r"\s+", " ", s).strip()


def fold_ascii(val):
    s = clean_str(val)
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")


def _normalize_numerals_and_roman(tokens):
    out = []
    for t in tokens:
        if t in ROMAN_TO_NUM:
            out.append(ROMAN_TO_NUM[t])
        else:
            out.append(t)
    return out


def norm_title(val):
    s = fold_ascii(val).lower()
    s = re.sub(r"\(\d{4}\)", " ", s)
    s = NOISE_RE.sub(" ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    toks = _normalize_numerals_and_roman(s.split())
    return " ".join(toks).strip()


def base_title_no_part(val):
    s = norm_title(val)
    s = PART_STRIP_RE.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


def _seq_ratio(a, b):
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def _token_jaccard(a, b):
    ta = set(a.split())
    tb = set(b.split())
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / float(len(ta | tb))


def _has_conflicting_part_number(req_title, cand_title):
    """Prevent attaching Part 1 to Part 2 or vice versa (strict anti-fake guard)."""
    rm = re.search(r"\b(?:part|vol(?:ume)?|chapter|s)\s*[-:.]?\s*(\d+|i{1,3}|iv|v)\b", str(req_title or ""), re.I)
    cm = re.search(r"\b(?:part|vol(?:ume)?|chapter|s)\s*[-:.]?\s*(\d+|i{1,3}|iv|v)\b", str(cand_title or ""), re.I)
    if not rm or not cm:
        return False
    r_num = ROMAN_TO_NUM.get(rm.group(1).lower(), rm.group(1).lower())
    c_num = ROMAN_TO_NUM.get(cm.group(1).lower(), cm.group(1).lower())
    return r_num != c_num


def verify_candidate_match(req_title, req_year, doc, allow_fuzzy=True):
    """Strict anti-fake verifier. Returns (matched: bool, reason: str)."""
    if not isinstance(doc, dict) or not doc.get("id"):
        return False, "no_doc"

    cand_titles = []
    for k in ("title", "name", "original_title", "original_name"):
        if doc.get(k):
            cand_titles.append(str(doc[k]))
    alt = doc.get("alternative_titles") or {}
    for arr_key in ("titles", "results"):
        for r in (alt.get(arr_key) or []):
            if isinstance(r, dict) and r.get("title"):
                cand_titles.append(str(r["title"]))

    req_norm = norm_title(req_title)
    req_base = base_title_no_part(req_title)
    if not req_norm:
        return False, "empty_req_title"

    dt = str(doc.get("release_date") or doc.get("first_air_date") or "")
    cand_yr = int(dt[:4]) if len(dt) >= 4 and dt[:4].isdigit() else 0
    req_yr = int(req_year) if str(req_year or "").isdigit() and int(req_year) > 1900 else 0

    # Hard year guard: never match across > 1 year difference
    if req_yr and cand_yr and abs(req_yr - cand_yr) > 1:
        return False, f"year_mismatch({req_yr}!={cand_yr})"

    for ct in cand_titles:
        if _has_conflicting_part_number(req_title, ct):
            continue
        cn = norm_title(ct)
        cb = base_title_no_part(ct)
        if not cn:
            continue
        # Exact / substring check for non-trivial titles
        if req_norm == cn or (len(req_norm) >= 5 and (req_norm in cn or cn in req_norm)):
            return True, "exact_or_sub"
        if allow_fuzzy:
            seq = max(_seq_ratio(req_norm, cn), _seq_ratio(req_base, cb))
            jac = max(_token_jaccard(req_norm, cn), _token_jaccard(req_base, cb))
            # Require high similarity + year check (exact year for 0.72+, +/-1 for 0.82+)
            yr_ok = (not req_yr or not cand_yr) or (
                (abs(req_yr - cand_yr) == 0 and (seq >= 0.72 or jac >= 0.65))
                or (abs(req_yr - cand_yr) <= 1 and seq >= 0.82)
            )
            if yr_ok:
                return True, f"fuzzy(seq={seq:.2f},jac={jac:.2f})"

    return False, "title_mismatch"


def fetch_json(url, timeout=12, retries=2):
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, context=_ctx, timeout=timeout) as resp:
                _API_DIAG["ok"] += 1
                return json.loads(resp.read().decode("utf-8", "ignore"))
        except urllib.error.HTTPError as e:
            if e.code == 401:
                _API_DIAG["err_401"] += 1
            elif e.code == 429:
                _API_DIAG["err_429"] += 1
                time.sleep(1.5 * (attempt + 1))
                continue
            else:
                _API_DIAG["err_other"] += 1
            if len(_API_DIAG["samples"]) < 5:
                _API_DIAG["samples"].append(f"HTTP {e.code}: {url.split('?')[0]}")
            return {}
        except Exception as e:
            _API_DIAG["err_other"] += 1
            if len(_API_DIAG["samples"]) < 5:
                _API_DIAG["samples"].append(f"{type(e).__name__}: {str(e)[:80]}")
            if attempt < retries:
                time.sleep(0.8 * (attempt + 1))
                continue
            return {}
    return {}


def img_id(val):
    s = clean_str(val)
    return s.rstrip("/").split("/")[-1] if s else ""


def extract_num_id(rid):
    m = re.search(r"-(\d+)$", str(rid or "").strip())
    return int(m.group(1)) if m else 0


def is_tv_id(rid):
    return str(rid or "").startswith(("s-", "b-", "ks-", "kb-", "as-", "ab-", "ds-", "db-"))


def is_empty(val):
    if val is None:
        return True
    if isinstance(val, str):
        return not val.strip()
    if isinstance(val, (list, dict)):
        return len(val) == 0
    return False


def merge_rows(prev, curr):
    out = dict(prev)
    for k, v in curr.items():
        if not is_empty(v):
            out[k] = v
    for child_key in ("versions", "episodes"):
        if child_key in prev or child_key in curr:
            by_key = {}
            for arr in (prev.get(child_key) or [], curr.get(child_key) or []):
                if not isinstance(arr, list):
                    continue
                for ch in arr:
                    if not isinstance(ch, dict):
                        continue
                    k = (
                        str(ch.get("file_id") or "").strip().lower()
                        or f"{ch.get('season','')}:{ch.get('episode','')}:{ch.get('slot','')}:{ch.get('id','')}"
                    )
                    if k not in by_key:
                        by_key[k] = ch
            out[child_key] = list(by_key.values())
    return out


def dedupe_shard_data(raw):
    if isinstance(raw, list):
        by_id, order = {}, []
        for it in raw:
            if not isinstance(it, dict) or not it.get("id"):
                continue
            iid = str(it["id"])
            if iid not in by_id:
                by_id[iid] = it
                order.append(iid)
            else:
                by_id[iid] = merge_rows(by_id[iid], it)
        return [by_id[i] for i in order], max(0, len(raw) - len(order))
    if isinstance(raw, dict):
        removed = 0
        out = {}
        for k, v in raw.items():
            if isinstance(v, list):
                cleaned, r = dedupe_shard_data(v)
                out[k] = cleaned
                removed += r
            else:
                out[k] = v
        return out, removed
    return raw, 0


def fetch_4k_backdrop(ep, tid, fallback=""):
    ck = f"{ep}:{tid}"
    if ck in _4K_BD_CACHE:
        return _4K_BD_CACHE[ck] or fallback
    imgs = fetch_json(
        f"https://api.themoviedb.org/3/{ep}/{tid}/images?api_key={TMDB_KEY}&include_image_language=null,en,ta,hi"
    )
    bds = (imgs.get("backdrops") or []) if isinstance(imgs, dict) else []
    picked = ""
    if bds:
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
        picked = img_id(best.get("file_path") or "")
    _4K_BD_CACHE[ck] = picked
    return picked or fallback


def fetch_logo_multi(ep, tid, imdb_id):
    lookup = clean_str(imdb_id) or str(tid)
    ck = f"{ep}:{lookup}:{tid}"
    if ck in _LOGO_CACHE:
        return _LOGO_CACHE[ck]

    logo = ""
    if FANART_KEY and lookup:
        fd_ep = "tv" if ep == "tv" else "movies"
        fd = fetch_json(f"https://webservice.fanart.tv/v3/{fd_ep}/{lookup}?api_key={FANART_KEY}")
        if isinstance(fd, dict):
            keys = ("hdtvlogo", "clearlogo") if ep == "tv" else ("hdmovielogo", "movielogo")
            for k in keys:
                arr = fd.get(k) or []
                if arr:
                    best = sorted(arr, key=lambda x: int(x.get("likes") or 0), reverse=True)[0]
                    logo = img_id(best.get("url") or "")
                    if logo:
                        break

    if not logo and tid and TMDB_KEY:
        imgs = fetch_json(
            f"https://api.themoviedb.org/3/{ep}/{tid}/images?api_key={TMDB_KEY}&include_image_language=en,ta,hi,null"
        )
        logos = (imgs.get("logos") or []) if isinstance(imgs, dict) else []
        if logos:
            best = sorted(
                logos,
                key=lambda x: (1 if x.get("iso_639_1") in ("en", "ta", "hi") else 0, int(x.get("width") or 0)),
                reverse=True,
            )[0]
            logo = img_id(best.get("file_path") or "")

    _LOGO_CACHE[ck] = logo
    return logo


def _search_candidates(ep, query, year=0):
    q = urllib.parse.quote(clean_str(query))
    if not q:
        return []
    yr_q = (
        f"&first_air_date_year={int(year)}" if ep == "tv" else f"&year={int(year)}"
    ) if year and int(year) > 1900 else ""
    res = fetch_json(f"https://api.themoviedb.org/3/search/{ep}?api_key={TMDB_KEY}&query={q}{yr_q}")
    arr = [x for x in (res.get("results") or []) if isinstance(x, dict) and x.get("id")]
    if not arr and yr_q:
        res = fetch_json(f"https://api.themoviedb.org/3/search/{ep}?api_key={TMDB_KEY}&query={q}")
        arr = [x for x in (res.get("results") or []) if isinstance(x, dict) and x.get("id")]
    return arr


def fetch_tmdb_verified(rid, title, year, imdb_id, is_tv):
    if not TMDB_KEY:
        return {"doc": {}, "reason": "missing_tmdb_key"}
    ck = f"{'tv' if is_tv else 'movie'}:{rid}:{imdb_id}:{norm_title(title)}:{year}"
    if ck in _TMDB_CACHE:
        return _TMDB_CACHE[ck]

    ep = "tv" if is_tv else "movie"
    alt_q = "alternative_titles"
    num_id = extract_num_id(rid)
    doc = {}
    match_reason = "no_match"
    yr_int = int(year) if str(year or "").isdigit() else 0

    # 1. Exact IMDb ID lookup (highest trust)
    if imdb_id:
        fnd = fetch_json(
            f"https://api.themoviedb.org/3/find/{urllib.parse.quote(imdb_id)}"
            f"?api_key={TMDB_KEY}&external_source=imdb_id"
        )
        arr = (fnd.get(f"{ep}_results") or []) if isinstance(fnd, dict) else []
        if arr and arr[0].get("id"):
            cand = fetch_json(
                f"https://api.themoviedb.org/3/{ep}/{int(arr[0]['id'])}?api_key={TMDB_KEY}&append_to_response={alt_q}"
            )
            ok, reason = verify_candidate_match(title, yr_int, cand, allow_fuzzy=True)
            if ok:
                doc = cand
                match_reason = f"imdb:{reason}"

    # 2. Direct TMDb numeric ID (only if verified against title & year)
    if not doc and num_id > 0:
        cand = fetch_json(f"https://api.themoviedb.org/3/{ep}/{num_id}?api_key={TMDB_KEY}&append_to_response={alt_q}")
        ok, reason = verify_candidate_match(title, yr_int, cand, allow_fuzzy=False)
        if ok:
            doc = cand
            match_reason = f"id:{reason}"

    # 3. Verified multi-query search (no single-hit blind guess)
    if not doc and title:
        queries = []
        for q_cand in (clean_str(title), norm_title(title), base_title_no_part(title)):
            if q_cand and q_cand.lower() not in {x.lower() for x in queries}:
                queries.append(q_cand)

        best_cand = None
        best_score = (-1.0, "no_match")
        for q_str in queries:
            arr = _search_candidates(ep, q_str, yr_int)
            for x in arr:
                if _has_conflicting_part_number(title, x.get("title") or x.get("name") or ""):
                    continue
                c_names = [x.get("title") or "", x.get("name") or "", x.get("original_title") or "", x.get("original_name") or ""]
                dt = str(x.get("release_date") or x.get("first_air_date") or "")
                cy = int(dt[:4]) if len(dt) >= 4 and dt[:4].isdigit() else 0
                if yr_int > 1900 and cy > 1900 and abs(cy - yr_int) > 1:
                    continue
                req_n = norm_title(title)
                req_b = base_title_no_part(title)
                seq = max(
                    max((_seq_ratio(req_n, norm_title(n)) for n in c_names if n), default=0.0),
                    max((_seq_ratio(req_b, base_title_no_part(n)) for n in c_names if n), default=0.0),
                )
                jac = max(
                    max((_token_jaccard(req_n, norm_title(n)) for n in c_names if n), default=0.0),
                    max((_token_jaccard(req_b, base_title_no_part(n)) for n in c_names if n), default=0.0),
                )
                yr_bonus = 0.12 if (yr_int and cy == yr_int) else (0.04 if (yr_int and cy and abs(cy - yr_int) == 1) else 0.0)
                poster_bonus = 0.05 if x.get("poster_path") else 0.0
                score = max(seq, jac) + yr_bonus + poster_bonus
                if score > best_score[0]:
                    best_score = (score, f"search(seq={seq:.2f},jac={jac:.2f})")
                    best_cand = x

        if best_cand and best_cand.get("id"):
            cand = fetch_json(
                f"https://api.themoviedb.org/3/{ep}/{int(best_cand['id'])}?api_key={TMDB_KEY}&append_to_response={alt_q}"
            )
            ok, reason = verify_candidate_match(title, yr_int, cand, allow_fuzzy=True)
            if ok:
                doc = cand
                match_reason = best_score[1]

    if not isinstance(doc, dict) or not doc.get("id"):
        out = {"doc": {}, "reason": match_reason}
        _TMDB_CACHE[ck] = out
        return out

    tid = int(doc["id"])
    real_imdb = clean_str(doc.get("imdb_id") or imdb_id or "")
    ep_map = {}

    if is_tv:
        if not real_imdb:
            ext = fetch_json(f"https://api.themoviedb.org/3/tv/{tid}/external_ids?api_key={TMDB_KEY}")
            real_imdb = clean_str((ext or {}).get("imdb_id") or "")
        for s in (doc.get("seasons") or []):
            sn = int(s.get("season_number") or 0)
            if sn <= 0:
                continue
            sd = fetch_json(f"https://api.themoviedb.org/3/tv/{tid}/season/{sn}?api_key={TMDB_KEY}")
            for ep_row in (sd.get("episodes") or []):
                en = int(ep_row.get("episode_number") or 0)
                if en > 0:
                    ep_map[(sn, en)] = {
                        "title": clean_str(ep_row.get("name")) or f"Episode {en:02d}",
                        "fanart": img_id(ep_row.get("still_path") or ""),
                    }

    logo = fetch_logo_multi(ep, tid, real_imdb)
    hq_bd = fetch_4k_backdrop(ep, tid, fallback=img_id(doc.get("backdrop_path") or ""))

    out = {
        "doc": doc,
        "tmdb_id": tid,
        "imdb_id": real_imdb,
        "ep_map": ep_map,
        "logo": logo,
        "hq_fanart": hq_bd,
        "reason": match_reason,
    }
    _TMDB_CACHE[ck] = out
    return out


def fill_item_fields(row, item, pack_info, is_tv):
    doc = pack_info.get("doc") or {}
    if not doc:
        return False
    changed = False

    title = clean_str(doc.get("title") or doc.get("name") or "")
    rel_date = clean_str(doc.get("release_date") or doc.get("first_air_date") or "")
    year = int(rel_date[:4]) if len(rel_date) >= 4 else 0
    orig_lang = clean_str(doc.get("original_language") or "")
    genres = ", ".join(
        [clean_str(g.get("name")) for g in (doc.get("genres") or []) if isinstance(g, dict) and g.get("name")]
    )
    overview = clean_str(doc.get("overview") or "")
    poster = img_id(doc.get("poster_path") or "")
    fanart = pack_info.get("hq_fanart") or img_id(doc.get("backdrop_path") or "")
    logo = pack_info.get("logo") or ""
    imdb_id = pack_info.get("imdb_id") or ""
    runtime = doc.get("runtime") or ((doc.get("episode_run_time") or [None])[0])

    if isinstance(item, dict):
        if is_empty(item.get("imdb_id")) and imdb_id:
            item["imdb_id"] = imdb_id; changed = True
        if is_empty(item.get("title")) and title:
            item["title"] = title; changed = True
        if is_empty(item.get("year")) and year:
            item["year"] = year; changed = True
        if is_empty(item.get("release_date")) and rel_date:
            item["release_date"] = rel_date; changed = True
        if is_empty(item.get("runtime_min")) and runtime:
            item["runtime_min"] = runtime; changed = True
        if is_empty(item.get("language")) and orig_lang:
            item["language"] = orig_lang; changed = True
        if is_empty(item.get("genres")) and genres:
            item["genres"] = genres; changed = True
        if is_empty(item.get("plot")) and overview:
            item["plot"] = overview; changed = True

        art = item.get("art") if isinstance(item.get("art"), dict) else {}
        if is_empty(art.get("poster")) and poster:
            art["poster"] = poster; changed = True
        if is_empty(art.get("fanart")) and fanart:
            art["fanart"] = fanart; changed = True
        if is_empty(art.get("landscape")) and fanart:
            art["landscape"] = fanart; changed = True
        if is_empty(art.get("logo")) and logo:
            art["logo"] = logo; changed = True
        item["art"] = art

        if not is_tv and is_empty(item.get("collection")):
            col = doc.get("belongs_to_collection")
            if isinstance(col, dict) and col.get("id"):
                item["collection"] = {
                    "id": f"col_{col['id']}",
                    "name": clean_str(col.get("name") or ""),
                    "poster": img_id(col.get("poster_path") or ""),
                    "fanart": img_id(col.get("backdrop_path") or ""),
                }
                changed = True

        ep_map = pack_info.get("ep_map") or {}
        if isinstance(item.get("episodes"), list):
            for ep in item["episodes"]:
                if not isinstance(ep, dict):
                    continue
                key = (int(ep.get("season") or 0), int(ep.get("episode") or 0))
                info = ep_map.get(key) or {}
                if is_empty(ep.get("title")) and info.get("title"):
                    ep["title"] = info["title"]; changed = True
                if is_empty(ep.get("fanart")) and (info.get("fanart") or fanart):
                    ep["fanart"] = info.get("fanart") or fanart; changed = True

        if is_empty(row.get("title")) and (item.get("title") or title):
            row["title"] = item.get("title") or title; changed = True
        if is_empty(row.get("year")) and (item.get("year") or year):
            row["year"] = item.get("year") or year; changed = True
        if is_empty(row.get("lang")) and (item.get("language") or orig_lang):
            row["lang"] = item.get("language") or orig_lang; changed = True
        if is_empty(row.get("poster")) and art.get("poster"):
            row["poster"] = art["poster"]; changed = True
    else:
        if is_empty(row.get("year")) and year:
            row["year"] = year; changed = True
        if is_empty(row.get("lang")) and orig_lang:
            row["lang"] = orig_lang; changed = True
        if is_empty(row.get("poster")) and poster:
            row["poster"] = poster; changed = True

    return changed


def main():
    if not TMDB_KEY:
        print("[ERR] TMDB_KEY secret/env is empty! Aborting without fake matches.")
        return

    meta_fp = os.path.join(STORE_ROOT, "index_meta.json")
    if not os.path.exists(meta_fp):
        print(f"[ERR] index_meta.json not found: {meta_fp}")
        return

    with open(meta_fp, "r", encoding="utf-8") as f:
        meta = json.load(f)

    raw_items = meta.get("items") or []
    deduped_items = []
    seen_ids = set()
    meta_dupes_removed = 0
    shard_paths = set()

    for row in raw_items:
        if not isinstance(row, dict) or not row.get("id"):
            continue
        rid = str(row["id"])
        if row.get("shard"):
            shard_paths.add(str(row["shard"]).strip())
        if rid in seen_ids:
            meta_dupes_removed += 1
            continue
        seen_ids.add(rid)
        deduped_items.append(row)

    shard_cache = {}
    dirty_shards = set()
    shard_dupes_removed = 0

    for rel in sorted(shard_paths):
        sfp = os.path.join(STORE_ROOT, rel)
        if not os.path.exists(sfp):
            continue
        with open(sfp, "r", encoding="utf-8") as f:
            data = json.load(f)
        cleaned, removed = dedupe_shard_data(data)
        shard_cache[rel] = cleaned
        if removed > 0:
            dirty_shards.add(rel)
            shard_dupes_removed += removed

    print(
        f"[DEDUPE] meta_removed={meta_dupes_removed} shard_removed={shard_dupes_removed} "
        f"unique_items={len(deduped_items)}"
    )

    filled = 0
    skipped = 0
    review_queue = []

    if not DEDUPE_ONLY:
        targets = []
        for row in deduped_items:
            if not is_empty(row.get("poster")):
                continue
            rid = str(row.get("id") or "")
            shard_rel = str(row.get("shard") or "").strip()
            item_ref = None
            if shard_rel in shard_cache and isinstance(shard_cache[shard_rel], list):
                item_ref = next(
                    (x for x in shard_cache[shard_rel] if isinstance(x, dict) and x.get("id") == rid),
                    None,
                )
            targets.append((row, item_ref, shard_rel))

        if LIMIT > 0:
            targets = targets[:LIMIT]
        print(f"[SCAN] missing_poster_only={len(targets)} limit={LIMIT}")

        for idx, (row, item_ref, shard_rel) in enumerate(targets, 1):
            rid = str(row.get("id") or "")
            title = clean_str((item_ref or {}).get("title") or row.get("title") or "")
            year = (item_ref or {}).get("year") or row.get("year") or 0
            imdb_id = clean_str((item_ref or {}).get("imdb_id") or "")
            if not title:
                continue

            tv = is_tv_id(rid)
            info = fetch_tmdb_verified(rid, title, year, imdb_id, tv)
            if not info.get("doc"):
                skipped += 1
                reason = info.get("reason") or "no_match"
                print(f"[{idx}/{len(targets)}] SKIP ({reason}): {rid} | {title} ({year})")
                review_queue.append({"id": rid, "title": title, "year": year, "shard": shard_rel, "reason": reason})
                continue

            if fill_item_fields(row, item_ref, info, tv):
                filled += 1
                if shard_rel:
                    dirty_shards.add(shard_rel)
                print(f"[{idx}/{len(targets)}] FILLED ({info.get('reason')}): {rid} | tmdb={info.get('tmdb_id')} | {row.get('title') or title}")
            time.sleep(0.15)

    for rel in sorted(dirty_shards):
        sfp = os.path.join(STORE_ROOT, rel)
        with open(sfp, "w", encoding="utf-8") as f:
            json.dump(shard_cache[rel], f, ensure_ascii=False, indent=2)
            f.write("\n")

    if meta_dupes_removed > 0 or shard_dupes_removed > 0 or filled > 0:
        meta["items"] = deduped_items
        meta["total_items"] = len(deduped_items)
        with open(meta_fp, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
            f.write("\n")

    # Write non-fake review queue inside STORE_ROOT/_missing for inspection
    os.makedirs(os.path.join(STORE_ROOT, "_missing"), exist_ok=True)
    rq_path = os.path.join(STORE_ROOT, "_missing", "needs_tmdb_review.json")
    with open(rq_path, "w", encoding="utf-8") as f:
        json.dump(review_queue, f, ensure_ascii=False, indent=2)
        f.write("\n")

    print(f"[API_DIAG] ok={_API_DIAG['ok']} 401={_API_DIAG['err_401']} 429={_API_DIAG['err_429']} other={_API_DIAG['err_other']}")
    if _API_DIAG["samples"]:
        print("[API_SAMPLES]", " | ".join(_API_DIAG["samples"]))
    print(
        f"[DONE] meta_dupes_removed={meta_dupes_removed} shard_dupes_removed={shard_dupes_removed} "
        f"filled={filled} skipped={skipped} updated_shards={len(dirty_shards)}"
    )


if __name__ == "__main__":
    main()
