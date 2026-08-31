"""
TradingView Script Collector
============================
Tai toan bo source code (Pine Script) tu cac danh muc:
  - Editors' picks  -> /scripts/editors-picks/
  - Top             -> /scripts/top/
  - Trending        -> /scripts/trending/

Co che:
  1. Fetch trang danh muc (SSR HTML) + cac trang phan trang page-2, page-3...
  2. Trich link script: https://www.tradingview.com/script/{id}-{name}/
  3. Fetch trang script, trich "script_id_part" (VD: PUB;abc123...) va "has_access"
  4. Fetch source tu pine-facade:
       https://pine-facade.tradingview.com/pine-facade/get/{quote(script_id_part)}/1?no_4xx=true
     -> JSON co field "source" (toan bo Pine Script)
  5. Luu .pine vao output/{category}/

Chi dung thu vien chuan (stdlib) de chay duoc moi noi.
"""

import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

BASE = "https://www.tradingview.com"
PINE_FACADE = "https://pine-facade.tradingview.com/pine-facade"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/148.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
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

# LUU Y: khong them "trending" o day — /scripts/trending/ redirect ve
# /scripts/editors-picks/ (trung lap). Trending that su lay qua API
# sort=trending: chay scraper_v2_trending.py
CATEGORIES = {
    "editors_picks": "/scripts/editors-picks/",
    "top": "/scripts/top/",
}

OUT_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "output")
META_PATH = os.path.join(OUT_ROOT, "metadata.json")
LOG_PATH = os.path.join(OUT_ROOT, "log.txt")

DELAY = 0.4          # giay giua cac request (rate limit)
MAX_PAGES = 60       # toi da so trang phan trang moi danh muc
RETRIES = 3


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line)
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def http_get(url, timeout=25):
    """GET voi retry, tra ve (status, text)."""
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


def script_links_from_html(html):
    """Trich cac link script tu trang danh muc."""
    links = set()
    for m in re.finditer(r'href="(https://www\.tradingview\.com/script/[A-Za-z0-9]+[^"#?]*?)"', html):
        href = m.group(1)
        if "/script/" in href and not href.endswith("/"):
            href += "/"
        if href.count("/script/") == 1:
            links.add(href)
    return sorted(links)


def fetch_category_pages(cat_path):
    """Fetch tat ca trang phan trang cua 1 danh muc, gop cac link script."""
    links = set()
    for page_no in range(1, MAX_PAGES + 1):
        if page_no == 1:
            url = BASE + cat_path
        else:
            url = f"{BASE}{cat_path}page-{page_no}/"
        status, html = http_get(url)
        if status != 200:
            log(f"  stop phan trang: {url} -> HTTP {status}")
            break
        page_links = script_links_from_html(html)
        if not page_links:
            log(f"  page {page_no}: khong co script nao -> stop")
            break
        before = len(links)
        links.update(page_links)
        log(f"  page {page_no}: {len(page_links)} link (tong {len(links)})")
        if len(links) == before:
            log("  khong co link moi -> stop")
            break
        time.sleep(DELAY)
    return sorted(links)


def extract_script_info(html):
    """Trich script_id_part, has_access, access tu trang script."""
    info = {}
    m = re.search(r'"script_id_part":"([^"]+)"', html)
    if m:
        info["script_id_part"] = m.group(1)
    m = re.search(r'"has_access":(true|false)', html)
    if m:
        info["has_access"] = m.group(1) == "true"
    m = re.search(r'"access":(\d+)', html)
    if m:
        info["access"] = int(m.group(1))
    m = re.search(r'"is_favorite":(true|false)', html)
    if m:
        info["is_favorite"] = m.group(1) == "true"
    return info


def fetch_source(script_id_part):
    """Lay source tu pine-facade. Tra ve (ok, source_hoac_err).
    Dung version -1 (nhu site TradingView) — version 1 that bai
    voi cac script cu (ID dang PUB;175...)."""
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
        return False, f"no source field: {str(data)[:200]}"
    src = data["source"]
    if not isinstance(src, str) or not src.strip():
        return False, "empty source"
    return True, src


def slugify(name):
    """Ten file an toan tu ten script."""
    name = re.sub(r"[^\w\-. ]+", "", name, flags=re.UNICODE)
    name = re.sub(r"\s+", " ", name).strip().replace(" ", "_")
    name = re.sub(r"[\\/:*?\"<>|]", "", name)
    return name[:120] or "unnamed"


