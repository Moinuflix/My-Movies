# -*- coding: utf-8 -*-
"""
Moinuflix — Same-Link / Duplicate Entry Cleaner (remove_dup_links.py)
Finds items in bin/store_v1 that share GDFlix file_ids (or normalized title+year),
merges their versions/episodes, keeps the verified TMDb entry (preferring poster),
removes the duplicate entry, and syncs index_meta.json.
"""
import json
import os
import re

STORE_ROOT = os.environ.get("STORE_ROOT", "bin/store_v1")
DRY_RUN = os.environ.get("DRY_RUN", "0").strip().lower() in ("1", "true", "yes")


def norm_title(s):
    s = re.sub(r"\([^)]*\)", " ", str(s or "").lower())
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def links_of(item):
    if not isinstance(item, dict):
        return []
    if isinstance(item.get("episodes"), list) and item["episodes"]:
        return item["episodes"]
    if isinstance(item.get("versions"), list):
        return item["versions"]
    return []


def file_ids_of(item):
    out = set()
    for v in links_of(item):
        if isinstance(v, dict):
            fid = str(v.get("file_id") or "").strip().lower()
            if fid:
                out.add(fid)
    return out


def score_item(item):
    art = item.get("art") if isinstance(item.get("art"), dict) else {}
    has_poster = 1 if str(art.get("poster") or "").strip() else 0
    has_fanart = 1 if str(art.get("fanart") or "").strip() else 0
    link_cnt = len(links_of(item))
    rid = str(item.get("id") or "")
    # Prefer verified-looking larger numeric TMDb IDs over tiny/fake ones if tied
    num = int(re.search(r"-(\d+)$", rid).group(1)) if re.search(r"-(\d+)$", rid) else 0
    return (has_poster, has_fanart, link_cnt, num)


def merge_links(keep, drop):
    for key in ("versions", "episodes"):
        if isinstance(keep.get(key), list) or isinstance(drop.get(key), list):
            merged = []
            seen = set()
            for arr in (keep.get(key) or [], drop.get(key) or []):
                if not isinstance(arr, list):
                    continue
                for ch in arr:
                    if not isinstance(ch, dict):
                        continue
                    fid = str(ch.get("file_id") or "").strip().lower()
                    sig = fid or json.dumps(ch, sort_keys=True, ensure_ascii=False)
                    if sig not in seen:
                        seen.add(sig)
                        merged.append(ch)
            if merged:
                keep[key] = merged


def clean_shard_list(rows, removed_ids):
    if not isinstance(rows, list):
        return rows, 0

    # Group indices by overlapping file_ids (union-find style)
    n = len(rows)
    parent = list(range(n))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    fid_owner = {}
    title_year_owner = {}

    for i, item in enumerate(rows):
        if not isinstance(item, dict):
            continue
        for fid in file_ids_of(item):
            if fid in fid_owner:
                union(fid_owner[fid], i)
            else:
                fid_owner[fid] = i

        ty = (norm_title(item.get("title")), str(item.get("year") or ""))
        if ty[0] and ty[1]:
            if ty in title_year_owner:
                union(title_year_owner[ty], i)
            else:
                title_year_owner[ty] = i

    groups = {}
    for i in range(n):
        if isinstance(rows[i], dict):
            groups.setdefault(find(i), []).append(i)

    drop_indices = set()
    for idxs in groups.values():
        if len(idxs) <= 1:
            continue
        # Only merge if they actually share at least 1 file_id OR have identical title+year
        all_fids = [file_ids_of(rows[i]) for i in idxs]
        shared_fid = False
        for a in range(len(all_fids)):
            for b in range(a + 1, len(all_fids)):
                if all_fids[a] and all_fids[b] and (all_fids[a] & all_fids[b]):
                    shared_fid = True
                    break
        same_ty = len({(norm_title(rows[i].get("title")), str(rows[i].get("year") or "")) for i in idxs}) == 1
        if not (shared_fid or same_ty):
            continue

        best_i = max(idxs, key=lambda i: score_item(rows[i]))
        keep = rows[best_i]
        for i in idxs:
            if i == best_i:
                continue
            drop = rows[i]
            merge_links(keep, drop)
            drop_indices.add(i)
            removed_ids.add(str(drop.get("id") or ""))
            print(f"[DUP-DROP] keep={keep.get('id')} ({keep.get('title')}) <- drop={drop.get('id')}")

    cleaned = [rows[i] for i in range(n) if i not in drop_indices]
    return cleaned, len(drop_indices)


def main():
    meta_fp = os.path.join(STORE_ROOT, "index_meta.json")
    if not os.path.exists(meta_fp):
        print(f"[ERR] Missing {meta_fp}")
        return

    with open(meta_fp, "r", encoding="utf-8") as f:
        meta = json.load(f)

    items = meta.get("items") or []
    shards = sorted({str(r.get("shard") or "").strip() for r in items if isinstance(r, dict) and r.get("shard")})

    removed_ids = set()
    total_removed = 0
    updated_shards = 0

    for rel in shards:
        sfp = os.path.join(STORE_ROOT, rel)
        if not os.path.exists(sfp):
            continue
        with open(sfp, "r", encoding="utf-8") as f:
            data = json.load(f)

        if isinstance(data, list):
            cleaned, rem = clean_shard_list(data, removed_ids)
            if rem > 0:
                total_removed += rem
                updated_shards += 1
                if not DRY_RUN:
                    with open(sfp, "w", encoding="utf-8") as f:
                        json.dump(cleaned, f, ensure_ascii=False, indent=2)
                        f.write("\n")

    # Rebuild index_meta poster/title from kept items & drop removed IDs
    kept_meta = []
    seen_ids = set()
    for r in items:
        if not isinstance(r, dict):
            continue
        rid = str(r.get("id") or "")
        if rid in removed_ids or rid in seen_ids:
            continue
        seen_ids.add(rid)
        kept_meta.append(r)

    if not DRY_RUN and (total_removed > 0 or len(kept_meta) != len(items)):
        meta["items"] = kept_meta
        meta["total_items"] = len(kept_meta)
        with open(meta_fp, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
            f.write("\n")

    print(f"[DONE] dry_run={DRY_RUN} removed_entries={total_removed} updated_shards={updated_shards}")


if __name__ == "__main__":
    main()
