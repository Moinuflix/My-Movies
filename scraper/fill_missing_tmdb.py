# -*- coding: utf-8 -*-
import json
import os
import re
import ssl
import time
import urllib.parse
import urllib.request

STORE_ROOT = os.environ.get("STORE_ROOT", "bin/store_v1")
TMDB_KEY = os.environ.get("TMDB_KEY", "")
LIMIT = max(0, int(os.environ.get("LIMIT", "0") or "0"))
DEDUPE_ONLY = os.environ.get("DEDUPE_ONLY", "0").strip() in ("1", "true", "yes")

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


def find_tmdb(rid, title, year, is_tv):
    if not TMDB_KEY:
        return {}
    ep = "tv" if is_tv else "movie"
    num_id = extract_num_id(rid)

    # 1. Direct TMDb ID lookup (when poster is missing, verify if ID actually matches)
    if num_id > 0:
        doc = fetch_json(f"https://api.themoviedb.org/3/{ep}/{num_id}?api_key={TMDB_KEY}")
        if isinstance(doc, dict) and doc.get("poster_path"):
            doc_title = str(doc.get("title") or doc.get("name") or "").lower()
            req_title = re.sub(r"[^a-z0-9]+", " ", str(title or "").lower()).strip()
            doc_norm = re.sub(r"[^a-z0-9]+", " ", doc_title).strip()
            if not req_title or req_title in doc_norm or doc_norm in req_title:
                return doc

    # 2. Search with title + year
    q = urllib.parse.quote(str(title or "").strip())
    yr_q = (
        f"&first_air_date_year={year}" if is_tv else f"&year={year}"
    ) if year and int(year) > 1900 else ""
    res = fetch_json(f"https://api.themoviedb.org/3/search/{ep}?api_key={TMDB_KEY}&query={q}{yr_q}")
    arr = [x for x in (res.get("results") or []) if isinstance(x, dict) and x.get("poster_path")]
    if arr:
        return arr[0]

    # 3. Fallback search without year
    if yr_q:
        res = fetch_json(f"https://api.themoviedb.org/3/search/{ep}?api_key={TMDB_KEY}&query={q}")
        arr = [x for x in (res.get("results") or []) if isinstance(x, dict) and x.get("poster_path")]
        if arr:
            return arr[0]
    return {}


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
        if removed > 0:
            shard_cache[rel] = cleaned
            dirty_shards.add(rel)
            shard_dupes_removed += removed

    print(
        f"[DEDUPE] meta_removed={meta_dupes_removed} shard_removed={shard_dupes_removed} "
        f"unique_items={len(deduped_items)}"
    )

    fixed = 0
    if not DEDUPE_ONLY:
        missing = [x for x in deduped_items if not str(x.get("poster") or "").strip()]
        if LIMIT > 0:
            missing = missing[:LIMIT]
        print(f"[SCAN] missing_poster_batch={len(missing)} limit={LIMIT}")

        for idx, row in enumerate(missing, 1):
            rid = str(row.get("id") or "")
            title = str(row.get("title") or "").strip()
            year = row.get("year") or 0
            shard_rel = str(row.get("shard") or "").strip()
            if not title:
                continue

            hit = find_tmdb(rid, title, year, is_tv_id(rid))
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
                    data = shard_cache[shard_rel]
                    rows = data if isinstance(data, list) else []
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

    if meta_dupes_removed > 0 or shard_dupes_removed > 0 or fixed > 0:
        meta["items"] = deduped_items
        meta["total_items"] = len(deduped_items)
        with open(meta_fp, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
            f.write("\n")

    print(
        f"[DONE] meta_dupes_removed={meta_dupes_removed} shard_dupes_removed={shard_dupes_removed} "
        f"fixed={fixed} updated_shards={len(dirty_shards)}"
    )


if __name__ == "__main__":
    main()
