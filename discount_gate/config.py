# -*- coding: utf-8 -*-
"""Discount Gate V1 — Cấu hình (FROZEN 2026-08-05, theo config/discount_gate_v1_spec.md).
KHÔNG thay đổi tham số chiến lược. Chỉ đổi đường dẫn / vận hành nếu cần."""

# ── Universe: 33 mã VN30 hiện tại ──
VN30 = ["ACB", "BCM", "BID", "BVH", "CTG", "FPT", "GAS", "GVR", "HDB", "HPG",
        "MBB", "MSN", "MWG", "PLX", "POW", "SAB", "SHB", "SSB", "SSI", "STB",
        "TCB", "TPB", "VCB", "VHM", "VIB", "VIC", "VJC", "VNM", "VPB", "VRE",
        "KDH", "VND", "PDR"]

# ── Rule (đóng băng) ──
THRESHOLD_PCT = -20.0   # DD_20d <= -20% mới phát tín hiệu
WINDOW        = 20      # rolling window tính DD_20d
MIN_PERIODS   = 5       # < 5 Close hợp lệ -> NaN -> không tín hiệu
HOLD          = 30      # giữ đúng 30 phiên giao dịch
MAX_POS       = 10      # tối đa 10 vị thế đồng thời

# ── Portfolio ──
LOT           = 100          # lot 100 cổ phiếu
BUY_FEE       = 0.0015       # phí mua 0.15%
SELL_FEE      = 0.0015       # phí bán 0.15%
SELL_TAX      = 0.0010       # thuế bán 0.1%

# ── Vận hành ──
START_CASH    = 100_000_000.0   # vốn khởi đầu paper mode
DATA_START    = "2017-06-01"    # tải lịch sử từ đây (đủ để rolling 20 + hold 30)
PAPER_START   = "2025-01-01"    # paper mode: bắt đầu giả lập từ ngày này
YF_SUFFIX     = ".VN"           # yfinance suffix cổ phiếu VN
LOG_FILE      = r"e:\crypto\outputs\discount_gate\discount_gate_signal_log.csv"
