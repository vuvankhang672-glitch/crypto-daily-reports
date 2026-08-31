"""
TradingView Script Collector v2 — Trending via API
==================================================
Tai source code cua danh muc "Trending" (sort=trending) tu API chinh thuc:
    https://www.tradingview.com/api/v1/scripts/?sort=trending&page=N

Vi sao dung API: /scripts/trending/ tren web redirect ve editors-picks,
nhung tab "Trending" trong TradingView IDE dung sort=trending — day la
danh sach rieng biet (bat dau bang LazyBear Squeeze Momentum Indicator...).

API tra ve script_id_part truc tiep -> khong can fetch tung trang script.
Chay sau scraper.py (v1) de tranh tranh chap metadata.json.
"""

import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

BASE = "https://www.tradingview.com"
API_SCRIPTS = BASE + "/api/v1/scripts/"
PINE_FACADE = "https://pine-facade.tradingview.com/pine-facade"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/148.0 Safari/537.36",
    "Accept": "application/json, text/html, */*",
    "Accept-Language": "en-US,en;q=0.9",
    # QUAN TRONG: pine-facade tu choi (Script is not found) neu thieu
    # Referer/Origin/Sec-Fetch giong trinh duyet — nhat la voi script cu
    # (ID dang PUB;175).
    "Referer": "https://www.tradingview.com/",
    "Origin": "https://www.tradingview.com",
    "Sec-Fetch-Site": "same-site",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Dest": "empty",
}

# Danh muc API: {ten_folder: {sort, max_pages, per_page}}
API_CATEGORIES = {
    "trending": {"sort": "trending", "max_pages": 50},
}

OUT_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "output")
META_PATH = os.path.join(OUT_ROOT, "metadata.json")
LOG_PATH = os.path.join(OUT_ROOT, "log.txt")

DELAY = 0.35
RETRIES = 3


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def http_get(url, timeout=25):
    last_err = None
    for attempt in range(RETRIES):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = resp.read().decode("utf-8", "ignore")
                return resp.status, data
        except urllib.error.HTTPError as e:
            return e.code, ""
        except Exception as e:
            last_err = e
            time.sleep(1.5 * (attempt + 1))
    return 0, f"ERR: {last_err}"


def fetch_source(script_id_part):
    # Dung version -1 (nhu site TradingView) — version 1 that bai
    # voi cac script cu (ID dang PUB;175...).
    quoted = urllib.parse.quote(script_id_part, safe="")
    url = f"{PINE_FACADE}/get/{quoted}/-1?no_4xx=true"
    status, text = http_get(url, timeout=30)
    if status != 200:
        return False, f"HTTP {status}"
    try:
        data = json.loads(text)
    except Exception as e:
        return False, f"JSON err: {e}"
    if not isinstance(data, dict) or "source" not in data:
        return False, f"no source field: {str(data)[:150]}"
    src = data["source"]
    if not isinstance(src, str) or not src.strip():
        return False, "empty source"
    return True, src


def slugify(name):
    name = re.sub(r"[^\w\-. ]+", "", name, flags=re.UNICODE)
    name = re.sub(r"\s+", " ", name).strip().replace(" ", "_")
    name = re.sub(r"[\\/:*?\"<>|]", "", name)
    return name[:120] or "unnamed"


def save_meta(meta):
    try:
        with open(META_PATH, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=1)
    except Exception as e:
        log(f"WARN: khong luu duoc metadata: {e}")


def main():
    os.makedirs(OUT_ROOT, exist_ok=True)
    meta = {}
    if os.path.exists(META_PATH):
        try:
            with open(META_PATH, encoding="utf-8") as f:
                meta = json.load(f)
        except Exception:
            meta = {}

    for cat, cfg in API_CATEGORIES.items():
        cat_dir = os.path.join(OUT_ROOT, cat)
        os.makedirs(cat_dir, exist_ok=True)
        log(f"=== DANH MUC (API): {cat} (sort={cfg['sort']}) ===")

        items = []          # list of (chart_url, script_id_part, name)
        seen = set()
        for page in range(1, cfg["max_pages"] + 1):
            url = f"{API_SCRIPTS}?sort={cfg['sort']}&page={page}"
            status, text = http_get(url, timeout=30)
            if status != 200:
                log(f"  page {page}: HTTP {status} -> stop")
                break
            try:
                j = json.loads(text)
            except Exception as e:
                log(f"  page {page}: JSON err {e} -> stop")
                break
            results = j.get("results") or []
            if not results:
                log(f"  page {page}: het ket qua -> stop")
                break
            added = 0
            for r in results:
                c = r.get("chart_url", "")
                if not c:
                    continue
                if c in seen:
                    continue
                seen.add(c)
                items.append((c, r.get("script_id_part", ""), r.get("name", "")))
                added += 1
            log(f"  page {page}: +{added} (tong {len(items)})")
            time.sleep(DELAY)

        log(f"Tong {len(items)} script trong danh muc {cat}")

        for i, (url, spart, name) in enumerate(items, 1):
            meta_key = f"{cat}|{url}"
            rec = meta.get(meta_key, {})
            if rec.get("status") == "ok" and os.path.exists(rec.get("file", "")):
                continue  # da tai roi

            short = name or url.rstrip("/").split("/")[-1]
            log(f"[{i}/{len(items)}] {short[:70]}")

            if not spart:
                rec = {"url": url, "name": name, "status": "no_script_id"}
                meta[meta_key] = rec
                save_meta(meta)
                time.sleep(DELAY)
                continue

            ok, result = fetch_source(spart)
            if not ok:
                rec = {"url": url, "name": name, "script_id_part": spart,
                       "status": "source_error", "note": result}
                meta[meta_key] = rec
                save_meta(meta)
                log(f"    -> error: {result}")
                time.sleep(DELAY)
                continue

            fname = f"{slugify(name or short)}.pine"
            fpath = os.path.join(cat_dir, fname)
            n = 1
            while os.path.exists(fpath):
                fpath = os.path.join(cat_dir, f"{fname[:-5]}__{n}.pine")
                n += 1
            with open(fpath, "w", encoding="utf-8") as f:
                f.write(result)

            rec = {"url": url, "name": name, "script_id_part": spart,
                   "status": "ok", "file": fpath, "src_len": len(result)}
            meta[meta_key] = rec
            save_meta(meta)
            log(f"    -> OK {len(result)} ky tu")
            time.sleep(DELAY)

    # Tong ket
    log("\n===== TONG KET =====")
    for cat in API_CATEGORIES:
        cat_dir = os.path.join(OUT_ROOT, cat)
        if os.path.isdir(cat_dir):
            n = len([f for f in os.listdir(cat_dir) if f.endswith(".pine")])
            log(f"  {cat}: {n} file")
    log(f"Metadata: {META_PATH}")


if __name__ == "__main__":
    main()
