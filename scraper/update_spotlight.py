# -*- coding: utf-8 -*-
import os, re, json, time, urllib.request, ssl, socket
from datetime import datetime, timezone

_old_gai = socket.getaddrinfo
socket.getaddrinfo = lambda *a, **k: [r for r in _old_gai(*a, **k) if r[0] == socket.AF_INET]

_ctx = ssl.create_default_context()
_ctx.check_hostname = False
_ctx.verify_mode = ssl.CERT_NONE

STORE_ROOT = os.environ.get("STORE_ROOT", "bin/store_v1")
TMDB_KEY = os.environ.get("TMDB_KEY", "051ccf72e026820cb53b8b8531b6a2ba")
MAX_SPOT = 10

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
}

SPLIT_PACKS = {
    "k_pack": ("kids_movies.json", "kids_series.json", "kids_tvshows.json", "k_spot.json"),
    "a_pack": ("animes_movies.json", "animes_series.json", "animes_tvshows.json", "a_spot.json"),
    "d_pack": ("kdrama_movies.json", "kdrama_series.json", "kdrama_tvshows.json", "d_spot.json"),
}


def load_json_safe(path, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def fetch_json(url, timeout=12):
    for attempt in range(2):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            raw = urllib.request.urlopen(req, context=_ctx, timeout=timeout).read().decode("utf-8", "ignore")
            return json.loads(raw)
        except Exception:
            if attempt == 0:
                time.sleep(0.5)
    return {}


def norm_title(s):
    s = re.sub(r"[^a-z0-9]+", " ", str(s or "").lower()).strip()
    return re.sub(r"\s+", " ", s)


def fetch_tmdb_trending_ranks(media_type="movie"):
    ranks = {}
    if not TMDB_KEY:
        return ranks
    endpoints = (
        [
            f"https://api.themoviedb.org/3/trending/movie/day?api_key={TMDB_KEY}",
            f"https://api.themoviedb.org/3/trending/movie/week?api_key={TMDB_KEY}",
            f"https://api.themoviedb.org/3/movie/now_playing?api_key={TMDB_KEY}&region=IN",
        ]
        if media_type == "movie"
        else [
            f"https://api.themoviedb.org/3/trending/tv/day?api_key={TMDB_KEY}",
            f"https://api.themoviedb.org/3/trending/tv/week?api_key={TMDB_KEY}",
            f"https://api.themoviedb.org/3/tv/on_the_air?api_key={TMDB_KEY}",
        ]
    )
    score = 1000
    for ep in endpoints:
        data = fetch_json(ep)
        for row in (data.get("results") or [])[:20]:
            if not isinstance(row, dict):
                continue
            tid = str(row.get("id") or "").strip()
            title = norm_title(row.get("title") or row.get("name") or "")
            if tid and f"id:{tid}" not in ranks:
                ranks[f"id:{tid}"] = score
            if title and f"t:{title}" not in ranks:
                ranks[f"t:{title}"] = score
            score -= 5
    return ranks


def numeric_tmdb_id(item_id):
    m = re.search(r"(\d+)$", str(item_id or ""))
    return m.group(1) if m else ""


def trending_sort_key(item, trending_ranks):
    iid = str(item.get("id") or "")
    tid = numeric_tmdb_id(iid)
    title = norm_title(item.get("title") or item.get("name") or "")
    t_score = max(
        trending_ranks.get(f"id:{tid}", 0),
        trending_ranks.get(f"t:{title}", 0),
    )
    rel = str(item.get("release_date") or item.get("first_air_date") or "")
    yr = int(item.get("year") or 0)
    return (t_score, rel, yr, int(tid or 0))


def to_spot_entry(item, pack, lang, shard):
    art = item.get("art") if isinstance(item.get("art"), dict) else {}
    entry = {
        "id": item.get("id"),
        "pack": pack,
        "title": item.get("title") or item.get("name") or item.get("id"),
        "year": item.get("year") or 0,
        "lang": lang,
        "art": {
            "poster": art.get("poster") or item.get("poster") or "",
            "fanart": art.get("fanart") or item.get("fanart") or "",
            "logo": art.get("logo") or item.get("logo") or "",
        },
        "shard": shard,
    }
    if item.get("ott"):
        entry["ott"] = item.get("ott")
    return entry


def collect_lang_shards(pack_dir):
    by_lang = {}
    if not os.path.isdir(pack_dir):
        return by_lang
    for entry in sorted(os.listdir(pack_dir)):
        sub = os.path.join(pack_dir, entry)
        if not os.path.isdir(sub) or entry.startswith("_"):
            continue
        for fn in sorted(os.listdir(sub)):
            if not re.fullmatch(r"\d{4}\.json", fn):
                continue
            fp = os.path.join(sub, fn)
            rel = os.path.relpath(fp, STORE_ROOT).replace("\\", "/")
            rows = load_json_safe(fp, [])
            if not isinstance(rows, list):
                continue
            for it in rows:
                if isinstance(it, dict) and it.get("id"):
                    by_lang.setdefault(entry, []).append((rel, it))
    return by_lang


def update_per_lang_pack(pack, trending_ranks):
    pack_dir = os.path.join(STORE_ROOT, pack)
    by_lang = collect_lang_shards(pack_dir)
    updated_files = 0
    for lang, pairs in sorted(by_lang.items()):
        dedup = {}
        for rel, it in pairs:
            iid = it["id"]
            if iid not in dedup or str(it.get("year") or 0) >= str(dedup[iid][1].get("year") or 0):
                dedup[iid] = (rel, it)
        ranked = sorted(
            dedup.values(),
            key=lambda p: trending_sort_key(p[1], trending_ranks),
            reverse=True,
        )[:MAX_SPOT]
        spot_list = [to_spot_entry(it, pack, lang, rel) for rel, it in ranked]
        write_json(os.path.join(pack_dir, lang, "spotlight.json"), spot_list)
        updated_files += 1
        print(f"[SPOT] {pack}/{lang}/spotlight.json -> {len(spot_list)} item(s)")
    return updated_files


def update_b_pack(trending_ranks):
    b_path = os.path.join(STORE_ROOT, "b_pack", "tvshows.json")
    rows = load_json_safe(b_path, [])
    if not isinstance(rows, list):
        rows = []
    valid = [r for r in rows if isinstance(r, dict) and r.get("id")]
    ranked = sorted(valid, key=lambda it: trending_sort_key(it, trending_ranks), reverse=True)[:MAX_SPOT]
    spot_list = [to_spot_entry(it, "b_pack", it.get("language") or "", "b_pack/tvshows.json") for it in ranked]
    write_json(os.path.join(STORE_ROOT, "b_pack", "b_spot.json"), spot_list)
    print(f"[SPOT] b_pack/b_spot.json -> {len(spot_list)} item(s)")
    return 1


def update_split_packs(trending_ranks):
    count = 0
    for pack, (m_fn, s_fn, b_fn, spot_fn) in SPLIT_PACKS.items():
        pack_dir = os.path.join(STORE_ROOT, pack)
        pool = []
        for fn in (m_fn, s_fn, b_fn):
            fp = os.path.join(pack_dir, fn)
            rows = load_json_safe(fp, [])
            if not isinstance(rows, list):
                continue
            rel = f"{pack}/{fn}"
            for it in rows:
                if isinstance(it, dict) and it.get("id"):
                    pool.append((rel, it))
        dedup = {it["id"]: (rel, it) for rel, it in pool}
        ranked = sorted(
            dedup.values(),
            key=lambda p: trending_sort_key(p[1], trending_ranks),
            reverse=True,
        )[:MAX_SPOT]
        spot_list = [to_spot_entry(it, pack, it.get("language") or "", rel) for rel, it in ranked]
        write_json(os.path.join(pack_dir, spot_fn), spot_list)
        count += 1
        print(f"[SPOT] {pack}/{spot_fn} -> {len(spot_list)} item(s)")
    return count


def main():
    print(f"[START] update_spotlight.py store={STORE_ROOT} max={MAX_SPOT}")
    movie_ranks = fetch_tmdb_trending_ranks("movie")
    tv_ranks = fetch_tmdb_trending_ranks("tv")

    total = 0
    total += update_per_lang_pack("m_pack", movie_ranks)
    total += update_per_lang_pack("s_pack", tv_ranks)
    total += update_b_pack(tv_ranks)
    total += update_split_packs(movie_ranks)
    print(f"[DONE] updated_spotlight_files={total} at {datetime.now(timezone.utc).isoformat()}")


if __name__ == "__main__":
    main()
