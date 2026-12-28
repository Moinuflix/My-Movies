# -*- coding: utf-8 -*-
import html
import json
import os
import re
import ssl
import time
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


def clean_str(val):
    s = html.unescape(re.sub(r"<[^>]+>", "", str(val or "")))
    return re.sub(r"\s+", " ", s).strip()


def fetch_json(url, timeout=12):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, context=_ctx, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", "ignore"))
    except Exception:
        return {}


def img_id(val):
    s = clean_str(val)
    return s.rstrip("/").split("/")[-1] if s else ""


def extract_num_id(rid):
    m = re.search(r"-(\d+)$", str(rid or "").strip())
    return int(m.group(1)) if m else 0


def is_tv_id(rid):
    return str(rid or "").startswith(("s-", "b-", "ks-", "kb-", "as-", "ab-", "ds-", "db-"))


def merge_rows(prev, curr):
    out = dict(prev)
    for k, v in curr.items():
        if v not in (None, "", []):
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


def is_empty(val):
    if val is None:
        return True
    if isinstance(val, str):
        return not val.strip()
    if isinstance(val, (list, dict)):
        return len(val) == 0
    return False


def row_needs_full_fill(row, item):
    if is_empty(row.get("poster")) or is_empty(row.get("year")) or is_empty(row.get("lang")):
        return True
    if not isinstance(item, dict):
        return False
    art = item.get("art") if isinstance(item.get("art"), dict) else {}
    if any(is_empty(item.get(k)) for k in ("imdb_id", "title", "year", "release_date", "language", "genres", "plot")):
        return True
    if any(is_empty(art.get(k)) for k in ("poster", "fanart", "logo")):
        return True
    if isinstance(item.get("episodes"), list) and item["episodes"]:
        for ep in item["episodes"]:
            if isinstance(ep, dict) and (is_empty(ep.get("title")) or is_empty(ep.get("fanart"))):
                return True
    return False


