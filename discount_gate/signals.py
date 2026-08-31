# -*- coding: utf-8 -*-
"""Discount Gate V1 — signal: tính DD_20d + detect first-touch.

Công thức (khớp chính xác nghiên cứu master_dataset):
    DD_20d(t) = ( Close(t) / max(Close(t-19 .. t)) - 1 ) * 100
    rolling(window=20, min_periods=5)
    Nếu < 5 Close hợp lệ -> NaN -> KHÔNG có tín hiệu.

First-touch:
    below(t)      = DD_20d(t) <= -20
    first_touch   = below(t) AND NOT below(t-1)
    => mỗi đợt giảm chỉ tạo ĐÚNG 1 tín hiệu.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pandas as pd
from config import THRESHOLD_PCT, WINDOW, MIN_PERIODS


def compute_dd20(close: pd.Series) -> pd.Series:
    """Đầu vào: series Close đã sort tăng dần theo thời gian, đã sạch NaN.
    Trả về series DD_20d (%) cùng index. Cột phụ thuộc chính xác công thức research."""
    peak = close.rolling(WINDOW, min_periods=MIN_PERIODS).max()
    return (close / peak - 1) * 100


def detect_first_touch(dd20: pd.Series, threshold: float = THRESHOLD_PCT) -> pd.Series:
    """First-touch: DD_20d <= threshold và phiên trước > threshold.
    Trả về series bool (True = ngày phát tín hiệu)."""
    below = dd20 <= threshold
    prev = below.shift(1, fill_value=False)
    return below & ~prev


def signals_from_df(df: pd.DataFrame, symbol: str) -> list:
    """Nhận df OHLCV của 1 mã (cột bắt buộc: Date, Close — đã sort tăng dần).
    Trả về list tín hiệu BUY: {Date, Symbol, Close, DD_20d}."""
    if df is None or df.empty or "Close" not in df.columns:
        return []
    dd20 = compute_dd20(df["Close"].astype(float))
    ft = detect_first_touch(dd20)
    out = []
    for i in df.index[ft.fillna(False)]:
        out.append({
            "Date": df.loc[i, "Date"],
            "Symbol": symbol,
            "Close": float(df.loc[i, "Close"]),
            "DD_20d": float(dd20.loc[i]),
        })
    return out
