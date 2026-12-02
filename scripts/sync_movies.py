import json
import os
import re
import urllib.parse
import urllib.request

TMDB_KEY = os.environ.get("TMDB_KEY", "051ccf72e026820cb53b8b8531b6a2ba")
FANART_KEY = os.environ.get("FANART_KEY", "b207628faa5a1fc82f7dc07575c224f7")
OMDB_KEY = os.environ.get("OMDB_KEY", "119b8ea5")

LANG_FILES = {
    "ta": "data/movies_ta.json",
    "hi": "data/movies_hi.json",
    "te": "data/movies_te.json",
    "ml": "data/movies_ml.json",
    "kn": "data/movies_kn.json",
    "en": "data/movies_en.json",
    "ja": "data/movies_ja.json",
    "ko": "data/movies_ko.json",
    "other": "data/movies_other.json",
}

LANG_ALIASES = {
    "tamil": "ta", "ta": "ta",
    "hindi": "hi", "hi": "hi",
    "telugu": "te", "te": "te",
    "malayalam": "ml", "ml": "ml",
    "kannada": "kn", "kn": "kn",
    "english": "en", "en": "en",
    "japanese": "ja", "ja": "ja",
    "korean": "ko", "ko": "ko",
}

OTT_LOGOS = {
    "Netflix": "https://upload.wikimedia.org/wikipedia/commons/thumb/0/08/Netflix_2015_logo.svg/200px-Netflix_2015_logo.svg.png",
    "Prime Video": "https://upload.wikimedia.org/wikipedia/commons/thumb/f/f1/Prime_Video.png/200px-Prime_Video.png",
    "JioHotstar": "https://upload.wikimedia.org/wikipedia/commons/thumb/1/1e/Disney%2B_Hotstar_logo.svg/200px-Disney%2B_Hotstar_logo.svg.png",
    "SonyLIV": "https://upload.wikimedia.org/wikipedia/commons/thumb/a/a7/SonyLIV_2020.png/200px-SonyLIV_2020.png",
    "ZEE5": "https://upload.wikimedia.org/wikipedia/commons/thumb/5/5a/Zee5-official-logo.jpeg/200px-Zee5-official-logo.jpeg",
    "Sun NXT": "https://upload.wikimedia.org/wikipedia/en/thumb/5/52/Sun_NXT_Logo.png/200px-Sun_NXT_Logo.png",
    "Aha": "https://upload.wikimedia.org/wikipedia/commons/thumb/b/b3/Aha_OTT_Logo.svg/200px-Aha_OTT_Logo.svg.png",
    "Hoichoi": "https://upload.wikimedia.org/wikipedia/commons/thumb/b/b8/Hoichoi-Logo.png/200px-Hoichoi-Logo.png",
    "ETV Win": "https://upload.wikimedia.org/wikipedia/en/thumb/9/9f/ETV_Win_logo.png/200px-ETV_Win_logo.png",
    "ManoramaMAX": "https://upload.wikimedia.org/wikipedia/en/thumb/0/0a/ManoramaMAX_logo.png/200px-ManoramaMAX_logo.png",
    "Amazon MX Player": "https://upload.wikimedia.org/wikipedia/commons/thumb/5/58/MX_Player_logo.png/200px-MX_Player_logo.png",
    "Apple TV+": "https://upload.wikimedia.org/wikipedia/commons/thumb/2/28/Apple_TV_Plus_Logo.svg/200px-Apple_TV_Plus_Logo.svg.png",
    "Lionsgate Play": "https://upload.wikimedia.org/wikipedia/commons/thumb/2/26/Lionsgate_Play_logo.png/200px-Lionsgate_Play_logo.png",
    "MUBI": "https://upload.wikimedia.org/wikipedia/commons/thumb/5/52/Mubi_logo.svg/200px-Mubi_logo.svg.png",
    "Crunchyroll": "https://upload.wikimedia.org/wikipedia/commons/thumb/0/08/Crunchyroll_Logo.png/200px-Crunchyroll_Logo.png",
    "Discovery+": "https://upload.wikimedia.org/wikipedia/commons/thumb/f/f1/Discovery_Plus_logo.svg/200px-Discovery_Plus_logo.svg.png",
    "Chaupal": "https://upload.wikimedia.org/wikipedia/en/thumb/3/3e/Chaupal_OTT_logo.png/200px-Chaupal_OTT_logo.png",
    "ShemarooMe": "https://upload.wikimedia.org/wikipedia/en/thumb/4/4e/ShemarooMe_logo.png/200px-ShemarooMe_logo.png",
    "FanCode": "https://upload.wikimedia.org/wikipedia/commons/thumb/6/6b/FanCode_logo.png/200px-FanCode_logo.png",
    "Stage": "https://upload.wikimedia.org/wikipedia/en/thumb/8/87/STAGE_OTT_logo.png/200px-STAGE_OTT_logo.png",
    "Simply South": "https://upload.wikimedia.org/wikipedia/en/thumb/2/29/Simply_South_logo.png/200px-Simply_South_logo.png",
    "YouTube Movies": "https://upload.wikimedia.org/wikipedia/commons/thumb/0/09/YouTube_full-color_icon_%282017%29.svg/200px-YouTube_full-color_icon_%282017%29.svg.png",
}

