# -*- coding: utf-8 -*-
"""Discount Gate V1 — portfolio: vốn, vị thế, exit 30 phiên, phí, lot, capacity.

Rule cố định (không thay đổi):
- Tối đa MAX_POS vị thế, chia vốn đều: alloc = Equity / MAX_POS
- Lot 100 cp, làm tròn xuống
- Phí mua 0.15%; phí bán 0.15% + thuế 0.1%
- Exit duy nhất: đóng sau đúng HOLD phiên giao dịch của mã đó
- Không stop-loss, không DCA, không trailing
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
from config import START_CASH, HOLD, MAX_POS, LOT, BUY_FEE, SELL_FEE, SELL_TAX


class Portfolio:
    def __init__(self, start_cash: float = START_CASH):
        self.cash = float(start_cash)
        self.positions = {}   # sym -> dict(entry_date, hold_count, shares, entry_price, cost)
        self.trades = []      # (action, date, sym, price, dd20, shares, reason, pnl_pct)

    # ── định giá ──
    def equity(self, date, px_lookup) -> float:
        """Vốn hiện tại = cash + mark-to-market các vị thế."""
        eq = self.cash
        for sym, p in self.positions.items():
            px = px_lookup(sym, date)
            if px is not None and np.isfinite(px):
                eq += p["shares"] * px
        return eq

    # ── mua ──
    def try_buy(self, date, sym, close, dd20, px_lookup):
        """Cố mua 1 tín hiệu. Trả (action, shares, reason).
        action: BUY | SKIP ; reason: FIRST_TOUCH | CAPACITY | DUPLICATE | CASH."""
        if len(self.positions) >= MAX_POS:
            return ("SKIP", 0, "CAPACITY")
        if sym in self.positions:
            return ("SKIP", 0, "DUPLICATE")
        alloc = self.equity(date, px_lookup) / MAX_POS
        shares = int(alloc / close / LOT) * LOT
        while shares > 0 and shares * close * (1 + BUY_FEE) > self.cash:
            shares -= LOT
        if shares <= 0:
            return ("SKIP", 0, "CASH")
        cost = shares * close * (1 + BUY_FEE)
        self.cash -= cost
        self.positions[sym] = {
            "entry_date": date, "hold_count": 0, "shares": shares,
            "entry_price": close, "cost": cost,
        }
        self.trades.append(("BUY", date, sym, close, dd20, shares, "FIRST_TOUCH", None))
        return ("BUY", shares, "FIRST_TOUCH")

    # ── exit ──
    def process_exits(self, date, close_map):
        """Tăng hold_count cho vị thế của mã giao dịch hôm nay; đóng khi >= HOLD.
        close_map: {sym: close hôm nay} (None nếu mã không giao dịch hôm nay).
        Trả list dict các vị thế vừa đóng (để logger ghi)."""
        for sym, p in self.positions.items():
            if sym in close_map and close_map[sym] is not None:
                p["hold_count"] += 1
        closed = []
        for sym in list(self.positions.keys()):
            p = self.positions[sym]
            if p["hold_count"] >= HOLD:
                del self.positions[sym]
                px = close_map[sym]
                proceeds = p["shares"] * px * (1 - SELL_FEE - SELL_TAX)
                pnl_pct = (proceeds - p["cost"]) / p["cost"] * 100
                self.cash += proceeds
                self.trades.append(("EXIT", date, sym, px, None, p["shares"], "HOLD_30", pnl_pct))
                closed.append({"Date": date, "Symbol": sym, "Price": px,
                               "Shares": p["shares"], "PnL_pct": pnl_pct})
        return closed
