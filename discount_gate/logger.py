# -*- coding: utf-8 -*-
"""Discount Gate V1 — logger: ghi discount_gate_signal_log.csv.

Cột: Date, Symbol, Action, Price, DD_20d, Shares, Reason
Ví dụ:
    BUY | BID  | 32450 | -20.7 | 300 | FIRST_TOUCH
    SKIP| VND  | 18200 | -21.3 | 0   | CAPACITY
    EXIT| BID  | 36100 |       | 300 | HOLD_30
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import csv
from config import LOG_FILE

COLUMNS = ["Date", "Symbol", "Action", "Price", "DD_20d", "Shares", "Reason"]


class SignalLogger:
    def __init__(self, path: str = LOG_FILE):
        self.path = path
        os.makedirs(os.path.dirname(path), exist_ok=True)
        new = not os.path.exists(path)
        self.f = open(path, "a", newline="", encoding="utf-8-sig")
        self.writer = csv.writer(self.f)
        if new:
            self.writer.writerow(COLUMNS)
        self.f.flush()

    def log(self, date, symbol, action, price, dd20, shares, reason):
        """price/DD_20d là số hoặc None. shares là int hoặc 0."""
        row = [
            pd_timestamp_str(date), symbol, action,
            f"{price:,.0f}" if price is not None else "",
            f"{dd20:.1f}" if dd20 is not None else "",
            int(shares) if shares is not None else "",
            reason,
        ]
        self.writer.writerow(row)
        self.f.flush()

    def close(self):
        self.f.flush()
        self.f.close()


def pd_timestamp_str(d):
    """pd.Timestamp / str / np.datetime64 -> 'YYYY-MM-DD'."""
    s = str(d)
    return s[:10]