OTT_PATTERNS = [
    (r"\[NF\]|\bNetflix\b", "Netflix"),
    (r"\[AMZN\]|\bPrime\s*Video\b|\bAmazon\b", "Prime Video"),
    (r"\[DSNP\]|\[JHS\]|\bJioHotstar\b|\bHotstar\b", "JioHotstar"),
    (r"\[SLIV\]|\bSonyLIV\b", "SonyLIV"),
    (r"\[ZEE5\]|\bZEE5\b", "ZEE5"),
    (r"\[SNXT\]|\bSun\s*NXT\b|\bSunNXT\b", "Sun NXT"),
    (r"\[AHA\]|\bAha\b", "Aha"),
    (r"\[HOI\]|\bHoichoi\b", "Hoichoi"),
    (r"\[ETV\]|\bETV\s*Win\b", "ETV Win"),
    (r"\[MMAX\]|\bManoramaMAX\b", "ManoramaMAX"),
    (r"\[MXP\]|\bMX\s*Player\b|\bAmazon\s*MX\b", "Amazon MX Player"),
    (r"\[ATVP\]|\bApple\s*TV\+?\b", "Apple TV+"),
    (r"\[LGP\]|\bLionsgate\b", "Lionsgate Play"),
    (r"\[MUBI\]|\bMUBI\b", "MUBI"),
    (r"\[CR\]|\bCrunchyroll\b", "Crunchyroll"),
    (r"\[DSCP\]|\bDiscovery\+?\b", "Discovery+"),
    (r"\[CHPL\]|\bChaupal\b", "Chaupal"),
    (r"\[SHMR\]|\bShemaroo\b", "ShemarooMe"),
    (r"\[FC\]|\bFanCode\b", "FanCode"),
    (r"\[STG\]|\bStage\b", "Stage"),
    (r"\[SS\]|\bSimply\s*South\b", "Simply South"),
    (r"\[YT\]|\bYouTube\b", "YouTube Movies"),
]


def norm_lang(raw):
    s = str(raw or "").strip().lower()
    code = LANG_ALIASES.get(s, s)
    return code if code in LANG_FILES else "other"


def get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=12) as resp:
        return json.loads(resp.read().decode("utf-8", "ignore"))


def size_gb(s):
    m = re.search(r"(\d+(?:\.\d+)?)\s*(TB|GB|MB|KB)?", str(s or "").replace(",", "."), re.I)
    if not m:
        return 999999.0
    val = float(m.group(1))
    u = (m.group(2) or "GB").upper()
    if u == "TB":
        return val * 1024.0
    if u == "MB":
        return val / 1024.0
    if u == "KB":
        return val / (1024.0 * 1024.0)
    return val


def parse_meta(text):
    s = str(text or "")
    langs = []
    for pat, lbl in [
        (r"\b(tamil|tam)\b", "Tamil"),
        (r"\b(hindi|hin)\b", "Hindi"),
        (r"\b(telugu|tel)\b", "Telugu"),
        (r"\b(malayalam|mal)\b", "Malayalam"),
        (r"\b(kannada|kan)\b", "Kannada"),
        (r"\b(english|eng)\b", "English"),
        (r"\b(japanese|jap)\b", "Japanese"),
        (r"\b(korean|kor)\b", "Korean"),
    ]:
        if re.search(pat, s, re.I) and lbl not in langs:
            langs.append(lbl)

    codec = ""
    if re.search(r"\b(ddp|e-?ac-?3|dolby\s*digital\s*plus)\b", s, re.I):
        codec = "E-AC-3"
    elif re.search(r"\btruehd\b", s, re.I):
        codec = "TrueHD"
    elif re.search(r"\bdts-?hd\s*ma\b", s, re.I):
        codec = "DTS-HD MA"
    elif re.search(r"\bdts\b", s, re.I):
        codec = "DTS"
    elif re.search(r"\b(dd|ac-?3)\b", s, re.I):
        codec = "AC-3"
    elif re.search(r"\baac\b", s, re.I):
        codec = "AAC"
    elif re.search(r"\bflac\b", s, re.I):
        codec = "FLAC"

    channels = ""
    for ch in ("7.1", "5.1", "2.1", "2.0"):
        if re.search(rf"\b{re.escape(ch)}\b", s):
            channels = ch
            break

    fmt = ""
    if re.search(r"\batmos\b", s, re.I):
        fmt = "Atmos"
    elif re.search(r"\bdts:?x\b", s, re.I):
        fmt = "DTS:X"

    bitrate = None
    bm = re.search(r"\b(\d{3,4})\s*kbps\b", s, re.I)
    if bm:
        bitrate = int(bm.group(1))

    audio = []
    if codec or channels or fmt or bitrate:
        item = {}
        if codec:
            item["codec"] = codec
        if channels:
            item["channels"] = channels
        if fmt:
            item["format"] = fmt
        if bitrate:
            item["bitrate_kbps"] = bitrate
        audio.append(item)

    ott = ""
    for pat, ott_name in OTT_PATTERNS:
        if re.search(pat, s, re.I):
            ott = ott_name
            break

    return langs, audio, ott


