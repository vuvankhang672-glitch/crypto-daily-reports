# -*- coding: utf-8 -*-
"""Discount Gate V1 — Test tối thiểu (không đánh giá hiệu quả, chỉ kiểm tra triển khai).

1. Công thức : BID 09/04/2025 -> DD_20d ~ -20.7% (khớp master_dataset)
2. First-touch: nhiều ngày liên tiếp <= -20% -> chỉ 1 tín hiệu; 2 đợt -> 2 tín hiệu
3. Exit      : vị thế tự đóng sau đúng 30 phiên giao dịch
4. Capacity  : tối đa 10 vị thế; thứ 11 -> SKIP CAPACITY
5. Duplicate : cùng mã đang giữ -> SKIP DUPLICATE
6. Cash      : không đủ tiền lot 100 -> SKIP CASH

Chạy: python test_gate.py   (exit code 0 nếu pass hết)
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
import pandas as pd
import numpy as np
import yfinance as yf

from signals import compute_dd20, detect_first_touch
from portfolio import Portfolio
from config import THRESHOLD_PCT, HOLD, MAX_POS, LOT

PASS = 0
FAIL = 0

def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name} {detail}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name} {detail}")

print("== Test 1: công thức DD_20d — BID 09/04/2025 ==")
df = yf.download("BID.VN", start="2017-06-01", auto_adjust=False, progress=False)
df = df.reset_index()
df.columns = [c[0] if isinstance(c, tuple) else c for c in df.columns]
df["Date"] = pd.to_datetime(df["Date"])
df = df.sort_values("Date").reset_index(drop=True)
df["DD_20d"] = compute_dd20(df["Close"])
row = df[df["Date"] == "2025-04-09"]
if len(row):
    v = float(row["DD_20d"].iloc[0])
    check("BID 09/04/2025 DD_20d ~ -20.7%", abs(v - (-20.7)) < 1.5, f"(got {v:.2f}%)")
    check("DD_20d <= -20 (đủ điều kiện tín hiệu)", v <= -20, f"(got {v:.2f}%)")
else:
    check("BID có dữ liệu 09/04/2025", False, "(thiếu dữ liệu)")

print("\n== Test 2: first-touch không lặp ==")
# 1 block dưới -20% liên tiếp -> 1 tín hiệu
dd1 = pd.Series([-5.0] * 10 + [-21, -22, -23, -24, -25, -23, -21, -22, -24, -21] * 3 + [-6.0] * 10)
ft1 = detect_first_touch(dd1, THRESHOLD_PCT)
check("1 đợt giảm dưới -20% -> đúng 1 tín hiệu", int(ft1.sum()) == 1, f"(got {int(ft1.sum())})")
# 2 block -> 2 tín hiệu
dd2 = pd.Series([-5.0] * 10 + [-21, -22, -23, -22, -21] * 2 + [-6.0] * 8 + [-21, -22, -23, -24] * 2 + [-6.0] * 10)
ft2 = detect_first_touch(dd2, THRESHOLD_PCT)
check("2 đợt giảm riêng biệt -> đúng 2 tín hiệu", int(ft2.sum()) == 2, f"(got {int(ft2.sum())})")

print("\n== Test 3: exit sau đúng 30 phiên ==")
pf = Portfolio(start_cash=1_000_000)
days = pd.date_range("2025-01-01", periods=45, freq="B")

def px_flat(sym, date):
    return 100.0

act, sh, reason = pf.try_buy(days[0], "A", 100.0, -20.5, px_flat)
check("BUY thành công ngày 0", act == "BUY" and sh >= LOT, f"(shares={sh})")
exit_day = None
for k in range(1, len(days)):
    pf.process_exits(days[k], {"A": 100.0 + k})
    if any(t[0] == "EXIT" for t in pf.trades):
        exit_day = k
        break
check("Vị thế tự đóng sau 30 phiên giao dịch", exit_day == HOLD, f"(exit_day={exit_day})")
check("Sau exit: cash > 0 và không còn vị thế", len(pf.positions) == 0 and pf.cash > 1_000_000)

print("\n== Test 4: giới hạn 10 vị thế ==")
pf2 = Portfolio(start_cash=10_000_000)
d = pd.Timestamp("2025-01-02")

def px50(sym, date):
    return 50.0  # giá bằng giá mua -> equity không bị phồng ảo

for i in range(12):
    act2, sh2, reason2 = pf2.try_buy(d, f"S{i:02d}", 50.0, -21.0, px50)
n_buy = sum(1 for t in pf2.trades if t[0] == "BUY")
check("Chỉ mua được 10 vị thế", n_buy == MAX_POS, f"(buys={n_buy})")
check("Vị thế thứ 11 -> SKIP CAPACITY", act2 == "SKIP" and reason2 == "CAPACITY", f"({reason2})")

print("\n== Test 5: trùng mã đang giữ ==")
pf5 = Portfolio(start_cash=10_000_000)
d5 = pd.Timestamp("2025-01-02")
pf5.try_buy(d5, "S00", 50.0, -21.0, px50)          # đã giữ S00, portfolio chưa đầy
act3, _, reason3 = pf5.try_buy(d5, "S00", 50.0, -21.0, px50)
check("Mã đang giữ -> SKIP DUPLICATE", act3 == "SKIP" and reason3 == "DUPLICATE", f"({reason3})")

print("\n== Test 6: không đủ tiền lot 100 ==")
pf3 = Portfolio(start_cash=1_000)
act4, _, reason4 = pf3.try_buy(d, "X", 100_000.0, -21.0, px50)
check("Không đủ tiền 1 lot -> SKIP CASH", act4 == "SKIP" and reason4 == "CASH", f"({reason4})")

print("\n" + "=" * 40)
print(f"KẾT QUẢ: {PASS} PASS / {FAIL} FAIL")
print("=" * 40)
sys.exit(1 if FAIL else 0)
