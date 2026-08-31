"""
Retry: xu ly lai cac script trending loi "Script is not found"
=============================================================
Van de: API /api/v1/scripts/?sort=trending tra script_id_part kieu
CUU (ID so ngan, VD "PUB;175") cho cac script cu. Pine-facade khong
giai quyet duoc ID nay.

Giai phap: fetch trang script (SSR) de lay script_id_part HIEN TAI
(hash 32 ky tu, VD "PUB;c7d751cfc..."), roi thu lai pine-facade.

Khong dong cham den script loi "User is not allowed..." (that su
invite-only, khong lay duoc).
"""

import json
import os
import re
import time
import urllib.parse
import urllib.request

OUT_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "output")
META_PATH = os.path.join(OUT_ROOT, "metadata.json")
LOG_PATH = os.path.join(OUT_ROOT, "log.txt")
PINE_FACADE = "https://pine-facade.tradingview.com/pine-facade"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/148.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.tradingview.com/",
    "Origin": "https://www.tradingview.com",
    "Sec-Fetch-Site": "same-site",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Dest": "empty",
}
DELAY = 0.35


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def http_get(url, timeout=25):
    try:
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "ignore")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except Exception as e:
        return 0, f"ERR: {e}"


def fetch_source(script_id_part):
    # QUAN TRONG: dung version -1 (nhu TradingView site van dung khi mo
    # tab "Source code"). Version 1 (/1) that bai voi cac script cu
    # (ID dang "PUB;175").
    quoted = urllib.parse.quote(script_id_part, safe="")
    url = f"{PINE_FACADE}/get/{quoted}/-1?no_4xx=true"
    status, text = http_get(url, timeout=30)
    if status != 200:
        return False, f"HTTP {status}"
    try:
        data = json.loads(text)
    except Exception:
        return False, "JSON err"
    src = data.get("source") if isinstance(data, dict) else None
    if isinstance(src, str) and src.strip():
        return True, src
    return False, str(data)[:150]


def slugify(name):
    name = re.sub(r"[^\w\-. ]+", "", name, flags=re.UNICODE)
    name = re.sub(r"\s+", " ", name).strip().replace(" ", "_")
    name = re.sub(r"[\\/:*?\"<>|]", "", name)
    return name[:120] or "unnamed"


def main():
    meta = {}
    if os.path.exists(META_PATH):
        with open(META_PATH, encoding="utf-8") as f:
            meta = json.load(f)

    # Cac ban ghi loi "Script is not found" (trending + top)
    targets = []
    for key, rec in meta.items():
        if (key.startswith("trending|") or key.startswith("top|")) and rec.get("status") == "source_error":
            note = rec.get("note") or ""
            if "Script is not found" in note:
                targets.append((key, rec))

    log(f"Retry {len(targets)} script loi 'Script is not found'")

    fixed = 0
    still_fail = 0
    for i, (key, rec) in enumerate(targets, 1):
        url = rec.get("url", "")
        name = rec.get("name", "") or url.rstrip("/").split("/")[-1]
        log(f"[{i}/{len(targets)}] {name[:60]}")

        # 1. Lay script_id_part hien tai tu trang script
        status, html = http_get(url, timeout=25)
        if status != 200:
            log(f"    -> trang script HTTP {status}")
            still_fail += 1
            time.sleep(DELAY)
            continue
        m = re.search(r'"script_id_part":"([^"]+)"', html)
        if not m:
            log("    -> khong thay script_id_part tren trang")
            still_fail += 1
            time.sleep(DELAY)
            continue
        cur_part = m.group(1)

        # 2. Retry pine-facade voi hash moi
        ok, result = fetch_source(cur_part)
        if not ok:
            log(f"    -> van loi: {result[:80]}")
            rec["script_id_part"] = cur_part
            rec["note"] = result[:200]
            still_fail += 1
            time.sleep(DELAY)
            continue

        # 3. Luu file
        cat_dir = os.path.join(OUT_ROOT, "trending")
        os.makedirs(cat_dir, exist_ok=True)
        fname = f"{slugify(name)}.pine"
        fpath = os.path.join(cat_dir, fname)
        n = 1
        while os.path.exists(fpath):
            fpath = os.path.join(cat_dir, f"{fname[:-5]}__{n}.pine")
            n += 1
        with open(fpath, "w", encoding="utf-8") as f:
            f.write(result)

        rec["status"] = "ok"
        rec["script_id_part"] = cur_part
        rec["file"] = fpath
        rec["src_len"] = len(result)
        rec.pop("note", None)
        fixed += 1
        log(f"    -> OK {len(result)} ky tu -> {os.path.basename(fpath)}")
        time.sleep(DELAY)

    # Luu metadata
    with open(META_PATH, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)

    log(f"\nFixed: {fixed} | Van loi: {still_fail}")
    n = len([x for x in os.listdir(os.path.join(OUT_ROOT, "trending")) if x.endswith(".pine")])
    log(f"Tong file trending/: {n}")


if __name__ == "__main__":
    main()