def norm_slot_res_codec(v):
    slot = str(v.get("slot") or "").strip()
    raw_txt = f"{slot} {v.get('version') or ''} {v.get('resolution') or ''} {v.get('display_name') or ''}".upper()
    if "2160" in raw_txt or "4K" in raw_txt or slot == "pc_tv_4k":
        res = "2160p"
        ver = "4K UHD"
        slot = slot or "pc_tv_4k"
    elif "720" in raw_txt or slot == "mobile_720p":
        res = "720p"
        ver = "720p"
        slot = slot or "mobile_720p"
    elif "480" in raw_txt:
        res = "480p"
        ver = "480p"
        slot = slot or "mobile_480p"
    else:
        res = "1080p"
        ver = "1080p Max" if slot == "max_1080p" else "1080p"
        slot = slot or "firestick_1080p"

    c_raw = f"{v.get('codec') or ''} {v.get('version') or ''} {v.get('display_name') or ''}".upper()
    if "DV" in c_raw and ("HEVC" in c_raw or "265" in c_raw):
        codec = "DV HEVC"
    elif "HDR" in c_raw and ("HEVC" in c_raw or "265" in c_raw):
        codec = "HDR HEVC"
    elif "HEVC" in c_raw or "X265" in c_raw or "H265" in c_raw:
        codec = "HEVC"
    elif "AVC" in c_raw or "X264" in c_raw or "H264" in c_raw:
        codec = "AVC"
    else:
        codec = v.get("codec") or ("AVC" if res == "720p" else "HEVC")

    return slot, ver, res, codec