def main():
    os.makedirs(OUT_ROOT, exist_ok=True)

    # Load metadata cu (de tiep tuc khi bi gian doan)
    meta = {}
    if os.path.exists(META_PATH):
        try:
            with open(META_PATH, encoding="utf-8") as f:
                meta = json.load(f)
        except Exception:
            meta = {}

    for cat, cat_path in CATEGORIES.items():
        cat_dir = os.path.join(OUT_ROOT, cat)
        os.makedirs(cat_dir, exist_ok=True)
        log(f"=== DANH MUC: {cat} ({BASE}{cat_path}) ===")

        links = fetch_category_pages(cat_path)
        log(f"Tong {len(links)} script trong danh muc {cat}")

        for i, url in enumerate(links, 1):
            script_id = url.rstrip("/").split("/")[-1]
            # script_id co dang {id}-{name}
            id_part = script_id.split("-")[0]
            name_part = "-".join(script_id.split("-")[1:])

            meta_key = f"{cat}|{url}"
            rec = meta.get(meta_key, {})
            if rec.get("status") == "ok" and os.path.exists(rec.get("file", "")):
                log(f"[{i}/{len(links)}] bo qua (da co): {name_part or id_part}")
                continue

            log(f"[{i}/{len(links)}] {name_part or id_part} ({url})")
            status, html = http_get(url)
            if status != 200:
                rec = {"url": url, "id": id_part, "name": name_part,
                       "status": "page_error", "http": status}
                meta[meta_key] = rec
                save_meta(meta)
                time.sleep(DELAY)
                continue

            info = extract_script_info(html)
            rec.update({"url": url, "id": id_part, "name": name_part, **info})

            if not info.get("has_access"):
                rec["status"] = "no_access"
                rec["note"] = "Khong co quyen xem source (invite-only hoac khong duoc phep)"
                meta[meta_key] = rec
                save_meta(meta)
                log(f"    -> {rec['status']}")
                time.sleep(DELAY)
                continue

            spart = info.get("script_id_part", "")
            if not spart:
                rec["status"] = "no_script_id"
                meta[meta_key] = rec
                save_meta(meta)
                log("    -> khong tim thay script_id_part")
                time.sleep(DELAY)
                continue

            ok, result = fetch_source(spart)
            if not ok:
                rec["status"] = "source_error"
                rec["note"] = result
                meta[meta_key] = rec
                save_meta(meta)
                log(f"    -> source error: {result}")
                time.sleep(DELAY)
                continue

            fname = f"{slugify(name_part or id_part)}.pine"
            fpath = os.path.join(cat_dir, fname)
            n = 1
            while os.path.exists(fpath):
                stem = fname[:-5]
                fpath = os.path.join(cat_dir, f"{stem}__{n}.pine")
                n += 1
            with open(fpath, "w", encoding="utf-8") as f:
                f.write(result)

            rec["status"] = "ok"
            rec["file"] = fpath
            rec["src_len"] = len(result)
            meta[meta_key] = rec
            save_meta(meta)
            log(f"    -> OK {len(result)} ky tu -> {os.path.basename(fpath)}")
            time.sleep(DELAY)

    summary(meta)


def save_meta(meta):
    """Luu metadata de tiep tuc khi chay lai."""
    try:
        with open(META_PATH, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=1)
    except Exception as e:
        log(f"WARN: khong luu duoc metadata: {e}")


def summary(meta):
    log("\n===== TONG KET =====")
    ok = sum(1 for r in meta.values() if r.get("status") == "ok")
    no_acc = sum(1 for r in meta.values() if r.get("status") == "no_access")
    err = sum(1 for r in meta.values() if r.get("status") not in ("ok", "no_access"))
    log(f"OK: {ok} | Khong co quyen: {no_acc} | Loi: {err} | Tong: {len(meta)}")
    for cat in CATEGORIES:
        cat_dir = os.path.join(OUT_ROOT, cat)
        if os.path.isdir(cat_dir):
            n = len([f for f in os.listdir(cat_dir) if f.endswith(".pine")])
            log(f"  {cat}: {n} file")
    log(f"Metadata: {META_PATH}")
    log(f"Log: {LOG_PATH}")


if __name__ == "__main__":
    main()
