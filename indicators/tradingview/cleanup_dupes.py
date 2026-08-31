"""
Cleanup: xoa cac file trung lap trong output/trending/
=====================================================
Van de: scraper.py (v1) chay danh muc "trending" qua HTML
(/scripts/trending/ redirect ve editors-picks) -> da tai trung
723 script cua editors_picks vao output/trending/.

Sau khi scraper_v2_trending.py (API sort=trending) chay xong,
script nay xoa cac file trong output/trending/ ma script ID
cung ton tai trong danh muc editors_picks (da co ban sao o do).

Chi xoa file, khong dong cham den metadata.json (metadata chi la nhat ky).
"""

import json
import os
import re
import time

OUT_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "output")
META_PATH = os.path.join(OUT_ROOT, "metadata.json")
LOG_PATH = os.path.join(OUT_ROOT, "log.txt")


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def script_id_from_url(url):
    """Trich script ID tu chart_url: https://www.tradingview.com/script/{ID}-{name}/"""
    m = re.search(r"/script/([A-Za-z0-9]+)", url or "")
    return m.group(1) if m else None


def main():
    meta = {}
    if os.path.exists(META_PATH):
        try:
            with open(META_PATH, encoding="utf-8") as f:
                meta = json.load(f)
        except Exception as e:
            log(f"WARN: khong doc duoc metadata: {e}")

    # Tap script ID da co trong editors_picks (da tai thanh cong)
    ep_ids = set()
    for key, rec in meta.items():
        if key.startswith("editors_picks|") and rec.get("status") == "ok":
            sid = script_id_from_url(rec.get("url", ""))
            if sid:
                ep_ids.add(sid)
    log(f"editors_picks: {len(ep_ids)} script ID (da co)")

    # Duyet cac file trong output/trending/, xoa file trung ID
    trend_dir = os.path.join(OUT_ROOT, "trending")
    removed = 0
    kept = 0
    if os.path.isdir(trend_dir):
        for fname in os.listdir(trend_dir):
            if not fname.endswith(".pine"):
                continue
            # Tim ID cua file nay trong metadata (trending|...)
            fpath = os.path.join(trend_dir, fname)
            sid = None
            for key, rec in meta.items():
                if key.startswith("trending|") and rec.get("file") == fpath:
                    sid = script_id_from_url(rec.get("url", ""))
                    break
            if sid is None:
                # Khong co trong metadata -> giu lai (khong chac chan la dupe)
                kept += 1
                continue
            if sid in ep_ids:
                os.remove(fpath)
                removed += 1
            else:
                kept += 1
    else:
        log("Khong co thu muc trending")

    log(f"Xoa {removed} file trung lap | Giu lai {kept} file trending")
    n_left = len([f for f in os.listdir(trend_dir) if f.endswith(".pine")]) if os.path.isdir(trend_dir) else 0
    log(f"So file .pine con lai trong trending/: {n_left}")


if __name__ == "__main__":
    main()