def main():
    merged = {}
    order = []

    def add_record(m):
        if not isinstance(m, dict):
            return
        tmdb_k = str(m.get("tmdb_id") or "").strip()
        title_k = re.sub(r"\W+", "", (m.get("title") or m.get("clean_name") or "").lower())
        yr_k = str(m.get("year") or "").strip()
        key = f"tmdb_{tmdb_k}" if (tmdb_k and tmdb_k != "0") else f"t_{title_k}_{yr_k}"
        if key not in merged:
            merged[key] = m
            order.append(key)
        else:
            ex = merged[key]
            ex_vs = ex.get("versions") or ex.get("variants") or []
            seen_fids = {str(v.get("file_id") or v.get("id")) for v in ex_vs if v.get("file_id") or v.get("id")}
            for v in (m.get("versions") or m.get("variants") or []):
                fid = str(v.get("file_id") or v.get("id") or "")
                if fid and fid not in seen_fids:
                    ex_vs.append(v)
                    seen_fids.add(fid)
            ex["versions"] = ex_vs

    if os.path.exists("data/movies.json"):
        try:
            for item in json.load(open("data/movies.json", "r", encoding="utf-8")):
                add_record(item)
        except Exception:
            pass

    for shard_path in LANG_FILES.values():
        if os.path.exists(shard_path):
            try:
                for item in json.load(open(shard_path, "r", encoding="utf-8")):
                    add_record(item)
            except Exception:
                pass

    buckets = {k: [] for k in LANG_FILES}
    index_rows = []
    enriched_count = 0

    for idx, key in enumerate(order, 1):
        m = merged[key]
        mv_id = f"mv-{idx:04d}"
        release_name = (m.get("release_name") or m.get("clean_name") or m.get("title") or "").strip()
        orig_title = (m.get("title") or release_name).strip()
        year = m.get("year")
        tmdb_id = int(m.get("tmdb_id") or 0)
        imdb_id = str(m.get("imdb_id") or "").strip()
        orig_lang = norm_lang(m.get("orig_lang"))
        plot = m.get("plot") or ""
        poster = (m.get("poster") or "").replace("http://", "https://")
        fanart = (m.get("fanart") or "").replace("http://", "https://")
        clearlogo = (m.get("clearlogo") or "").replace("http://", "https://")
        rating = m.get("rating")
        was_enriched = False

        if tmdb_id and (not poster or not fanart or not plot or not imdb_id or orig_lang == "other"):
            try:
                det = get_json(f"https://api.themoviedb.org/3/movie/{tmdb_id}?api_key={TMDB_KEY}&append_to_response=external_ids")
                if det.get("original_title"):
                    orig_title = det["original_title"].strip()
                if det.get("original_language") and orig_lang == "other":
                    orig_lang = norm_lang(det["original_language"])
                    was_enriched = True
                if not poster and det.get("poster_path"):
                    poster = "https://image.tmdb.org/t/p/original" + det["poster_path"]
                    was_enriched = True
                if not fanart and det.get("backdrop_path"):
                    fanart = "https://image.tmdb.org/t/p/original" + det["backdrop_path"]
                    was_enriched = True
                if not plot and det.get("overview"):
                    plot = det["overview"]
                    was_enriched = True
                ext_imdb = (det.get("external_ids") or {}).get("imdb_id") or det.get("imdb_id")
                if not imdb_id and ext_imdb:
                    imdb_id = str(ext_imdb)
                    was_enriched = True
            except Exception:
                pass

        search_q = re.sub(r"\b(19\d{2}|20\d{2})\b", "", orig_title or release_name).strip()
        if search_q and (not tmdb_id or not poster or not fanart):
            try:
                yr_q = f"&year={year}" if year else ""
                res = get_json(f"https://api.themoviedb.org/3/search/movie?api_key={TMDB_KEY}&query={urllib.parse.quote(search_q)}{yr_q}").get("results") or []
                if res:
                    hit = res[0]
                    if not tmdb_id and hit.get("id"):
                        tmdb_id = int(hit["id"])
                        was_enriched = True
                    if hit.get("original_title"):
                        orig_title = hit["original_title"].strip()
                    if hit.get("original_language") and orig_lang == "other":
                        orig_lang = norm_lang(hit["original_language"])
                        was_enriched = True
                    if not poster and hit.get("poster_path"):
                        poster = "https://image.tmdb.org/t/p/original" + hit["poster_path"]
                        was_enriched = True
                    if not fanart and hit.get("backdrop_path"):
                        fanart = "https://image.tmdb.org/t/p/original" + hit["backdrop_path"]
                        was_enriched = True
                    if not plot and hit.get("overview"):
                        plot = hit["overview"]
                        was_enriched = True
            except Exception:
                pass

        if tmdb_id and not imdb_id:
            try:
                ext = get_json(f"https://api.themoviedb.org/3/movie/{tmdb_id}/external_ids?api_key={TMDB_KEY}")
                if ext.get("imdb_id"):
                    imdb_id = str(ext["imdb_id"])
                    was_enriched = True
            except Exception:
                pass

        if (imdb_id or search_q) and (not imdb_id or not rating or not plot):
            try:
                omdb_url = (
                    f"https://www.omdbapi.com/?apikey={OMDB_KEY}&i={urllib.parse.quote(imdb_id)}"
                    if imdb_id
                    else f"https://www.omdbapi.com/?apikey={OMDB_KEY}&t={urllib.parse.quote(search_q)}{f'&y={year}' if year else ''}"
                )
                od = get_json(omdb_url)
                if od.get("Response") == "True":
                    if not imdb_id and od.get("imdbID"):
                        imdb_id = str(od["imdbID"])
                        was_enriched = True
                    if not rating and od.get("imdbRating") not in (None, "N/A"):
                        rating = float(od["imdbRating"])
                        was_enriched = True
                    if not plot and od.get("Plot") not in (None, "N/A"):
                        plot = od["Plot"]
                        was_enriched = True
            except Exception:
                pass

        fa_lookup = tmdb_id or imdb_id
        if fa_lookup and (not clearlogo or not fanart or not poster):
            try:
                fa = get_json(f"https://webservice.fanart.tv/v3/movies/{fa_lookup}?api_key={FANART_KEY}")
                if not clearlogo and fa.get("hdmovielogo"):
                    clearlogo = fa["hdmovielogo"][0]["url"].replace("http://", "https://")
                    was_enriched = True
                if not fanart and fa.get("moviebackground"):
                    fanart = fa["moviebackground"][0]["url"].replace("http://", "https://")
                    was_enriched = True
                if not poster and fa.get("movieposter"):
                    poster = fa["movieposter"][0]["url"].replace("http://", "https://")
                    was_enriched = True
            except Exception:
                pass

        if was_enriched:
            enriched_count += 1

        clean_name = orig_title or release_name

        raw_vs = m.get("versions") or m.get("variants") or []
        clean_vs = []
        all_langs = []
        all_aud = []
        qualities = []
        otts_found = []

        for v in sorted(raw_vs, key=lambda x: size_gb(x.get("size"))):
            fid = str(v.get("file_id") or v.get("id") or "").strip()
            if "file/" in fid:
                fid = fid.split("file/")[-1].split("?")[0]
            raw_disp = v.get("display_name") or v.get("new_name") or ""
            langs, audio, ott = parse_meta(raw_disp)
            avail_langs = v.get("available_languages") or v.get("languages") or langs
            aud_list = v.get("audio") or audio
            slot, ver, res, codec = norm_slot_res_codec(v)
            sz = str(v.get("size") or "").strip()

            clean_disp = f"{clean_name} ({year}) [{res}] [{codec}]" + (f" [{sz}]" if sz else "") + ".mkv"
            ver_obj = {
                "source": v.get("source") or "gdflix",
                "slot": slot,
                "version": ver,
                "resolution": res,
                "codec": codec,
                "size": sz,
                "file_id": fid,
                "display_name": clean_disp,
            }
            src_ott = v.get("source_ott") or ott
            if src_ott:
                ver_obj["source_ott"] = src_ott
                if src_ott not in otts_found:
                    otts_found.append(src_ott)
            if avail_langs:
                ver_obj["available_languages"] = avail_langs
                for l in avail_langs:
                    if l not in all_langs:
                        all_langs.append(l)
            if aud_list:
                ver_obj["audio"] = aud_list
                for a in aud_list:
                    for k in ("channels", "format", "codec"):
                        val = a.get(k)
                        if val and val not in all_aud:
                            all_aud.append(val)

            if ver not in qualities:
                qualities.append(ver)
            clean_vs.append(ver_obj)

        parts = [f"{clean_name} ({year})" if year else clean_name]
        if qualities:
            parts.append(" · ".join(qualities[:4]))
        if all_aud:
            parts.append(" · ".join(all_aud))
        kodi_title = " • ".join(parts)

        clean_movie = {
            "id": mv_id,
            "tmdb_id": tmdb_id,
            "imdb_id": imdb_id,
            "clean_name": clean_name,
            "release_name": release_name,
            "year": year,
            "orig_lang": orig_lang,
            "qualities": qualities[:4],
            "audio_tags": all_aud,
            "available_languages": all_langs,
            "kodi_title": kodi_title,
            "plot": plot,
            "poster": poster,
            "fanart": fanart,
        }
        if clearlogo:
            clean_movie["clearlogo"] = clearlogo
        if rating:
            clean_movie["rating"] = rating
        clean_movie["versions"] = clean_vs

        buckets[orig_lang].append(clean_movie)

        idx_row = {
            "id": mv_id,
            "tmdb_id": tmdb_id,
            "imdb_id": imdb_id,
            "clean_name": clean_name,
            "release_name": release_name,
            "year": year,
            "orig_lang": orig_lang,
            "poster": poster,
            "fanart": fanart,
            "qualities": qualities[:4],
            "audio_tags": all_aud,
            "available_languages": all_langs,
            "kodi_title": kodi_title,
        }
        if clearlogo:
            idx_row["clearlogo"] = clearlogo
        if otts_found:
            idx_row["otts"] = otts_found
        index_rows.append(idx_row)

        os.makedirs("data", exist_ok=True)
    with open("data/ott_logos.json", "w", encoding="utf-8") as f:
        json.dump(OTT_LOGOS, f, indent=2, ensure_ascii=False)

    with open("data/movies_index.json", "w", encoding="utf-8") as f:
        json.dump(index_rows, f, indent=2, ensure_ascii=False)

    for code, path in LANG_FILES.items():
        with open(path, "w", encoding="utf-8") as f:
            json.dump(buckets[code], f, indent=2, ensure_ascii=False)
        print(f"Wrote {path}: {len(buckets[code])} movies")

    print(f"Total indexed: {len(index_rows)}, enriched: {enriched_count}, ott_logos: {len(OTT_LOGOS)}")


if __name__ == "__main__":
    main()
