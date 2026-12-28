# -*- coding: utf-8 -*-
import json
import os
import ssl
import time
import urllib.parse
import urllib.request

STORE_ROOT = os.environ.get("STORE_ROOT", "bin/store_v1")
TMDB_KEY = os.environ.get("TMDB_KEY", "")
LIMIT = max(0, int(os.environ.get("LIMIT", "0") or "0"))

_ctx = ssl.create_default_context()
_ctx.check_hostname = False
_ctx.verify_mode = ssl.CERT_NONE


def fetch_json(url, timeout=12):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, context=_ctx, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", "ignore"))
    except Exception:
        return {}


def img_id(val):
    s = str(val or "").strip()
    return s.rstrip("/").split("/")[-1] if s else ""


def flatten_shard_rows(raw):
    if isinstance(raw, list):
        return raw
    if isinstance(raw, dict):
        out = []
        for k in ("movies", "series", "tvshows"):
            if isinstance(raw.get(k), list):
                out.extend(raw[k])
        return out
    return []


def find_tmdb(title, year, is_tv):
    if not TMDB_KEY:
        return {}
    ep = "tv" if is_tv else "movie"
    q = urllib.parse.quote(str(title or "").strip())
    yr_q = (
        f"&first_air_date_year={year}" if is_tv else f"&year={year}"
    ) if year and int(year) > 1900 else ""
    res = fetch_json(f"https://api.themoviedb.org/3/search/{ep}?api_key={TMDB_KEY}&query={q}{yr_q}")
    arr = res.get("results") or []
    if not arr and yr_q:
        res = fetch_json(f"https://api.themoviedb.org/3/search/{ep}?api_key={TMDB_KEY}&query={q}")
        arr = res.get("results") or []
    return arr[0] if arr else {}


def main():
    meta_fp = os.path.join(STORE_ROOT, "index_meta.json")
    if not os.path.exists(meta_fp):
        print(f"[ERR] index_meta.json not found: {meta_fp}")
        return

    with open(meta_fp, "r", encoding="utf-8") as f:
        meta = json.load(f)

    items = meta.get("items") or []
    missing = [x for x in items if isinstance(x, dict) and not str(x.get("poster") or "").strip()]
    if LIMIT > 0:
        missing = missing[:LIMIT]

    print(f"[SCAN] total={len(items)} missing_poster_batch={len(missing)} limit={LIMIT}")

    shard_cache = {}
    dirty_shards = set()
    fixed = 0

    for idx, row in enumerate(missing, 1):
        rid = str(row.get("id") or "")
        title = str(row.get("title") or "").strip()
        year = row.get("year") or 0
        shard_rel = str(row.get("shard") or "").strip()
        if not title:
            continue

        is_tv = rid.startswith(("s-", "b-", "ks-", "kb-", "as-", "ab-", "ds-", "db-"))
        hit = find_tmdb(title, year, is_tv)
        poster = img_id(hit.get("poster_path"))
        fanart = img_id(hit.get("backdrop_path"))

        if not poster:
            print(f"[{idx}/{len(missing)}] SKIP: {rid} | {title} ({year})")
            continue

        row["poster"] = poster
        fixed += 1

        if shard_rel:
            sfp = os.path.join(STORE_ROOT, shard_rel)
            if os.path.exists(sfp):
                if shard_rel not in shard_cache:
                    with open(sfp, "r", encoding="utf-8") as f:
                        shard_cache[shard_rel] = json.load(f)
                rows = flatten_shard_rows(shard_cache[shard_rel])
                for it in rows:
                    if isinstance(it, dict) and it.get("id") == rid:
                        art = it.get("art") if isinstance(it.get("art"), dict) else {}
                        art["poster"] = poster
                        if fanart and not art.get("fanart"):
                            art["fanart"] = fanart
                        it["art"] = art
                        if not it.get("plot") and hit.get("overview"):
                            it["plot"] = hit["overview"]
                        dirty_shards.add(shard_rel)
                        break

        print(f"[{idx}/{len(missing)}] FIXED: {rid} | {title} -> {poster}")
        time.sleep(0.15)

    for rel in sorted(dirty_shards):
        sfp = os.path.join(STORE_ROOT, rel)
        with open(sfp, "w", encoding="utf-8") as f:
            json.dump(shard_cache[rel], f, ensure_ascii=False, indent=2)
            f.write("\n")

    if fixed > 0:
        meta["items"] = items
        meta["total_items"] = len(items)
        with open(meta_fp, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
            f.write("\n")

    print(f"[DONE] fixed={fixed} updated_shards={len(dirty_shards)}")


if __name__ == "__main__":
    main()
