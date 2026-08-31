# -*- coding: utf-8 -*-
"""Discount Gate V1 — PAPER MODE (không đặt lệnh thật).

Luồng: đọc OHLCV cuối ngày 33 mã VN30 (yfinance) -> tính DD_20d ->
detect first-touch -> giả lập portfolio (10 vị thế, phí, lot 100, exit 30 phiên)
-> ghi discount_gate_signal_log.csv.

Chạy: python paper.py   (từ thư mục discount_gate hoặc chạy trực tiếp file)
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
import pandas as pd
import numpy as np
import yfinance as yf

from config import (VN30, THRESHOLD_PCT, DATA_START, PAPER_START, LOG_FILE,
                    YF_SUFFIX, START_CASH)
from signals import compute_dd20, detect_first_touch
from portfolio import Portfolio
from logger import SignalLogger


def fetch_symbol(sym):
    """Tải OHLCV 1 mã (Close thật, không adjust — khớp research)."""
    df = yf.download(sym + YF_SUFFIX, start=DATA_START, auto_adjust=False,
                     progress=False, timeout=30)
    if df is None or df.empty:
        return None
    df = df.reset_index()
    df.columns = [c[0] if isinstance(c, tuple) else c for c in df.columns]
    df["Date"] = pd.to_datetime(df["Date"])
    df = df.sort_values("Date").reset_index(drop=True)
    df = df[df["Close"].notna()].reset_index(drop=True)
    return df[["Date", "Close", "Low", "High", "Open", "Volume"]]


def main(start_date=PAPER_START):
    print("Tải dữ liệu 33 mã VN30 (yfinance)...")
    data = {}
    for sym in VN30:
        df = fetch_symbol(sym)
        if df is None or len(df) < 60:
            print(f"  {sym}: thiếu dữ liệu ({0 if df is None else len(df)} phiên) — bỏ qua")
            continue
        df["DD_20d"] = compute_dd20(df["Close"])
        data[sym] = df.reset_index(drop=True)
    print(f"  OK: {len(data)}/{len(VN30)} mã có dữ liệu\n")

    # lookup giá: ffill theo ngày (searchsorted)
    lookups = {s: (d["Date"].to_numpy(dtype="datetime64[ns]"),
                   d["Close"].to_numpy(dtype=float)) for s, d in data.items()}

    def px_lookup(sym, date):
        if sym not in lookups:
            return None
        dts, cls = lookups[sym]
        i = int(np.searchsorted(dts, np.datetime64(date), side="right")) - 1
        return float(cls[i]) if i >= 0 else None

    # first-touch per mã
    ft_dates = {}
    for sym, d in data.items():
        ft = detect_first_touch(d["DD_20d"], THRESHOLD_PCT)
        ft_dates[sym] = set(d.loc[ft, "Date"])

    # lịch ngày giao dịch trong khoảng paper
    start = pd.Timestamp(start_date)
    all_dates = sorted(set().union(*[set(d["Date"]) for d in data.values()]))
    all_dates = [x for x in all_dates if start <= x]
    print(f"Paper mode: {start:%Y-%m-%d} -> {all_dates[-1]:%Y-%m-%d} "
          f"({len(all_dates)} phiên, {len(data)} mã)\n")

    pf = Portfolio()
    logger = SignalLogger()
    stats = {"signal": 0, "buy": 0, "skip_capacity": 0, "skip_cash": 0, "skip_duplicate": 0, "exit": 0}

    for d in all_dates:
        close_map = {sym: px_lookup(sym, d) for sym in data}
        # 1) EXIT trước (đúng thứ tự nghiên cứu/backtest)
        for c in pf.process_exits(d, close_map):
            stats["exit"] += 1
            logger.log(c["Date"], c["Symbol"], "EXIT", c["Price"], None, c["Shares"], "HOLD_30")
        # 2) BUY: duyệt symbol theo bảng chữ cái (tie-breaker, khớp backtest)
        for sym in sorted(data.keys()):
            if d not in ft_dates.get(sym, set()):
                continue
            stats["signal"] += 1
            r = data[sym]
            row = r[r["Date"] == d]
            if len(row) == 0:
                continue
            close = float(row["Close"].iloc[0])
            dd20 = float(row["DD_20d"].iloc[0])
            act, shares, reason = pf.try_buy(d, sym, close, dd20, px_lookup)
            if act == "BUY":
                stats["buy"] += 1
                logger.log(d, sym, "BUY", close, dd20, shares, "FIRST_TOUCH")
            else:
                stats[f"skip_{reason.lower()}"] += 1
                logger.log(d, sym, "SKIP", close, dd20, 0, reason)

    logger.close()
    final_eq = pf.equity(all_dates[-1], px_lookup)

    print("=" * 64)
    print("KẾT QUẢ PAPER MODE")
    print("=" * 64)
    print(f"  Số tín hiệu first-touch : {stats['signal']}")
    print(f"  Số BUY                 : {stats['buy']}")
    print(f"  Số SKIP                : {stats['skip_capacity'] + stats['skip_cash'] + stats['skip_duplicate']} "
          f"(CAPACITY={stats['skip_capacity']}, CASH={stats['skip_cash']}, DUPLICATE={stats['skip_duplicate']})")
    print(f"  Số EXIT (HOLD_30)      : {stats['exit']}")
    print(f"  Vốn                    : {START_CASH/1e6:.0f}M -> {final_eq/1e6:,.2f}M "
          f"| vị thế đang mở: {len(pf.positions)}")
    print(f"  Log                     : {LOG_FILE}")

    # kiểm tra format log
    if os.path.exists(LOG_FILE):
        ldf = pd.read_csv(LOG_FILE)
        print("\nLog format:")
        print("  Columns:", list(ldf.columns))
        print("  Rows   :", len(ldf))
        print(ldf.head(10).to_string(index=False))


if __name__ == "__main__":
    main()
