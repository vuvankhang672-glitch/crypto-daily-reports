"""
Tong ket cuoi: kiem tra va don dep metadata.
- Dem file .pine thuc te trong tung danh muc
- Danh dau cac ban ghi ok nhung file da bi xoa (cleanup truoc do)
"""

import json
import os
import time

OUT_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "output")
META_PATH = os.path.join(OUT_ROOT, "metadata.json")
LOG_PATH = os.path.join(OUT_ROOT, "log.txt")


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def main():
    meta = {}
    if os.path.exists(META_PATH):
        with open(META_PATH, encoding="utf-8") as f:
            meta = json.load(f)

    # Dem file thuc te
    for cat in ["editors_picks", "top", "trending"]:
        d = os.path.join(OUT_ROOT, cat)
        n = len([x for x in os.listdir(d) if x.endswith(".pine")]) if os.path.isdir(d) else 0
        log(f"File thuc te {cat}: {n}")

    # Thong ke metadata theo danh muc + status
    from collections import Counter
    for cat in ["editors_picks", "top", "trending"]:
        recs = [r for k, r in meta.items() if k.startswith(cat + "|")]
        st = Counter(r.get("status") for r in recs)
        log(f"Metadata {cat}: {dict(st)} (tong {len(recs)})")

    # Danh dau ban ghi ok nhung file mat tich
    missing = 0
    for key, rec in meta.items():
        if rec.get("status") == "ok" and rec.get("file"):
            if not os.path.exists(rec["file"]):
                rec["status"] = "ok_file_missing"
                rec["note"] = "file bi xoa boi cleanup_dupes.py (trung lap editors_picks)"
                missing += 1
    if missing:
        with open(META_PATH, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=1)
        log(f"Da danh dau {missing} ban ghi ok_file_missing")


if __name__ == "__main__":
    main()
