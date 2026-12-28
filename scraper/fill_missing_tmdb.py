# -*- coding: utf-8 -*-
"""
Moinuflix — Missing TMDb Poster / Meta Filler (fill_missing_tmdb.py)
Scans bin/store_v1/index_meta.json and updates any item whose poster is empty
by searching TMDb and writing back both the shard JSON and index_meta.json.
"""
import os, json, time, urllib.parse, urllib.request, ssl

STORE_ROOT = os.environ.get("STORE_ROOT", "bin/store_v1")
TMDB_KEY = os.environ.get("TMDB_KEY", "051ccf72e026820cb53b8b8531b6a2ba")

_ctx = ssl.create_default_context()
_ctx.check_hostname = False
_ctx.verify_mode = ssl.CERT_NONE


def fetch_json(url, timeout=12):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        return json.loads(urllib.request.urlopen(req, context=_ctx, timeout=timeout).read().decode("utf-8", "ignore"))
    except Exception:
        return {}


def img_id(p):
    s = str(p or "").strip()
    return s.rstrip("/").split("/")[-1] if s else ""


def find_tmdb(title, year, is_tv):
    ep = "tv" if is_tv else "movie"
    q = urllib.parse.quote(str(title or "").strip())
    yr_q = (f"&first_air_date_year={year}" if is_tv else f"&year={year}") if year and int(year) > 1900 else ""
    res = fetch_json(f"https://api.themoviedb.org/3/search/{ep}?api_key={TMDB_KEY}&query={q}{yr_q}")
    arr = res.get("results") or []
    if not arr and yr_q:
        res = fetch_json(f"https://api.themoviedb.org/3/search/{ep}?api_key={TMDB_KEY}&query={q}")
        arr = res.get("results") or []
    return arr[0] if arr else {}


def main():
    meta_fp = os.path.join(STORE_ROOT, "index_meta.json")
    with open(meta_fp, "r", encoding="utf-8") as f:
        meta = json.load(f)

    items = meta.get("items") or []
    missing = [x for x in items if not str(x.get("poster") or "").strip()]
    print(f"[SCAN] total={len(items)} missing_poster={len(missing)}")

    shard_cache = {}
    dirty_shards = set()
    fixed = 0

    for idx, row in enumerate(missing, 1):
        rid = str(row.get("id") or "")
        title = row.get("title") or ""
        year = row.get("year") or 0
        shard_rel = row.get("shard") or ""
        is_tv = rid.startswith(("s-", "b-", "ks-", "kb-", "as-", "ab-", "ds-", "db-"))

        hit = find_tmdb(title, year, is_tv)
        poster = img_id(hit.get("poster_path"))
        fanart = img_id(hit.get("backdrop_path"))
        if not poster:
            print(f"[{idx}/{len(missing)}] SKIP (no poster): {rid} | {title} ({year})")
            continue

        row["poster"] = poster
        fixed += 1

        if shard_rel:
            sfp = os.path.join(STORE_ROOT, shard_rel)
            if os.path.exists(sfp):
                if shard_rel not in shard_cache:
                    with open(sfp, "r", encoding="utf-8") as f:
                        shard_cache[shard_rel] = json.load(f)
                data = shard_cache[shard_rel]
                rows = data if isinstance(data, list) else []
                for it in rows:
                    if isinstance(it, dict) and it.get("id") == rid:
                        art = it.get("art") or {}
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
        with open(meta_fp, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
            f.write("\n")

    print(f"[DONE] fixed={fixed} updated_shards={len(dirty_shards)}")


if __name__ == "__main__":
    main()