def fetch_tmdb_full(rid, title, year, imdb_id, is_tv):
    if not TMDB_KEY:
        return {}
    ck = f"{'tv' if is_tv else 'movie'}:{rid}:{imdb_id}:{title}:{year}"
    if ck in _TMDB_CACHE:
        return _TMDB_CACHE[ck]

    ep = "tv" if is_tv else "movie"
    num_id = extract_num_id(rid)
    doc = {}

    if num_id > 0:
        cand = fetch_json(f"https://api.themoviedb.org/3/{ep}/{num_id}?api_key={TMDB_KEY}")
        if isinstance(cand, dict) and cand.get("id"):
            cand_t = clean_str(cand.get("title") or cand.get("name") or "").lower()
            req_t = re.sub(r"[^a-z0-9]+", " ", str(title or "").lower()).strip()
            cand_n = re.sub(r"[^a-z0-9]+", " ", cand_t).strip()
            if not req_t or req_t in cand_n or cand_n in req_t or cand.get("poster_path"):
                doc = cand

    if not doc and imdb_id:
        fnd = fetch_json(f"https://api.themoviedb.org/3/find/{urllib.parse.quote(imdb_id)}?api_key={TMDB_KEY}&external_source=imdb_id")
        arr = (fnd.get(f"{ep}_results") or []) if isinstance(fnd, dict) else []
        if arr and arr[0].get("id"):
            doc = fetch_json(f"https://api.themoviedb.org/3/{ep}/{int(arr[0]['id'])}?api_key={TMDB_KEY}")

    if not doc and title:
        q = urllib.parse.quote(clean_str(title))
        yr_q = (f"&first_air_date_year={year}" if is_tv else f"&year={year}") if year and int(year) > 1900 else ""
        res = fetch_json(f"https://api.themoviedb.org/3/search/{ep}?api_key={TMDB_KEY}&query={q}{yr_q}")
        arr = [x for x in (res.get("results") or []) if isinstance(x, dict) and x.get("id")]
        if not arr and yr_q:
            res = fetch_json(f"https://api.themoviedb.org/3/search/{ep}?api_key={TMDB_KEY}&query={q}")
            arr = [x for x in (res.get("results") or []) if isinstance(x, dict) and x.get("id")]
        if arr:
            best = next((x for x in arr if x.get("poster_path")), arr[0])
            doc = fetch_json(f"https://api.themoviedb.org/3/{ep}/{int(best['id'])}?api_key={TMDB_KEY}")

    if not isinstance(doc, dict) or not doc.get("id"):
        _TMDB_CACHE[ck] = {}
        return {}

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

    logo = ""
    lookup = real_imdb or str(tid)
    if FANART_KEY and lookup:
        lck = f"{ep}:{lookup}"
        if lck not in _LOGO_CACHE:
            fd_ep = "tv" if is_tv else "movies"
            fd = fetch_json(f"https://webservice.fanart.tv/v3/{fd_ep}/{lookup}?api_key={FANART_KEY}")
            found_logo = ""
            if isinstance(fd, dict):
                keys = ("hdtvlogo", "clearlogo") if is_tv else ("hdmovielogo", "movielogo")
                for k in keys:
                    arr = fd.get(k) or []
                    if arr:
                        best = sorted(arr, key=lambda x: int(x.get("likes") or 0), reverse=True)[0]
                        found_logo = img_id(best.get("url") or "")
                        if found_logo:
                            break
            _LOGO_CACHE[lck] = found_logo
        logo = _LOGO_CACHE[lck]

    out = {"doc": doc, "imdb_id": real_imdb, "ep_map": ep_map, "logo": logo}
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
    genres = ", ".join([clean_str(g.get("name")) for g in (doc.get("genres") or []) if isinstance(g, dict) and g.get("name")])
    overview = clean_str(doc.get("overview") or "")
    poster = img_id(doc.get("poster_path") or "")
    fanart = img_id(doc.get("backdrop_path") or "")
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
        if is_empty(art.get("logo")) and logo:
            art["logo"] = logo; changed = True
        item["art"] = art

        if not is_tv and is_empty(item.get("collection")):
            col = doc.get("belongs_to_collection")
            if isinstance(col, dict) and col.get("id"):
                item["collection"] = {
                    "id": f"col_{col['id']}",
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

    print(f"[DEDUPE] meta_removed={meta_dupes_removed} shard_removed={shard_dupes_removed} unique_items={len(deduped_items)}")

    filled = 0
    if not DEDUPE_ONLY:
        targets = []
        for row in deduped_items:
            rid = str(row.get("id") or "")
            shard_rel = str(row.get("shard") or "").strip()
            item_ref = None
            if shard_rel in shard_cache and isinstance(shard_cache[shard_rel], list):
                item_ref = next((x for x in shard_cache[shard_rel] if isinstance(x, dict) and x.get("id") == rid), None)
            if row_needs_full_fill(row, item_ref):
                targets.append((row, item_ref, shard_rel))
        if LIMIT > 0:
            targets = targets[:LIMIT]
        print(f"[SCAN] incomplete_items_batch={len(targets)} limit={LIMIT}")

        for idx, (row, item_ref, shard_rel) in enumerate(targets, 1):
            rid = str(row.get("id") or "")
            title = clean_str((item_ref or {}).get("title") or row.get("title") or "")
            year = (item_ref or {}).get("year") or row.get("year") or 0
            imdb_id = clean_str((item_ref or {}).get("imdb_id") or "")
            if not title and not extract_num_id(rid):
                continue

            tv = is_tv_id(rid)
            info = fetch_tmdb_full(rid, title, year, imdb_id, tv)
            if not info.get("doc"):
                print(f"[{idx}/{len(targets)}] SKIP: {rid} | {title} ({year})")
                continue

            if fill_item_fields(row, item_ref, info, tv):
                filled += 1
                if shard_rel:
                    dirty_shards.add(shard_rel)
                print(f"[{idx}/{len(targets)}] FILLED: {rid} | {row.get('title') or title}")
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

    print(f"[DONE] meta_dupes_removed={meta_dupes_removed} shard_dupes_removed={shard_dupes_removed} filled={filled} updated_shards={len(dirty_shards)}")


if __name__ == "__main__":
    main()
