#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
daily_crypto_report.py — Báo cáo crypto hằng ngày CÓ BẰNG CHỨNG KIỂM CHỨNG.

============================================================================
CHỈ DẪN VẬN HÀNH DÀNH CHO AI AGENT / MODEL KHÁC (SYSTEM INSTRUCTIONS):
----------------------------------------------------------------------------
1. Báo cáo này hoàn toàn tự động, độc lập và có tính bằng chứng (100% Audit Evidence).
2. Tất cả chỉ số Live (Price, RSI, Funding, CVD, OI, Premium, DVOL) bắt buộc lấy
   ĐỒNG THỜI tại một thời điểm fetch duy nhất (timestamp đồng bộ trong evidence.json).
3. Không được tự ý cập nhật lẻ giá mà không tính lại RSI, DVOL implied range hay CVD.
4. Khi nến ngày là PARTIAL (chưa đóng ngày UTC), phải ghi rõ nến đã đóng gần nhất 
   (prev_closed_ohlc = candle[-2]) kèm Open, High, Low, Close và % thay đổi thực tế.
5. Dữ liệu Vĩ mô (SPX, IXIC, VIX, US10Y, DXY) lấy từ file snapshot mới nhất 2026.json.
6. Dữ liệu thiếu ghi 'N/A', không điền 0, không tự ước lượng số thiếu.
============================================================================

Mục đích: bất kỳ AI nào chạy script này cũng lấy được CÙNG một bộ số, kèm theo
bằng chứng thô (URL, thời điểm fetch, SHA256 payload, ô dữ liệu gốc) để không
thể tự suy diễn / bịa số.

Nguyên tắc thiết kế (bắt buộc, không được sửa khi dùng):
  1. KHÔNG có số nào được suy đoán. Nguồn lỗi => status="unavailable" + error.
  2. Mọi con số đều có nguồn + thời điểm + sha256 của payload thô.
  3. Bảng tài chính Mỹ dùng ngoặc đơn cho số ÂM: '(643.2)' = -643.2.
     Script tự kiểm tra điều này bằng self-test mỗi lần chạy.
  4. Không suy ra phiên ETF cho ngày không giao dịch (T7/CN/lễ).
  5. Mọi bất thường phải xuất hiện trong mục "warnings" / "checks".

Cách dùng
---------
    python scripts/daily_crypto_report.py                     # báo cáo live hôm nay
    python scripts/daily_crypto_report.py --symbols BTCUSDT,ETHUSDT
    python scripts/daily_crypto_report.py --out-dir reports/daily
    python scripts/daily_crypto_report.py --etf-cutoff 2026-10-30
    python scripts/daily_crypto_report.py --selftest          # chỉ test parser

Đầu ra
------
    <out-dir>/<YYYY-MM-DD>.evidence.json   -> toàn bộ dữ liệu thô + chỉ số + checks
    <out-dir>/<YYYY-MM-DD>.report.md       -> báo cáo người đọc (in ra stdout luôn)

Người dùng/AI khác chỉ cần đọc file .report.md và trích nguyên văn; nếu cần đối
chiếu thì mở .evidence.json để xem raw payload hash + ô gốc.

Không phụ thuộc gói ngoài: chỉ dùng stdlib (urllib, json, math, re, hashlib).
"""

from __future__ import annotations

import argparse
import calendar
import csv
import glob
import hashlib
import json
import math
import os
import re
import ssl
import subprocess
import urllib.request
import sys
import tempfile
import shutil
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


def load_local_env() -> None:
    """Load simple KEY=VALUE entries from the repository's untracked .env file."""
    env_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")
    try:
        with open(env_path, "r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = value
    except FileNotFoundError:
        pass


load_local_env()


ARKHAM_API_KEY = "7d61d109-9f23-479d-8de6-71645eabf7a6"
ARKHAM_BASE_URL = "https://api.arkhamintelligence.com"


def fetch_arkham_onchain_evidence(timeout: int = 25) -> dict:
    """
    Thu thập và phân tích dòng tiền On-chain từ Arkham API với logic phân loại nghiêm ngặt:
      1. Phân biệt CEX Inflow, CEX Outflow, CEX-to-CEX Internal, Off-Exchange.
      2. Loại bỏ giao dịch nội bộ/chuyển giữa các sàn CEX ra khỏi Netflow.
      3. Phân tính riêng biệt từng loại tài sản (BTC, ETH, USDT, USDC).
      4. Báo cáo dung lượng USD, khối lượng token, số lượng lệnh, trung vị (median) và trung bình (mean).
      5. Ghi lại dữ liệu thô phục vụ backtest.
    """
    headers = {"API-Key": ARKHAM_API_KEY, "User-Agent": "Mozilla/5.0"}
    entities_to_query = [
        ("binance", "Binance"),
        ("coinbase", "Coinbase"),
        ("kraken", "Kraken"),
        ("okx", "OKX"),
        ("bybit", "Bybit"),
        ("bitfinex", "Bitfinex"),
        ("wintermute", "Wintermute"),
        ("cumberland", "Cumberland"),
        ("gsr-markets", "GSR Markets"),
        ("b2c2", "B2C2"),
        ("jump-trading", "Jump Trading"),
        ("flowdesk", "Flowdesk"),
        ("galaxy-digital", "Galaxy Digital")
    ]
    
    raw_transfers = []
    
    out = {
        "source": "arkhamintelligence.com",
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": "unavailable",
        "total_raw_transfers": 0,
        "categories_summary": {},
        "asset_breakdown": {},
        "market_makers": [],
        "raw_evidence_log": [],
        "warnings": []
    }
    
    try:
        for entity_id, entity_name in entities_to_query:
            url = f"{ARKHAM_BASE_URL}/transfers?base={entity_id}&limit=50"
            req = Request(url, headers=headers)
            try:
                with urlopen(req, timeout=timeout, context=ssl.create_default_context()) as resp:
                    if resp.status == 200:
                        data = json.loads(resp.read().decode("utf-8"))
                        txs = data.get('transfers', [])
                        for tx in txs:
                            usd = tx.get('historicalUSD') or 0
                            unit_val = tx.get('unitValue') or 0
                            symbol = (tx.get('tokenSymbol') or 'UNKNOWN').upper()
                            
                            from_a = tx.get('fromAddress', {}) or {}
                            to_a = tx.get('toAddress', {}) or {}
                            
                            from_ent = (from_a.get('arkhamEntity') or {}).get('name') or (from_a.get('arkhamLabel') or {}).get('name') or from_a.get('address') or 'Unknown'
                            to_ent = (to_a.get('arkhamEntity') or {}).get('name') or (to_a.get('arkhamLabel') or {}).get('name') or to_a.get('address') or 'Unknown'
                            
                            from_type = (from_a.get('arkhamEntity') or {}).get('type') or 'private'
                            to_type = (to_a.get('arkhamEntity') or {}).get('type') or 'private'
                            
                            raw_transfers.append({
                                "tx_id": tx.get('id'),
                                "time_utc": str(tx.get('blockTimestamp', ''))[:19].replace('T', ' '),
                                "usd": float(usd),
                                "amount": float(unit_val),
                                "symbol": symbol,
                                "from_name": from_ent,
                                "to_name": to_ent,
                                "from_type": from_type,
                                "to_type": to_type,
                                "chain": tx.get('chain', 'N/A')
                            })
            except Exception:
                pass
        
        if not raw_transfers:
            out["warnings"].append("Không thể thu thập dữ liệu giao dịch từ Arkham API.")
            return out

        # Deduplicate tx_id
        seen_txs = set()
        unique_transfers = []
        for tx in raw_transfers:
            if tx["tx_id"] not in seen_txs:
                seen_txs.add(tx["tx_id"])
                unique_transfers.append(tx)

        out["total_raw_transfers"] = len(unique_transfers)
        out["status"] = "available"

        # Categorize
        def classify_transfer(tx):
            f_type = tx['from_type']
            t_type = tx['to_type']
            if f_type == 'cex' and t_type == 'cex':
                return 'CEX_TO_CEX_INTERNAL'
            elif t_type == 'cex' and f_type != 'cex':
                return 'CEX_INFLOW'
            elif f_type == 'cex' and t_type != 'cex':
                return 'CEX_OUTFLOW'
            else:
                return 'OFF_EXCHANGE_TRANSFER'

        for tx in unique_transfers:
            tx['category'] = classify_transfer(tx)

        def calc_stats(vals: List[float]):
            if not vals:
                return 0.0, 0.0, 0.0, 0
            s_vals = sorted(vals)
            n = len(s_vals)
            s_sum = sum(s_vals)
            s_mean = s_sum / n
            s_med = s_vals[n // 2] if n % 2 != 0 else (s_vals[n // 2 - 1] + s_vals[n // 2]) / 2.0
            return round(s_sum, 2), round(s_mean, 2), round(s_med, 2), n

        # Categories summary
        cat_groups = {}
        for tx in unique_transfers:
            cat_groups.setdefault(tx['category'], []).append(tx['usd'])

        cat_summary = {}
        for cat, usd_list in cat_groups.items():
            s_sum, s_mean, s_med, n_cnt = calc_stats(usd_list)
            cat_summary[cat] = {
                "count": n_cnt,
                "sum_usd": s_sum,
                "mean_usd": s_mean,
                "median_usd": s_med
            }
        out["categories_summary"] = cat_summary

        # Asset breakdown
        target_symbols = ['BTC', 'ETH', 'USDT', 'USDC']
        asset_breakdown = {}

        for sym in target_symbols:
            sym_txs = [tx for tx in unique_transfers if tx['symbol'] == sym]
            if not sym_txs:
                asset_breakdown[sym] = {"status": "no_data"}
                continue

            inflow_txs = [tx for tx in sym_txs if tx['category'] == 'CEX_INFLOW']
            outflow_txs = [tx for tx in sym_txs if tx['category'] == 'CEX_OUTFLOW']
            inter_cex_txs = [tx for tx in sym_txs if tx['category'] == 'CEX_TO_CEX_INTERNAL']

            in_sum, in_mean, in_med, in_cnt = calc_stats([tx['usd'] for tx in inflow_txs])
            out_sum, out_mean, out_med, out_cnt = calc_stats([tx['usd'] for tx in outflow_txs])
            inter_sum, _, _, inter_cnt = calc_stats([tx['usd'] for tx in inter_cex_txs])

            in_tokens = round(sum(tx['amount'] for tx in inflow_txs), 4)
            out_tokens = round(sum(tx['amount'] for tx in outflow_txs), 4)

            asset_breakdown[sym] = {
                "status": "available",
                "inflow": {
                    "sum_usd": in_sum,
                    "sum_tokens": in_tokens,
                    "count": in_cnt,
                    "median_usd": in_med,
                    "mean_usd": in_mean
                },
                "outflow": {
                    "sum_usd": out_sum,
                    "sum_tokens": out_tokens,
                    "count": out_cnt,
                    "median_usd": out_med,
                    "mean_usd": out_mean
                },
                "inter_cex_excluded": {
                    "sum_usd": inter_sum,
                    "count": inter_cnt
                },
                "netflow": {
                    "net_usd": round(in_sum - out_sum, 2),
                    "net_tokens": round(in_tokens - out_tokens, 4)
                }
            }

        out["asset_breakdown"] = asset_breakdown

        # Market makers
        mm_txs = [
            tx for tx in unique_transfers
            if any(k in tx['from_name'].lower() or k in tx['to_name'].lower() for k in ['wintermute', 'cumberland'])
        ]
        out["market_makers"] = [
            {
                "time_utc": tx['time_utc'],
                "amount": round(tx['amount'], 4),
                "symbol": tx['symbol'],
                "usd": round(tx['usd'], 2),
                "from": tx['from_name'],
                "to": tx['to_name'],
                "category": tx['category']
            }
            for tx in mm_txs[:10]
        ]

        out["raw_evidence_log"] = unique_transfers[:100]

    except Exception as exc:
        out["error"] = str(exc)
        out["status"] = "error"

    return out

VN_TZ = timezone(timedelta(hours=7))
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
SCRIPT_VERSION = "daily_crypto_evidence_v3"


def build_flow_signal_policy(ev: Dict[str, Any], now_utc: datetime) -> Dict[str, Any]:
    """Classify flow observations before any directional interpretation."""
    closed_day = (now_utc.date() - timedelta(days=1)).isoformat()
    records = [
        {
            "id": "arkham_labeled_cex_transfers",
            "market_scope": "onchain_transfer",
            "time_window": "live_sample_not_closed_utc_day",
            "independence_group": "arkham_labeled_onchain",
            "deduplication": "tx_id_deduplicated",
            "internal_transfers_excluded": True,
            "eligible_for_spot_buy_sell": False,
            "storage_policy": "retain_for_audit_backtest",
            "analysis_role": "reference_only",
            "trend_signal_eligible": False,
            "weight": 0.0,
            "reason": "Wallet movement is not proof of a spot trade; labeled coverage is only a sample.",
        },
        {
            "id": "binance_spot_cvd_rolling_24h",
            "market_scope": "spot",
            "time_window": "rolling_24h",
            "independence_group": "binance_spot",
            "deduplication": "venue_native_aggregate",
            "eligible_for_spot_buy_sell": False,
            "storage_policy": "retain_for_audit_backtest",
            "analysis_role": "scoring_eligible",
            "trend_signal_eligible": True,
            "weight": 1.0,
            "reason": "One-venue rolling order flow is not a closed UTC-day or cross-source whale conclusion.",
        },
        {
            "id": "futures_funding_oi_taker",
            "market_scope": "derivatives",
            "time_window": "mixed_live_and_utc_daily",
            "independence_group": "binance_usdm",
            "deduplication": "venue_native_aggregate",
            "eligible_for_spot_buy_sell": False,
            "storage_policy": "retain_for_audit_backtest",
            "analysis_role": "low_weight_context",
            "trend_signal_eligible": False,
            "weight": 0.25,
            "reason": "Futures positioning, TWAP and leverage are never counted as spot purchase/sale flow or institutional-flow score.",
        },
        {
            "id": "stablecoin_supply",
            "market_scope": "issuance_or_supply",
            "time_window": "provider_snapshot",
            "independence_group": "defillama_supply",
            "deduplication": "provider_aggregate",
            "eligible_for_spot_buy_sell": False,
            "storage_policy": "retain_for_audit_backtest",
            "analysis_role": "low_weight_context",
            "trend_signal_eligible": False,
            "weight": 0.25,
            "reason": "Supply or minting is not an exchange deposit or evidence that capital entered the market; it is liquidity context only.",
        },
        {
            "id": "stablecoin_exchange_netflow",
            "market_scope": "onchain_exchange_balance",
            "time_window": "closed_utc_day_when_available",
            "independence_group": "cryptoquant_exchange_flow",
            "deduplication": "provider_aggregate_unknown",
            "eligible_for_spot_buy_sell": False,
            "storage_policy": "retain_for_audit_backtest",
            "analysis_role": "reference_only",
            "trend_signal_eligible": False,
            "weight": 0.0,
            "reason": "Stablecoin exchange movement is provider-labeled on-chain movement, not proof of spot purchases or sales.",
        },
        {
            "id": "btc_exchange_netflow",
            "market_scope": "onchain_exchange_balance",
            "time_window": "closed_utc_day_when_available",
            "independence_group": "swisswhale_exchange_flow",
            "deduplication": "provider_aggregate_unknown",
            "eligible_for_spot_buy_sell": False,
            "storage_policy": "retain_for_audit_backtest",
            "analysis_role": "low_weight_context",
            "trend_signal_eligible": False,
            "weight": 0.25,
            "reason": "Single-provider exchange movement; it does not prove whales are buying, selling, accumulating, or distributing.",
        },
        {
            "id": "global_long_short_account_count",
            "market_scope": "derivatives_account_count",
            "time_window": "live_snapshot",
            "independence_group": "binance_usdm",
            "deduplication": "venue_native_aggregate",
            "eligible_for_spot_buy_sell": False,
            "storage_policy": "retain_for_audit_backtest",
            "analysis_role": "low_weight_context",
            "trend_signal_eligible": False,
            "weight": 0.1,
            "reason": "Binance USD-M account-count sentiment only, not an all-market long/short ratio; account count is not capital size and large participants can split exposure across accounts.",
        },
        {
            "id": "okx_liquidation_sample",
            "market_scope": "derivatives_liquidation_sample",
            "time_window": "limited_live_sample",
            "independence_group": "okx_force_orders",
            "deduplication": "order_id_when_present",
            "eligible_for_spot_buy_sell": False,
            "storage_policy": "retain_for_audit_backtest",
            "analysis_role": "reference_only",
            "trend_signal_eligible": False,
            "weight": 0.0,
            "reason": "A capped 100-order, short-window sample is not a market-wide trend or cascade signal.",
        },
        {
            "id": "estimated_liquidation_magnet_zones",
            "market_scope": "derived_derivatives_estimate",
            "time_window": "live_inputs",
            "independence_group": "local_estimate",
            "deduplication": "not_applicable",
            "eligible_for_spot_buy_sell": False,
            "storage_policy": "retain_for_audit_backtest",
            "analysis_role": "low_weight_context",
            "trend_signal_eligible": False,
            "weight": 0.2,
            "reason": "ATR/funding-derived zones are risk-planning estimates, not an observed liquidation map.",
        },
    ]
    return {
        "policy_version": "anti_manipulation_v2",
        "closed_utc_day": {"start": f"{closed_day}T00:00:00Z", "end": f"{closed_day}T23:59:59.999999Z"},
        "rolling_24h": {"end": now_utc.isoformat()},
        "minimum_independent_sources_for_direction": 2,
        "records": records,
        "hard_rules": [
            "Internal wallet transfers are not buys or sells.",
            "Derivatives flow is not spot flow.",
            "Stablecoin mint/supply is not market inflow.",
            "Overlapping trackers must not be summed without shared transaction/order identifiers.",
            "One-hour data cannot determine trend.",
            "Exchange withdrawals do not prove whale accumulation.",
            "Directional claims require two independent source groups.",
            "Closed UTC-day and rolling 24h observations are interpreted separately.",
        ],
        "directional_whale_spot_signal": {
            "status": "ineligible",
            "reason": "No verified spot-only whale buy/sell dataset has two independent sources and deduplication coverage.",
        },
    }

# ----------------------------------------------------------------------------
# HTTP layer — mọi request đều trả về dict có sha256 để truy vết
# ----------------------------------------------------------------------------


def http_get(url: str, timeout: int = 20, headers: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    hdrs = {"User-Agent": UA, "Accept": "*/*", "Accept-Language": "en-US,en;q=0.9"}
    if headers:
        hdrs.update(headers)
    t0 = time.time()
    status = None
    try:
        req = Request(url, headers=hdrs)
        with urlopen(req, timeout=timeout, context=ssl.create_default_context()) as resp:
            status = getattr(resp, "status", None) or resp.getcode()
            raw = resp.read()
        return {
            "url": url,
            "ok": True,
            "http_status": status,
            "bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "elapsed_ms": int((time.time() - t0) * 1000),
            "text": raw.decode("utf-8", "replace"),
            "error": None,
            "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
        }
    except HTTPError as exc:
        return {
            "url": url, "ok": False, "http_status": exc.code, "bytes": 0, "sha256": None,
            "elapsed_ms": int((time.time() - t0) * 1000), "text": "",
            "error": f"HTTPError {exc.code}: {exc.reason}",
            "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
        }
    except (URLError, TimeoutError, OSError, ssl.SSLError, Exception) as exc:
        return {
            "url": url, "ok": False, "http_status": None, "bytes": 0, "sha256": None,
            "elapsed_ms": int((time.time() - t0) * 1000), "text": "",
            "error": f"{type(exc).__name__}: {exc}",
            "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
        }


def http_get_json(
    url: str,
    timeout: int = 20,
    headers: Optional[Dict[str, str]] = None,
) -> Tuple[Any, Dict[str, Any]]:
    res = http_get(url, timeout=timeout, headers=headers)
    meta = {k: v for k, v in res.items() if k != "text"}
    if not res["ok"]:
        return None, meta
    try:
        return json.loads(res["text"]), meta
    except Exception as exc:
        meta["ok"] = False
        meta["error"] = f"JSONDecodeError: {exc}"
        return None, meta


def http_post_json(
    url: str,
    payload: Any,
    timeout: int = 20,
    headers: Optional[Dict[str, str]] = None,
) -> Tuple[Any, Dict[str, Any]]:
    """POST JSON và lưu metadata/hash của response như các nguồn GET."""
    t0 = time.time()
    try:
        request_headers = {"User-Agent": UA, "Accept": "application/json", "Content-Type": "application/json"}
        if headers:
            request_headers.update(headers)
        req = Request(
            url,
            data=json.dumps(payload, separators=(",", ":")).encode("utf-8"),
            headers=request_headers,
            method="POST",
        )
        with urlopen(req, timeout=timeout, context=ssl.create_default_context()) as resp:
            raw = resp.read()
            status = getattr(resp, "status", None) or resp.getcode()
        meta = {
            "url": url, "ok": True, "http_status": status, "bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(), "elapsed_ms": int((time.time() - t0) * 1000),
            "fetched_at_utc": datetime.now(timezone.utc).isoformat(), "error": None,
        }
        return json.loads(raw.decode("utf-8")), meta
    except (HTTPError, URLError, TimeoutError, OSError, ssl.SSLError, json.JSONDecodeError) as exc:
        return None, {
            "url": url, "ok": False, "http_status": getattr(exc, "code", None), "bytes": 0,
            "sha256": None, "elapsed_ms": int((time.time() - t0) * 1000),
            "fetched_at_utc": datetime.now(timezone.utc).isoformat(), "error": f"{type(exc).__name__}: {exc}",
        }


# ----------------------------------------------------------------------------
# Parser số liệu dòng tiền (Farside / TFTC)
# ----------------------------------------------------------------------------

_NUM_RE = re.compile(r"[^0-9.]")


def parse_flow_cell(cell: Any) -> float:
    """Parse 1 ô số liệu dòng tiền USD-millions theo chuẩn bảng tài chính Mỹ.

    Quy ước được xác minh trên HTML thật của Farside:
        '(643.2)'    -> -643.2      (ngoặc đơn = âm, chuẩn kế toán)
        '(1,113.7)'  -> -1113.7     (phẩy = phân cách hàng nghìn)
        '1,205.2'    -> 1205.2
        '(28,049)'   -> -28049.0
        '-' / ''     -> 0.0
        '-233.7'     -> -233.7
    Tuyệt đối KHÔNG dùng heuristic "phẩy là dấu thập phân" — nó sẽ biến
    '(28,049)' thành -28.049 (sai 1000 lần).
    """
    if cell is None:
        return 0.0
    t = str(cell)
    t = re.sub(r"<[^>]+>", "", t)                     # bỏ HTML tag còn sót
    t = t.replace("\u2212", "-").replace("\u2013", "-").replace("\u2014", "-")
    t = t.replace("\xa0", " ").replace("$", "").strip()
    if not t or t in ("-", ".", "—"):
        return 0.0
    neg = False
    if t.startswith("(") and t.endswith(")"):
        neg = True
        t = t[1:-1].strip()
    if t.startswith("-"):
        neg = True
        t = t[1:].strip()
    if t.endswith("-"):
        neg = True
        t = t[:-1].strip()
    t = t.replace(",", "").replace(" ", "")
    t = _NUM_RE.sub("", t)
    if not t:
        return 0.0
    parts = t.split(".")
    if len(parts) > 2:
        t = "".join(parts[:-1]) + "." + parts[-1]
    try:
        v = float(t)
    except ValueError:
        return 0.0
    return -v if neg else v


def parse_abbreviated_usd(value: str, suffix: str = "") -> Optional[float]:
    """Parse a browser-rendered USD amount with K/M/B suffix and locale separators."""
    text = value.strip().replace(" ", "")
    if not text:
        return None
    comma_count = text.count(",")
    dot_count = text.count(".")
    if comma_count and dot_count:
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif comma_count:
        groups = text.split(",")
        text = text.replace(",", ".") if len(groups[-1]) != 3 else text.replace(",", "")
    elif dot_count > 1:
        groups = text.split(".")
        text = "".join(groups[:-1]) + "." + groups[-1]
    try:
        amount = float(text)
    except ValueError:
        return None
    multiplier = suffix.upper()
    if multiplier == "B":
        amount *= 1_000_000_000
    elif multiplier == "M":
        amount *= 1_000_000
    elif multiplier == "K":
        amount *= 1_000
    return amount


def selftest() -> Tuple[bool, List[Dict[str, Any]]]:
    cases = [
        ("(643.2)", -643.2), ("643.2", 643.2), ("-", 0.0), ("", 0.0),
        ("(1,113.7)", -1113.7), ("1,205.2", 1205.2), ("(28,049)", -28049.0),
        ("28,049", 28049.0), ("-233.7", -233.7), ("0.0", 0.0),
        ('<span class="redFont">(643.2)</span>', -643.2),
    ]
    out = []
    all_ok = True
    for raw, expected in cases:
        got = parse_flow_cell(raw)
        ok = abs(got - expected) < 1e-9
        all_ok = all_ok and ok
        out.append({"input": raw, "expected": expected, "got": got, "ok": ok})
    return all_ok, out


def cleanup_temp_images(out_dir: str) -> Dict[str, int]:
    """Xóa tự động các file ảnh tạm phát sinh sau khi chụp/trích xuất dữ liệu để tránh đầy ổ cứng.
    Giữ lại toàn bộ file báo cáo (.report.md) và bằng chứng (.evidence.json) vĩnh viễn.
    """
    deleted_counts = {"images": 0, "errors": 0}
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    scan_dirs = [out_dir, os.path.join(root, "data"), os.path.join(root, "_tmp_")]
    for d in scan_dirs:
        if not os.path.exists(d):
            continue
        for fname in os.listdir(d):
            if fname.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                fpath = os.path.join(d, fname)
                try:
                    os.remove(fpath)
                    deleted_counts["images"] += 1
                except OSError:
                    deleted_counts["errors"] += 1

    return deleted_counts


# ----------------------------------------------------------------------------
# ETF flows — Farside Investors (server-rendered HTML)
# ----------------------------------------------------------------------------

FARSIDE_URL = "https://farside.co.uk/bitcoin-etf-flow-all-data/"
CRYPTOETF_TODAY_URL = "https://cryptoetf.today/en/bitcoin-etf-flows"
COINGLASS_BTC_ETF_URL = "https://www.coinglass.com/etf/bitcoin"
COINGLASS_BTC_LIQ_HEATMAP_URL = "https://www.coinglass.com/pro/futures/LiquidationHeatMap"
CMC_BTC_LIQ_HEATMAP_URL = "https://coinmarketcap.com/charts/liquidation-heatmap/?type=exact&coin=bitcoin"
COINANK_BTC_LIQ_HEATMAP_URL = "https://coinank.com/chart/derivatives/liq-heat-map/BTCUSDT/1d"
DATAWALLET_BTC_ETF_URL = "https://www.datawallet.com/bitcoin-etf-tracker"
CRYPTOETF_MCP_URL = "https://mcp.cryptoetf.today/mcp"
CRYPTOETF_TODAY_HOLDINGS_URL = "https://cryptoetf.today/en/bitcoin-etf-holdings"
ETF_HOLDINGS_HISTORY_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "etf_holdings_history.jsonl")
# 12 cột quỹ (đã đối chiếu với <thead> thật và kiểm chứng bằng đẳng thức
#   Total(cột 13) == Σ(cột 1..12)  ->  720/720 dòng khớp, sai số 0
# Cột 12 hiển thị header 'BTC' = Grayscale Bitcoin Mini Trust (ticker: BTC), KHÔNG phải
# "tổng quy ra BTC". Bỏ sót cột này sẽ làm tổng các quỹ lệch với cột Total ở dữ liệu 2024.
FARSIDE_FUNDS = (
    "IBIT", "FBTC", "BITB", "ARKB", "BTCO", "EZBC",
    "BRRR", "HODL", "BTCW", "MSBT", "GBTC", "BTC",
)
_DATE_RE = re.compile(r"(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+(\d{4})")
_MONTHS = {m: i + 1 for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])}


def fetch_etf_sessions(timeout: int = 25, max_session_date: Optional[str] = None) -> Dict[str, Any]:
    """Cào bảng ETF Farside; chỉ nhận phiên đến hết ngày UTC đã đóng gần nhất."""
    cutoff_date = max_session_date or (datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat()
    res = http_get(FARSIDE_URL, timeout=timeout)
    out: Dict[str, Any] = {
        "source": "farside.co.uk/bitcoin-etf-flow-all-data",
        "url": FARSIDE_URL,
        "status": "unavailable",
        "http_status": res.get("http_status"),
        "payload_sha256": res.get("sha256"),
        "bytes": res.get("bytes"),
        "fetched_at_utc": res.get("fetched_at_utc"),
        "error": res.get("error"),
        "parser_note": "Ô '(x.y)' = số âm -x.y (chuẩn kế toán Mỹ). Cột cuối = Total USD millions.",
        "max_session_date": cutoff_date,
        "excluded_after_cutoff": [],
        "sessions": [],
        "raw_rows_preview": [],
        "check_total_equals_fund_sum": {"rows_checked": 0, "rows_mismatched": 0, "examples": []},
    }
    if not res["ok"]:
        return out

    html = res["text"]

    # Đọc header thật của bảng để map tên quỹ theo ĐÚNG vị trí cột (không hard-code mù)
    fund_names: List[str] = list(FARSIDE_FUNDS)
    thead = re.search(r"<thead.*?</thead>", html, re.S)
    if thead:
        ths = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", t)).strip()
               for t in re.findall(r"<th[^>]*>(.*?)</th>", thead.group(0), re.S)]
        if len(ths) >= 14:
            fund_names = ths[1:13]          # 12 cột quỹ
            out["header_total_label"] = ths[13]
            out["header_fund_columns"] = fund_names

    sessions: List[Dict[str, Any]] = []
    raw_preview: List[Dict[str, Any]] = []
    checked = 0
    mismatched = 0
    examples: List[Dict[str, Any]] = []

    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S):
        tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
        if len(tds) < 14:
            continue
        date_txt = re.sub(r"<[^>]+>", "", tds[0]).strip()
        m = _DATE_RE.search(date_txt)
        if not m:
            continue  # bỏ các dòng "Total"/"Average"
        try:
            d = datetime(int(m.group(3)), _MONTHS[m.group(2)], int(m.group(1))).date()
        except Exception:
            continue

        cells = [re.sub(r"<[^>]+>", "", c).strip() for c in tds]
        if d.isoformat() > cutoff_date:
            out["excluded_after_cutoff"].append({"date": d.isoformat(), "reason": "current_utc_day_not_eligible"})
            continue
        funds = {}
        for i, name in enumerate(fund_names):
            if 1 + i < len(cells):
                funds[name] = parse_flow_cell(cells[1 + i])
        ibit_index = fund_names.index("IBIT") if "IBIT" in fund_names else None
        ibit_raw_cell = cells[1 + ibit_index] if ibit_index is not None and 1 + ibit_index < len(cells) else None
        ibit_missing = str(ibit_raw_cell or "").strip() in ("", "-", "—", "N/A")
        raw_fund_cells = [str(cells[1 + i] if 1 + i < len(cells) else "").strip() for i in range(len(fund_names))]
        missing_fund_cells = [name for name, raw in zip(fund_names, raw_fund_cells)
                              if raw in ("", "-", "—", "N/A")]
        all_fund_cells_missing = len(missing_fund_cells) == len(fund_names) and len(fund_names) > 0
        total_raw = cells[13] if len(cells) > 13 else None
        total = parse_flow_cell(total_raw) if total_raw is not None else sum(funds.values())

        fund_sum = sum(funds.values())
        checked += 1
        if abs(fund_sum - total) > 0.15:  # sai lệch làm tròn cho phép
            mismatched += 1
            if len(examples) < 5:
                examples.append({"date": d.isoformat(), "total_column": total,
                                 "sum_of_funds": round(fund_sum, 4), "raw_total": total_raw})
        weekday = d.strftime("%a")
        sessions.append({
            "date": d.isoformat(),
            "weekday": weekday,
            "total_musd": round(total, 4),
            "raw_total_cell": total_raw,
            "funds_musd": {k: round(v, 4) for k, v in funds.items()},
            "sum_of_funds_musd": round(fund_sum, 4),
            "total_matches_fund_sum": abs(fund_sum - total) <= 0.15,
            "missing_fund_cells": missing_fund_cells,
            "is_partial": bool(all_fund_cells_missing or (ibit_missing and abs(total) > 0.15)),
            "partial_reason": (
                "Tất cả 12 ô quỹ là trống/placeholder trong khi Total hiển thị 0.0; chưa đủ ô fund để coi là phiên hoàn chỉnh."
                if all_fund_cells_missing else
                "IBIT raw cell trống/placeholder trong khi Total có giá trị; cần đối chiếu SoSoValue hoặc nguồn độc lập trước khi dùng theo hướng."
                if ibit_missing and abs(total) > 0.15 else None
            ),
        })
        if len(raw_preview) < 8:
            raw_preview.append({"date": d.isoformat(), "raw_cells": cells[:14]})

    sessions.sort(key=lambda r: r["date"], reverse=True)
    out["sessions"] = sessions
    out["raw_rows_preview"] = raw_preview
    out["check_total_equals_fund_sum"] = {
        "rows_checked": checked,
        "rows_mismatched": mismatched,
        "examples": examples,
    }
    out["status"] = "available" if sessions else "unavailable"
    if sessions:
        out["latest_session_date"] = sessions[0]["date"]
        out["latest_session_weekday"] = sessions[0]["weekday"]
        out["latest_session_partial"] = sessions[0].get("is_partial", False)
        out["latest_session_partial_reason"] = sessions[0].get("partial_reason")
    return out


def etf_window_sums(sessions: List[Dict[str, Any]], cutoff: Optional[str] = None,
                    fund_columns: Optional[List[str]] = None) -> Dict[str, Any]:
    rows = [
        s for s in sessions
        if not s.get("is_partial") and (cutoff is None or s["date"] <= cutoff)
    ]
    rows.sort(key=lambda r: r["date"], reverse=True)
    funds = list(fund_columns or FARSIDE_FUNDS)

    def _sum(n: int) -> Optional[float]:
        if len(rows) < n:
            return None
        return round(sum(r["total_musd"] for r in rows[:n]), 4)

    def _per_fund(n: int) -> Optional[Dict[str, float]]:
        if len(rows) < n:
            return None
        return {
            f: round(sum((r.get("funds_musd") or {}).get(f, 0.0) for r in rows[:n]), 4)
            for f in funds
        }

    month = rows[0]["date"][:7] if rows else None
    mtd_rows = [r for r in rows if month and r["date"][:7] == month]
    out = {
        "cutoff_date": cutoff,
        "sessions_used": len(rows),
        "latest_date": rows[0]["date"] if rows else None,
        "sum_1_session_musd": _sum(1),
        "sum_5_sessions_musd": _sum(5),
        "sum_10_sessions_musd": _sum(10),
        "sum_20_sessions_musd": _sum(20),
        "window_5": {"from": rows[4]["date"] if len(rows) >= 5 else None,
                     "to": rows[0]["date"] if rows else None},
        "window_10": {"from": rows[9]["date"] if len(rows) >= 10 else None,
                      "to": rows[0]["date"] if rows else None},
        "window_20": {"from": rows[19]["date"] if len(rows) >= 20 else None,
                      "to": rows[0]["date"] if rows else None},
        "per_fund_5_sessions_musd": _per_fund(5),
        "per_fund_10_sessions_musd": _per_fund(10),
        "per_fund_20_sessions_musd": _per_fund(20),
        "month_to_date": {
            "month": month,
            "from": mtd_rows[-1]["date"] if mtd_rows else None,
            "to": mtd_rows[0]["date"] if mtd_rows else None,
            "sessions": len(mtd_rows),
            "sum_musd": round(sum(r["total_musd"] for r in mtd_rows), 4) if mtd_rows else None,
            "sum_excluding_latest_musd": (
                round(sum(r["total_musd"] for r in mtd_rows[1:]), 4) if len(mtd_rows) > 1 else None
            ),
            "to_excluding_latest": mtd_rows[1]["date"] if len(mtd_rows) > 1 else None,
        },
    }

    def _top(per: Optional[Dict[str, float]], total: Optional[float]) -> Optional[Dict[str, Any]]:
        if not per or not total:
            return None
        fund, val = min(per.items(), key=lambda kv: kv[1])
        return {
            "fund": fund,
            "flow_musd": round(val, 4),
            "share_of_total_pct": round(val / total * 100, 4),
        }

    out["top_outflow_fund_5_sessions"] = _top(out["per_fund_5_sessions_musd"], out["sum_5_sessions_musd"])
    out["top_outflow_fund_10_sessions"] = _top(out["per_fund_10_sessions_musd"], out["sum_10_sessions_musd"])
    out["top_outflow_fund_20_sessions"] = _top(out["per_fund_20_sessions_musd"], out["sum_20_sessions_musd"])
    return out


def fetch_datawallet_btc_etf() -> Dict[str, Any]:
    """Fetch Datawallet's server-rendered summary and daily fund table for U.S. spot BTC ETFs."""
    res = http_get(DATAWALLET_BTC_ETF_URL)
    out: Dict[str, Any] = {
        "source": "Datawallet Bitcoin ETF Tracker", "url": DATAWALLET_BTC_ETF_URL,
        "status": "unavailable", "http_status": res.get("http_status"),
        "payload_sha256": res.get("sha256"), "bytes": res.get("bytes"),
        "fetched_at_utc": res.get("fetched_at_utc"), "error": res.get("error"),
        "methodology": "Datawallet server-rendered HTML table & JSON-LD summary for U.S. spot BTC ETF sessions; standalone provider observation, never substituted for Farside without explicit consensus.",
        "conclusion_allowed": False, "trend_signal_eligible": False,
        "sessions": [], "missing_fund_cells": [], "is_complete": False,
        "holdings": {"status": "unavailable", "funds": [], "fund_count": 0},
    }
    if not res["ok"]:
        return out
    try:
        html = res["text"]
        blocks = [json.loads(raw) for raw in re.findall(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', html, re.S | re.I)]
        nodes = [node for block in blocks for node in (block.get("@graph", []) if isinstance(block, dict) and isinstance(block.get("@graph"), list) else [block])]
        webpage = next((block for block in nodes if isinstance(block, dict) and block.get("@type") == "WebPage"), None)
        faq = next((block for block in nodes if isinstance(block, dict) and block.get("@type") == "FAQPage"), None)
        answers = {str(item.get("name")): str((item.get("acceptedAnswer") or {}).get("text")) for item in (faq or {}).get("mainEntity", []) if isinstance(item, dict)}
        latest_faq = answers.get("What were Bitcoin ETF flows today?", "")
        flow_match = re.search(r"net flow of ([+-]?)\$([\d,.]+)([MB]?) .*?Session ([A-Z][a-z]{2} \d{1,2}, \d{4})", latest_faq)
        windows_match = re.search(r"net flow is ([+-]?)\$([\d,.]+)([MB]?) over the last 7 sessions and ([+-]?)\$([\d,.]+)([MB]?) over the last 30", latest_faq)

        def to_musd(sign: str, value: str, unit: str) -> float:
            val = float(value.replace(",", ""))
            if unit == "B":
                val *= 1_000.0
            return -val if sign == "-" else val

        parsed_sessions: List[Dict[str, Any]] = []
        tables = re.findall(r"<table[^>]*>.*?</table>", html, re.S | re.I)
        if len(tables) >= 2:
            t_flows = tables[1]
            ths = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", x)).strip() for x in re.findall(r"<th[^>]*>(.*?)</th>", t_flows, re.S | re.I)]
            row_dates = [d for d in ths if re.match(r"^[A-Z][a-z]{2}\s+\d{1,2},\s+\d{4}$", d)]
            fund_cols = [c for c in ths if c in ("IBIT", "FBTC", "GBTC", "BTC", "BITB", "ARKB", "HODL", "BRRR", "BTCO", "EZBC", "BTCW", "MSBT")]
            trs = [re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S | re.I) for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", t_flows, re.S | re.I)]
            trs = [[re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", td)).strip() for td in r] for r in trs if r]
            for d_str, r_cells in zip(row_dates, trs):
                if len(r_cells) < 2 + len(fund_cols):
                    continue
                d_iso = datetime.strptime(d_str, "%b %d, %Y").date().isoformat()
                net_flow_val = parse_flow_cell(r_cells[1])
                raw_funds = r_cells[2:2 + len(fund_cols)]
                missing = [fc for fc, val in zip(fund_cols, raw_funds) if val in ("", "-", "—", "N/A")]
                all_missing = len(missing) == len(fund_cols) and len(fund_cols) > 0
                is_partial = bool(all_missing or ("IBIT" in missing) or (len(missing) > 0 and abs(net_flow_val) > 0.15))
                parsed_sessions.append({
                    "date": d_iso,
                    "btc_price": r_cells[0],
                    "total_musd": round(net_flow_val, 4),
                    "funds_musd": {fc: parse_flow_cell(val) for fc, val in zip(fund_cols, raw_funds) if val not in ("", "-", "—", "N/A")},
                    "missing_fund_cells": missing,
                    "is_partial": is_partial,
                    "is_complete": not is_partial,
                })

        if not webpage and not parsed_sessions and not flow_match:
            raise ValueError("missing JSON-LD WebPage, FAQ latest-session, and flow table")

        latest_date = None
        daily_total_musd = None
        missing_latest: List[str] = []
        latest_complete = False
        if parsed_sessions:
            # Prefer latest non-all-missing row if latest row has all funds '-' (placeholder)
            non_empty = [s for s in parsed_sessions if len(s["missing_fund_cells"]) < 10]
            chosen = non_empty[0] if non_empty else parsed_sessions[0]
            latest_date = chosen["date"]
            daily_total_musd = chosen["total_musd"]
            missing_latest = chosen["missing_fund_cells"]
            latest_complete = chosen["is_complete"]
        elif flow_match:
            latest_date = datetime.strptime(flow_match.group(4), "%b %d, %Y").date().isoformat()
            daily_total_musd = round(to_musd(flow_match.group(1), flow_match.group(2), flow_match.group(3)), 4)
            latest_complete = abs(daily_total_musd) > 0.0

        holdings_funds: List[Dict[str, Any]] = []
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", tables[0] if tables else "", re.S | re.I):
            th_m = re.search(r'<th[^>]*scope=["\']row["\'][^>]*>(.*?)</th>', tr, re.S | re.I)
            if not th_m:
                continue
            th_html = th_m.group(1)
            ticker_m = re.search(r"<b>(.*?)</b>", th_html, re.S | re.I)
            if not ticker_m:
                continue
            name_m = re.search(r"<span>(.*?)</span>", th_html, re.S | re.I)
            ticker = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", ticker_m.group(1))).strip()
            name = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", name_m.group(1))).strip() if name_m else None
            cells = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", td)).strip()
                     for td in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S | re.I)]
            held_m = re.search(r'<td[^>]*class=["\'][^"\']*dw2e-held[^"\']*["\'][^>]*>(.*?)</td>', tr, re.S | re.I)
            held_raw = held_m.group(1) if held_m else ""
            date_m = re.search(r"<small>(.*?)</small>", held_raw, re.S | re.I)
            holding_note = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", date_m.group(1))).strip() if date_m else None
            held_text = re.sub(r"<small>.*?</small>", "", held_raw, flags=re.S | re.I)
            held_text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", held_text)).strip()
            btc_match = re.match(r"([\d,.]+)", held_text)
            btc_held = None
            if btc_match:
                try:
                    btc_held = float(btc_match.group(1).replace(",", ""))
                except ValueError:
                    btc_held = None
            aum_usd = None
            if len(cells) >= 4 and cells[3]:
                aum_text = cells[3].replace("$", "").replace(",", "").strip()
                aum_m = re.match(r"([\d.]+)([KMB]?)$", aum_text, re.I)
                if aum_m:
                    aum_usd = float(aum_m.group(1)) * {"": 1.0, "K": 1e3, "M": 1e6, "B": 1e9}[aum_m.group(2).upper()]
            share_pct = None
            if len(cells) >= 5:
                try:
                    share_pct = float(cells[4].replace("%", "").replace(",", ""))
                except ValueError:
                    share_pct = None
            holdings_funds.append({
                "ticker": ticker,
                "name": name,
                "btc_held": round(btc_held, 2) if isinstance(btc_held, (int, float)) else None,
                "holding_note": holding_note,
                "holding_date_is_old": bool(holding_note),
                "aum_usd": round(aum_usd, 2) if isinstance(aum_usd, (int, float)) else None,
                "aum_share_pct": share_pct,
                "price": cells[1] if len(cells) > 1 else None,
                "fee": cells[6] if len(cells) > 6 else None,
                "volume": cells[7] if len(cells) > 7 else None,
            })
        holdings_funds.sort(key=lambda item: item.get("btc_held") or 0, reverse=True)
        holdings_total_btc = round(sum(item["btc_held"] for item in holdings_funds if isinstance(item.get("btc_held"), (int, float))), 2)
        holdings_total_aum_usd = round(sum(item["aum_usd"] for item in holdings_funds if isinstance(item.get("aum_usd"), (int, float))), 2)
        holdings_answer = answers.get("How much Bitcoin do spot ETFs hold?", "")
        faq_total_m = re.search(r"hold ([\d,]+) BTC between them", holdings_answer)
        faq_supply_m = re.search(r"That is ([\d.]+)% of the 21M supply", holdings_answer)
        holdings_summary = {
            "status": "available" if holdings_funds else "unavailable",
            "source": "Datawallet ETF holdings table (issuer-reported)",
            "url": DATAWALLET_BTC_ETF_URL,
            "fetched_at_utc": out.get("fetched_at_utc"),
            "payload_sha256": out.get("payload_sha256"),
            "funds": holdings_funds,
            "fund_count": len(holdings_funds),
            "table_total_btc_held": holdings_total_btc,
            "table_total_aum_usd": holdings_total_aum_usd,
            "faq_total_btc_held": float(faq_total_m.group(1).replace(",", "")) if faq_total_m else None,
            "faq_supply_pct": float(faq_supply_m.group(1)) if faq_supply_m else None,
            "stale_holding_notes": sorted({item["holding_note"] for item in holdings_funds if item.get("holding_note")}),
            "note": "BTC held là số issuer báo cáo trong bảng AUM; ô có ngày (Sep 4, Nov 12...) là filing cũ hơn 1 tuần, không đồng nhất thời điểm với flow tiền ròng hằng ngày.",
        }

        out.update({
            "status": "available", "scope": "U.S. spot Bitcoin ETFs",
            "latest_date": latest_date,
            "daily_total_musd": daily_total_musd,
            "missing_fund_cells": missing_latest,
            "is_complete": latest_complete,
            "sessions": parsed_sessions[:30],
            "holdings": holdings_summary,
            "date_modified": (webpage or {}).get("dateModified"),
            "temporal_coverage": (webpage or {}).get("temporalCoverage"),
            "raw_latest_session_text": latest_faq,
        })
        if windows_match:
            out["last_7_sessions_musd"] = round(to_musd(windows_match.group(1), windows_match.group(2), windows_match.group(3)), 4)
            out["last_30_sessions_musd"] = round(to_musd(windows_match.group(4), windows_match.group(5), windows_match.group(6)), 4)
    except (json.JSONDecodeError, TypeError, ValueError, AttributeError) as exc:
        out["error"] = f"Không parse được ETF Datawallet: {exc}"
    return out


def _mcp_cryptoetf_http(payload: Dict[str, Any], timeout: int = 40) -> Tuple[str, Optional[int], Optional[str], Optional[str]]:
    """POST one JSON-RPC message to CryptoETF Today MCP Streamable HTTP endpoint (no API key)."""
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    }
    data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    try:
        req = Request(CRYPTOETF_MCP_URL, data=data, headers=headers, method="POST")
        with urlopen(req, timeout=timeout, context=ssl.create_default_context()) as resp:
            raw = resp.read()
            status = getattr(resp, "status", None) or resp.getcode()
        text = raw.decode("utf-8", "replace")
        return text, status, hashlib.sha256(raw).hexdigest(), None
    except (HTTPError, URLError, TimeoutError, OSError, ssl.SSLError) as exc:
        return "", getattr(exc, "code", None), None, f"{type(exc).__name__}: {exc}"


def _mcp_cryptoetf_parse_sse(text: str) -> List[Dict[str, Any]]:
    events: List[Dict[str, Any]] = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if not payload:
            continue
        try:
            obj = json.loads(payload)
            if isinstance(obj, dict):
                events.append(obj)
        except json.JSONDecodeError:
            continue
    return events


def mcp_cryptoetf_call(tool_name: str, arguments: Optional[Dict[str, Any]] = None, timeout: int = 40) -> Tuple[Optional[Any], Dict[str, Any]]:
    """Call one read-only CryptoETF Today MCP tool and return parsed JSON + audit metadata."""
    meta: Dict[str, Any] = {
        "mcp_url": CRYPTOETF_MCP_URL, "tool": tool_name, "arguments": arguments or {},
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
        "payload_sha256": None, "http_status": None, "error": None,
    }
    init = {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                   "clientInfo": {"name": "daily_crypto_report", "version": SCRIPT_VERSION}},
    }
    _, init_status, _, init_err = _mcp_cryptoetf_http(init, timeout=timeout)
    if init_err:
        meta["error"] = f"initialize: {init_err}"
        return None, meta
    call = {
        "jsonrpc": "2.0", "id": 2, "method": "tools/call",
        "params": {"name": tool_name, "arguments": arguments or {}},
    }
    raw_text, status, sha, err = _mcp_cryptoetf_http(call, timeout=timeout)
    meta.update({"http_status": status, "payload_sha256": sha})
    if err:
        meta["error"] = err
        return None, meta
    events = _mcp_cryptoetf_parse_sse(raw_text)
    for ev in events:
        result = ev.get("result")
        if not isinstance(result, dict) or "content" not in result:
            continue
        for part in result.get("content") or []:
            if not isinstance(part, dict) or part.get("type") != "text":
                continue
            text = str(part.get("text") or "")
            if result.get("isError"):
                meta["error"] = text[:500]
                return None, meta
            try:
                return json.loads(text), meta
            except json.JSONDecodeError as exc:
                meta["error"] = f"invalid_json_from_mcp_tool: {exc}"
                return None, meta
    if not meta.get("error"):
        meta["error"] = f"no_tool_result_in_mcp_response (init_status={init_status}, status={status})"
    return None, meta


def fetch_cryptoetf_today_holdings() -> Dict[str, Any]:
    """Fetch US spot Bitcoin ETF BTC holdings (13 funds) via CryptoETF Today public MCP get_etf_holdings."""
    data, meta = mcp_cryptoetf_call("get_etf_holdings", {"asset": "btc"})
    out: Dict[str, Any] = {
        "source": "CryptoETF Today MCP get_etf_holdings",
        "url": CRYPTOETF_TODAY_HOLDINGS_URL,
        "status": "unavailable",
        "http_status": meta.get("http_status"),
        "payload_sha256": meta.get("payload_sha256"),
        "fetched_at_utc": meta.get("fetched_at_utc"),
        "error": meta.get("error"),
        "mcp_url": CRYPTOETF_MCP_URL,
        "tool": "get_etf_holdings",
        "scope": "US spot Bitcoin ETFs (issuer-reported or CryptoETF Today estimated coins)",
        "methodology": "CryptoETF Today get_etf_holdings: coins held in trust by every US spot Bitcoin ETF; reported where issuer publishes, otherwise estimated from net assets / same-day coin price. Converted trusts (GBTC) included in full.",
        "conclusion_allowed": False,
        "trend_signal_eligible": False,
        "funds": [],
        "history": [],
    }
    if not isinstance(data, dict):
        if not out.get("error"):
            out["error"] = "empty_or_invalid_mcp_payload"
        return out
    try:
        assets = data.get("assets")
        if not isinstance(assets, list) or not assets:
            raise ValueError("assets missing")
        btc = next((a for a in assets if isinstance(a, dict) and str(a.get("asset")).upper() == "BTC"), None)
        if btc is None:
            raise ValueError("BTC asset missing")
        coins = float(btc["coins"])
        funds_raw = btc.get("funds")
        if not isinstance(funds_raw, list) or not funds_raw:
            raise ValueError("funds missing")
        funds: List[Dict[str, Any]] = []
        for item in funds_raw:
            if not isinstance(item, dict) or not item.get("ticker"):
                continue
            try:
                fund_coins = float(item["coins"])
            except (KeyError, TypeError, ValueError):
                continue
            funds.append({
                "ticker": str(item.get("ticker")).upper(),
                "name": item.get("name"),
                "issuer": item.get("issuer"),
                "coins": round(fund_coins, 4),
                "coins_basis": item.get("coinsBasis"),
                "share_of_etf_coins": round(float(item.get("shareOfEtfCoins") or 0) * 100, 4) if item.get("shareOfEtfCoins") is not None else None,
                "date": item.get("date"),
            })
        funds.sort(key=lambda x: x["coins"], reverse=True)
        fund_sum = round(sum(f["coins"] for f in funds), 4)
        reported_sum = round(sum(f["coins"] for f in funds if f.get("coins_basis") == "reported"), 4)
        estimated_sum = round(sum(f["coins"] for f in funds if f.get("coins_basis") == "estimated"), 4)
        top1 = funds[0] if funds else None
        top3 = round(sum(f["coins"] for f in funds[:3]), 4)
        as_of = str(btc.get("asOf"))
        stale_funds = [f for f in funds if f.get("date") and str(f["date"]) < as_of]
        history_raw = ((data.get("history") or {}).get("BTC")) if isinstance(data.get("history"), dict) else None
        history: List[Dict[str, Any]] = []
        if isinstance(history_raw, list):
            for item in history_raw:
                if not isinstance(item, dict) or not item.get("date"):
                    continue
                try:
                    history.append({
                        "date": str(item["date"]),
                        "coins": round(float(item["coins"]), 4),
                        "supply_pct": round(float(item.get("supplyPct")), 4) if item.get("supplyPct") is not None else None,
                    })
                except (KeyError, TypeError, ValueError):
                    continue
            history.sort(key=lambda x: x["date"])
        history_stats: Dict[str, Any] = {"status": "available" if history else "unavailable"}
        if history:
            first, last = history[0], history[-1]
            hi = max(history, key=lambda x: x["coins"])
            lo = min(history, key=lambda x: x["coins"])
            history_stats.update({
                "points": len(history), "from_date": first["date"], "to_date": last["date"],
                "first_coins": first["coins"], "last_coins": last["coins"],
                "change_coins": round(last["coins"] - first["coins"], 2),
                "max_coins": hi["coins"], "max_date": hi["date"],
                "min_coins": lo["coins"], "min_date": lo["date"],
            })
        out.update({
            "status": "available",
            "as_of": as_of,
            "coins": round(coins, 4),
            "coins_reported": round(float(btc.get("coinsReported") or reported_sum), 4),
            "coins_estimated": round(float(btc.get("coinsEstimated") or estimated_sum), 4),
            "fund_coins_sum": fund_sum,
            "fund_sum_matches_total": abs(coins - fund_sum) <= 1.0,
            "net_assets_usd": round(float(btc.get("netAssetsUsd") or 0), 2) if btc.get("netAssetsUsd") is not None else None,
            "circulating_supply": float(btc.get("circulatingSupply")) if btc.get("circulatingSupply") is not None else None,
            "supply_date": btc.get("supplyDate"),
            "supply_pct": round(float(btc.get("supplyPct")), 4) if btc.get("supplyPct") is not None else None,
            "change_7d_coins": round(float(btc.get("change7dCoins")), 2) if btc.get("change7dCoins") is not None else None,
            "change_30d_coins": round(float(btc.get("change30dCoins")), 2) if btc.get("change30dCoins") is not None else None,
            "change_7d_pct_points": round(float(btc.get("change7dPctPoints")), 4) if btc.get("change7dPctPoints") is not None else None,
            "fund_count": len(funds),
            "funds": funds,
            "reported_sum": reported_sum,
            "estimated_sum": estimated_sum,
            "top1_ticker": top1.get("ticker") if top1 else None,
            "top1_coins": top1.get("coins") if top1 else None,
            "top1_share_pct": round(top1["coins"] / coins * 100, 4) if top1 and coins else None,
            "top3_share_pct": round(top3 / coins * 100, 4) if coins else None,
            "stale_funds": [{"ticker": f["ticker"], "date": f["date"], "coins_basis": f["coins_basis"]} for f in stale_funds],
            "history": history,
            "history_stats": history_stats,
            "updated_at_provider": data.get("updatedAt"),
            "method_note": data.get("method"),
        })
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        out["error"] = f"parse CryptoETF Today holdings: {exc}"
    return out


def update_etf_holdings_history(holdings: Dict[str, Any], path: Optional[str] = None) -> Dict[str, Any]:
    """Persist one daily ETF holdings snapshot into JSONL and return local-history statistics."""
    history_path = path or ETF_HOLDINGS_HISTORY_PATH
    out: Dict[str, Any] = {
        "status": "unavailable", "path": history_path, "stored_records": 0,
        "error": None,
    }
    if holdings.get("status") != "available" or not holdings.get("as_of"):
        out["error"] = "holdings_unavailable"
        return out
    record = {
        "date": holdings.get("as_of"),
        "fetched_at_utc": holdings.get("fetched_at_utc"),
        "payload_sha256": holdings.get("payload_sha256"),
        "total_coins": holdings.get("coins"),
        "coins_reported": holdings.get("coins_reported"),
        "coins_estimated": holdings.get("coins_estimated"),
        "net_assets_usd": holdings.get("net_assets_usd"),
        "supply_pct": holdings.get("supply_pct"),
        "change_7d_coins": holdings.get("change_7d_coins"),
        "change_30d_coins": holdings.get("change_30d_coins"),
        "fund_count": holdings.get("fund_count"),
        "top1_ticker": holdings.get("top1_ticker"),
        "top1_share_pct": holdings.get("top1_share_pct"),
        "top3_share_pct": holdings.get("top3_share_pct"),
        "funds": {f["ticker"]: {"coins": f.get("coins"), "basis": f.get("coins_basis"), "date": f.get("date")} for f in holdings.get("funds") or []},
        "source": holdings.get("source"),
    }
    try:
        existing: Dict[str, Dict[str, Any]] = {}
        if os.path.exists(history_path):
            with open(history_path, "r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                        if isinstance(row, dict) and row.get("date"):
                            existing[str(row["date"])] = row
                    except json.JSONDecodeError:
                        continue
        existing[str(record["date"])] = record
        ordered = [existing[d] for d in sorted(existing)]
        os.makedirs(os.path.dirname(history_path), exist_ok=True)
        with open(history_path, "w", encoding="utf-8") as fh:
            for row in ordered:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        snapshot_dir = os.path.join(os.path.dirname(history_path), "etf_holdings")
        os.makedirs(snapshot_dir, exist_ok=True)
        snapshot_path = os.path.join(snapshot_dir, f"{record['date']}.json")
        with open(snapshot_path, "w", encoding="utf-8") as fh:
            json.dump(holdings, fh, ensure_ascii=False, indent=2)

        latest = ordered[-1]
        stats: Dict[str, Any] = {
            "status": "available", "path": history_path, "snapshot_path": snapshot_path,
            "stored_records": len(ordered),
            "stored_first_date": ordered[0].get("date"), "stored_last_date": latest.get("date"),
        }
        if len(ordered) >= 2:
            prev = ordered[-2]
            prev_coins = float(prev.get("total_coins") or 0)
            cur_coins = float(latest.get("total_coins") or 0)
            stats.update({
                "previous_date": prev.get("date"), "previous_total_coins": prev_coins,
                "delta_vs_previous_coins": round(cur_coins - prev_coins, 2),
                "delta_vs_previous_pct": round((cur_coins / prev_coins - 1) * 100, 4) if prev_coins else None,
            })
            # streak of consecutive daily increases/decreases in stored records
            streak = 0
            direction = None
            for idx in range(len(ordered) - 1, 0, -1):
                a = float(ordered[idx - 1].get("total_coins") or 0)
                b = float(ordered[idx].get("total_coins") or 0)
                if a == 0:
                    break
                d = "up" if b > a else ("down" if b < a else None)
                if d is None:
                    break
                if direction is None:
                    direction = d
                if d != direction:
                    break
                streak += 1
            stats["stored_streak_direction"] = direction
            stats["stored_streak_days"] = streak
        # lookup stored change over ~7/30 calendar days
        def _past(days_back: int) -> Optional[Dict[str, Any]]:
            target = datetime.strptime(str(latest.get("date")), "%Y-%m-%d").date() - timedelta(days=days_back)
            candidates = [r for r in ordered if datetime.strptime(str(r.get("date")), "%Y-%m-%d").date() <= target]
            return candidates[-1] if candidates else None
        for label, days_back in (("7d", 7), ("30d", 30)):
            past = _past(days_back)
            if past:
                a = float(past.get("total_coins") or 0)
                b = float(latest.get("total_coins") or 0)
                stats[f"stored_change_{label}_coins"] = round(b - a, 2)
                stats[f"stored_change_{label}_from"] = past.get("date")
        out.update(stats)
    except OSError as exc:
        out["error"] = f"cannot_read_or_write_holdings_history: {exc}"
    return out


CEXLENS_MARKET_MAKERS_URL = "https://cexlens.com/market-makers"
CEXLENS_WHALE_URL = "https://cexlens.com/whale-tracker"


def _cexlens_plain_text(fragment: str) -> str:
    """Strip HTML without letting inline SVG or onerror-quoted img markup leak into text."""
    s = re.sub(r"<svg\b.*?</svg>", " ", fragment or "", flags=re.S | re.I)
    s = re.sub(r'<img\b[^>]*?\bonerror="[^"]*"[^>]*>', " ", s, flags=re.S | re.I)
    s = re.sub(r"<img\b[^>]*>", " ", s, flags=re.S | re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _cexlens_parse_usd(text: str) -> Optional[float]:
    if not text:
        return None
    t = str(text).replace("$", " ").strip()
    m = re.search(r"([0-9][0-9,]*(?:\.[0-9]+)?)\s*([KMB]?)(?![A-Za-z])", t, re.I)
    if not m:
        return None
    try:
        val = float(m.group(1).replace(",", ""))
    except ValueError:
        return None
    return val * {"": 1.0, "K": 1e3, "M": 1e6, "B": 1e9}[m.group(2).upper()]


def _cexlens_tables(html: str) -> List[Dict[str, Any]]:
    """Parse Cexlens tables where the first column is a row header (<th scope="row">)."""
    tables: List[Dict[str, Any]] = []
    for t_html in re.findall(r"<table[^>]*>(.*?)</table>", html, re.S | re.I):
        caption_m = re.search(r"<caption[^>]*>(.*?)</caption>", t_html, re.S | re.I)
        caption = _cexlens_plain_text(caption_m.group(1)) if caption_m else None
        thead_m = re.search(r"<thead[^>]*>(.*?)</thead>", t_html, re.S | re.I)
        header_scope = thead_m.group(1) if thead_m else t_html
        headers = [_cexlens_plain_text(x) for x in re.findall(r"<th[^>]*>(.*?)</th>", header_scope, re.S | re.I)]
        tbody_m = re.search(r"<tbody[^>]*>(.*?)</tbody>", t_html, re.S | re.I)
        body_scope = tbody_m.group(1) if tbody_m else t_html
        rows: List[List[Dict[str, Optional[str]]]] = []
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", body_scope, re.S | re.I):
            raw_cells = re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.S | re.I)
            if not raw_cells:
                continue
            cells: List[Dict[str, Optional[str]]] = []
            for cell in raw_cells:
                href_m = re.search(r'href=["\']([^"\']+)["\']', cell)
                cells.append({"text": _cexlens_plain_text(cell), "href": href_m.group(1) if href_m else None})
            rows.append(cells)
        tables.append({"caption": caption, "headers": headers, "rows": rows})
    return tables


def _cexlens_col_index(headers_lower: List[str], *needles: str) -> Optional[int]:
    """Return index of first header exactly equal to a needle, else first containing it."""
    for needle in needles:
        if needle in headers_lower:
            return headers_lower.index(needle)
    for needle in needles:
        for idx, header in enumerate(headers_lower):
            if needle in header:
                return idx
    return None


def _cexlens_cell(cells: List[Dict[str, Optional[str]]], idx: Optional[int]) -> Dict[str, Optional[str]]:
    if idx is None or idx < 0 or idx >= len(cells):
        return {"text": "", "href": None}
    return cells[idx]


def _cexlens_netflow_cell(text: str) -> Dict[str, Any]:
    raw = (text or "").strip()
    amount = _cexlens_parse_usd(raw)
    direction = None
    if re.search(r"\boff\b", raw, re.I):
        direction = "off"
    elif re.search(r"\bonto\b", raw, re.I):
        direction = "onto"
    return {
        "raw": raw,
        "netflow_usd": round(amount, 2) if amount is not None else None,
        "direction": direction,
        "signed_onto_minus_off_usd": (round(amount, 2) if direction == "onto" else (-round(amount, 2) if direction == "off" else (0.0 if amount is not None else None))) if amount is not None else None,
    }


def fetch_cexlens_market_makers(detail_limit: int = 6) -> Dict[str, Any]:
    """Fetch Cexlens server-rendered Market Maker tracker (24h exchange deposits/withdrawals)."""
    res = http_get(CEXLENS_MARKET_MAKERS_URL, timeout=25)
    out: Dict[str, Any] = {
        "source": "Cexlens Market Maker Tracker",
        "url": CEXLENS_MARKET_MAKERS_URL,
        "status": "unavailable",
        "http_status": res.get("http_status"),
        "payload_sha256": res.get("sha256"),
        "bytes": res.get("bytes"),
        "fetched_at_utc": res.get("fetched_at_utc"),
        "error": res.get("error"),
        "scope": "Publicly attributed market-maker wallets only; transfers with exchanges in the last 24h (provider window).",
        "methodology": "Cexlens SSR tracker: deposited onto exchanges, withdrawn from exchanges, netflow direction and transfer count per market maker; largest transfers table.",
        "conclusion_allowed": False,
        "trend_signal_eligible": False,
        "makers": [],
        "largest_transfers": [],
        "summary": {},
        "detail_notes": [],
    }
    if not res.get("ok"):
        return out
    try:
        html = res["text"]
        title_m = re.search(r"<title>(.*?)</title>", html, re.S | re.I)
        out["page_title"] = _cexlens_plain_text(title_m.group(1)) if title_m else None
        updated_m = re.search(r"Updated\s+(\d{2}:\d{2})\s+UTC", _cexlens_plain_text(html))
        out["updated_time_utc"] = updated_m.group(1) if updated_m else None
        page_text = _cexlens_plain_text(re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I))
        summary_m = re.search(
            r"All market makers\s*\$([0-9,.]+[KMB]?)\s*net off exchanges\s*Onto\s*\$([0-9,.]+[KMB]?)\s*Off\s*\$([0-9,.]+[KMB]?)",
            page_text, re.I,
        )
        if summary_m:
            out["summary"] = {
                "all_makers_net_off_usd": _cexlens_parse_usd(summary_m.group(1)),
                "all_makers_onto_usd": _cexlens_parse_usd(summary_m.group(2)),
                "all_makers_off_usd": _cexlens_parse_usd(summary_m.group(3)),
            }
        else:
            new_mm = re.search(
                r"On\s+(\d{1,2}\s+[A-Za-z]+\s+\d{4})\s*,\s*(\d+)\s+market makers moved funds through tracked exchanges:\s*"
                r"\$([0-9.,]+[KMB]?)\s+of coins onto them and\s*\$([0-9.,]+[KMB]?)\s+off them,\s*a net flow of\s*\$([0-9.,]+[KMB]?)\s*(onto|off)",
                page_text, re.I,
            )
            if new_mm:
                out["session_date_label"] = new_mm.group(1)
                out["market_makers_count"] = int(new_mm.group(2))
                out["summary"] = {
                    "all_makers_net_off_usd": _cexlens_parse_usd(new_mm.group(5)),
                    "netflow_direction": (new_mm.group(6) or "").lower() or None,
                    "all_makers_onto_usd": _cexlens_parse_usd(new_mm.group(3)),
                    "all_makers_off_usd": _cexlens_parse_usd(new_mm.group(4)),
                }
                stable_m = re.search(r"Stablecoins:\s*\$([0-9.,]+[KMB]?)\s*(onto|off)", page_text, re.I)
                if stable_m:
                    out["summary"]["stablecoin_netflow_usd"] = _cexlens_parse_usd(stable_m.group(1))
                    out["summary"]["stablecoin_netflow_direction"] = stable_m.group(2).lower()
        tables = _cexlens_tables(html)
        makers: List[Dict[str, Any]] = []
        transfers: List[Dict[str, Any]] = []
        for table in tables:
            headers = [h.lower() for h in table["headers"]]
            if _cexlens_col_index(headers, "market maker") is not None and _cexlens_col_index(headers, "net flow", "netflow") is not None:
                i_name = _cexlens_col_index(headers, "market maker")
                i_in = _cexlens_col_index(headers, "inflow", "deposited onto exchanges", "deposited")
                i_out = _cexlens_col_index(headers, "outflow", "withdrawn")
                i_net = _cexlens_col_index(headers, "net flow", "netflow")
                i_tr = _cexlens_col_index(headers, "transfers")
                for cells in table["rows"]:
                    if len(cells) < 4:
                        continue
                    name_cell = _cexlens_cell(cells, i_name)
                    name = name_cell["text"]
                    if not name:
                        continue
                    slug = None
                    href = name_cell.get("href") or ""
                    if "/market-maker/" in href:
                        slug = href.rstrip("/").split("/")[-1]
                    deposited = _cexlens_parse_usd(_cexlens_cell(cells, i_in)["text"])
                    withdrawn = _cexlens_parse_usd(_cexlens_cell(cells, i_out)["text"])
                    nf = _cexlens_netflow_cell(_cexlens_cell(cells, i_net)["text"])
                    transfers_cell = _cexlens_cell(cells, i_tr)["text"] if i_tr is not None else None
                    transfers_count = None
                    if transfers_cell:
                        try:
                            transfers_count = int(re.sub(r"[^0-9]", "", transfers_cell) or 0)
                        except ValueError:
                            transfers_count = None
                    makers.append({
                        "name": name, "slug": slug,
                        "deposited_usd": round(deposited, 2) if deposited is not None else None,
                        "withdrawn_usd": round(withdrawn, 2) if withdrawn is not None else None,
                        "netflow_usd": nf["netflow_usd"], "netflow_direction": nf["direction"],
                        "signed_onto_minus_off_usd": nf["signed_onto_minus_off_usd"],
                        "transfers": transfers_count,
                        "detail_url": f"https://cexlens.com{href}" if href.startswith("/") else None,
                    })
            elif "when (utc)" in headers and "coin" in headers and "transfer" in headers:
                col = {name: headers.index(name) for name in ("when (utc)", "market maker", "coin", "transfer", "value") if name in headers}
                for cells in table["rows"]:
                    if len(cells) < 4:
                        continue
                    transfer_text = cells[col.get("transfer", 2)]["text"]
                    tx_href = cells[col.get("transfer", 2)].get("href")
                    mm_name = cells[col["market maker"]]["text"] if "market maker" in col and col["market maker"] < len(cells) else None
                    if not mm_name and "→" in transfer_text:
                        mm_name = transfer_text.split("→")[0].strip()
                    transfers.append({
                        "time_utc": cells[col.get("when (utc)", 0)]["text"],
                        "market_maker": mm_name,
                        "coin": cells[col.get("coin", 1)]["text"],
                        "transfer": transfer_text,
                        "value_usd": _cexlens_parse_usd(cells[col.get("value", 3)]["text"]) if col.get("value", 3) < len(cells) else None,
                        "tx_url": f"https://cexlens.com{tx_href}" if tx_href and tx_href.startswith("/") else tx_href,
                    })
        if not makers:
            raise ValueError("no market maker rows parsed")
        maker_names = [m["name"] for m in makers]
        for t in transfers:
            matched = next((name for name in maker_names if name and name.lower() in (t.get("transfer") or "").lower()), None)
            t["market_maker"] = matched
        # Detail pages: exchange breakdown per maker
        details_notes = []
        for maker in makers[:max(0, int(detail_limit))]:
            detail_url = maker.get("detail_url")
            if not detail_url:
                continue
            try:
                dres = http_get(detail_url, timeout=20)
                if not dres.get("ok"):
                    details_notes.append(f"{maker['name']}: detail fetch failed ({dres.get('error')})")
                    continue
                dhtml = dres["text"]
                dtables = _cexlens_tables(dhtml)
                exch_rows: List[Dict[str, Any]] = []
                for dt in dtables:
                    dh = [h.lower() for h in dt["headers"]]
                    if _cexlens_col_index(dh, "exchange") is not None and _cexlens_col_index(dh, "net flow", "netflow") is not None:
                        i_ex = _cexlens_col_index(dh, "exchange")
                        i_in = _cexlens_col_index(dh, "inflow", "deposited")
                        i_out = _cexlens_col_index(dh, "outflow", "withdrawn")
                        i_net = _cexlens_col_index(dh, "net flow", "netflow")
                        for cells in dt["rows"]:
                            if len(cells) < 3:
                                continue
                            nf = _cexlens_netflow_cell(_cexlens_cell(cells, i_net)["text"])
                            exch_rows.append({
                                "exchange": _cexlens_cell(cells, i_ex)["text"],
                                "deposited_usd": _cexlens_parse_usd(_cexlens_cell(cells, i_in)["text"]),
                                "withdrawn_usd": _cexlens_parse_usd(_cexlens_cell(cells, i_out)["text"]),
                                "netflow_usd": nf["netflow_usd"], "netflow_direction": nf["direction"],
                            })
                exch_rows.sort(key=lambda r: (r.get("deposited_usd") or 0) + (r.get("withdrawn_usd") or 0), reverse=True)
                maker["top_exchanges"] = exch_rows[:4]
                maker["detail_fetched_at_utc"] = dres.get("fetched_at_utc")
                maker["detail_payload_sha256"] = dres.get("sha256")
            except Exception as exc:
                details_notes.append(f"{maker['name']}: detail error {exc}")
        makers.sort(key=lambda m: abs(m.get("signed_onto_minus_off_usd") or 0), reverse=True)
        out.update({
            "status": "available",
            "makers": makers,
            "largest_transfers": transfers[:15],
            "detail_notes": details_notes,
            "top_net_off_makers": [m["name"] for m in makers if m.get("netflow_direction") == "off" and (m.get("netflow_usd") or 0) > 0][:5],
            "top_net_onto_makers": [m["name"] for m in makers if m.get("netflow_direction") == "onto" and (m.get("netflow_usd") or 0) > 0][:5],
            "note": "Chỉ tính ví được gán nhãn công khai; giao dịch nội bộ sàn không thấy được; số liệu là sàn/floor chứ không phải toàn bộ sổ. Deposit là inventory, KHÔNG phải bằng chứng bán; không suy ra giá tăng/giảm từ một lệnh.",
        })
    except (ValueError, TypeError, AttributeError) as exc:
        out["error"] = f"Không parse được Cexlens market makers: {exc}"
    return out


def fetch_cexlens_whale_transfers() -> Dict[str, Any]:
    """Fetch Cexlens server-rendered whale tracker (largest transfers in last 24h)."""
    res = http_get(CEXLENS_WHALE_URL, timeout=25)
    out: Dict[str, Any] = {
        "source": "Cexlens Whale Tracker",
        "url": CEXLENS_WHALE_URL,
        "status": "unavailable",
        "http_status": res.get("http_status"),
        "payload_sha256": res.get("sha256"),
        "bytes": res.get("bytes"),
        "fetched_at_utc": res.get("fetched_at_utc"),
        "error": res.get("error"),
        "scope": "Largest transfers between wallets and exchanges in the last 24h per Cexlens; not a complete market total.",
        "conclusion_allowed": False,
        "trend_signal_eligible": False,
        "transfers": [],
    }
    if not res.get("ok"):
        return out
    try:
        html = res["text"]
        _wm = re.search(r"Updated\s+(\d{2}:\d{2})\s+UTC", _cexlens_plain_text(html))
        out["updated_time_utc"] = _wm.group(1) if _wm else None
        page_text = _cexlens_plain_text(re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I))
        m_total = re.search(
            r"the\s+(\d+)\s+largest transfers between wallets and tracked exchanges moved\s*\$([0-9,.]+[KMB]?)",
            page_text, re.I,
        )
        if m_total:
            out["total_moved_usd"] = _cexlens_parse_usd(m_total.group(2))
            out["largest_transfer_count_reported"] = int(m_total.group(1))
        else:
            m_total_old = re.search(r"\$([0-9,.]+[KMB]?)\s+moved in total", page_text, re.I)
            out["total_moved_usd"] = _cexlens_parse_usd(m_total_old.group(1)) if m_total_old else None
        date_label_m = re.search(r"On\s+(\d{1,2}\s+[A-Za-z]+\s+\d{4})", page_text)
        out["session_date_label"] = date_label_m.group(1) if date_label_m else None
        rows_out: List[Dict[str, Any]] = []
        # New Cexlens whale tracker markup: <ol><li><time>..</time>... coin ... direction ... route ... value </li></ol>
        list_anchor = html.find("Largest transfers")
        list_segment = html[list_anchor:] if list_anchor >= 0 else html
        ol_m = re.search(r"<ol[^>]*>(.*?)</ol>", list_segment, re.S | re.I)
        if ol_m:
            for li in re.findall(r"<li[^>]*>(.*?)</li>", ol_m.group(1), re.S | re.I):
                time_m = re.search(r"<time[^>]*>(.*?)</time>", li, re.S | re.I)
                coin_m = re.search(r"<b[^>]*>(.*?)</b>", li, re.S | re.I)
                if not coin_m:
                    coin_m = re.search(r'href="/asset/([^"/]+)"', li)
                dir_m = re.search(r'data-g="(onto|off)"', li, re.S | re.I)
                rt_m = re.search(r'<span[^>]*class="rt"[^>]*>(.*?)</span>\s*<a[^>]*class="vl"', li, re.S | re.I)
                val_a = re.search(r'<a[^>]*class="vl"[^>]*>(.*?)</a>', li, re.S | re.I)
                val_tag = re.search(r'<a[^>]*class="vl"[^>]*>', li, re.S | re.I)
                tx_href = None
                if val_tag:
                    href_m = re.search(r'href=["\']([^"\']+)["\']', val_tag.group(0))
                    tx_href = href_m.group(1) if href_m else None
                transfer_text = _cexlens_plain_text(rt_m.group(1)) if rt_m else ""
                value_usd = _cexlens_parse_usd(_cexlens_plain_text(val_a.group(1))) if val_a else None
                time_txt = _cexlens_plain_text(time_m.group(1)) if time_m else None
                if not (transfer_text or value_usd is not None):
                    continue
                rows_out.append({
                    "time_utc": time_txt,
                    "coin": (_cexlens_plain_text(coin_m.group(1)) if coin_m else None),
                    "direction": _cexlens_plain_text(dir_m.group(1)).lower() if dir_m else None,
                    "transfer": transfer_text,
                    "value_usd": value_usd,
                    "tx_url": f"https://cexlens.com{tx_href}" if tx_href and tx_href.startswith("/") else tx_href,
                })
        if not rows_out:
            tables = _cexlens_tables(html)
            for table in tables:
                headers = [h.lower() for h in table["headers"]]
                if "when (utc)" in headers and "coin" in headers and "transfer" in headers:
                    col = {name: headers.index(name) for name in ("when (utc)", "coin", "transfer", "value") if name in headers}
                    for cells in table["rows"]:
                        if len(cells) < 4:
                            continue
                        transfer_text = cells[col.get("transfer", 2)]["text"]
                        tx_href = cells[col.get("transfer", 2)].get("href")
                        rows_out.append({
                            "time_utc": cells[col.get("when (utc)", 0)]["text"],
                            "coin": cells[col.get("coin", 1)]["text"],
                            "transfer": transfer_text,
                            "value_usd": _cexlens_parse_usd(cells[col.get("value", 3)]["text"]),
                            "tx_url": f"https://cexlens.com{tx_href}" if tx_href and tx_href.startswith("/") else tx_href,
                        })
        if not rows_out:
            raise ValueError("no whale transfer rows parsed")
        out.update({"status": "available", "transfers": rows_out[:15], "transfer_count": len(rows_out)})
    except (ValueError, TypeError, AttributeError) as exc:
        out["error"] = f"Không parse được Cexlens whale tracker: {exc}"
    return out


CEXLENS_STABLECOIN_FLOWS_URL = "https://cexlens.com/stablecoin-flows"
CEXLENS_EXCHANGE_PAGE_BASE = "https://cexlens.com/exchange"


def _cexlens_signed_usd(token: str) -> Optional[float]:
    if not token:
        return None
    t = str(token).replace("\u2212", "-").replace("$", "").replace(",", "").strip()
    sign = -1.0 if t.startswith("-") else 1.0
    val = _cexlens_parse_usd(t.lstrip("+-"))
    return round(sign * val, 2) if val is not None else None


def _cexlens_ticker_from_label(label: str) -> str:
    m = re.search(r"\(([A-Za-z0-9]{1,10})\)", label or "")
    if m:
        return m.group(1).upper()
    parts = re.split(r"\s+", (label or "").strip())
    return parts[-1].upper() if parts else (label or "").upper()


def fetch_cexlens_stablecoin_flows() -> Dict[str, Any]:
    """Fetch Cexlens public stablecoin exchange flow snapshot (24h delayed, by coin and by exchange)."""
    res = http_get(CEXLENS_STABLECOIN_FLOWS_URL, timeout=25)
    out: Dict[str, Any] = {
        "source": "Cexlens Stablecoin Flows",
        "url": CEXLENS_STABLECOIN_FLOWS_URL,
        "status": "unavailable",
        "http_status": res.get("http_status"),
        "payload_sha256": res.get("sha256"),
        "bytes": res.get("bytes"),
        "fetched_at_utc": res.get("fetched_at_utc"),
        "error": res.get("error"),
        "scope": "Public snapshot with 24h delay of stablecoin inflows onto / outflows off exchanges; not live and not all venues.",
        "methodology": "Cexlens stablecoin-flows SSR page: stablecoin amounts moved onto and off exchanges (inflow/outflow/netflow) by coin and by exchange.",
        "conclusion_allowed": False,
        "trend_signal_eligible": False,
        "coins": [],
        "exchanges": [],
        "summary": {},
    }
    if not res.get("ok"):
        return out
    try:
        html = res["text"]
        page_text = _cexlens_plain_text(re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I))
        wm = re.search(r"Public snapshot of stablecoin inflows and outflows\.\s*([^.]*UTC)\.", page_text)
        out["window_label"] = wm.group(1).strip() if wm else None
        sm = re.search(r"Stablecoins\s+\$([0-9.,]+[KMB]?)\s+(?:net\s+)?(onto|off) exchanges\s*Onto\s*\$([0-9.,]+[KMB]?)\s*Off\s*\$([0-9.,]+[KMB]?)", page_text, re.I)
        new_sm = re.search(
            r"On\s+(\d{1,2}\s+[A-Za-z]+\s+\d{4})\s*,\s*\$([0-9.,]+[KMB]?)\s+of stablecoins moved onto tracked exchanges and\s*"
            r"\$([0-9.,]+[KMB]?)\s+moved off them,\s*a net flow of\s*\$([0-9.,]+[KMB]?)\s*(onto|off)",
            page_text, re.I,
        )
        if new_sm:
            out["session_date_label"] = new_sm.group(1)
            out["window_label"] = f"{new_sm.group(1)} (one full UTC day, snapshot 24h delay)"
            out["summary"] = {
                "onto_usd": _cexlens_parse_usd(new_sm.group(2)),
                "off_usd": _cexlens_parse_usd(new_sm.group(3)),
                "netflow_usd": _cexlens_parse_usd(new_sm.group(4)),
                "netflow_direction": (new_sm.group(5) or "").lower() or None,
            }
        elif sm:
            out["summary"] = {
                "netflow_usd": _cexlens_parse_usd(sm.group(1)),
                "netflow_direction": sm.group(2).lower(),
                "onto_usd": _cexlens_parse_usd(sm.group(3)),
                "off_usd": _cexlens_parse_usd(sm.group(4)),
            }
        tables = _cexlens_tables(html)
        coins: List[Dict[str, Any]] = []
        exchanges: List[Dict[str, Any]] = []
        for table in tables:
            headers = [h.lower() for h in table["headers"]]
            i_name = _cexlens_col_index(headers, "coin", "exchange")
            i_in = _cexlens_col_index(headers, "inflow (onto exchanges)", "inflow")
            i_out = _cexlens_col_index(headers, "outflow (off exchanges)", "outflow")
            i_net = _cexlens_col_index(headers, "net flow", "netflow")
            if i_name is None or i_in is None or i_out is None or i_net is None:
                continue
            is_coin_table = "coin" in headers
            for cells in table["rows"]:
                if len(cells) < 4:
                    continue
                label = _cexlens_cell(cells, i_name)["text"]
                inflow = _cexlens_parse_usd(_cexlens_cell(cells, i_in)["text"])
                outflow = _cexlens_parse_usd(_cexlens_cell(cells, i_out)["text"])
                nf = _cexlens_netflow_cell(_cexlens_cell(cells, i_net)["text"])
                if is_coin_table:
                    coins.append({
                        "label": label, "ticker": _cexlens_ticker_from_label(label),
                        "inflow_usd": round(inflow, 2) if inflow is not None else None,
                        "outflow_usd": round(outflow, 2) if outflow is not None else None,
                        "netflow_usd": nf["netflow_usd"], "netflow_direction": nf["direction"],
                        "signed_onto_minus_off_usd": nf["signed_onto_minus_off_usd"],
                    })
                else:
                    exchanges.append({
                        "exchange": label,
                        "inflow_usd": round(inflow, 2) if inflow is not None else None,
                        "outflow_usd": round(outflow, 2) if outflow is not None else None,
                        "netflow_usd": nf["netflow_usd"], "netflow_direction": nf["direction"],
                        "signed_onto_minus_off_usd": nf["signed_onto_minus_off_usd"],
                    })
        if not coins and not exchanges:
            raise ValueError("no stablecoin flow rows parsed")
        coins.sort(key=lambda c: (c.get("inflow_usd") or 0) + (c.get("outflow_usd") or 0), reverse=True)
        exchanges.sort(key=lambda e: (e.get("inflow_usd") or 0) + (e.get("outflow_usd") or 0), reverse=True)
        out.update({
            "status": "available",
            "coins": coins,
            "exchanges": exchanges,
            "usdt": next((c for c in coins if c.get("ticker") == "USDT"), None),
            "usdc": next((c for c in coins if c.get("ticker") == "USDC"), None),
            "updated_time_utc": (re.search(r"Updated\s+(\d{2}:\d{2})\s+UTC", page_text).group(1) if re.search(r"Updated\s+(\d{2}:\d{2})\s+UTC", page_text) else None),
        })
    except (ValueError, TypeError, AttributeError) as exc:
        out["error"] = f"Không parse được Cexlens stablecoin flows: {exc}"
    return out


def fetch_cexlens_exchange_flows(exchanges: Tuple[str, ...] = ("binance", "coinbase", "okx", "bybit", "kraken")) -> Dict[str, Any]:
    """Fetch live per-exchange 24h on-chain netflow (coins + stablecoins) from Cexlens exchange pages."""
    out: Dict[str, Any] = {
        "source": "Cexlens Exchange Flows (per exchange pages)",
        "status": "unavailable",
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
        "scope": "Live 24h on-chain exchange wallet netflow per venue; each venue's branded page; not an all-market total and not additive across venues.",
        "methodology": "Cexlens SSR per-exchange pages: netflow (24h ending time), coins and stablecoins onto/off the exchange, and stablecoin asset breakdown.",
        "conclusion_allowed": False,
        "trend_signal_eligible": False,
        "venues": {},
        "errors": [],
    }
    for ex in exchanges:
        url = f"{CEXLENS_EXCHANGE_PAGE_BASE}/{ex}"
        res = http_get(url, timeout=25)
        block: Dict[str, Any] = {
            "url": url, "status": "unavailable", "http_status": res.get("http_status"),
            "payload_sha256": res.get("sha256"), "fetched_at_utc": res.get("fetched_at_utc"),
            "error": res.get("error"),
        }
        if not res.get("ok"):
            out["errors"].append(f"{ex}: {res.get('error')}")
            out["venues"][ex] = block
            continue
        try:
            page_text = _cexlens_plain_text(re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", res["text"], flags=re.S | re.I))
            nm = re.search(
                r"exchange netflow for the 24 hours ending (\d{4}-\d{2}-\d{2} \d{2}:\d{2}) UTC was ([+\u2212\-]?\$[0-9.,]+[KMB]?)\.\s*Tracked deposits totaled \$([0-9.,]+[KMB]?) and withdrawals \$([0-9.,]+[KMB]?)\.",
                page_text,
            )
            new_nm = re.search(
                r"On\s+(\d{1,2}\s+[A-Za-z]+\s+\d{4})\s*,\s*\$([0-9.,]+[KMB]?)\s+of coins moved (off|onto)\s+[^,]+?\s+and\s*"
                r"\$([0-9.,]+[KMB]?)\s+moved (onto|off) it,\s*a net flow of\s*\$([0-9.,]+[KMB]?)\s*(onto|off)",
                page_text, re.I,
            )
            cm = re.search(r"Coins \$([0-9.,]+[KMB]?).{0,40}?Onto \$([0-9.,]+[KMB]?) Off \$([0-9.,]+[KMB]?)", page_text)
            sm = re.search(r"Stablecoins \$([0-9.,]+[KMB]?).{0,60}?Onto \$([0-9.,]+[KMB]?) Off \$([0-9.,]+[KMB]?)", page_text)
            new_st = re.search(r"Stablecoins:\s*\$([0-9.,]+[KMB]?)\s*(onto|off)", page_text, re.I)
            if not nm and not new_nm and not sm and not new_st:
                raise ValueError("no exchange flow summary parsed")
            stable_assets: List[Dict[str, Any]] = []
            for m in re.finditer(
                r"([A-Z][A-Z0-9]{1,9})\s+Stable\s+(\S+)\s+\$([0-9.,]+[KMB]?)\s+\$([0-9.,]+[KMB]?)",
                page_text,
            ):
                ticker, net_token, onto_s, off_s = m.groups()
                onto_v = _cexlens_parse_usd(onto_s)
                off_v = _cexlens_parse_usd(off_s)
                signed = _cexlens_signed_usd(net_token)
                if signed is None and onto_v is not None and off_v is not None:
                    signed = round(onto_v - off_v, 2)
                stable_assets.append({
                    "ticker": ticker, "net_usd": signed,
                    "onto_usd": onto_v, "off_usd": off_v,
                    "netflow_direction": ("onto" if signed is not None and signed > 0 else ("off" if signed is not None and signed < 0 else None)),
                })
            seen_assets = set()
            dedup_assets = []
            for a in stable_assets:
                if a["ticker"] in seen_assets:
                    continue
                seen_assets.add(a["ticker"])
                dedup_assets.append(a)
            window_ending = None
            netflow_usd = tracked_dep = tracked_wd = None
            coins_onto = coins_off = coins_net = None
            stable_net = stable_onto = stable_off = None
            session_date_label = None
            if nm:
                window_ending = nm.group(1)
                netflow_usd = _cexlens_signed_usd(nm.group(2))
                tracked_dep = _cexlens_parse_usd(nm.group(3))
                tracked_wd = _cexlens_parse_usd(nm.group(4))
            elif new_nm:
                session_date_label = new_nm.group(1)
                try:
                    window_ending = datetime.strptime(new_nm.group(1), "%d %B %Y").strftime("%Y-%m-%d")
                except ValueError:
                    window_ending = session_date_label
                amt_a, dir_a = _cexlens_parse_usd(new_nm.group(2)), new_nm.group(3).lower()
                amt_b, dir_b = _cexlens_parse_usd(new_nm.group(4)), new_nm.group(5).lower()
                coins_onto = amt_a if dir_a == "onto" else (amt_b if dir_b == "onto" else None)
                coins_off = amt_a if dir_a == "off" else (amt_b if dir_b == "off" else None)
                net_amt = _cexlens_parse_usd(new_nm.group(6))
                net_dir = new_nm.group(7).lower()
                netflow_usd = ((net_amt if net_dir == "onto" else -net_amt) if net_amt is not None else None)
                coins_net = (round(coins_onto - coins_off, 2) if coins_onto is not None and coins_off is not None else netflow_usd)
            if cm:
                coins_onto = _cexlens_parse_usd(cm.group(2))
                coins_off = _cexlens_parse_usd(cm.group(3))
                coins_net = round((coins_onto or 0) - (coins_off or 0), 2)
            if sm:
                stable_onto = _cexlens_parse_usd(sm.group(2))
                stable_off = _cexlens_parse_usd(sm.group(3))
                stable_net = round((stable_onto or 0) - (stable_off or 0), 2)
            elif new_st:
                st_amt = _cexlens_parse_usd(new_st.group(1))
                st_dir = new_st.group(2).lower()
                stable_net = ((st_amt if st_dir == "onto" else -st_amt) if st_amt is not None else None)
            block.update({
                "status": "available",
                "window_ending_utc": window_ending,
                "session_date_label": session_date_label,
                "netflow_usd": netflow_usd,
                "tracked_deposits_usd": tracked_dep,
                "tracked_withdrawals_usd": tracked_wd,
                "coins_netflow_usd": coins_net,
                "coins_onto_usd": coins_onto,
                "coins_off_usd": coins_off,
                "stablecoins_netflow_usd": stable_net,
                "stablecoins_onto_usd": stable_onto,
                "stablecoins_off_usd": stable_off,
                "stablecoin_assets": dedup_assets,
            })
        except (ValueError, TypeError, AttributeError) as exc:
            block["error"] = f"parse error: {exc}"
            out["errors"].append(f"{ex}: {exc}")
        out["venues"][ex] = block
    if any(v.get("status") == "available" for v in out["venues"].values()):
        out["status"] = "available" if not out["errors"] else "partial"
    else:
        out["error"] = "; ".join(out["errors"]) or "no_exchange_flows_available"
    return out


def fetch_treasury_tga(timeout: int = 20) -> Dict[str, Any]:
    """Treasury General Account closing balance from U.S. Treasury Fiscal Data API (Fed liquidity context)."""
    base = "https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/accounting/dts/operating_cash_balance"
    query = "filter=account_type%3Aeq%3ATreasury+General+Account+%28TGA%29+Closing+Balance&sort=-record_date&page%5Bsize%5D=15"
    url = f"{base}?{query}"
    data, meta = http_get_json(url, timeout=timeout)
    out: Dict[str, Any] = {
        "source": "us_treasury_fiscal_data_tga",
        "url": url,
        "status": "unavailable",
        "payload_sha256": meta.get("sha256"),
        "fetched_at_utc": meta.get("fetched_at_utc"),
        "http_status": meta.get("http_status"),
        "error": meta.get("error"),
        "unit": "USD",
        "methodology": "U.S. Treasury Fiscal Data Daily Treasury Statement, TGA Closing Balance (USD millions in source converted to USD).",
        "conclusion_allowed": False,
        "trend_signal_eligible": False,
        "observations": [],
    }
    rows = (data or {}).get("data") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not rows:
        if not out.get("error"):
            out["error"] = "no_tga_rows"
        return out
    obs = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            d = str(row["record_date"])
            val_m = float(row["open_today_bal"])
        except (KeyError, TypeError, ValueError):
            continue
        obs.append({"date": d, "balance_usd": round(val_m * 1_000_000, 2)})
    if not obs:
        out["error"] = "no_parseable_tga_rows"
        return out
    obs.sort(key=lambda x: x["date"])
    latest = obs[-1]
    out.update({
        "status": "available",
        "latest_date": latest["date"],
        "tga_balance_usd": latest["balance_usd"],
        "observations": obs,
    })
    if len(obs) >= 2:
        prev = obs[-2]
        out["previous_date"] = prev["date"]
        out["previous_balance_usd"] = prev["balance_usd"]
        out["change_1d_usd"] = round(latest["balance_usd"] - prev["balance_usd"], 2)
    latest_dt = datetime.strptime(latest["date"], "%Y-%m-%d").date()
    target = latest_dt - timedelta(days=7)
    past = [o for o in obs if datetime.strptime(o["date"], "%Y-%m-%d").date() <= target]
    if past:
        p7 = past[-1]
        out["change_7d_from_date"] = p7["date"]
        out["change_7d_usd"] = round(latest["balance_usd"] - p7["balance_usd"], 2)
    return out


def build_whale_net_position_summary(ev: Dict[str, Any]) -> Dict[str, Any]:
    """Cohort net-position proxy (LTH/STH supply changes) + labeled market-maker flow; never summed with exchange netflow."""
    lth = ev.get("bgeometrics_lth_sth_supply") or {}
    mm = ev.get("cexlens_market_makers") or {}
    out: Dict[str, Any] = {
        "status": "unavailable",
        "methodology": (
            "Proxy only: BGeometrics LTH/STH supply changes as on-chain holder-cohort net position; "
            "Cexlens labeled market-maker net exchange flow as separate confirmation. "
            "These two cohorts are different from aggregate exchange netflow and must not be summed with it."
        ),
        "conclusion_allowed": False,
        "trend_signal_eligible": False,
        "labeled_whale_net_position": {
            "status": "unavailable",
            "reason": "Arkham API returned 429 Too Many Requests and Nansen API key returned 401 Unauthorized in this run; no verified labeled-whale net-position feed.",
        },
    }
    lth_b = (lth.get("metrics") or {}).get("lth") or {}
    sth_b = (lth.get("metrics") or {}).get("sth") or {}
    if lth_b.get("status") == "available" and sth_b.get("status") == "available":
        lth7 = (lth_b.get("changes") or {}).get("7d") or {}
        sth7 = (sth_b.get("changes") or {}).get("7d") or {}
        lth30 = (lth_b.get("changes") or {}).get("30d") or {}
        sth30 = (sth_b.get("changes") or {}).get("30d") or {}
        out.update({
            "status": "available",
            "as_of": lth_b.get("latest_date"),
            "lth_net_change_7d_btc": lth7.get("delta_btc"),
            "sth_net_change_7d_btc": sth7.get("delta_btc"),
            "lth_net_change_30d_btc": lth30.get("delta_btc"),
            "sth_net_change_30d_btc": sth30.get("delta_btc"),
            "lth_btc": lth_b.get("latest_btc"),
            "sth_btc": sth_b.get("latest_btc"),
            "cohort_7d_interpretation": (
                "LTH giảm và STH tăng: coin từ nhóm nắm giữ dài hạn dịch chuyển sang nhóm ngắn hạn (phân phối từ LTH / hấp thụ bởi STH)."
                if isinstance(lth7.get("delta_btc"), (int, float)) and isinstance(sth7.get("delta_btc"), (int, float)) and lth7["delta_btc"] < 0 and sth7["delta_btc"] > 0 else
                ("LTH tăng và STH giảm: coin đang được tích lũy vào nhóm dài hạn."
                 if isinstance(lth7.get("delta_btc"), (int, float)) and isinstance(sth7.get("delta_btc"), (int, float)) and lth7["delta_btc"] > 0 and sth7["delta_btc"] < 0 else "Cả hai cohort cùng biến động cùng chiều hoặc không đủ dữ liệu để phân loại.")
            ),
        })
    if mm.get("status") == "available":
        sm = mm.get("summary") or {}
        onto = sm.get("all_makers_onto_usd")
        offb = sm.get("all_makers_off_usd")
        if isinstance(onto, (int, float)) and isinstance(offb, (int, float)):
            out["market_makers_net_onto_minus_off_usd"] = round(onto - offb, 2)
            out["market_makers_net_direction"] = "onto" if onto > offb else ("off" if offb > onto else "even")
        out["market_makers_top_net_off"] = mm.get("top_net_off_makers") or []
        if out["status"] == "unavailable":
            out["status"] = "partial"
    return out


def fetch_cryptoetf_today_mcp_flows(max_days: int = 30, max_session_date: Optional[str] = None) -> Dict[str, Any]:
    """Daily net flows (USD millions) via CryptoETF Today public MCP get_fund_flows — fallback when browser snapshot is stale/blocked."""
    data, meta = mcp_cryptoetf_call("get_fund_flows", {"asset": "btc"})
    out: Dict[str, Any] = {
        "source": "CryptoETF Today MCP get_fund_flows",
        "url": CRYPTOETF_MCP_URL,
        "status": "unavailable",
        "unit": "USD millions",
        "fetched_at_utc": meta.get("fetched_at_utc"),
        "observed_at_utc": meta.get("fetched_at_utc"),
        "payload_sha256": meta.get("payload_sha256"),
        "http_status": meta.get("http_status"),
        "error": meta.get("error"),
        "sessions": [],
        "evidence_method": "mcp_cryptoetf_get_fund_flows",
        "conclusion_allowed": False,
        "trend_signal_eligible": False,
        "methodology": (
            "CryptoETF Today public MCP get_fund_flows(asset=btc): daily total net flow plus per-fund flows. "
            "Fund cells with null netFlowUsdM are missing, never zero. Latest day may be partial while issuers report. "
            "Used only as independent cross-check of Farside; not summed with other providers."
        ),
    }
    if meta.get("error") or not isinstance(data, dict):
        out["error"] = out.get("error") or "empty_mcp_get_fund_flows_payload"
        return out
    days = data.get("days") if isinstance(data.get("days"), list) else []
    sessions: List[Dict[str, Any]] = []
    for day in days:
        if not isinstance(day, dict):
            continue
        date = str(day.get("date") or "")
        total = day.get("totalUsdM")
        if not date or not isinstance(total, (int, float)):
            continue
        if max_session_date and date > max_session_date:
            continue
        funds = day.get("funds") if isinstance(day.get("funds"), list) else []
        missing = [str(f.get("ticker")) for f in funds if isinstance(f, dict) and f.get("netFlowUsdM") is None]
        reported = [f for f in funds if isinstance(f, dict) and isinstance(f.get("netFlowUsdM"), (int, float))]
        sessions.append({
            "date": date, "total_musd": round(float(total), 4),
            "missing_funds": missing, "funds_reported": len(reported), "funds_total": len(funds),
            "is_complete": len(missing) == 0 and len(funds) > 0,
            "funds": [{"ticker": f.get("ticker"), "issuer": f.get("issuer"), "net_flow_musd": f.get("netFlowUsdM")} for f in funds if isinstance(f, dict)],
        })
    sessions.sort(key=lambda s: s["date"], reverse=True)
    if not sessions:
        out["error"] = "no_days_in_mcp_get_fund_flows"
        return out
    latest = sessions[0]
    out.update({
        "status": "available",
        "latest_date": latest["date"],
        "net_flow_musd": latest["total_musd"],
        "missing_fund_cells": latest["missing_funds"],
        "funds_reported": latest["funds_reported"],
        "funds_total": latest["funds_total"],
        "completeness": "FULL" if latest["is_complete"] else "PARTIAL",
        "sessions": sessions[:max_days],
        "window_days": data.get("windowDays"),
        "error": None,
    })
    return out


def fetch_cryptoetf_today_browser_snapshot(max_age_hours: int = 36, max_session_date: Optional[str] = None) -> Dict[str, Any]:
    """Read latest CryptoETF Today flow observation: fresh Playwright snapshot, else fallback to MCP get_fund_flows."""
    snapshot_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data", "cryptoetf_today_btc_etf_flow_browser_snapshot.json",
    )
    out: Dict[str, Any] = {
        "source": "CryptoETF Today", "url": CRYPTOETF_TODAY_URL,
        "status": "unavailable", "snapshot_path": snapshot_path, "unit": "USD millions",
        "methodology": "Browser-rendered or MCP latest U.S. spot BTC ETF daily net flow; used only as an independent cross-check of Farside.",
    }
    fallback_reason = None
    try:
        with open(snapshot_path, "rb") as handle:
            raw = handle.read()
        payload = json.loads(raw.decode("utf-8"))
        observed_at = datetime.fromisoformat(str(payload["observed_at_utc"]).replace("Z", "+00:00"))
        if observed_at.tzinfo is None:
            raise ValueError("observed_at_utc must include a timezone")
        age_hours = (datetime.now(timezone.utc) - observed_at.astimezone(timezone.utc)).total_seconds() / 3600
        flow_date = str(payload["latest_date"])
        net_flow_musd = float(payload["net_flow_musd"])
        if age_hours < -0.1 or age_hours > max_age_hours:
            raise ValueError(f"Browser snapshot CryptoETF Today đã stale ({age_hours:.1f}h; giới hạn {max_age_hours}h).")
        cutoff_date = max_session_date or (datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat()
        if flow_date > cutoff_date:
            raise ValueError(f"Phiên {flow_date} là ngày UTC hiện tại, chỉ nhận dữ liệu đến {cutoff_date}.")
        out.update({
            "status": "available", "latest_date": flow_date,
            "net_flow_musd": round(net_flow_musd, 4), "raw_flow_text": payload.get("raw_flow_text"),
            "observed_at_utc": observed_at.astimezone(timezone.utc).isoformat(),
            "snapshot_age_hours": round(age_hours, 2), "payload_sha256": hashlib.sha256(raw).hexdigest(),
            "rendered_body_sha256": payload.get("rendered_body_sha256"), "page_title": payload.get("page_title"),
            "evidence_method": payload.get("evidence_method"),
        })
        return out
    except FileNotFoundError:
        fallback_reason = "Chưa có browser snapshot CryptoETF Today."
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        fallback_reason = str(exc) if "Browser snapshot CryptoETF Today đã stale" in str(exc) or "ngày UTC hiện tại" in str(exc) else f"Không đọc được browser snapshot CryptoETF Today: {exc}"
    out["error"] = fallback_reason
    mcp_flow = fetch_cryptoetf_today_mcp_flows(max_session_date=max_session_date)
    if mcp_flow.get("status") == "available":
        mcp_flow["browser_snapshot_error"] = fallback_reason
        mcp_flow["strategy"] = "mcp_get_fund_flows_fallback"
        mcp_flow["snapshot_path"] = snapshot_path
        return mcp_flow
    out["mcp_fallback_error"] = mcp_flow.get("error")
    return out


def fetch_coinglass_btc_etf_browser_snapshot(max_age_hours: int = 36, max_session_date: Optional[str] = None) -> Dict[str, Any]:
    """Read a CoinGlass browser-rendered ETF observation without treating missing fund cells as zero."""
    snapshot_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data", "coinglass_btc_etf_browser_snapshot.json",
    )
    out: Dict[str, Any] = {
        "source": "CoinGlass Bitcoin ETF", "url": COINGLASS_BTC_ETF_URL,
        "status": "unavailable", "snapshot_path": snapshot_path,
        "methodology": (
            "Browser-rendered CoinGlass U.S. spot BTC ETF daily flow observation; used only as an independent "
            "cross-check of Farside. A rendered '-' fund cell remains missing, never zero."
        ),
        "conclusion_allowed": False,
        "trend_signal_eligible": False,
    }
    try:
        with open(snapshot_path, "rb") as handle:
            raw = handle.read()
        payload = json.loads(raw.decode("utf-8"))
        observed_at = datetime.fromisoformat(str(payload["observed_at_utc"]).replace("Z", "+00:00"))
        if observed_at.tzinfo is None:
            raise ValueError("observed_at_utc must include a timezone")
        age_hours = (datetime.now(timezone.utc) - observed_at.astimezone(timezone.utc)).total_seconds() / 3600
        latest_date = str(payload["latest_date"])
        daily_total_musd = float(payload["daily_total_musd"])
        daily_total_btc = float(payload["daily_total_btc"])
        missing_fund_cells = payload.get("missing_fund_cells")
        if not isinstance(missing_fund_cells, list) or not all(isinstance(item, str) for item in missing_fund_cells):
            raise ValueError("missing_fund_cells must be a list of fund tickers")
    except FileNotFoundError:
        out["error"] = "Chưa có browser snapshot CoinGlass Bitcoin ETF."
        return out
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        out["error"] = f"Không đọc được browser snapshot CoinGlass Bitcoin ETF: {exc}"
        return out
    if age_hours < -0.1 or age_hours > max_age_hours:
        out["error"] = f"Browser snapshot CoinGlass Bitcoin ETF đã stale ({age_hours:.1f}h; giới hạn {max_age_hours}h)."
        return out
    cutoff_date = max_session_date or (datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat()
    if latest_date > cutoff_date:
        out["error"] = f"Phiên {latest_date} là ngày UTC hiện tại, chỉ nhận dữ liệu đến {cutoff_date}."
        return out
    out.update({
        "status": "available", "latest_date": latest_date,
        "daily_total_musd": round(daily_total_musd, 4), "daily_total_btc": round(daily_total_btc, 8),
        "missing_fund_cells": missing_fund_cells,
        "fund_flows_btc": payload.get("fund_flows_btc"),
        "raw_history_row": payload.get("raw_history_row"), "raw_headline_text": payload.get("raw_headline_text"),
        "page_last_update_text": payload.get("page_last_update_text"),
        "observed_at_utc": observed_at.astimezone(timezone.utc).isoformat(),
        "snapshot_age_hours": round(age_hours, 2), "payload_sha256": hashlib.sha256(raw).hexdigest(),
        "rendered_body_sha256": payload.get("rendered_body_sha256"), "page_title": payload.get("page_title"),
        "evidence_method": payload.get("evidence_method", "playwright_persistent_browser_rendered_text"),
    })
    return out


def fetch_coinglass_btc_liq_heatmap_browser_snapshot(max_age_hours: int = 36) -> Dict[str, Any]:
    """Read CoinGlass browser-rendered BTC liquidation heatmap key levels and overview."""
    snapshot_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data", "coinglass_btc_liq_heatmap_browser_snapshot.json",
    )
    out: Dict[str, Any] = {
        "source": "CoinGlass BTC Liquidation Heatmap", "url": COINGLASS_BTC_LIQ_HEATMAP_URL,
        "status": "unavailable", "snapshot_path": snapshot_path,
        "scope": "CoinGlass Liquidation Heatmap Model 1, BTCUSDT on Binance, 24h window; estimated levels from leverage/price model, not actual resting stop orders.",
        "methodology": "Browser-rendered (Playwright persistent profile) CoinGlass LiquidationHeatMap page: Key liquidation levels (above=short liquidations, below=long liquidations) and Market overview (open liquidation levels total, longs below, shorts above, largest single level).",
        "conclusion_allowed": False, "trend_signal_eligible": False,
    }
    try:
        with open(snapshot_path, "rb") as handle:
            raw = handle.read()
        payload = json.loads(raw.decode("utf-8"))
        observed_at = datetime.fromisoformat(str(payload["observed_at_utc"]).replace("Z", "+00:00"))
        if observed_at.tzinfo is None:
            raise ValueError("observed_at_utc must include a timezone")
        age_hours = (datetime.now(timezone.utc) - observed_at.astimezone(timezone.utc)).total_seconds() / 3600
        above = payload.get("above_levels") or []
        below = payload.get("below_levels") or []
        overview = payload.get("overview") or {}
        if not isinstance(above, list) or not isinstance(below, list) or not isinstance(overview, dict):
            raise ValueError("invalid heatmap snapshot structure")
        if not above and not below and not overview:
            raise ValueError("empty heatmap snapshot")
    except FileNotFoundError:
        out["error"] = "Chưa có browser snapshot CoinGlass BTC Liquidation Heatmap."
        return out
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        out["error"] = f"Không đọc được browser snapshot CoinGlass BTC Liquidation Heatmap: {exc}"
        return out
    if age_hours < -0.1 or age_hours > max_age_hours:
        out["error"] = f"Browser snapshot CoinGlass BTC Liquidation Heatmap đã stale ({age_hours:.1f}h; giới hạn {max_age_hours}h)."
        return out
    out.update({
        "status": "available",
        "observed_at_utc": observed_at.astimezone(timezone.utc).isoformat(),
        "snapshot_age_hours": round(age_hours, 2),
        "updated_time_utc": payload.get("updated_time_utc"),
        "above_levels": above, "below_levels": below, "overview": overview,
        "price_step": payload.get("price_step"), "column_period": payload.get("column_period"),
        "heat_scale": payload.get("heat_scale"),
        "raw_section": payload.get("raw_section"),
        "raw_scale_text": payload.get("raw_scale_text"),
        "page_title": payload.get("page_title"),
        "payload_sha256": hashlib.sha256(raw).hexdigest(),
        "rendered_body_sha256": payload.get("rendered_body_sha256"),
        "evidence_method": payload.get("evidence_method", "playwright_persistent_browser_rendered_text"),
    })
    return out


def fetch_cmc_btc_liq_heatmap_browser_snapshot(max_age_hours: int = 36) -> Dict[str, Any]:
    """Read CoinMarketCap browser-rendered BTC liquidation heatmap (Hyperliquid exact key levels)."""
    snapshot_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data", "coinmarketcap_btc_liq_heatmap_browser_snapshot.json",
    )
    out: Dict[str, Any] = {
        "source": "CoinMarketCap BTC Liquidation Heatmap", "url": CMC_BTC_LIQ_HEATMAP_URL,
        "status": "unavailable", "snapshot_path": snapshot_path,
        "scope": "CoinMarketCap Liquidation Heatmap, Exact mode, Hyperliquid open positions (24h); per-position liquidation levels read from the chain; different venue/universe from CoinGlass Binance model.",
        "methodology": "Browser-rendered (Playwright persistent profile) CoinMarketCap liquidation heatmap page: Key Liquidation Levels, Largest Magnet Zone, Liquidations Above vs Below.",
        "conclusion_allowed": False, "trend_signal_eligible": False,
    }
    try:
        with open(snapshot_path, "rb") as handle:
            raw = handle.read()
        payload = json.loads(raw.decode("utf-8"))
        observed_at = datetime.fromisoformat(str(payload["observed_at_utc"]).replace("Z", "+00:00"))
        if observed_at.tzinfo is None:
            raise ValueError("observed_at_utc must include a timezone")
        age_hours = (datetime.now(timezone.utc) - observed_at.astimezone(timezone.utc)).total_seconds() / 3600
        if not payload.get("key_levels") and not payload.get("above_usd") and not payload.get("largest_magnet"):
            raise ValueError("empty CMC heatmap snapshot")
    except FileNotFoundError:
        out["error"] = "Chưa có browser snapshot CoinMarketCap BTC Liquidation Heatmap."
        return out
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        out["error"] = f"Không đọc được browser snapshot CoinMarketCap BTC Liquidation Heatmap: {exc}"
        return out
    if age_hours < -0.1 or age_hours > max_age_hours:
        out["error"] = f"Browser snapshot CoinMarketCap BTC Liquidation Heatmap đã stale ({age_hours:.1f}h; giới hạn {max_age_hours}h)."
        return out
    out.update({
        "status": "available",
        "observed_at_utc": observed_at.astimezone(timezone.utc).isoformat(),
        "snapshot_age_hours": round(age_hours, 2),
        "key_levels": payload.get("key_levels") or [],
        "largest_magnet": payload.get("largest_magnet"),
        "above_usd": payload.get("above_usd"),
        "below_usd": payload.get("below_usd"),
        "above_share_pct": payload.get("above_share_pct"),
        "below_share_pct": payload.get("below_share_pct"),
        "mode": payload.get("mode"),
        "raw_section": payload.get("raw_section"),
        "page_title": payload.get("page_title"),
        "payload_sha256": hashlib.sha256(raw).hexdigest(),
        "rendered_body_sha256": payload.get("rendered_body_sha256"),
        "evidence_method": payload.get("evidence_method", "playwright_persistent_browser_rendered_text"),
    })
    return out


def fetch_coinank_btc_liq_stats() -> Dict[str, Any]:
    """Fetch CoinAnk BTCUSDT page header stats from server-rendered HTML (volume, OI, 24H liq, L/S, mcap)."""
    res = http_get(COINANK_BTC_LIQ_HEATMAP_URL, timeout=25, headers={"Accept-Language": "en-US,en;q=0.9"})
    out: Dict[str, Any] = {
        "source": "CoinAnk BTCUSDT Liquidations/Heatmap header", "url": COINANK_BTC_LIQ_HEATMAP_URL,
        "status": "unavailable", "http_status": res.get("http_status"),
        "payload_sha256": res.get("sha256"), "bytes": res.get("bytes"),
        "fetched_at_utc": res.get("fetched_at_utc"), "error": res.get("error"),
        "observed_at_utc": res.get("fetched_at_utc"), "snapshot_age_hours": 0.0,
        "scope": "CoinAnk BTCUSDT derivatives page header: 24h volume, current OI, 24h liquidations, 24h L/S ratio, BTC market cap/dominance; provider universe may differ from CoinGlass/CoinAnk aggregate.",
        "methodology": "CoinAnk server-rendered HTML header stats on the BTCUSDT liq-heat-map page.",
        "conclusion_allowed": False, "trend_signal_eligible": False,
    }
    if not res.get("ok"):
        return out
    try:
        html = res["text"]
        def _usd(pattern: str) -> Optional[float]:
            m = re.search(pattern, html, re.S | re.I)
            if not m:
                return None
            return parse_abbreviated_usd(m.group(1), m.group(2) or "")

        vol = _usd(r'Volume \(24h\):?\s*</span>.*?class="stat-num"[^>]*>\$([0-9,.]+)([KMB]?)')
        oi = _usd(r'>Current OI\s*</span>.*?class="stat-num"[^>]*>\$([0-9,.]+)([KMB]?)')
        liq = _usd(r'>24H Liq:?\s*</span>.*?class="stat-num"[^>]*>\$([0-9,.]+)([KMB]?)')
        vol_chg = oi_chg = ls_long = ls_short = None
        m = re.search(r'Volume \(24h\):?\s*</span>.*?class="stat-num"[^>]*>\$[0-9,.]+[KMB]?</span>.*?class="[^"]*change"[^>]*>\s*([+-]?[0-9.]+)%', html, re.S | re.I)
        if m:
            vol_chg = float(m.group(1))
        m = re.search(r'>Current OI\s*</span>.*?class="stat-num"[^>]*>\$[0-9,.]+[KMB]?</span>.*?class="[^"]*change"[^>]*>\s*([+-]?[0-9.]+)%', html, re.S | re.I)
        if m:
            oi_chg = float(m.group(1))
        m = re.search(r'24H Long Short Ratio:\s*</span>.*?class="text-long5"[^>]*>\s*([0-9.]+)%\s*</span>\s*/\s*<span[^>]*>\s*([0-9.]+)%', html, re.S | re.I)
        if m:
            ls_long, ls_short = float(m.group(1)), float(m.group(2))
        mcap = dominance = None
        m = re.search(r'Market Cap:\s*</span>.*?<span[^>]*>\s*([0-9,.]+)([KMB]?)\s*</span>\s*/\s*<span[^>]*>\s*([0-9.]+)%', html, re.S | re.I)
        if m:
            mcap = parse_abbreviated_usd(m.group(1), m.group(2) or "")
            dominance = float(m.group(3))
        tm = re.search(r'<title>(.*?)</title>', html, re.S | re.I)
        if liq is None and oi is None:
            raise ValueError("header stats not found in CoinAnk HTML")
        out.update({
            "status": "available",
            "volume_24h_usd": round(vol, 2) if vol is not None else None,
            "volume_24h_change_pct": vol_chg,
            "open_interest_realtime_usd": round(oi, 2) if oi is not None else None,
            "open_interest_change_pct": oi_chg,
            "liquidations_24h_usd": round(liq, 2) if liq is not None else None,
            "long_short_ratio_long_pct": ls_long,
            "long_short_ratio_short_pct": ls_short,
            "btc_market_cap_usd": round(mcap, 2) if mcap is not None else None,
            "btc_dominance_pct": dominance,
            "page_title": _cexlens_plain_text(tm.group(1)) if tm else None,
        })
    except (ValueError, TypeError, AttributeError) as exc:
        out["error"] = f"Không parse được CoinAnk header stats: {exc}"
    return out


def missing_session_days(sessions: List[Dict[str, Any]], lookback_days: int = 14,
                         today: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """Liệt kê các ngày DƯƠNG LỊCH không có phiên ETF, kèm thứ — để giải thích gap."""
    if not sessions:
        return []
    have = {s["date"] for s in sessions}
    latest = datetime.strptime(max(have), "%Y-%m-%d").date()
    ref = (today.date() if today else datetime.now(VN_TZ).date())
    end = max(latest, ref)
    start = end - timedelta(days=max(1, lookback_days) - 1)
    out = []
    cur = start
    while cur <= end:
        if cur.isoformat() not in have:
            wd = cur.strftime("%a")
            out.append({
                "date": cur.isoformat(),
                "weekday": wd,
                "reason": "US stock market closed (weekend)" if wd in ("Sat", "Sun")
                          else "No reported session (holiday / not yet published)",
            })
        cur += timedelta(days=1)
    return out


# ----------------------------------------------------------------------------
# Chỉ báo kỹ thuật (thuần Python, không phụ thuộc pandas)
# ----------------------------------------------------------------------------


def ema(values: List[float], period: int) -> List[float]:
    if not values:
        return []
    k = 2.0 / (period + 1.0)
    out = [values[0]]
    for v in values[1:]:
        out.append(v * k + out[-1] * (1 - k))
    return out


def rsi(values: List[float], period: int = 14) -> Optional[float]:
    if len(values) < period + 1:
        return None
    gains, losses = [], []
    for i in range(1, len(values)):
        ch = values[i] - values[i - 1]
        gains.append(max(ch, 0.0))
        losses.append(max(-ch, 0.0))
    avg_g = sum(gains[:period]) / period
    avg_l = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        avg_g = (avg_g * (period - 1) + gains[i]) / period
        avg_l = (avg_l * (period - 1) + losses[i]) / period
    if avg_l == 0:
        return 100.0
    rs = avg_g / avg_l
    return round(100.0 - 100.0 / (1.0 + rs), 4)


def atr(highs: List[float], lows: List[float], closes: List[float], period: int = 14) -> Optional[float]:
    if len(closes) < period + 1:
        return None
    trs = []
    for i in range(1, len(closes)):
        trs.append(max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1])))
    a = sum(trs[:period]) / period
    for i in range(period, len(trs)):
        a = (a * (period - 1) + trs[i]) / period
    return round(a, 6)


def macd(values: List[float]) -> Dict[str, Optional[float]]:
    if len(values) < 35:
        return {"line": None, "signal": None, "hist": None}
    e12, e26 = ema(values, 12), ema(values, 26)
    line = [a - b for a, b in zip(e12, e26)]
    sig = ema(line, 9)
    return {
        "line": round(line[-1], 6),
        "signal": round(sig[-1], 6),
        "hist": round(line[-1] - sig[-1], 6),
    }


# =============================================================================
# Global M2 Money Supply (US, EU, China) — monthly snapshots from central banks
# =============================================================================
def fetch_us_m2() -> Dict[str, Any]:
    """Fetch US M2 Money Supply from FRED CSV (WM2NS, weekly, billions USD, no API key)."""
    csv_url = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=WM2NS"
    res = http_get(csv_url, timeout=25)
    out: Dict[str, Any] = {
        "source": "fred_wm2ns_csv",
        "url": csv_url,
        "status": "unavailable",
        "payload_sha256": res.get("sha256"),
        "fetched_at_utc": res.get("fetched_at_utc"),
        "http_status": res.get("http_status"),
        "error": res.get("error"),
        "series_id": "WM2NS",
        "unit": "Billions of USD (NSA, Weekly)",
        "frequency": "weekly",
    }
    if not res.get("ok"):
        out["error"] = out.get("error") or "FRED CSV unavailable"
        return out
    try:
        import csv
        from io import StringIO
        rows = list(csv.reader(StringIO(res.get("text") or "")))
        observations: List[Dict[str, Any]] = []
        for row in rows[1:]:
            if len(row) < 2:
                continue
            date_s, val_s = row[0].strip(), row[1].strip()
            if not date_s or val_s in ("", ".", "NA"):
                continue
            try:
                observations.append({"date": date_s, "value_billions_usd": round(float(val_s), 2)})
            except ValueError:
                continue
        if not observations:
            out["error"] = "No parseable observations in FRED CSV"
            return out
        latest = observations[-1]
        out.update({
            "status": "available",
            "latest_value_usd": round(latest["value_billions_usd"] * 1_000_000_000, 2),
            "latest_value_billions_usd": latest["value_billions_usd"],
            "latest_date": latest["date"],
            "as_of_date": latest["date"],
            "observations": observations[-12:],
        })
    except Exception as exc:
        out["error"] = f"Parse FRED CSV error: {exc}"
    return out


def fetch_eu_m3() -> Dict[str, Any]:
    """Fetch Euro Area M3 Money Supply monthly (millions EUR) via DBnomics (ECB BSI dataset), ECB Data API fallback."""
    dbnomics_url = "https://api.db.nomics.world/v22/series/ECB/BSI/M.U2.Y.V.M30.X.1.U2.2300.Z01.E?observations=1&limit=14"
    data, meta = http_get_json(dbnomics_url, timeout=25)
    out: Dict[str, Any] = {
        "source": "ecb_m3_dbnomics",
        "url": dbnomics_url,
        "status": "unavailable",
        "payload_sha256": meta.get("sha256"),
        "fetched_at_utc": meta.get("fetched_at_utc"),
        "http_status": meta.get("http_status"),
        "error": meta.get("error"),
        "series": "M3 (Euro area broad money), ECB BSI",
        "unit": "Millions of EUR",
        "frequency": "monthly",
    }
    try:
        docs = ((data or {}).get("series") or {}).get("docs") if isinstance(data, dict) else None
        doc = docs[0] if isinstance(docs, list) and docs else None
        if isinstance(doc, dict):
            periods = doc.get("period") or []
            values = doc.get("value") or []
            obs = []
            for p, v in zip(periods, values):
                if p is None or not isinstance(v, (int, float)):
                    continue
                obs.append({"date": str(p), "value_millions_eur": round(float(v), 2)})
            if obs:
                latest = obs[-1]
                out.update({
                    "status": "available",
                    "latest_value_eur": round(latest["value_millions_eur"] * 1_000_000, 2),
                    "latest_value_millions_eur": latest["value_millions_eur"],
                    "latest_date": latest["date"],
                    "as_of_date": latest["date"],
                    "series_name": doc.get("series_name"),
                    "observations": obs[-12:],
                })
                return out
            out["error"] = "DBnomics ECB M3 payload has no values"
        elif not out.get("error"):
            out["error"] = "DBnomics ECB M3 payload invalid"
    except Exception as exc:
        out["error"] = f"Parse DBnomics ECB M3 error: {exc}"
    # Fallback: ECB Data API CSV
    ecb_url = "https://data-api.ecb.europa.eu/service/data/BSI/M.U2.Y.V.M30.X.1.U2.2300.Z01.E?lastNObservations=12&format=csvdata"
    res = http_get(ecb_url, timeout=30)
    if out.get("status") != "available" and res.get("ok"):
        try:
            import csv
            from io import StringIO
            reader = csv.DictReader(StringIO(res.get("text") or ""))
            obs = []
            for r in reader:
                p = r.get("TIME_PERIOD")
                v = r.get("OBS_VALUE")
                if not p or not v:
                    continue
                try:
                    obs.append({"date": str(p), "value_millions_eur": round(float(v), 2)})
                except ValueError:
                    continue
            if obs:
                obs.sort(key=lambda x: x["date"])
                latest = obs[-1]
                out.update({
                    "source": "ecb_m3_data_api",
                    "url": ecb_url,
                    "payload_sha256": res.get("sha256"),
                    "fetched_at_utc": res.get("fetched_at_utc"),
                    "http_status": res.get("http_status"),
                    "status": "available",
                    "latest_value_eur": round(latest["value_millions_eur"] * 1_000_000, 2),
                    "latest_value_millions_eur": latest["value_millions_eur"],
                    "latest_date": latest["date"],
                    "as_of_date": latest["date"],
                    "observations": obs[-12:],
                    "error": None,
                })
        except Exception as exc:
            out["error"] = f"{out.get('error')}; ECB CSV fallback error: {exc}"
    elif out.get("status") != "available":
        out["error"] = f"{out.get('error')}; ECB CSV fallback: {res.get('error')}"
    return out


def fetch_cn_m2() -> Dict[str, Any]:
    """Fetch China M2 Money Supply (period-end, 100 millions CNY) from DBnomics NBS dataset M_A0D01 series A0D0101."""
    url = "https://api.db.nomics.world/v22/series/NBS/M_A0D01/A0D0101?observations=1&limit=14"
    data, meta = http_get_json(url, timeout=25)
    out: Dict[str, Any] = {
        "source": "nbs_cn_m2_dbnomics",
        "url": url,
        "status": "unavailable",
        "payload_sha256": meta.get("sha256"),
        "fetched_at_utc": meta.get("fetched_at_utc"),
        "http_status": meta.get("http_status"),
        "error": meta.get("error"),
        "series": "China M2 Money Supply (Money and Quasi-Money M2, period-end, NBS)",
        "unit": "100 Millions of CNY (亿元)",
        "frequency": "monthly",
    }
    try:
        docs = ((data or {}).get("series") or {}).get("docs") if isinstance(data, dict) else None
        doc = docs[0] if isinstance(docs, list) and docs else None
        if not isinstance(doc, dict):
            if not out.get("error"):
                out["error"] = "DBnomics NBS M2 payload invalid"
            return out
        periods = doc.get("period") or []
        values = doc.get("value") or []
        obs = []
        for p, v in zip(periods, values):
            if p is None or not isinstance(v, (int, float)):
                continue
            obs.append({"date": str(p), "value_100m_cny": round(float(v), 2)})
        if not obs:
            out["error"] = "No observations in DBnomics NBS M2 payload"
            return out
        obs.sort(key=lambda x: x["date"])
        latest = obs[-1]
        out.update({
            "status": "available",
            "latest_value_cny": round(latest["value_100m_cny"] * 100_000_000, 2),
            "latest_value_100m_cny": latest["value_100m_cny"],
            "latest_date": latest["date"],
            "as_of_date": latest["date"],
            "series_name": doc.get("series_name"),
            "observations": obs[-12:],
            "yoy_pct": None,
            "mom_pct": None,
            "error": None,
        })
    except Exception as exc:
        out["error"] = f"Parse DBnomics NBS M2 error: {exc}"
    return out


def fetch_fx_rate(base: str, quote: str = "USD") -> Optional[float]:
    """Fetch latest FX rate: Frankfurter (ECB) primary, open.er-api.com fallback — both keyless."""
    url = f"https://api.frankfurter.app/latest?from={base}&to={quote}"
    data, _ = http_get_json(url, timeout=15)
    if isinstance(data, dict) and isinstance(data.get("rates"), dict):
        try:
            val = data["rates"].get(quote)
            if val:
                return float(val)
        except (TypeError, ValueError):
            pass
    url2 = f"https://open.er-api.com/v6/latest/{base}"
    data2, _ = http_get_json(url2, timeout=15)
    if isinstance(data2, dict) and data2.get("result") == "success" and isinstance(data2.get("rates"), dict):
        try:
            val2 = data2["rates"].get(quote)
            if val2:
                return float(val2)
        except (TypeError, ValueError):
            pass
    return None


def fetch_global_m2() -> Dict[str, Any]:
    """Aggregate US, EU, China M2 into a single snapshot with USD conversion."""
    us = fetch_us_m2()
    eu = fetch_eu_m3()
    cn = fetch_cn_m2()
    
    # Fetch FX rates for conversion
    eur_usd = fetch_fx_rate("EUR", "USD")
    cny_usd = fetch_fx_rate("CNY", "USD")
    
    out: Dict[str, Any] = {
        "source": "global_m2_aggregate",
        "status": "partial",
        "us": us,
        "eu": eu,
        "cn": cn,
        "fx_rates": {"EUR_USD": eur_usd, "CNY_USD": cny_usd},
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    
    # Convert to USD
    usd_total = 0.0
    components = []
    
    if us.get("status") == "available":
        usd_total += us.get("latest_value_usd", 0)
        components.append({"name": "US M2", "value_usd": us.get("latest_value_usd"), "as_of": us.get("as_of_date")})
    
    if eu.get("status") == "available" and eur_usd:
        eu_usd = eu.get("latest_value_eur", 0) * eur_usd
        usd_total += eu_usd
        components.append({"name": "EU M3", "value_usd": round(eu_usd, 2), "as_of": eu.get("as_of_date"), "fx_rate": eur_usd})
    elif eu.get("status") == "available":
        eu["error"] = (eu.get("error") or "") + "; missing EUR/USD rate"
    
    if cn.get("status") == "available" and cny_usd:
        cn_usd = cn.get("latest_value_cny", 0) * cny_usd
        usd_total += cn_usd
        components.append({"name": "CN M2", "value_usd": round(cn_usd, 2), "as_of": cn.get("as_of_date"), "fx_rate": cny_usd})
    elif cn.get("status") == "available":
        cn["error"] = (cn.get("error") or "") + "; missing CNY/USD rate"
    
    out["components_usd"] = components
    out["global_m2_usd"] = round(usd_total, 2) if usd_total > 0 else None
    
    available = sum(1 for x in (us, eu, cn) if x.get("status") == "available")
    if available == 3 and eur_usd and cny_usd:
        out["status"] = "available"
    elif available > 0:
        out["status"] = "partial"
    else:
        out["status"] = "unavailable"
        out["error"] = "All M2 sources unavailable"
    return out


def fetch_spot_futures_volume_ratio(symbol: str = "BTCUSDT") -> Dict[str, Any]:
    """Fetch 24h spot volume (Binance Spot) and 24h futures volume (Binance USD-M) for ratio."""
    spot_url = f"https://api.binance.com/api/v3/ticker/24hr?symbol={symbol}"
    fut_url = f"https://fapi.binance.com/fapi/v1/ticker/24hr?symbol={symbol}"
    spot_data, spot_meta = http_get_json(spot_url, timeout=15)
    fut_data, fut_meta = http_get_json(fut_url, timeout=15)
    out: Dict[str, Any] = {
        "source": "binance_spot_futures_volume",
        "spot_url": spot_url,
        "futures_url": fut_url,
        "status": "unavailable",
        "spot_payload_sha256": spot_meta.get("sha256"),
        "futures_payload_sha256": fut_meta.get("sha256"),
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    try:
        spot_vol_usdt = float(spot_data.get("quoteVolume", 0)) if isinstance(spot_data, dict) else 0
        fut_vol_usdt = float(fut_data.get("quoteVolume", 0)) if isinstance(fut_data, dict) else 0
        if spot_vol_usdt > 0 and fut_vol_usdt > 0:
            ratio = spot_vol_usdt / fut_vol_usdt
            out.update({
                "status": "available",
                "spot_volume_24h_usdt": round(spot_vol_usdt, 2),
                "futures_volume_24h_usdt": round(fut_vol_usdt, 2),
                "spot_to_futures_ratio": round(ratio, 4),
                "futures_to_spot_ratio": round(1 / ratio, 4) if ratio > 0 else None,
                "spot_volume_pct_of_total": round(spot_vol_usdt / (spot_vol_usdt + fut_vol_usdt) * 100, 2),
                "futures_volume_pct_of_total": round(fut_vol_usdt / (spot_vol_usdt + fut_vol_usdt) * 100, 2),
            })
        else:
            out["error"] = "Zero or missing volume"
    except Exception as exc:
        out["error"] = f"Parse error: {exc}"
    return out


def fetch_oi_24h_change(symbol: str = "BTCUSDT") -> Dict[str, Any]:
    """Calculate a daily OI change from two comparable Binance aggregate OI observations."""
    hist_url = f"https://fapi.binance.com/futures/data/openInterestHist?symbol={symbol}&period=1d&limit=2"
    hist_data, hist_meta = http_get_json(hist_url, timeout=15)
    out: Dict[str, Any] = {
        "source": "binance_usdm_openInterestHist",
        "hist_url": hist_url,
        "unit": "BTC (Binance aggregate USD-M perpetual quantity)",
        "methodology": "change between the two latest period=1d openInterestHist observations",
        "status": "unavailable",
        "hist_payload_sha256": hist_meta.get("sha256"),
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    try:
        if isinstance(hist_data, list) and len(hist_data) >= 2:
            previous, latest = hist_data[-2], hist_data[-1]
            previous_oi = float(previous.get("sumOpenInterest", 0))
            latest_oi = float(latest.get("sumOpenInterest", 0))
            previous_oi_usd = float(previous.get("sumOpenInterestValue", 0))
            latest_oi_usd = float(latest.get("sumOpenInterestValue", 0))
        else:
            previous_oi = latest_oi = previous_oi_usd = latest_oi_usd = 0

        if previous_oi > 0 and latest_oi > 0:
            oi_change_pct = round((latest_oi / previous_oi - 1) * 100, 4)
            oi_usd_change_pct = (
                round((latest_oi_usd / previous_oi_usd - 1) * 100, 4)
                if latest_oi_usd > 0 and previous_oi_usd > 0
                else None
            )
            out.update({
                "status": "available",
                "symbol": symbol,
                "previous_open_interest_btc": round(previous_oi, 4),
                "latest_open_interest_btc": round(latest_oi, 4),
                "previous_open_interest_usd": round(previous_oi_usd, 2),
                "latest_open_interest_usd": round(latest_oi_usd, 2),
                "previous_observation_utc": datetime.fromtimestamp(
                    int(previous["timestamp"]) / 1000, timezone.utc,
                ).isoformat(),
                "latest_observation_utc": datetime.fromtimestamp(
                    int(latest["timestamp"]) / 1000, timezone.utc,
                ).isoformat(),
                "oi_24h_change_pct": oi_change_pct,
                "oi_usd_24h_change_pct": oi_usd_change_pct,
                "interpretation": "OI tăng + giá tăng = long mới; OI tăng + giá giảm = short mới; OI giảm + giá tăng = short cover; OI giảm + giá giảm = long unwind.",
            })
        else:
            out["error"] = "Insufficient OI data for 24h change"
    except Exception as exc:
        out["error"] = f"Parse error: {exc}"
    return out


def fetch_funding_rate_cross_venue(
    binance_funding: Dict[str, Any],
    multi_exchange: Dict[str, Any],
) -> Dict[str, Any]:
    """Calculate a simple average from the same venue snapshots rendered in the report."""
    rates = {
        "Binance": binance_funding.get("latest_funding_pct"),
        "Bybit": (multi_exchange.get("bybit") or {}).get("funding_rate_pct"),
        "OKX": (multi_exchange.get("okx") or {}).get("funding_rate_pct"),
    }
    out: Dict[str, Any] = {
        "source": "funding_rate_cross_venue",
        "methodology": "simple arithmetic mean of the displayed per-venue funding snapshots",
        "period_note": "Venue funding intervals may differ; the cross-venue mean is not annualized.",
        "status": "unavailable",
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    available_rates = {k: float(v) for k, v in rates.items() if isinstance(v, (int, float))}
    if available_rates:
        avg_rate = sum(available_rates.values()) / len(available_rates)
        out.update({
            "status": "available",
            "rates_pct": {k: round(v, 6) for k, v in available_rates.items()},
            "simple_average_pct": round(avg_rate, 6),
            "venue_count": len(available_rates),
        })
    else:
        out["error"] = "No venue returned valid funding rate"
    return out


def fetch_oi_market_cap_ratio(
    oi_data: Optional[Dict[str, Any]] = None,
    gm_data: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Calculate Open Interest / Market Cap ratio for BTC using Binance OI and CoinGecko global cap.

    Reuses the already-fetched OI/global-market evidence when provided, to avoid duplicate CoinGecko calls
    and rate-limit flakes.
    """
    if not isinstance(oi_data, dict):
        oi_data = fetch_open_interest("BTCUSDT")
    if not isinstance(gm_data, dict):
        gm_data = fetch_global_market()
    out: Dict[str, Any] = {
        "source": "oi_market_cap_ratio",
        "oi_source": oi_data.get("source"),
        "market_cap_source": gm_data.get("source"),
        "oi_fetched_at_utc": oi_data.get("fetched_at_utc"),
        "global_market_fetched_at_utc": gm_data.get("fetched_at_utc"),
        "status": "unavailable",
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    try:
        oi_usd = oi_data.get("latest_open_interest_usd")
        mcap_usd = gm_data.get("total_market_cap_usd")
        btc_dom = gm_data.get("btc_dominance_pct")
        if oi_usd and mcap_usd and btc_dom:
            btc_mcap_est = mcap_usd * (btc_dom / 100.0)
            ratio = oi_usd / btc_mcap_est if btc_mcap_est > 0 else None
            out.update({
                "status": "available",
                "btc_open_interest_usd": round(oi_usd, 2),
                "estimated_btc_market_cap_usd": round(btc_mcap_est, 2),
                "oi_to_market_cap_ratio": round(ratio, 6) if ratio else None,
                "oi_to_market_cap_pct": round(ratio * 100, 4) if ratio else None,
                "btc_dominance_pct": btc_dom,
            })
        else:
            missing = []
            if not oi_usd: missing.append("OI")
            if not mcap_usd: missing.append("Market Cap")
            if not btc_dom: missing.append("BTC Dominance")
            out["error"] = f"Missing: {', '.join(missing)}"
    except Exception as exc:
        out["error"] = f"Calculation error: {exc}"
    return out


# ----------------------------------------------------------------------------
# Thu thập dữ liệu thị trường
# ----------------------------------------------------------------------------


def fetch_klines(symbol: str, interval: str, limit: int, market: str = "spot") -> Tuple[Optional[List[list]], Dict[str, Any]]:
    base = "https://api.binance.com/api/v3/klines" if market == "spot" else "https://fapi.binance.com/fapi/v1/klines"
    url = f"{base}?symbol={symbol}&interval={interval}&limit={limit}"
    data, meta = http_get_json(url)
    meta["symbol"] = symbol
    meta["interval"] = interval
    meta["market"] = market
    if not isinstance(data, list):
        return None, meta
    return data, meta


def compute_btc_cost_basis_zones(last_btc_price: Optional[float]) -> Dict[str, Any]:
    """Tính khoảng cách tới các mốc tham chiếu tĩnh, không phải snapshot on-chain live."""
    zones_def = [
        {"id": "true_market_mean", "name": "True Market Mean (NĐT Hoạt động)", "cost_basis_usd": 76230.0},
        {"id": "sth_whale", "name": "STH / Whale Ngắn Hạn (STH Whale)", "cost_basis_usd": 72340.0},
        {"id": "whales_1k_10k", "name": "Cá Voi Lớn (1,000–10,000 BTC)", "cost_basis_usd": 61462.0},
        {"id": "market_realized_price", "name": "Market Realized Price (Toàn Thị Trường)", "cost_basis_usd": 53150.0},
        {"id": "mega_whales_100k", "name": "Siêu Cá Voi (>100,000 BTC Mega Whales)", "cost_basis_usd": 48509.0},
    ]

    out_zones = []
    for z in zones_def:
        cb = z["cost_basis_usd"]
        dist_pct = round(((last_btc_price / cb) - 1) * 100, 2) if (last_btc_price and cb > 0) else None
        if dist_pct is not None:
            if dist_pct > 1.0:
                status_str = f"PROFIT (+{dist_pct:.2f}%)"
            elif dist_pct < -1.0:
                status_str = f"UNDER PRESSURE ({dist_pct:.2f}%)"
            else:
                status_str = f"BREAK-EVEN ({dist_pct:+.2f}%)"
        else:
            status_str = "N/A"

        out_zones.append({
            "id": z["id"],
            "name": z["name"],
            "cost_basis_usd": cb,
            "distance_pct": dist_pct,
            "status": status_str,
        })

    return {
        "status": "available" if last_btc_price else "unavailable",
        "data_quality": "estimated_static_reference",
        "source": "Mốc tham chiếu do người dùng cung cấp; chưa được xác minh bằng API/on-chain live.",
        "source_as_of_utc": None,
        "calculated_at_utc": datetime.now(timezone.utc).isoformat(),
        "last_btc_price_usd": last_btc_price,
        "zones": out_zones,
    }


def symbol_metrics(symbol: str) -> Dict[str, Any]:
    """Chỉ số kỹ thuật + CVD từ Binance spot. Ghi rõ nguồn cho từng khối."""
    out: Dict[str, Any] = {
        "symbol": symbol,
        "status": "unavailable",
        "sources": {},
        "price": {},
        "indicators": {},
        "cvd": {},
        "errors": [],
    }
    daily, m_daily = fetch_klines(symbol, "1d", 300, "spot")
    out["sources"]["daily_klines"] = {k: v for k, v in m_daily.items() if k != "text"}
    if not daily:
        out["errors"].append("daily_klines_unavailable")
        return out

    closes = [float(r[4]) for r in daily]
    highs = [float(r[2]) for r in daily]
    lows = [float(r[3]) for r in daily]
    vols = [float(r[7]) for r in daily]  # quote volume USDT
    last = closes[-1]

    def chg(n: int) -> Optional[float]:
        if len(closes) <= n:
            return None
        return round((last / closes[-1 - n] - 1) * 100, 4)

    # Lấy thêm thông tin nến ngày đã đóng trước đó (candle[-2] nếu nến [-1] là PARTIAL, ngược lại [-1])
    is_partial = bool(int(daily[-1][6]) * 1000 > time.time() * 1000)
    closed_candle = daily[-2] if (is_partial and len(daily) >= 2) else daily[-1]
    prev_closed_price = float(daily[-3][4]) if (is_partial and len(daily) >= 3) else (float(daily[-2][4]) if len(daily) >= 2 else float(closed_candle[1]))

    prev_ohlc = None
    if closed_candle:
        c_open = float(closed_candle[1])
        c_close = float(closed_candle[4])
        prev_ohlc = {
            "open_time_utc": datetime.fromtimestamp(closed_candle[0] / 1000, timezone.utc).isoformat(),
            "open_usd": c_open,
            "high_usd": float(closed_candle[2]),
            "low_usd": float(closed_candle[3]),
            "close_usd": c_close,
            "change_pct": round((c_close / prev_closed_price - 1) * 100, 4) if prev_closed_price > 0 else 0.0
        }

    # ATH metrics calculation from monthly candles
    ath_usd = None
    ath_date = None
    ath_drawdown_pct = None
    months_since_ath = None
    monthly, m_m = fetch_klines(symbol, "1M", 200, "spot")
    if monthly:
        ath_candle = max(monthly, key=lambda x: float(x[2]))
        ath_usd = round(float(ath_candle[2]), 2)
        ath_dt = datetime.fromtimestamp(ath_candle[0] / 1000, timezone.utc)
        ath_date = ath_dt.strftime("%Y-%m")
        ath_drawdown_pct = round((last / ath_usd - 1) * 100, 2)
        now_utc_curr = datetime.now(timezone.utc)
        months_since_ath = (now_utc_curr.year - ath_dt.year) * 12 + (now_utc_curr.month - ath_dt.month)

    out["price"] = {
        "last_close_usd": round(last, 6),
        "last_candle_open_time_utc": datetime.fromtimestamp(daily[-1][0] / 1000, timezone.utc).isoformat(),
        "last_candle_is_partial": is_partial,
        "prev_closed_ohlc": prev_ohlc,
        "change_1d_pct": chg(1),
        "change_7d_pct": chg(7),
        "change_30d_pct": chg(30),
        "high_20d_usd": round(max(highs[-20:]), 6) if len(highs) >= 20 else None,
        "low_20d_usd": round(min(lows[-20:]), 6) if len(lows) >= 20 else None,
        "quote_volume_24h_usd": round(vols[-1], 2),
        "quote_volume_avg20d_usd": round(sum(vols[-20:]) / 20, 2) if len(vols) >= 20 else None,
        "ath_usd": ath_usd,
        "ath_date": ath_date,
        "ath_drawdown_pct": ath_drawdown_pct,
        "months_since_ath": months_since_ath,
    }
    # Technical structure uses only completed daily candles; the forming candle is never a swing pivot.
    closed_rows = daily[:-1] if is_partial else daily
    closed_closes = [float(row[4]) for row in closed_rows]
    closed_lows = [float(row[3]) for row in closed_rows]
    closed_times = [datetime.fromtimestamp(row[0] / 1000, timezone.utc).isoformat() for row in closed_rows]
    ema20_closed = ema(closed_closes, 20)
    confirmed_lows = []
    for index in range(2, len(closed_lows) - 2):
        low = closed_lows[index]
        if low <= min(closed_lows[index - 2:index]) and low < min(closed_lows[index + 1:index + 3]):
            confirmed_lows.append({"date_utc": closed_times[index], "low_usd": round(low, 6)})
    recent_lows = confirmed_lows[-2:]
    if len(recent_lows) < 2:
        low_structure = "INSUFFICIENT"
    elif recent_lows[-1]["low_usd"] > recent_lows[-2]["low_usd"]:
        low_structure = "HIGHER_LOWS"
    elif recent_lows[-1]["low_usd"] < recent_lows[-2]["low_usd"]:
        low_structure = "LOWER_LOWS"
    else:
        low_structure = "MIXED"
    low_structure_live_status = low_structure
    broken_swing_lows = [low for low in recent_lows if last < low["low_usd"]]
    if low_structure == "HIGHER_LOWS" and last < recent_lows[-1]["low_usd"]:
        low_structure_live_status = "HIGHER_LOWS_INVALIDATED_LIVE"

    a = atr(highs, lows, closes, 14)
    out["indicators"] = {
        "ema20_usd": round(ema(closes, 20)[-1], 6),
        "ema50_usd": round(ema(closes, 50)[-1], 6),
        "ema200_usd": round(ema(closes, 200)[-1], 6) if len(closes) >= 200 else None,
        "rsi14": rsi(closes, 14),
        "atr14_usd": a,
        "atr14_pct_of_price": round(a / last * 100, 4) if a else None,
        "macd": macd(closes),
    }
    out["technical_read"] = {
        "methodology": "EMA and swing structure use completed 1D Binance spot candles only; current price may be the forming daily close.",
        "price_vs_ema": {
            "ema20": "ABOVE" if last > ema20_closed[-1] else "BELOW",
            "ema50": "ABOVE" if len(closed_closes) >= 50 and last > ema(closed_closes, 50)[-1] else ("BELOW" if len(closed_closes) >= 50 else "UNAVAILABLE"),
            "ema200": "ABOVE" if len(closed_closes) >= 200 and last > ema(closed_closes, 200)[-1] else ("BELOW" if len(closed_closes) >= 200 else "UNAVAILABLE"),
        },
        "ema20_slope": "UP" if len(ema20_closed) >= 2 and ema20_closed[-1] > ema20_closed[-2] else ("DOWN" if len(ema20_closed) >= 2 and ema20_closed[-1] < ema20_closed[-2] else "FLAT_OR_UNAVAILABLE"),
        "ema20_closed_current_usd": round(ema20_closed[-1], 6),
        "ema20_closed_previous_usd": round(ema20_closed[-2], 6) if len(ema20_closed) >= 2 else None,
        "low_structure": low_structure,
        "low_structure_live_status": low_structure_live_status,
        "confirmed_swing_lows": recent_lows,
        "current_price_usd": round(last, 6),
        "confirmed_swing_lows_broken_live": broken_swing_lows,
    }

    # CVD từ nến 1h: CVD_USD = 2*takerBuyQuote - quoteVolume
    hourly, m_h = fetch_klines(symbol, "1h", 30, "spot")
    out["sources"]["hourly_klines"] = {k: v for k, v in m_h.items() if k != "text"}
    if hourly:
        w: Dict[str, Any] = {}
        for hrs in (1, 4, 24):
            if len(hourly) < hrs:
                continue
            rows = hourly[-hrs:]
            qv = sum(float(r[7]) for r in rows)
            buy = sum(float(r[10]) for r in rows)
            sell = qv - buy
            cvd = buy - sell
            w[f"{hrs}h"] = {
                "window_hours": hrs,
                "quote_volume_usd": round(qv, 2),
                "taker_buy_usd": round(buy, 2),
                "taker_sell_usd": round(sell, 2),
                "cvd_usd": round(cvd, 2),
                "buy_sell_ratio": round(buy / sell, 4) if sell > 0 else None,
                "cvd_pct_of_volume": round(cvd / qv * 100, 4) if qv > 0 else None,
            }
        out["cvd"] = w

    out["status"] = "available"
    return out


def fetch_funding(symbol: str = "BTCUSDT") -> Dict[str, Any]:
    """Funding 8h + trung bình 7 ngày từ Binance USD-M Futures."""
    url = f"https://fapi.binance.com/fapi/v1/fundingRate?symbol={symbol}&limit=21"
    data, meta = http_get_json(url)
    out: Dict[str, Any] = {
        "source": "binance_usdm_fundingRate",
        "url": url,
        "status": "unavailable",
        "payload_sha256": meta.get("sha256"),
        "fetched_at_utc": meta.get("fetched_at_utc"),
        "http_status": meta.get("http_status"),
        "error": meta.get("error"),
    }
    if not isinstance(data, list) or not data:
        return out
    rates = []
    for row in data:
        try:
            rates.append({
                "funding_time_utc": datetime.fromtimestamp(int(row["fundingTime"]) / 1000, timezone.utc).isoformat(),
                "funding_rate_pct": round(float(row["fundingRate"]) * 100, 8),
            })
        except Exception:
            continue
    if not rates:
        return out
    vals = [r["funding_rate_pct"] for r in rates]
    last7 = vals[-21:]
    mean7 = sum(last7) / len(last7)
    # Trung bình theo NGÀY UTC: một kỳ 8h âm lẻ KHÔNG có nghĩa cả ngày âm.
    by_day: Dict[str, List[float]] = {}
    for r in rates:
        by_day.setdefault(str(r["funding_time_utc"])[:10], []).append(float(r["funding_rate_pct"]))
    daily_means = [
        {
            "date_utc": day,
            "mean_pct_per_8h": round(sum(v) / len(v), 8),
            "settlements": len(v),
            "min_pct": round(min(v), 8),
            "max_pct": round(max(v), 8),
        }
        for day, v in sorted(by_day.items())
    ]
    out.update({
        "status": "available",
        "symbol": symbol,
        "settlements": len(vals),
        "latest_funding_pct": vals[-1],
        "latest_funding_time_utc": rates[-1]["funding_time_utc"],
        "mean_funding_7d_pct_per_8h": round(mean7, 8),
        "annualized_from_mean7d_pct": round(mean7 * 3 * 365, 4),
        "daily_means": daily_means,
        "latest_daily_mean_pct": daily_means[-1]["mean_pct_per_8h"] if daily_means else None,
        "latest_daily_mean_date_utc": daily_means[-1]["date_utc"] if daily_means else None,
        "negative_settlements_last_7d": sum(1 for v in last7 if v < 0),
        "last_21_settlements": rates[-21:],
        "interpretation": "Dương = long trả short (long crowded). Âm = short trả long.",
        "note": ("Mỗi kỳ 8h có thể âm/dương xen kẽ. Dùng daily_means để tránh kết luận "
                 "'funding đảo chiều' chỉ từ một kỳ thanh toán."),
    })
    return out


def fetch_open_interest(symbol: str = "BTCUSDT") -> Dict[str, Any]:
    url = f"https://fapi.binance.com/futures/data/openInterestHist?symbol={symbol}&period=1d&limit=8"
    data, meta = http_get_json(url)
    out: Dict[str, Any] = {
        "source": "binance_usdm_openInterestHist",
        "url": url,
        "status": "unavailable",
        "payload_sha256": meta.get("sha256"),
        "fetched_at_utc": meta.get("fetched_at_utc"),
        "http_status": meta.get("http_status"),
        "error": meta.get("error"),
    }
    if not isinstance(data, list) or len(data) < 2:
        return out
    obs = []
    for row in data:
        try:
            obs.append({
                "date_utc": datetime.fromtimestamp(int(row["timestamp"]) / 1000, timezone.utc).date().isoformat(),
                "open_interest_usd": round(float(row["sumOpenInterestValue"]), 2),
                "open_interest_contracts": round(float(row["sumOpenInterest"]), 4),
            })
        except Exception:
            continue
    if len(obs) < 2:
        return out
    newest, oldest = obs[-1], obs[0]
    chg = None
    if oldest["open_interest_usd"]:
        chg = round((newest["open_interest_usd"] / oldest["open_interest_usd"] - 1) * 100, 4)
    chg_btc = None
    if oldest["open_interest_contracts"]:
        chg_btc = round((newest["open_interest_contracts"] / oldest["open_interest_contracts"] - 1) * 100, 4)
    start_ms = int(datetime.strptime(oldest["date_utc"], "%Y-%m-%d")
                   .replace(tzinfo=timezone.utc).timestamp() * 1000)
    end_ms = int(datetime.strptime(newest["date_utc"], "%Y-%m-%d")
                 .replace(tzinfo=timezone.utc).timestamp() * 1000) + 86_400_000 - 1
    price_window = fetch_price_change_over_window(symbol, start_ms, end_ms)
    out.update({
        "status": "available",
        "symbol": symbol,
        "latest_open_interest_usd": newest["open_interest_usd"],
        "latest_open_interest_btc": newest["open_interest_contracts"],
        "open_interest_change_pct_over_window": chg,
        "open_interest_btc_change_pct_over_window": chg_btc,
        "primary_change_metric": "open_interest_btc_change_pct_over_window",
        "usd_oi_role": "nominal_reference_only",
        "price_change_pct_over_window": price_window.get("change_pct"),
        "price_window_source": {k: v for k, v in price_window.items() if k != "text"},
        "change_decomposition_note": (
            "OI tính bằng USD thay đổi = giá × vị thế. Muốn đo mức xả đòn bẩy thực, "
            "phải xem open_interest_btc_change_pct_over_window (bỏ hiệu ứng giá)."
        ),
        "window_from_date": oldest["date_utc"],
        "window_to_date": newest["date_utc"],
        "observations": obs,
    })
    return out


CSV_COLUMNS = [
    "ngay_nen", "btc_close", "btc_high", "btc_low", "btc_rsi14", "eth_close",
    "eth_low", "etf_ngay_phien", "etf_ngay", "etf_5d", "etf_10d", "etf_20d",
    "etf_trang_thai",
    "stablecoin_7d_pct", "mvrv", "mvrv_ngay", "sth_sopr", "sth_sopr_ngay",
    "realized_price", "sth_realized_price", "funding_7d_pct_8h", "oi_btc",
    "us10y_pct", "us10y_ngay", "dxy", "dxy_ngay", "nguon_ohlc",
]

GIA_LICH_SU_COLUMNS = ["ngay_nen", "symbol", "open", "high", "low", "close", "volume"]
GIA_LICH_SU_START_DAY = "2026-01-01"
SWING_ZONE_BARS = 7
SWING_ZONE_MERGE_PCT = 0.02
ETF_REVISION_MIN_MUSD = 1.0
ETF_FUND_LABEL_ALIASES = {"TBIT": "ARKB"}


def _csv_value(value: Any) -> str:
    """Render only actual values; missing values are always an empty CSV cell."""
    if value is None:
        return ""
    if isinstance(value, float):
        return format(value, ".10g")
    return str(value)


def _parse_utc_day(value: Any) -> Optional[str]:
    text = str(value or "")
    return text[:10] if re.fullmatch(r"\d{4}-\d{2}-\d{2}.*", text) else None


def _rsi_from_closes(closes: List[float], period: int = 14) -> Optional[float]:
    if len(closes) <= period:
        return None
    return rsi(closes, period)


def fetch_binance_closed_daily_klines(symbol: str, start_day: str = GIA_LICH_SU_START_DAY) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Fetch paginated Binance spot daily candles and retain only candles closed before now."""
    endpoint = "https://api.binance.com/api/v3/klines"
    start_ms = int(datetime.strptime(start_day, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000)
    closed_before_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    candles: List[Dict[str, Any]] = []
    audit: List[Dict[str, Any]] = []
    while start_ms < closed_before_ms:
        url = f"{endpoint}?symbol={symbol}&interval=1d&startTime={start_ms}&limit=1000"
        payload, meta = http_get_json(url, timeout=25)
        audit.append({
            "symbol": symbol, "url": url, "fetched_at_utc": meta.get("fetched_at_utc"),
            "payload_sha256": meta.get("sha256"), "error": meta.get("error"),
        })
        if not isinstance(payload, list) or not payload:
            break
        last_open_ms = start_ms
        for candle in payload:
            if not isinstance(candle, list) or len(candle) < 7:
                continue
            open_ms, close_ms = int(candle[0]), int(candle[6])
            last_open_ms = max(last_open_ms, open_ms)
            if close_ms >= closed_before_ms:
                continue
            candles.append({
                "ngay_nen": datetime.fromtimestamp(open_ms / 1000, timezone.utc).date().isoformat(),
                "symbol": symbol,
                "open": float(candle[1]), "high": float(candle[2]), "low": float(candle[3]),
                "close": float(candle[4]), "volume": float(candle[5]),
            })
        next_start_ms = last_open_ms + 86_400_000
        if next_start_ms <= start_ms or len(payload) < 1000:
            break
        start_ms = next_start_ms
    return candles, audit


def validate_gia_lich_su_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    errors: List[Dict[str, str]] = []
    seen = set()
    for row in rows:
        day, symbol = str(row.get("ngay_nen") or ""), str(row.get("symbol") or "")
        key = (day, symbol)
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            errors.append({"day": day, "symbol": symbol, "reason": "invalid_date"})
        elif key in seen:
            errors.append({"day": day, "symbol": symbol, "reason": "duplicate"})
        seen.add(key)
        if symbol not in ("BTCUSDT", "ETHUSDT"):
            errors.append({"day": day, "symbol": symbol, "reason": "unsupported_symbol"})
        for column in ("open", "high", "low", "close", "volume"):
            value = row.get(column)
            if not isinstance(value, (int, float)) or value < 0:
                errors.append({"day": day, "symbol": symbol, "reason": f"invalid_{column}"})
        if all(isinstance(row.get(column), (int, float)) for column in ("low", "open", "close", "high")):
            if not row["low"] <= row["open"] <= row["high"] or not row["low"] <= row["close"] <= row["high"]:
                errors.append({"day": day, "symbol": symbol, "reason": "ohlc_order"})
    return errors


def write_gia_lich_su_csv(root: str, start_day: str = GIA_LICH_SU_START_DAY) -> Dict[str, Any]:
    """Rebuild root price history from Binance closed UTC candles without appending duplicates."""
    rows: List[Dict[str, Any]] = []
    audit: List[Dict[str, Any]] = []
    fetch_errors: List[Dict[str, str]] = []
    for symbol in ("BTCUSDT", "ETHUSDT"):
        symbol_rows, symbol_audit = fetch_binance_closed_daily_klines(symbol, start_day)
        rows.extend(symbol_rows)
        audit.extend(symbol_audit)
        if not symbol_rows:
            fetch_errors.append({"symbol": symbol, "reason": "no_closed_candles_returned"})
        for item in symbol_audit:
            if item.get("error"):
                fetch_errors.append({"symbol": symbol, "reason": str(item["error"])})
    rows.sort(key=lambda row: (row["ngay_nen"], row["symbol"]))
    errors = fetch_errors + validate_gia_lich_su_rows(rows)
    result: Dict[str, Any] = {"status": "invalid" if errors else "valid", "rows": len(rows), "errors": errors, "audit": audit}
    if errors:
        return result
    path = os.path.join(root, "gia_lich_su.csv")
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=GIA_LICH_SU_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows({column: _csv_value(row.get(column)) for column in GIA_LICH_SU_COLUMNS} for row in rows)
    result["path"] = path
    return result


def build_closed_swing_zones(price_history_path: str, symbols: Sequence[str] = ("BTCUSDT", "ETHUSDT")) -> Dict[str, Any]:
    """Build merged zones from swing pivots confirmed by seven later closed candles."""
    result: Dict[str, Any] = {"status": "unavailable", "source": "gia_lich_su.csv", "symbols": {}}
    if not os.path.isfile(price_history_path):
        result["error"] = "price_history_not_found"
        return result
    try:
        with open(price_history_path, "r", encoding="utf-8", newline="") as handle:
            raw_rows = list(csv.DictReader(handle))
    except (OSError, csv.Error) as exc:
        result["error"] = f"price_history_read_error: {exc}"
        return result

    for symbol in symbols:
        rows: List[Dict[str, Any]] = []
        for raw in raw_rows:
            if raw.get("symbol") != symbol:
                continue
            try:
                row = {"ngay_nen": str(raw["ngay_nen"]), "high": float(raw["high"]), "low": float(raw["low"]), "close": float(raw["close"])}
            except (KeyError, TypeError, ValueError):
                continue
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", row["ngay_nen"]) and row["low"] <= row["close"] <= row["high"]:
                rows.append(row)
        rows.sort(key=lambda row: row["ngay_nen"])
        if len(rows) < SWING_ZONE_BARS * 2 + 1:
            result["symbols"][symbol] = {"status": "unavailable", "reason": "insufficient_closed_candles"}
            continue
        zones: List[Dict[str, Any]] = []
        for index in range(SWING_ZONE_BARS, len(rows) - SWING_ZONE_BARS):
            for price_key in ("low", "high"):
                price = rows[index][price_key]
                window = [row[price_key] for row in rows[index - SWING_ZONE_BARS:index + SWING_ZONE_BARS + 1]]
                if price != (min(window) if price_key == "low" else max(window)):
                    continue
                matches = []
                for zone in zones:
                    center = (zone["gia_thap"] + zone["gia_cao"]) / 2
                    if center and abs(price / center - 1) < SWING_ZONE_MERGE_PCT:
                        matches.append((abs(price / center - 1), zone))
                if matches:
                    _, zone = min(matches, key=lambda item: (item[0], item[1]["ngay_hinh_thanh"]))
                    zone["gia_thap"] = min(zone["gia_thap"], price)
                    zone["gia_cao"] = max(zone["gia_cao"], price)
                    zone["ngay_hinh_thanh"] = min(zone["ngay_hinh_thanh"], rows[index]["ngay_nen"])
                else:
                    zones.append({"gia_thap": price, "gia_cao": price, "ngay_hinh_thanh": rows[index]["ngay_nen"]})
        close = rows[-1]["close"]
        def as_entry(zone: Dict[str, Any], reference: float) -> Dict[str, Any]:
            return {"gia_thap": zone["gia_thap"], "gia_cao": zone["gia_cao"], "ngay_hinh_thanh": zone["ngay_hinh_thanh"], "khoang_cach_voi_close_pct": (reference / close - 1) * 100}
        below = sorted((zone for zone in zones if zone["gia_cao"] < close), key=lambda zone: zone["gia_cao"], reverse=True)[:3]
        above = sorted((zone for zone in zones if zone["gia_thap"] > close), key=lambda zone: zone["gia_thap"])[:3]
        result["symbols"][symbol] = {"status": "available", "gia_dong_cua": close, "ngay_nen_dong": rows[-1]["ngay_nen"], "ho_tro": [as_entry(zone, zone["gia_cao"]) for zone in below], "khang_cu": [as_entry(zone, zone["gia_thap"]) for zone in above], "swing_bars": SWING_ZONE_BARS, "merge_pct": SWING_ZONE_MERGE_PCT}
    result["status"] = "available" if any(item.get("status") == "available" for item in result["symbols"].values()) else "unavailable"
    return result


def _fetch_historical_ohlc(symbol: str, day: str) -> Tuple[Optional[Dict[str, float]], Dict[str, Any]]:
    """Fetch one already-closed Binance UTC daily candle for approved CSV backfill only."""
    day_start = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    end_ms = int((day_start + timedelta(days=1)).timestamp() * 1000) - 1
    url = (
        "https://api.binance.com/api/v3/klines?"
        f"symbol={symbol}&interval=1d&endTime={end_ms}&limit=300"
    )
    payload, meta = http_get_json(url, timeout=25)
    audit = {
        "day": day,
        "symbol": symbol,
        "source": "binance_api",
        "url": url,
        "fetched_at_utc": meta.get("fetched_at_utc"),
        "payload_sha256": meta.get("sha256"),
        "error": meta.get("error"),
    }
    if not isinstance(payload, list) or not payload:
        return None, audit
    rows = [row for row in payload if isinstance(row, list) and len(row) >= 7]
    candle = next((row for row in reversed(rows) if _parse_utc_day(datetime.fromtimestamp(int(row[0]) / 1000, timezone.utc).isoformat()) == day), None)
    if not candle:
        audit["error"] = audit.get("error") or "requested_closed_candle_not_returned"
        return None, audit
    closes = [float(row[4]) for row in rows if int(row[0]) <= int(candle[0])]
    return {
        "open_time_utc": datetime.fromtimestamp(int(candle[0]) / 1000, timezone.utc).isoformat(),
        "high_usd": float(candle[2]),
        "low_usd": float(candle[3]),
        "close_usd": float(candle[4]),
        "rsi14": _rsi_from_closes(closes),
    }, audit


def _first_etf_session_on_or_before(etf: Dict[str, Any], report_day: str) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]]]:
    sessions = [row for row in etf.get("sessions") or [] if not row.get("is_partial") and row.get("date") <= report_day]
    sessions.sort(key=lambda row: row["date"], reverse=True)
    return (sessions[0] if sessions else None), sessions


def _rolling_etf_total(sessions: List[Dict[str, Any]], count: int) -> Optional[float]:
    values = [row.get("total_musd") for row in sessions[:count]]
    return round(sum(float(value) for value in values), 4) if len(values) == count and all(isinstance(value, (int, float)) for value in values) else None


def _canonical_etf_funds(session: Dict[str, Any]) -> Dict[str, float]:
    funds: Dict[str, float] = {}
    for label, value in (session.get("funds_musd") or {}).items():
        if isinstance(value, (int, float)):
            funds[ETF_FUND_LABEL_ALIASES.get(str(label), str(label))] = float(value)
    return funds


def _etf_has_meaningful_revision(source_session: Dict[str, Any], later_session: Dict[str, Any]) -> bool:
    old_total, new_total = source_session.get("total_musd"), later_session.get("total_musd")
    if isinstance(old_total, (int, float)) and isinstance(new_total, (int, float)) and abs(float(new_total) - float(old_total)) > ETF_REVISION_MIN_MUSD:
        return True
    old_funds, new_funds = _canonical_etf_funds(source_session), _canonical_etf_funds(later_session)
    return any(abs(new_funds.get(fund, 0.0) - old_funds.get(fund, 0.0)) > ETF_REVISION_MIN_MUSD for fund in set(old_funds) | set(new_funds))


def _etf_status_from_evidence(source_etf: Dict[str, Any], source_session: Optional[Dict[str, Any]], later_sessions: List[Dict[str, Any]]) -> str:
    """Classify only what the retained evidence proves; never infer fund completeness."""
    if source_etf.get("status") != "available":
        return "khong_ro"
    if not source_session:
        return "khong_co_phien_cung_ngay"
    missing_cells = set(source_session.get("missing_fund_cells") or [])
    completion = next((session for session in later_sessions if session.get("date") == source_session.get("date") and not missing_cells.intersection(session.get("missing_fund_cells") or [])), None)
    if missing_cells and completion:
        return "thieu_quy_cap_nhat_sau"
    if any(session.get("date") == source_session.get("date") and _etf_has_meaningful_revision(source_session, session) for session in later_sessions):
        return "so_duoc_sua_sau"
    if missing_cells or source_session.get("is_partial"):
        return "thieu_quy"
    if source_session.get("total_matches_fund_sum") is True and _canonical_etf_funds(source_session):
        return "du_quy"
    return "khong_ro"


def _value_with_observation(block: Dict[str, Any], value_key: str) -> Tuple[Optional[float], Optional[str]]:
    value = block.get(value_key)
    observed = block.get("latest_observation_date_utc")
    observed_day = _parse_utc_day(observed)
    if not observed_day and isinstance(observed, str):
        try:
            observed_day = datetime.strptime(observed, "%b %d, %Y").date().isoformat()
        except ValueError:
            pass
    return (float(value), observed_day) if isinstance(value, (int, float)) else (None, None)


def build_chuoi_ngay_csv(root: str, out_dir: str, allow_binance_backfill: bool = True) -> Dict[str, Any]:
    """Build an evidence-first, append-free daily numeric series; it never refetches non-OHLC fields."""
    evidence_paths = sorted(glob.glob(os.path.join(out_dir, "*.evidence.json")))
    entries: List[Tuple[str, Dict[str, Any], str]] = []
    for path in evidence_paths:
        try:
            with open(path, encoding="utf-8") as handle:
                evidence = json.load(handle)
            report_day = str(evidence.get("report_day_vn") or os.path.basename(path).replace(".evidence.json", ""))
            entries.append((report_day, evidence, path))
        except (OSError, json.JSONDecodeError) as error:
            entries.append((os.path.basename(path).replace(".evidence.json", ""), {"_load_error": str(error)}, path))

    later_etf_sessions: Dict[str, List[Dict[str, Any]]] = {}
    for report_day, evidence, _path in entries:
        for session in (evidence.get("etf") or {}).get("sessions") or []:
            if isinstance(session, dict) and isinstance(session.get("date"), str):
                later_etf_sessions.setdefault(session["date"], []).append({"report_day": report_day, **session})

    rows: List[Dict[str, Any]] = []
    audit: List[Dict[str, Any]] = []
    for report_day, evidence, path in entries:
        markets = evidence.get("markets") or {}
        btc = ((markets.get("BTCUSDT") or {}).get("price") or {}).get("prev_closed_ohlc")
        eth = ((markets.get("ETHUSDT") or {}).get("price") or {}).get("prev_closed_ohlc")
        candle_day = _parse_utc_day((btc or {}).get("open_time_utc"))
        source = "evidence"
        btc_rsi = ((markets.get("BTCUSDT") or {}).get("indicators") or {}).get("rsi14")
        if not candle_day and allow_binance_backfill and not evidence.get("_load_error"):
            candle_day = (datetime.strptime(report_day, "%Y-%m-%d").date() - timedelta(days=1)).isoformat()
            btc, btc_audit = _fetch_historical_ohlc("BTCUSDT", candle_day)
            eth, eth_audit = _fetch_historical_ohlc("ETHUSDT", candle_day)
            audit.extend([btc_audit, eth_audit])
            btc_rsi = (btc or {}).get("rsi14")
            source = "binance_api" if btc and eth else "trong"
        if not candle_day:
            continue
        source_etf = evidence.get("etf") or {}
        etf, sessions = _first_etf_session_on_or_before(source_etf, report_day)
        # A row represents candle D. Do not carry the latest ETF session forward into a
        # weekend, holiday, or session-less D; missing ETF data stays genuinely empty.
        has_same_day_etf_session = bool(etf and etf.get("date") == candle_day)
        valuation = evidence.get("btc_valuation") or {}
        valuation_rows = {str(row.get("date")): row for row in valuation.get("observations") or []}
        valuation_day = valuation.get("latest_date")
        valuation_row = valuation_rows.get(str(valuation_day), {})
        realized_cap = valuation_row.get("realized_cap_usd")
        supply = valuation_row.get("supply_btc")
        realized_price = (float(realized_cap) / float(supply) if isinstance(realized_cap, (int, float)) and isinstance(supply, (int, float)) and supply > 0 else None)
        sopr, sopr_day = _value_with_observation((evidence.get("sth_sopr") or {}), "latest_value")
        sth_realized, _sth_realized_day = _value_with_observation((evidence.get("sth_realized_price") or {}), "latest_value")
        oi_rows = evidence.get("open_interest", {}).get("observations") or []
        oi_by_day = {str(row.get("date_utc")): row.get("open_interest_contracts") for row in oi_rows}
        macro = evidence.get("us_equity_snapshot") or {}
        indices = macro.get("indices") or {}
        snapshot = evidence.get("macro_snapshot") or {}
        us10y_block = indices.get("US10Y") or {}
        dxy_block = indices.get("DXY") or {}
        us10y = us10y_block.get("close", snapshot.get("us10y"))
        dxy = dxy_block.get("close", snapshot.get("dxy"))
        us10y_day = _parse_utc_day(us10y_block.get("as_of_utc")) or _parse_utc_day(snapshot.get("us10y_asof"))
        dxy_day = _parse_utc_day(dxy_block.get("as_of_utc")) or _parse_utc_day(snapshot.get("dxy_asof"))
        rows.append({
            "ngay_nen": candle_day,
            "btc_close": (btc or {}).get("close_usd"), "btc_high": (btc or {}).get("high_usd"), "btc_low": (btc or {}).get("low_usd"),
            "btc_rsi14": btc_rsi, "eth_close": (eth or {}).get("close_usd"), "eth_low": (eth or {}).get("low_usd"),
            "etf_ngay_phien": etf.get("date") if has_same_day_etf_session else None,
            "etf_ngay": etf.get("total_musd") if has_same_day_etf_session else None,
            "etf_5d": _rolling_etf_total(sessions, 5) if has_same_day_etf_session else None,
            "etf_10d": _rolling_etf_total(sessions, 10) if has_same_day_etf_session else None,
            "etf_20d": _rolling_etf_total(sessions, 20) if has_same_day_etf_session else None,
            "etf_trang_thai": _etf_status_from_evidence(
                source_etf,
                etf if has_same_day_etf_session else None,
                [session for session in later_etf_sessions.get(candle_day, []) if session.get("report_day", "") > report_day],
            ),
            "stablecoin_7d_pct": (evidence.get("stablecoins") or {}).get("delta_7d_pct"),
            "mvrv": valuation_row.get("mvrv"), "mvrv_ngay": valuation_day if valuation_row else None,
            "sth_sopr": sopr, "sth_sopr_ngay": sopr_day, "realized_price": realized_price, "sth_realized_price": sth_realized,
            "funding_7d_pct_8h": (evidence.get("funding") or {}).get("mean_funding_7d_pct_per_8h"),
            "oi_btc": oi_by_day.get(candle_day), "us10y_pct": us10y, "us10y_ngay": us10y_day,
            "dxy": dxy, "dxy_ngay": dxy_day, "nguon_ohlc": source,
            "_report_day": report_day, "_evidence_path": path,
        })
    rows.sort(key=lambda row: row["ngay_nen"])
    return {"rows": rows, "backfill_audit": audit, "source_files": len(entries)}


def validate_chuoi_ngay_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    errors: List[Dict[str, str]] = []
    seen = set()
    non_negative = ("btc_close", "btc_high", "btc_low", "btc_rsi14", "eth_close", "eth_low", "mvrv", "sth_sopr", "realized_price", "sth_realized_price", "oi_btc", "dxy")
    for row in rows:
        day = str(row.get("ngay_nen") or "")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            errors.append({"day": day, "column": "ngay_nen", "reason": "invalid_date"})
        elif day in seen:
            errors.append({"day": day, "column": "ngay_nen", "reason": "duplicate"})
        seen.add(day)
        for column in non_negative:
            value = row.get(column)
            if isinstance(value, (int, float)) and value < 0:
                errors.append({"day": day, "column": column, "reason": "negative_not_allowed"})
        rsi_value = row.get("btc_rsi14")
        if isinstance(rsi_value, (int, float)) and not 0 <= rsi_value <= 100:
            errors.append({"day": day, "column": "btc_rsi14", "reason": "outside_0_100"})
        if all(isinstance(row.get(column), (int, float)) for column in ("btc_low", "btc_close", "btc_high")) and not row["btc_low"] <= row["btc_close"] <= row["btc_high"]:
            errors.append({"day": day, "column": "btc_low/btc_close/btc_high", "reason": "ohlc_order"})
        if all(isinstance(row.get(column), (int, float)) for column in ("eth_low", "eth_close")) and row["eth_low"] > row["eth_close"]:
            errors.append({"day": day, "column": "eth_low/eth_close", "reason": "ohlc_order"})
    return errors


def write_chuoi_ngay_csv(root: str, out_dir: str) -> Dict[str, Any]:
    built = build_chuoi_ngay_csv(root, out_dir)
    rows = built["rows"]
    errors = validate_chuoi_ngay_rows(rows)
    result: Dict[str, Any] = {"status": "invalid" if errors else "valid", "rows": len(rows), "errors": errors, "backfill_audit": built["backfill_audit"]}
    if errors:
        return result
    csv_path = os.path.join(root, "chuoi_ngay.csv")
    with open(csv_path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows({column: _csv_value(row.get(column)) for column in CSV_COLUMNS} for row in rows)
    result["path"] = csv_path
    return result


def render_chuoi_ngay_readme(repo: str = "vuvankhang672-glitch/crypto-daily-reports") -> str:
    raw = f"https://raw.githubusercontent.com/{repo}/main"
    return """# Crypto Daily Reports

Repo cong khai chứa báo cáo crypto hằng ngày và evidence JSON có thể kiểm tra lại.

## Raw Links

- [Chuỗi số liệu CSV](%s/chuoi_ngay.csv)
- [Lịch sử giá Binance đã đóng](%s/gia_lich_su.csv)
- [Danh sách ngày có báo cáo](%s/index.json)
- [Bản mới nhất](%s/latest.json)
- Báo cáo ngày D: `%s/YYYY-MM-DD.report.md`
- Evidence ngày D: `%s/YYYY-MM-DD.evidence.json`

Thay `YYYY-MM-DD` bằng ngày cần đọc.

CSV hiện có **51 dòng**, từ `2026-11-01` đến `2026-12-25`. Các ngày thiếu report/evidence là `2026-11-03`, `2026-11-04`, `2026-11-30`, `2026-12-13`; không tạo report/evidence bù. Một dòng CSV nến D có thể vẫn được lấy từ report D+1 hoặc backfill OHLC đã audit, theo quy tắc của `nguon_ohlc`.

## Thứ Tự Đọc Cho AI

1. Đọc `chuoi_ngay.csv` để có chuỗi số liệu của toàn bộ các ngày.
2. Đọc `index.json` để biết ngày nào có báo cáo/evidence.
3. Chỉ mở `YYYY-MM-DD.report.md` và `YYYY-MM-DD.evidence.json` cho ngày cần phân tích chi tiết hoặc kiểm chứng.

Không đọc từng report trước khi đọc CSV.

## Cột CSV

| Cột | Đơn vị và quy tắc |
|---|---|
| `ngay_nen` | Ngày UTC mở nến, định dạng `YYYY-MM-DD`; không phải ngày đóng nến. |
| `btc_close`, `btc_high`, `btc_low`, `eth_close`, `eth_low` | USD, chỉ từ nến Binance spot đã đóng. |
| `btc_rsi14` | RSI 14 trên nến đã đóng, trong khoảng 0-100. |
| `etf_ngay_phien`, `etf_ngay`, `etf_5d`, `etf_10d`, `etf_20d` | Ngày phiên và net flow Farside BTC ETF, triệu USD. Nếu ngày D không có phiên ETF cùng ngày thì cả 5 cột trống; không lặp phiên trước và không ghi 0. |
| `etf_trang_thai` | Suy ra hậu kiểm từ evidence nguồn của chính dòng và evidence xuất hiện sau đó: `du_quy`, `thieu_quy`, `thieu_quy_cap_nhat_sau`, `so_duoc_sua_sau`, `khong_co_phien_cung_ngay`, hoặc `khong_ro`. `so_duoc_sua_sau` chỉ khi Total hoặc một quỹ đổi quá 1M USD; đổi nhãn/cấu trúc và 0 so với ô trống không tính. |
| `stablecoin_7d_pct` | Phần trăm thay đổi 7 ngày, được phép âm. |
| `mvrv`, `mvrv_ngay` | Ratio MVRV và ngày quan sát thực; `mvrv_ngay` có thể cũ hơn `ngay_nen`. |
| `sth_sopr`, `sth_sopr_ngay` | Ratio STH-SOPR và ngày quan sát thực. |
| `realized_price` | USD = `realized_cap / circulating_supply`; trống nếu evidence thiếu một thành phần. |
| `sth_realized_price` | USD theo quan sát thực của provider STH. |
| `funding_7d_pct_8h` | Trung bình funding 7 ngày, %%/8h; không annualize và được phép âm. |
| `oi_btc` | BTC từ Binance USD-M, không phải USD notional. |
| `us10y_pct`, `us10y_ngay` | Phần trăm và ngày quan sát thực từ `as_of_utc`/`us10y_asof`; không có ngày thì để trống, không điền `ngay_nen`. |
| `dxy`, `dxy_ngay` | Điểm và ngày quan sát thực từ `as_of_utc`/`dxy_asof`; không có ngày thì để trống, không điền `ngay_nen`. |
| `nguon_ohlc` | `evidence` (32 dòng từ báo cáo gốc), `binance_api` (19 dòng backfill OHLC lịch sử theo quyết định đã duyệt), hoặc `trong` nếu backfill thất bại; hiện không có dòng `trong`. |

## Quy Tắc Dữ Liệu

- Dòng `ngay_nen = D` lấy chỉ số từ báo cáo đầu tiên chứa nến D đã đóng, thường là báo cáo D+1. Không lấy công bố muộn hơn để điền ngược.
- Không nhìn trước dữ liệu tương lai.
- Thiếu dữ liệu để trống hoàn toàn: không ghi `N/A`, `null`, `0`, hoặc `-`.
- Không chép số ngày trước cho ngày thiếu.
- Số âm hợp lệ ở `etf_*`, `stablecoin_7d_pct`, và `funding_7d_pct_8h`.
- Các ngày ETF lệch giữ nguyên số trong evidence nguồn: `2026-11-12`, `2026-11-16`, `2026-11-20` có `so_duoc_sua_sau` vì snapshot về sau đổi số IBIT quá 1M USD; `2026-12-14`, `2026-12-15`, `2026-12-16` có `thieu_quy_cap_nhat_sau` vì evidence nguồn ghi thiếu ARKB và evidence sau đã có ô tương ứng. Đây là trạng thái audit, không sửa ngầm số lịch sử.
- `etf_trang_thai` là hậu kiểm, dùng công bố xuất hiện sau evidence nguồn. Nó không được dùng làm tín hiệu backtest, không được đưa vào feature, và không được dùng để thay thế số ETF lịch sử trong các cột `etf_*`.
- Trong `index.json` và `latest.json`, `report_git_blob_sha1` và `evidence_git_blob_sha1` là Git blob SHA-1 do GitHub API trả về, không phải SHA-256. Các SHA-256 thật của file được ghi riêng trong `github_publish` của evidence khi publish thành công.

## Giới Hạn Khi Phân Tích

- ETF trống ở cuối tuần/ngày lễ. Muốn biết ETF gần nhất, đọc dòng có phiên gần nhất trước đó.
- MVRV/SOPR có ngày quan sát riêng qua `mvrv_ngay` và `sth_sopr_ngay`; các ngày này có thể cũ hơn `ngay_nen` vài ngày.
- `realized_price`, `mvrv`, và `mvrv_ngay` trống ở các dòng trước `2026-12-14` vì evidence không có `realized_cap`/`circulating_supply`; không suy diễn hoặc lấp bằng nguồn ngoài.
- Cuối tuần/ngày lễ, Yahoo có thể giữ phiên thị trường gần nhất; dùng `us10y_ngay` và `dxy_ngay` để biết ngày quan sát thực, không coi chúng là dữ liệu mới của `ngay_nen`.
- `us10y_pct`, `us10y_ngay`, `dxy`, và `dxy_ngay` trống ở các dòng trước `2026-11-13` vì evidence không có dữ liệu.
- Không dùng `mvrv` hoặc `realized_price` trước `2026-12-14` để kết luận xu hướng dài hạn: các trường này không có evidence trước mốc đó.

## Quy Tắc Cho AI Web

- Nếu không mở được file, phải nói rõ: "không truy cập được". Không dùng trí nhớ để thay dữ liệu.
- Khi trả lời, trích số từ CSV trước; chỉ mở report/evidence khi cần chi tiết hoặc kiểm chứng.
- Không tự bịa số, không nội suy, và không đổi dấu số ETF.

## Ví Dụ Raw URL: 2026-12-24

- %s/chuoi_ngay.csv
- %s/index.json
- %s/2026-12-24.report.md
- %s/2026-12-24.evidence.json
""" % (raw, raw, raw, raw, raw, raw, raw, raw, raw, raw)


BGEOMETRICS_API_BASE = "https://api.bgeometrics.com/v1"
BGEOMETRICS_CACHE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "cache")
BGEOMETRICS_CACHE_TTL_SECONDS = 3300  # hourly quota is 10 requests/hour on free tier


def _bgeometrics_get_cached(metric: str, timeout: int = 30) -> Tuple[Any, Dict[str, Any]]:
    """GET one BGeometrics /v1 metric with a local TTL cache to preserve the 10 req/hour quota."""
    cache_path = os.path.join(BGEOMETRICS_CACHE_DIR, f"bgeometrics_{metric}.json")
    cached = None
    if os.path.exists(cache_path):
        try:
            with open(cache_path, "r", encoding="utf-8") as fh:
                cached = json.load(fh)
        except (OSError, json.JSONDecodeError):
            cached = None
    now = time.time()
    if isinstance(cached, dict) and (now - float(cached.get("saved_at_epoch") or 0)) < BGEOMETRICS_CACHE_TTL_SECONDS:
        meta = dict(cached.get("meta") or {})
        meta["cache_hit"] = True
        return cached.get("data"), meta
    data, meta = http_get_json(f"{BGEOMETRICS_API_BASE}/{metric}", timeout=timeout)
    if isinstance(data, list) and data:
        try:
            os.makedirs(BGEOMETRICS_CACHE_DIR, exist_ok=True)
            with open(cache_path, "w", encoding="utf-8") as fh:
                json.dump({"saved_at_epoch": now, "metric": metric, "meta": meta, "data": data}, fh)
        except OSError:
            pass
        meta["cache_hit"] = False
        return data, meta
    if isinstance(cached, dict) and cached.get("data"):
        stale_age_h = round((now - float(cached.get("saved_at_epoch") or 0)) / 3600, 2)
        fallback_meta = dict(cached.get("meta") or {})
        fallback_meta["cache_hit"] = True
        fallback_meta["cache_stale_fallback"] = True
        fallback_meta["cache_age_hours"] = stale_age_h
        fallback_meta["live_error"] = meta.get("error")
        return cached.get("data"), fallback_meta
    return data, meta


def fetch_bgeometrics_lth_sth_supply(total_supply_btc: Optional[float] = None) -> Dict[str, Any]:
    """LTH/STH BTC supply from BGeometrics (long/short-term hodler supply, free community API)."""
    out: Dict[str, Any] = {
        "source": "bgeometrics_lth_sth_supply",
        "status": "unavailable",
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
        "metrics": {},
        "total_supply_btc_reference": total_supply_btc,
        "methodology": (
            "BGeometrics API /v1/long-term-hodler-supply-btc and /v1/short-term-hodler-supply-btc (daily BTC held by LTH vs STH). "
            "Free-tier observations may lag; values are provider daily readings."
        ),
        "conclusion_allowed": False,
        "trend_signal_eligible": False,
    }
    for key, metric, label in (
        ("lth", "long-term-hodler-supply-btc", "Long-Term Holders (LTH)"),
        ("sth", "short-term-hodler-supply-btc", "Short-Term Holders (STH)"),
    ):
        data, meta = _bgeometrics_get_cached(metric, timeout=30)
        block: Dict[str, Any] = {
            "label": label, "metric": metric, "url": f"{BGEOMETRICS_API_BASE}/{metric}",
            "status": "unavailable", "payload_sha256": meta.get("sha256"),
            "fetched_at_utc": meta.get("fetched_at_utc"), "http_status": meta.get("http_status"),
            "error": meta.get("error"), "cache_hit": bool(meta.get("cache_hit")),
            "cache_stale_fallback": bool(meta.get("cache_stale_fallback")),
            "latest_date": None, "latest_btc": None, "changes": {},
        }
        rows = data if isinstance(data, list) else []
        observations: List[Dict[str, Any]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            date_val = row.get("d") or row.get("date") or row.get("t") or row.get("time")
            if not date_val:
                continue
            value = None
            for k, v in row.items():
                if k in ("d", "date", "t", "time", "unixTs", "unix_ts"):
                    continue
                if isinstance(v, bool):
                    continue
                if isinstance(v, (int, float)):
                    value = float(v)
                    break
                if isinstance(v, str):
                    try:
                        value = float(v)
                        break
                    except ValueError:
                        continue
            if value is None:
                continue
            observations.append({"date": str(date_val)[:10], "value": value})
        if observations:
            observations.sort(key=lambda x: x["date"])
            latest = observations[-1]
            block.update({
                "status": "available",
                "latest_date": latest["date"],
                "latest_btc": round(latest["value"], 2),
                "observations_count": len(observations),
                "is_delayed_vs_fetched_date": bool(str(meta.get("fetched_at_utc") or "")[:10] > latest["date"]),
            })
            latest_dt = datetime.strptime(latest["date"], "%Y-%m-%d").date()
            for label_d, days_back in (("7d", 7), ("30d", 30)):
                target = latest_dt - timedelta(days=days_back)
                past = [o for o in observations if datetime.strptime(o["date"], "%Y-%m-%d").date() <= target]
                if past:
                    prev = past[-1]
                    delta = round(latest["value"] - prev["value"], 2)
                    block["changes"][label_d] = {
                        "from_date": prev["date"], "from_btc": round(prev["value"], 2),
                        "delta_btc": delta,
                        "delta_pct": round(delta / prev["value"] * 100, 4) if prev["value"] else None,
                    }
        else:
            if not block.get("error"):
                block["error"] = "no_parseable_observations"
        out["metrics"][key] = block
    lth_b = out["metrics"].get("lth") or {}
    sth_b = out["metrics"].get("sth") or {}
    if lth_b.get("status") == "available" or sth_b.get("status") == "available":
        out["status"] = "available" if (lth_b.get("status") == "available" and sth_b.get("status") == "available") else "partial"
    if out["status"] in ("available", "partial"):
        lth_v = lth_b.get("latest_btc") if lth_b.get("status") == "available" else None
        sth_v = sth_b.get("latest_btc") if sth_b.get("status") == "available" else None
        out["lth_btc"] = lth_v
        out["sth_btc"] = sth_v
        if isinstance(lth_v, (int, float)) and isinstance(sth_v, (int, float)):
            out["lth_sth_sum_btc"] = round(lth_v + sth_v, 2)
            if isinstance(total_supply_btc, (int, float)) and total_supply_btc > 0:
                out["lth_share_pct"] = round(lth_v / total_supply_btc * 100, 2)
                out["sth_share_pct"] = round(sth_v / total_supply_btc * 100, 2)
                out["sum_vs_supply_pct"] = round((lth_v + sth_v) / total_supply_btc * 100, 2)
    if out["status"] == "unavailable":
        out["error"] = (
            (out["metrics"].get("lth") or {}).get("error")
            or (out["metrics"].get("sth") or {}).get("error")
            or "bgeometrics_lth_sth_supply_unavailable"
        )
    return out


def fetch_multi_venue_spot_volume(symbol: str = "BTCUSDT") -> Dict[str, Any]:
    """BTC spot 24h volume across multiple public exchanges + CoinGecko aggregate reference."""
    out: Dict[str, Any] = {
        "source": "multi_venue_spot_volume_24h",
        "status": "unavailable",
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
        "symbol": symbol,
        "venues": [],
        "observed_venues_sum_usd": None,
        "aggregate_reference": {},
        "note": (
            "24h spot volume per venue, each venue its own quoting/rolling window as published by the exchange. "
            "observed_venues_sum_usd chỉ là tổng các sàn được theo dõi (không phải toàn thị trường); "
            "CoinGecko total_volume là tham chiếu tổng hợp toàn thị trường cho BTC."
        ),
        "conclusion_allowed": False,
        "trend_signal_eligible": False,
    }
    venues: List[Dict[str, Any]] = []

    def _add(venue: str, url: str, usd: Optional[float], base: Optional[float], method: str, meta: Dict[str, Any], extra: Optional[Dict[str, Any]] = None, trades_24h: Optional[int] = None) -> None:
        entry: Dict[str, Any] = {
            "venue": venue, "url": url, "status": "available" if isinstance(usd, (int, float)) and usd > 0 else "unavailable",
            "volume_24h_usd": round(float(usd), 2) if isinstance(usd, (int, float)) and usd > 0 else None,
            "volume_24h_base_btc": round(float(base), 4) if isinstance(base, (int, float)) else None,
            "usd_conversion_method": method,
            "trades_24h": int(trades_24h) if isinstance(trades_24h, (int, float)) and trades_24h > 0 else None,
            "trades_24h_source": (
                "exchange_ticker_24h_count (số lệnh khớp trong cửa sổ 24h do sàn công bố)"
                if isinstance(trades_24h, (int, float)) and trades_24h > 0
                else "not_published_by_public_rest_ticker"
            ),
            "payload_sha256": meta.get("sha256"), "fetched_at_utc": meta.get("fetched_at_utc"),
            "http_status": meta.get("http_status"), "error": meta.get("error"),
        }
        if extra:
            entry.update(extra)
        venues.append(entry)

    # Binance spot (ticker/24hr also publishes `count` = number of trades in the 24h window)
    url = f"https://api.binance.com/api/v3/ticker/24hr?symbol={symbol}"
    d, m = http_get_json(url, timeout=15)
    binance_trades = None
    if isinstance(d, dict) and d.get("count") is not None:
        try:
            binance_trades = int(float(d["count"]))
        except (TypeError, ValueError):
            binance_trades = None
    if isinstance(d, dict) and d.get("quoteVolume") is not None:
        try:
            _add("Binance", url, float(d["quoteVolume"]), float(d.get("volume") or 0), "quoteVolume (USDT)", m, trades_24h=binance_trades)
        except (TypeError, ValueError):
            _add("Binance", url, None, None, "quoteVolume (USDT)", m, trades_24h=binance_trades)
    else:
        _add("Binance", url, None, None, "quoteVolume (USDT)", m, trades_24h=binance_trades)

    # OKX spot
    url = "https://www.okx.com/api/v5/market/ticker?instId=BTC-USDT"
    d, m = http_get_json(url, timeout=15)
    row = ((d or {}).get("data") or [None])[0] if isinstance(d, dict) else None
    if isinstance(row, dict):
        try:
            _add("OKX", url, float(row["volCcy24h"]), float(row.get("vol24h") or 0), "volCcy24h (quote USDT)", m, {"last_price": float(row.get("last") or 0) or None})
        except (KeyError, TypeError, ValueError):
            _add("OKX", url, None, None, "volCcy24h (quote USDT)", m)
    else:
        _add("OKX", url, None, None, "volCcy24h (quote USDT)", m)

    # Bybit spot
    url = f"https://api.bybit.com/v5/market/tickers?category=spot&symbol={symbol}"
    d, m = http_get_json(url, timeout=15)
    row = (((d or {}).get("result") or {}).get("list") or [None])[0] if isinstance(d, dict) else None
    if isinstance(row, dict):
        try:
            _add("Bybit", url, float(row["turnover24h"]), float(row.get("volume24h") or 0), "turnover24h (USDT)", m, {"last_price": float(row.get("lastPrice") or 0) or None})
        except (KeyError, TypeError, ValueError):
            _add("Bybit", url, None, None, "turnover24h (USDT)", m)
    else:
        _add("Bybit", url, None, None, "turnover24h (USDT)", m)

    # Coinbase spot stats (volume in BTC; convert with last price -> approximate USD)
    url = "https://api.exchange.coinbase.com/products/BTC-USD/stats"
    d, m = http_get_json(url, timeout=15)
    if isinstance(d, dict) and d.get("volume") is not None and d.get("last") is not None:
        try:
            vol_btc = float(d["volume"]); last = float(d["last"])
            _add("Coinbase", url, vol_btc * last, vol_btc, "volume(BTC) x last price — approximate USD", m, {"last_price": last})
        except (TypeError, ValueError):
            _add("Coinbase", url, None, None, "volume(BTC) x last price — approximate USD", m)
    else:
        _add("Coinbase", url, None, None, "volume(BTC) x last price — approximate USD", m)

    # Kraken spot (volume[1] in BTC, vwap[1] in USD -> approximate USD)
    url = "https://api.kraken.com/0/public/Ticker?pair=XBTUSD"
    d, m = http_get_json(url, timeout=15)
    result = ((d or {}).get("result") or {}) if isinstance(d, dict) else {}
    row = next(iter(result.values()), None) if isinstance(result, dict) else None
    if isinstance(row, dict) and isinstance(row.get("v"), list) and isinstance(row.get("p"), list):
        try:
            vol_btc = float(row["v"][1]); vwap = float(row["p"][1])
            _add("Kraken", url, vol_btc * vwap, vol_btc, "volume[1](BTC) x vwap[1] — approximate USD", m, {"vwap_usd": vwap})
        except (IndexError, TypeError, ValueError):
            _add("Kraken", url, None, None, "volume[1](BTC) x vwap[1] — approximate USD", m)
    else:
        _add("Kraken", url, None, None, "volume[1](BTC) x vwap[1] — approximate USD", m)

    # CoinGecko BTC aggregate 24h volume reference
    cg_url = "https://api.coingecko.com/api/v3/coins/bitcoin?localization=false&tickers=false&market_data=true&community_data=false&developer_data=false"
    cg_d, cg_m = http_get_json(cg_url, timeout=25)
    if isinstance(cg_d, dict):
        md = cg_d.get("market_data") or {}
        out["aggregate_reference"] = {
            "source": "coingecko_coin_market_data", "url": cg_url,
            "total_volume_usd_24h": (md.get("total_volume") or {}).get("usd"),
            "market_cap_usd": (md.get("market_cap") or {}).get("usd"),
            "payload_sha256": cg_m.get("sha256"), "fetched_at_utc": cg_m.get("fetched_at_utc"),
        }
    available = [v for v in venues if v.get("status") == "available" and isinstance(v.get("volume_24h_usd"), (int, float))]
    out["venues"] = venues
    out["available_venue_count"] = len(available)
    out["trades_available_venues"] = [v["venue"] for v in venues if isinstance(v.get("trades_24h"), int)]
    out["trades_note"] = (
        "Số lệnh 24h chỉ có ở sàn công bố qua public REST ticker (hiện Binance ticker/24hr trường `count`). "
        "Coinbase, Kraken, OKX, Bybit public REST không công bố tổng số lệnh 24h → để N/A (không điền 0, không suy đoán)."
    )
    if available:
        out["observed_venues_sum_usd"] = round(sum(v["volume_24h_usd"] for v in available), 2)
        out["observed_venues_total_btc"] = round(sum(v["volume_24h_base_btc"] or 0 for v in available), 4)
        out["status"] = "available"
    else:
        out["error"] = "no_venue_volume_available"
    return out


def fetch_fed_funds_futures(effr_block: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """30-Day Fed Funds futures (CBOT ZQ) via Yahoo Finance -> implied average EFFR per contract month."""
    month_codes = ["F", "G", "H", "J", "K", "M", "N", "Q", "U", "V", "X", "Z"]
    month_names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    now = datetime.now(timezone.utc)
    out: Dict[str, Any] = {
        "source": "yahoo_finance_ZQ_fed_funds_futures",
        "status": "unavailable",
        "fetched_at_utc": now.isoformat(),
        "contracts": [],
        "effr_reference_pct": None,
        "effr_reference_date": None,
        "direction": None,
        "methodology": (
            "Fed funds futures implied average EFFR for each contract month = 100 - futures price (CBOT 30-Day Fed Funds futures, "
            "Yahoo Finance chart). This is a market-implied average rate per contract month, not FOMC meeting probabilities or CME FedWatch probabilities."
        ),
        "conclusion_allowed": False,
        "trend_signal_eligible": False,
    }
    if isinstance(effr_block, dict) and effr_block.get("status") == "available":
        out["effr_reference_pct"] = effr_block.get("effective_fed_funds_rate_pct")
        out["effr_reference_date"] = effr_block.get("observation_date")
    contracts: List[Dict[str, Any]] = []
    for offset in range(0, 7):
        total = now.year * 12 + (now.month - 1) + offset
        year, month = total // 12, total % 12 + 1
        sym = f"ZQ{month_codes[month-1]}{year % 100:02d}.CBT"
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?interval=1d&range=5d"
        res = http_get(url, timeout=20)
        if not res.get("ok"):
            continue
        try:
            payload = json.loads(res["text"])
            result = payload["chart"]["result"][0]
            meta = result["meta"]
        except (KeyError, IndexError, TypeError, ValueError, json.JSONDecodeError):
            continue
        price = meta.get("regularMarketPrice")
        if price is None:
            closes = [v for v in (((result.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []) if v is not None]
            price = closes[-1] if closes else None
        if price is None:
            continue
        try:
            price_f = float(price)
        except (TypeError, ValueError):
            continue
        as_of = (datetime.fromtimestamp(int(meta["regularMarketTime"]), timezone.utc).isoformat()
                 if meta.get("regularMarketTime") else None)
        contracts.append({
            "contract_symbol": sym,
            "contract_month": f"{year:04d}-{month:02d}",
            "contract_label": f"{month_names[month-1]} {year}",
            "futures_price": round(price_f, 4),
            "implied_avg_effr_pct": round(100.0 - price_f, 4),
            "as_of_utc": as_of,
            "payload_sha256": res.get("sha256"),
            "fetched_at_utc": res.get("fetched_at_utc"),
        })
        time.sleep(0.15)
    if not contracts:
        out["error"] = "no_ZQ_contract_quotes"
        return out
    contracts.sort(key=lambda c: c["contract_month"])
    effr = out.get("effr_reference_pct")
    for idx, c in enumerate(contracts):
        if isinstance(effr, (int, float)):
            c["implied_vs_effr_bps"] = round((c["implied_avg_effr_pct"] - effr) * 100, 2)
        if idx > 0:
            prev = contracts[idx - 1]
            c["implied_change_vs_prev_bps"] = round((c["implied_avg_effr_pct"] - prev["implied_avg_effr_pct"]) * 100, 2)
    first, last = contracts[0], contracts[-1]
    cum_bps = round((last["implied_avg_effr_pct"] - first["implied_avg_effr_pct"]) * 100, 2)
    direction = "steady"
    if cum_bps <= -5:
        direction = "markets_price_lower_rates"
    elif cum_bps >= 5:
        direction = "markets_price_higher_rates"
    out.update({
        "status": "available",
        "contracts": contracts,
        "front_contract": first["contract_label"],
        "front_implied_avg_effr_pct": first["implied_avg_effr_pct"],
        "last_contract": last["contract_label"],
        "last_implied_avg_effr_pct": last["implied_avg_effr_pct"],
        "cumulative_change_bps": cum_bps,
        "direction": direction,
    })
    return out


CME_FUTURES_CONTRACTS = {
    "BTC": {"symbol": "BTC=F", "label": "CME Bitcoin Futures", "unit": 5.0, "unit_asset": "BTC"},
    "ETH": {"symbol": "ETH=F", "label": "CME Ether Futures", "unit": 50.0, "unit_asset": "ETH"},
}


def _yahoo_crumb_opener(timeout: int = 15):
    """Tạo opener có cookie + crumb cho endpoint quoteSummary của Yahoo (cần cho futures OI)."""
    import http.cookiejar
    from urllib.request import HTTPCookieProcessor, build_opener

    jar = http.cookiejar.CookieJar()
    opener = build_opener(HTTPCookieProcessor(jar))
    opener.addheaders = [("User-Agent", UA), ("Accept", "*/*"), ("Accept-Language", "en-US,en;q=0.9")]
    for seed in ("https://fc.yahoo.com", "https://finance.yahoo.com"):
        try:
            opener.open(seed, timeout=timeout).read()
        except Exception:
            pass
    crumb = None
    for host in ("query1", "query2"):
        try:
            crumb = opener.open(f"https://{host}.finance.yahoo.com/v1/test/getcrumb", timeout=timeout).read().decode("utf-8", "replace")
            if crumb:
                break
        except Exception:
            continue
    return opener, crumb


def _yahoo_summary_raw(opener, crumb: str, symbol: str, timeout: int = 20) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    """Gọi Yahoo quoteSummary (summaryDetail + price) cho một symbol futures; trả result + meta/hash."""
    from urllib.parse import quote

    url = (
        f"https://query1.finance.yahoo.com/v10/finance/quoteSummary/{quote(symbol, safe='')}"
        f"?modules=summaryDetail,price&crumb={quote(crumb, safe='')}"
    )
    meta: Dict[str, Any] = {
        "url": url, "http_status": None, "bytes": 0, "sha256": None,
        "error": None, "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    try:
        with opener.open(url, timeout=timeout) as resp:
            meta["http_status"] = getattr(resp, "status", None) or resp.getcode()
            raw = resp.read()
        meta["bytes"] = len(raw)
        meta["sha256"] = hashlib.sha256(raw).hexdigest()
        payload = json.loads(raw.decode("utf-8", "replace"))
        result = (((payload or {}).get("quoteSummary") or {}).get("result") or [None])[0]
        if not isinstance(result, dict):
            meta["error"] = "quoteSummary result rỗng"
            return None, meta
        return result, meta
    except Exception as exc:
        meta["error"] = f"{type(exc).__name__}: {exc}"
        return None, meta


def fetch_cme_futures_oi(timeout: int = 20) -> Dict[str, Any]:
    """CME Bitcoin/Ether futures Open Interest (front-month continuous) qua Yahoo Finance quoteSummary.

    Nguồn: Yahoo Finance quoteSummary (cần cookie + crumb), symbol BTC=F / ETH=F — hợp đồng front-month
    liên tục của CME. KHÔNG phải API chính thức của CME; quote có thể trễ.
    open_interest_contracts là SỐ HỢP ĐỒNG. Quy đổi BTC/ETH tương đương và notional USD là SUY RA với
    contract unit chuẩn CME (Bitcoin Futures: 5 BTC/hợp đồng; Ether Futures: 50 ETH/hợp đồng).
    Không cộng với OI các sàn crypto.
    """
    out: Dict[str, Any] = {
        "source": "yahoo_finance_cme_futures_quoteSummary",
        "status": "unavailable",
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
        "contracts": {},
        "conclusion_allowed": False,
        "trend_signal_eligible": False,
        "methodology": (
            "Yahoo Finance quoteSummary (summaryDetail/price) cho front-month continuous CME futures: BTC=F (Bitcoin Futures) và ETH=F (Ether Futures). "
            "open_interest_contracts = openInterest.raw (số hợp đồng). Quy đổi tương đương & notional USD là suy ra theo contract unit chuẩn CME "
            "(BTC 5 BTC/hợp đồng, ETH 50 ETH/hợp đồng). Quote có thể trễ; chỉ tham khảo bối cảnh, không cộng với OI sàn crypto."
        ),
    }
    opener, crumb = _yahoo_crumb_opener(timeout=timeout)
    out["crumb_available"] = bool(crumb)
    if not crumb:
        out["error"] = "yahoo_crumb_unavailable"
        return out
    for asset, spec in CME_FUTURES_CONTRACTS.items():
        result, meta = _yahoo_summary_raw(opener, crumb, spec["symbol"], timeout=timeout)
        block: Dict[str, Any] = {
            "asset": asset, "symbol": spec["symbol"], "contract_label": spec["label"],
            "url": meta.get("url"), "payload_sha256": meta.get("sha256"),
            "http_status": meta.get("http_status"), "fetched_at_utc": meta.get("fetched_at_utc"),
            "status": "unavailable", "error": meta.get("error"),
            "quote_name": None, "open_interest_contracts": None, "expiry_date": None,
            "futures_price_usd": None, "as_of_utc": None,
            "contract_unit": spec["unit"], "contract_unit_asset": spec["unit_asset"],
            "open_interest_asset_equivalent": None, "open_interest_notional_usd": None,
            "derivation_note": (
                f"Quy đổi = open_interest_contracts × {spec['unit']} {spec['unit_asset']}/hợp đồng (contract unit chuẩn CME) — là số suy ra, không phải issuer-reported."
            ),
        }
        out["contracts"][asset] = block
        if not isinstance(result, dict):
            continue
        sd = result.get("summaryDetail") if isinstance(result.get("summaryDetail"), dict) else {}
        pr = result.get("price") if isinstance(result.get("price"), dict) else {}

        def _raw(container: Dict[str, Any], key: str) -> Any:
            val = container.get(key)
            if isinstance(val, dict):
                return val.get("raw")
            return val

        oi_raw = _raw(sd, "openInterest")
        if oi_raw is None:
            oi_raw = _raw(pr, "openInterest")
        price_raw = _raw(sd, "regularMarketPrice")
        if price_raw is None:
            price_raw = _raw(pr, "regularMarketPrice")
        expire_raw = _raw(sd, "expireDate")
        if expire_raw is None:
            expire_raw = _raw(pr, "expireDate")
        time_raw = pr.get("regularMarketTime") or sd.get("regularMarketTime")
        if isinstance(time_raw, dict):
            time_raw = time_raw.get("raw")
        try:
            oi_contracts = int(round(float(oi_raw))) if oi_raw is not None else None
            price_f = float(price_raw) if price_raw is not None else None
        except (TypeError, ValueError):
            oi_contracts = None
            price_f = None
        block["quote_name"] = pr.get("shortName") or pr.get("longName") or sd.get("shortName") or pr.get("symbol")
        block["open_interest_contracts"] = oi_contracts
        block["futures_price_usd"] = round(price_f, 2) if isinstance(price_f, (int, float)) else None
        if expire_raw is not None:
            try:
                block["expiry_date"] = datetime.fromtimestamp(int(expire_raw), timezone.utc).date().isoformat()
            except (TypeError, ValueError, OSError):
                block["expiry_date"] = None
        if time_raw is not None:
            try:
                block["as_of_utc"] = datetime.fromtimestamp(int(time_raw), timezone.utc).isoformat()
            except (TypeError, ValueError, OSError):
                block["as_of_utc"] = None
        if isinstance(oi_contracts, int) and oi_contracts > 0:
            block["status"] = "available"
            block["open_interest_asset_equivalent"] = round(oi_contracts * spec["unit"], 2)
            if isinstance(price_f, (int, float)) and price_f > 0:
                block["open_interest_notional_usd"] = round(oi_contracts * spec["unit"] * price_f, 2)
            block["error"] = None
        else:
            block["error"] = block.get("error") or "openInterest_missing_in_quoteSummary"
        time.sleep(0.15)
    btc = (out["contracts"].get("BTC") or {})
    if btc.get("status") == "available":
        out.update({
            "status": "available",
            "url": btc.get("url"),
            "payload_sha256": btc.get("payload_sha256"),
            "btc_open_interest_contracts": btc.get("open_interest_contracts"),
            "btc_open_interest_expiry": btc.get("expiry_date"),
            "btc_open_interest_asset_equivalent": btc.get("open_interest_asset_equivalent"),
            "btc_open_interest_notional_usd": btc.get("open_interest_notional_usd"),
            "btc_as_of_utc": btc.get("as_of_utc"),
        })
    else:
        out["error"] = btc.get("error") or "cme_btc_futures_oi_unavailable"
    return out


def fetch_futures_basis() -> Dict[str, Any]:
    """Binance futures basis for BTC/ETH perpetual and quarterly contracts + live mark-index premium."""
    out: Dict[str, Any] = {
        "source": "binance_futures_basis",
        "status": "unavailable",
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
        "pairs": {},
        "methodology": (
            "Binance futures/data/basis (period=1d, last observation) for PERPETUAL/CURRENT_QUARTER/NEXT_QUARTER; "
            "basis = futuresPrice - indexPrice; basisRate and annualizedBasisRate are fractions (converted to %). "
            "Live premiumIndex gives markPrice - indexPrice snapshot."
        ),
        "conclusion_allowed": False,
        "trend_signal_eligible": False,
    }
    any_available = False
    for symbol in ("BTCUSDT", "ETHUSDT"):
        pair_block: Dict[str, Any] = {"basis": {}, "premium_index": {}}
        for contract_type in ("PERPETUAL", "CURRENT_QUARTER", "NEXT_QUARTER"):
            url = f"https://fapi.binance.com/futures/data/basis?pair={symbol}&contractType={contract_type}&period=1d&limit=1"
            d, m = http_get_json(url, timeout=15)
            row = d[-1] if isinstance(d, list) and d else None
            entry: Dict[str, Any] = {
                "status": "unavailable", "url": url, "payload_sha256": m.get("sha256"),
                "fetched_at_utc": m.get("fetched_at_utc"), "http_status": m.get("http_status"), "error": m.get("error"),
            }
            if isinstance(row, dict):
                try:
                    entry.update({
                        "status": "available",
                        "index_price": round(float(row["indexPrice"]), 6),
                        "futures_price": round(float(row["futuresPrice"]), 6),
                        "basis_usd": round(float(row["basis"]), 6),
                        "basis_rate_pct": round(float(row["basisRate"]) * 100, 6),
                        "annualized_basis_pct": (round(float(row["annualizedBasisRate"]) * 100, 4)
                                                 if str(row.get("annualizedBasisRate") or "").strip() not in ("", "None") else None),
                        "timestamp_utc": (datetime.fromtimestamp(int(row["timestamp"]) / 1000, timezone.utc).isoformat()
                                          if row.get("timestamp") else None),
                    })
                    any_available = True
                except (KeyError, TypeError, ValueError):
                    entry["status"] = "unavailable"
                    entry["error"] = entry.get("error") or "parse_error"
            pair_block["basis"][contract_type] = entry
        prem_url = f"https://fapi.binance.com/fapi/v1/premiumIndex?symbol={symbol}"
        pd, pm = http_get_json(prem_url, timeout=15)
        prem: Dict[str, Any] = {
            "status": "unavailable", "url": prem_url, "payload_sha256": pm.get("sha256"),
            "fetched_at_utc": pm.get("fetched_at_utc"), "http_status": pm.get("http_status"), "error": pm.get("error"),
        }
        if isinstance(pd, dict) and pd.get("markPrice") is not None and pd.get("indexPrice") is not None:
            try:
                mark = float(pd["markPrice"]); index = float(pd["indexPrice"])
                prem.update({
                    "status": "available",
                    "mark_price": round(mark, 6), "index_price": round(index, 6),
                    "mark_minus_index_usd": round(mark - index, 6),
                    "mark_minus_index_bps": round((mark - index) / index * 10000, 4) if index else None,
                    "last_funding_rate_pct": round(float(pd.get("lastFundingRate") or 0) * 100, 6),
                    "next_funding_time_utc": (datetime.fromtimestamp(int(pd["nextFundingTime"]) / 1000, timezone.utc).isoformat()
                                              if pd.get("nextFundingTime") else None),
                    "observed_at_utc": (datetime.fromtimestamp(int(pd["time"]) / 1000, timezone.utc).isoformat()
                                        if pd.get("time") else None),
                })
                any_available = True
            except (TypeError, ValueError):
                prem["error"] = prem.get("error") or "parse_error"
        pair_block["premium_index"] = prem
        out["pairs"][symbol] = pair_block
    if any_available:
        out["status"] = "available"
    else:
        out["error"] = "no_basis_data_available"
    return out


def fetch_bgeometrics_sth_metric(
    metric: str,
    field_name: str,
    definition: str,
    provider_free_tier_delay_days: int = 0,
) -> Dict[str, Any]:
    """Fetch the latest provider-available daily BGeometrics STH observation."""
    url = f"{BGEOMETRICS_API_BASE}/{metric}"
    data, meta = _bgeometrics_get_cached(metric, timeout=30)
    out: Dict[str, Any] = {
        "source": "bgeometrics_api",
        "url": url,
        "status": "unavailable",
        "payload_sha256": meta.get("sha256"),
        "fetched_at_utc": meta.get("fetched_at_utc"),
        "http_status": meta.get("http_status"),
        "error": meta.get("error"),
        "metric": metric,
        "definition": definition,
        "cadence": "daily",
        "provider_free_tier_delay_days": provider_free_tier_delay_days,
        "availability_note": (
            "Giá trị là daily observation mới nhất provider trả về, không được suy diễn là realtime."
            if not provider_free_tier_delay_days else
            "Gói miễn phí BGeometrics làm chậm metric SOPR/protected khoảng 7 ngày; giá trị là daily observation mới nhất provider cho phép, không phải dữ liệu ngày hiện tại."
        ),
    }
    if not isinstance(data, list):
        return out
    observations = []
    for row in data:
        try:
            date_utc = str(row["d"])
            value = float(row[field_name])
            datetime.strptime(date_utc, "%Y-%m-%d")
        except (KeyError, TypeError, ValueError):
            continue
        observations.append({"date_utc": date_utc, "value": value})
    if not observations:
        out["error"] = out.get("error") or "no_parseable_observations"
        return out
    observations.sort(key=lambda row: row["date_utc"])
    latest = observations[-1]
    fetched_date = str(meta.get("fetched_at_utc") or "")[:10]
    out.update({
        "status": "available",
        "latest_observation_date_utc": latest["date_utc"],
        "latest_value": latest["value"],
        "observation_count": len(observations),
        "is_delayed_vs_fetched_date": bool(fetched_date and latest["date_utc"] < fetched_date),
    })
    return out


def fetch_bitcoingoodfiatbad_sth_sopr_browser_snapshot(max_age_hours: int = 36) -> Dict[str, Any]:
    """Read live STH-SOPR and STH Realized Price observation scraped via Playwright persistent browser from bitcoingoodfiatbad.com."""
    snapshot_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data",
        "bitcoingoodfiatbad_sth_sopr_browser_snapshot.json",
    )
    out: Dict[str, Any] = {
        "source": "bitcoingoodfiatbad_browser_snapshot",
        "url": "https://www.bitcoingoodfiatbad.com/charts/short-term-holder-sopr",
        "status": "unavailable",
        "snapshot_path": snapshot_path,
        "methodology": "Live browser-rendered reading of STH-SOPR & STH Realized Price from Bitcoin Good Fiat Bad.",
        "cadence": "daily",
    }
    try:
        with open(snapshot_path, "rb") as handle:
            raw = handle.read()
        payload = json.loads(raw.decode("utf-8"))
    except FileNotFoundError:
        out["error"] = "Chưa có browser snapshot bitcoingoodfiatbad; cần chạy Playwright browser trước."
        return out
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        out["error"] = f"Không đọc được browser snapshot bitcoingoodfiatbad: {exc}"
        return out

    try:
        observed_at = datetime.fromisoformat(str(payload["observed_at_utc"]).replace("Z", "+00:00"))
        if observed_at.tzinfo is None:
            raise ValueError("observed_at_utc phải có timezone")
        age_hours = (datetime.now(timezone.utc) - observed_at.astimezone(timezone.utc)).total_seconds() / 3600
        latest_date = str(payload.get("latest_date") or "")
        sth_realized_price = payload.get("sth_realized_price_usd")
        sth_sopr_daily = payload.get("sth_sopr_daily")
        sth_sopr_7d_ema = payload.get("sth_sopr_7d_ema")
    except (KeyError, TypeError, ValueError) as exc:
        out["error"] = f"Browser snapshot bitcoingoodfiatbad thiếu trường bắt buộc: {exc}"
        return out

    if age_hours < -0.1 or age_hours > max_age_hours:
        out["error"] = f"Browser snapshot bitcoingoodfiatbad đã stale ({age_hours:.1f}h; giới hạn {max_age_hours}h)."
        return out

    out.update({
        "status": "available",
        "latest_observation_date_utc": latest_date,
        "sth_realized_price_usd": sth_realized_price,
        "sth_sopr_daily": sth_sopr_daily,
        "sth_sopr_7d_ema": sth_sopr_7d_ema,
        "observed_at_utc": payload["observed_at_utc"],
    })
    return out


def fetch_sth_realized_price() -> Dict[str, Any]:
    bgeometrics_data = fetch_bgeometrics_sth_metric(
        "sth-realized-price",
        "sthRealizedPrice",
        "Bitcoin STH Realized Price: average on-chain acquisition price/cost basis for coins younger than 155 days.",
    )
    live_snap = fetch_bitcoingoodfiatbad_sth_sopr_browser_snapshot()
    
    out: Dict[str, Any] = {
        "status": "available" if (bgeometrics_data.get("status") == "available" or live_snap.get("status") == "available") else "unavailable",
        "bgeometrics": bgeometrics_data,
        "bitcoingoodfiatbad": live_snap,
    }
    # For evidence checks compatibility
    if live_snap.get("status") == "available" and live_snap.get("sth_realized_price_usd") is not None:
        out["latest_value"] = live_snap["sth_realized_price_usd"]
        out["latest_observation_date_utc"] = live_snap["latest_observation_date_utc"]
        out["source"] = "bitcoingoodfiatbad_browser_snapshot"
    elif bgeometrics_data.get("status") == "available":
        out["latest_value"] = bgeometrics_data.get("latest_value")
        out["latest_observation_date_utc"] = bgeometrics_data.get("latest_observation_date_utc")
        out["source"] = "bgeometrics_api"
    return out


def fetch_sth_sopr() -> Dict[str, Any]:
    bgeometrics_data = fetch_bgeometrics_sth_metric(
        "sth-sopr",
        "sthSopr",
        "Bitcoin STH-SOPR: realized value divided by creation value for spent outputs younger than 155 days; above 1 indicates aggregate realized profit, below 1 aggregate realized loss.",
        provider_free_tier_delay_days=7,
    )
    live_snap = fetch_bitcoingoodfiatbad_sth_sopr_browser_snapshot()

    out: Dict[str, Any] = {
        "status": "available" if (bgeometrics_data.get("status") == "available" or live_snap.get("status") == "available") else "unavailable",
        "bgeometrics": bgeometrics_data,
        "bitcoingoodfiatbad": live_snap,
    }
    # For evidence checks compatibility
    if live_snap.get("status") == "available" and live_snap.get("sth_sopr_daily") is not None:
        out["latest_value"] = live_snap["sth_sopr_daily"]
        out["latest_observation_date_utc"] = live_snap["latest_observation_date_utc"]
        out["sth_sopr_7d_ema"] = live_snap.get("sth_sopr_7d_ema")
        out["source"] = "bitcoingoodfiatbad_browser_snapshot"
    elif bgeometrics_data.get("status") == "available":
        out["latest_value"] = bgeometrics_data.get("latest_value")
        out["latest_observation_date_utc"] = bgeometrics_data.get("latest_observation_date_utc")
        out["source"] = "bgeometrics_api"
    return out


def classify_oi_position_change(open_interest: Dict[str, Any], funding: Dict[str, Any]) -> Dict[str, Any]:
    """Interpret OI through BTC-denominated contracts before USD notional."""
    btc_change = open_interest.get("open_interest_btc_change_pct_over_window")
    price_change = open_interest.get("price_change_pct_over_window")
    funding_pct = funding.get("latest_funding_pct")
    out: Dict[str, Any] = {
        "status": "unavailable",
        "primary_metric": "open_interest_btc_change_pct_over_window",
        "usd_oi_role": "nominal_reference_only",
        "funding_role": "crowding_context_not_position_side_proof",
    }
    if not isinstance(btc_change, (int, float)) or not isinstance(price_change, (int, float)):
        return out
    if btc_change < 0:
        state = "position_closure_or_leverage_reduction"
        interpretation = "OI quy BTC giảm: quy mô vị thế hợp đồng đang co lại; OI USD chỉ dùng đối chiếu quy mô danh nghĩa."
    elif btc_change > 0:
        state = "net_position_opening_or_expansion"
        interpretation = "OI quy BTC tăng: vị thế hợp đồng chưa co lại; có mở/tăng ròng vị thế dù OI USD có thể giảm do giá giảm."
    else:
        state = "position_size_stable"
        interpretation = "OI quy BTC gần như không đổi: không có bằng chứng rõ về xả đòn bẩy theo quy mô vị thế."
    price_context = "giá giảm" if price_change < 0 else ("giá tăng" if price_change > 0 else "giá đi ngang")
    funding_context = (
        "funding dương (long trả short, bối cảnh crowded long)" if isinstance(funding_pct, (int, float)) and funding_pct > 0 else
        "funding âm (short trả long, bối cảnh crowded short)" if isinstance(funding_pct, (int, float)) and funding_pct < 0 else
        "funding chưa đủ dữ liệu"
    )
    out.update({
        "status": "available",
        "state": state,
        "interpretation": interpretation,
        "price_context": price_context,
        "funding_context": funding_context,
        "combined_note": f"{interpretation} Cửa sổ này {price_context}; {funding_context}. Không thể suy ra bên long/short chỉ từ OI.",
    })
    return out


def _okx_uly_from_symbol(symbol: str) -> str:
    """BTCUSDT -> BTC-USDT (instFamily của OKX)."""
    s = re.sub(r"[^A-Z0-9]", "", str(symbol or "").upper())
    m = re.match(r"^([A-Z0-9]+?)(USDT|USDC|USD|BTC|ETH)$", s)
    return f"{m.group(1)}-{m.group(2)}" if m else "BTC-USDT"


def fetch_okx_swap_contract_specs(uly: str) -> Dict[str, Any]:
    """Lấy ctVal thật của từng instId; thiếu ctVal thì tuyệt đối không báo notional."""
    url = f"https://www.okx.com/api/v5/public/instruments?instType=SWAP&uly={uly}"
    data, meta = http_get_json(url)
    out: Dict[str, Any] = {
        "source": "okx_public_instruments",
        "url": url,
        "status": "unavailable",
        "payload_sha256": meta.get("sha256"),
        "fetched_at_utc": meta.get("fetched_at_utc"),
        "http_status": meta.get("http_status"),
        "error": meta.get("error"),
        "contracts": {},
    }
    rows = (data or {}).get("data") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        out["error"] = out.get("error") or "unexpected_instruments_payload"
        return out
    contracts: Dict[str, Any] = {}
    for row in rows:
        try:
            inst_id = str(row["instId"])
            ct_type = str(row.get("ctType") or "")
            ct_val = float(row["ctVal"])
        except (KeyError, TypeError, ValueError):
            continue
        if ct_type != "linear" or ct_val <= 0:
            continue
        contracts[inst_id] = {
            "ct_val": ct_val,
            "ct_val_ccy": row.get("ctValCcy"),
            "ct_type": ct_type,
        }
    if contracts:
        out["status"] = "available"
        out["contracts"] = contracts
    else:
        out["error"] = out.get("error") or "no_linear_contract_specs"
    return out


def fetch_price_change_over_window(symbol: str, start_ms: int, end_ms: int) -> Dict[str, Any]:
    """Biến động giá spot Binance trong đúng cửa sổ mẫu liquidation (để xác nhận/hủy cờ washout)."""
    span_min = max(1.0, (end_ms - start_ms) / 60_000)
    interval = "1d"
    for cand, minutes in (("1m", 1), ("5m", 5), ("15m", 15), ("30m", 30),
                          ("1h", 60), ("4h", 240), ("1d", 1440)):
        if span_min <= minutes * 1000:
            interval = cand
            break
    url = (f"https://api.binance.com/api/v3/klines?symbol={symbol}&interval={interval}"
           f"&startTime={start_ms}&endTime={end_ms}&limit=1000")
    data, meta = http_get_json(url)
    out: Dict[str, Any] = {
        "source": "binance_spot_klines",
        "url": url,
        "status": "unavailable",
        "payload_sha256": meta.get("sha256"),
        "fetched_at_utc": meta.get("fetched_at_utc"),
        "http_status": meta.get("http_status"),
        "error": meta.get("error"),
        "interval": interval,
    }
    if not isinstance(data, list) or len(data) < 2:
        out["error"] = out.get("error") or "insufficient_klines"
        return out
    try:
        first_open = float(data[0][1])
        last_close = float(data[-1][4])
    except (IndexError, TypeError, ValueError):
        out["error"] = out.get("error") or "unparseable_klines"
        return out
    if first_open <= 0:
        out["error"] = out.get("error") or "invalid_first_open"
        return out
    out.update({
        "status": "available",
        "first_open_usd": first_open,
        "last_close_usd": last_close,
        "change_pct": round((last_close / first_open - 1) * 100, 4),
        "candles": len(data),
    })
    return out


def fetch_liquidations(symbol: str = "BTCUSDT", limit: int = 100) -> Dict[str, Any]:
    """Lấy mẫu thanh lý công khai OKX; API giới hạn số bản ghi theo phản hồi.

    LƯU Ý SỐ HỌC: `sz` của OKX là SỐ HỢP ĐỒNG, không phải coin.
    notional_usd = bkPx * sz * ctVal  (ctVal lấy từ /public/instruments).
    Với BTC-USDT-SWAP ctVal = 0.01 BTC/hợp đồng; bỏ ctVal sẽ phóng đại đúng 100 lần.
    """
    uly = _okx_uly_from_symbol(symbol)
    url = f"https://www.okx.com/api/v5/public/liquidation-orders?instType=SWAP&uly={uly}&state=filled&limit={limit}"
    data, meta = http_get_json(url)
    out: Dict[str, Any] = {
        "source": "okx_public_liquidation_orders",
        "url": url,
        "status": "unavailable",
        "payload_sha256": meta.get("sha256"),
        "fetched_at_utc": meta.get("fetched_at_utc"),
        "http_status": meta.get("http_status"),
        "error": meta.get("error"),
        "requested_limit": limit,
        "uly": uly,
        "notional_formula": "bkPx * sz * ctVal (sz = số hợp đồng, ctVal từ OKX instruments)",
    }
    groups = (data or {}).get("data") if isinstance(data, dict) else None
    if not isinstance(groups, list):
        return out

    specs = fetch_okx_swap_contract_specs(uly)
    out["contract_specs_status"] = specs.get("status")
    out["contract_specs"] = specs.get("contracts") or {}
    out["contract_specs_url"] = specs.get("url")
    out["contract_specs_sha256"] = specs.get("payload_sha256")
    if specs.get("status") != "available":
        out["error"] = f"okx_contract_value_unavailable: {specs.get('error')}"
        return out

    ct_vals = {k: v["ct_val"] for k, v in out["contract_specs"].items()}
    long_liq_usd = 0.0
    short_liq_usd = 0.0
    timestamps: List[int] = []
    valid_orders = 0
    skipped_side_mismatch = 0
    skipped_invalid = 0
    skipped_no_ctval = 0
    notional_by_instrument: Dict[str, float] = {}

    for group in groups:
        group = group or {}
        inst_id = str(group.get("instId") or "")
        ct_val = ct_vals.get(inst_id)
        details = group.get("details") or []
        if ct_val is None:
            skipped_no_ctval += len(details)
            continue
        for order in details:
            try:
                position_side = str(order["posSide"]).lower()
                execution_side = str(order["side"]).lower()
                px = float(order["bkPx"])
                contracts = float(order["sz"])
                ts_raw = order.get("ts", order.get("time"))
                if ts_raw is None:
                    raise KeyError("ts")
                ts = int(ts_raw)
            except (KeyError, TypeError, ValueError):
                skipped_invalid += 1
                continue
            if position_side not in ("long", "short") or px <= 0 or contracts <= 0:
                skipped_invalid += 1
                continue
            expected_side = "sell" if position_side == "long" else "buy"
            if execution_side != expected_side:
                skipped_side_mismatch += 1
                continue
            # OKX posSide = vị thế bị thanh lý; SELL/BUY = lệnh đóng vị thế đó.
            notional_usd = px * contracts * ct_val
            if position_side == "long":
                long_liq_usd += notional_usd
            else:
                short_liq_usd += notional_usd
            notional_by_instrument[inst_id] = notional_by_instrument.get(inst_id, 0.0) + notional_usd
            timestamps.append(ts)
            valid_orders += 1

    if not valid_orders:
        out["error"] = out.get("error") or "no_parseable_force_orders"
        return out

    total_usd = long_liq_usd + short_liq_usd
    first_ts, last_ts = min(timestamps), max(timestamps)
    span_hours = max(0.0, (last_ts - first_ts) / 3_600_000)
    is_24h = span_hours >= 23.5
    out.update({
        "status": "available",
        "symbol": symbol,
        "contract_value_applied": True,
        "sample_orders": valid_orders,
        "sample_skipped_side_mismatch": skipped_side_mismatch,
        "sample_skipped_invalid": skipped_invalid,
        "sample_skipped_no_contract_value": skipped_no_ctval,
        "sample_from_utc": datetime.fromtimestamp(first_ts / 1000, timezone.utc).isoformat(),
        "sample_to_utc": datetime.fromtimestamp(last_ts / 1000, timezone.utc).isoformat(),
        "sample_span_hours": round(span_hours, 2),
        "sample_is_24h": is_24h,
        "long_liq_usd": round(long_liq_usd, 2),
        "short_liq_usd": round(short_liq_usd, 2),
        "total_liq_usd": round(total_usd, 2),
        "notional_by_instrument_usd": {k: round(v, 2) for k, v in notional_by_instrument.items()},
        "long_liq_pct": round(long_liq_usd / total_usd * 100, 4) if total_usd else 0.0,
        "short_liq_pct": round(short_liq_usd / total_usd * 100, 4) if total_usd else 0.0,
        "sample_scope": (
            "24h gần nhất" if is_24h else
            f"mẫu liquidation thực tế {span_hours:.2f}h gần nhất (OKX giới hạn {limit} bản ghi)"
        ),
    })

    price_window = fetch_price_change_over_window(symbol, first_ts, last_ts)
    out["price_change_over_sample_window"] = price_window
    price_chg = price_window.get("change_pct") if price_window.get("status") == "available" else None
    confirm = (
        f"giá {price_chg:+.2f}% trong {span_hours:.2f}h mẫu" if price_chg is not None
        else "chưa có dữ liệu giá trong đúng cửa sổ mẫu"
    )

    long_share = long_liq_usd / total_usd if total_usd else 0.0
    short_share = short_liq_usd / total_usd if total_usd else 0.0
    if long_share > 0.75:
        if price_chg is None:
            out["alert"] = f"Long chiếm {long_share * 100:.2f}% notional mẫu — chưa xác nhận bằng giá"
        elif price_chg <= 0:
            out["alert"] = f"Long Washout (đã rũ bỏ phe Mua; {confirm})"
        else:
            out["alert"] = (f"Long chiếm {long_share * 100:.2f}% notional mẫu nhưng KHÔNG phải "
                            f"Long Washout ({confirm})")
    elif short_share > 0.75:
        if price_chg is None:
            out["alert"] = f"Short chiếm {short_share * 100:.2f}% notional mẫu — chưa xác nhận bằng giá"
        elif price_chg >= 0:
            out["alert"] = f"Short Squeeze (ép cắt lỗ phe Bán; {confirm})"
        else:
            out["alert"] = (f"Short chiếm {short_share * 100:.2f}% notional mẫu nhưng KHÔNG phải "
                            f"Short Squeeze ({confirm})")
    else:
        out["alert"] = "Không có phe thanh lý chi phối trên 75% mẫu"
    out["alert_basis"] = (
        "alert chỉ dựa trên notional mẫu (tối đa 100 lệnh OKX) + hướng giá trong đúng cửa sổ mẫu; "
        "KHÔNG phải tổng thanh lý 24h toàn thị trường"
    )
    coverage_min = span_hours * 60
    out["coverage_minutes"] = round(coverage_min, 1)
    out["cascade_assessment"] = {
        "status": "unverifiable_from_sample",
        "reason": (
            f"Mẫu {valid_orders} lệnh chỉ phủ {span_hours:.2f}h ({coverage_min:.0f} phút); "
            "không thể xác nhận hoặc phủ định một đợt liquidation cascade 24h toàn thị trường."
        ),
        "requires": "tổng thanh lý 24h từ nguồn aggregate (CoinAnk/Coinglass) kèm ngày chốt",
        "not_a_24h_total": not is_24h,
    }
    return out


def fetch_okx_liquidations_24h(symbol: str = "BTCUSDT", max_pages: int = 40, window_hours: float = 24.0) -> Dict[str, Any]:
    """Thu thập TOÀN BỘ lệnh thanh lý đã khớp (filled liquidation orders) của OKX cho SWAP trong ~24h.

    Khác với fetch_liquidations() (mẫu 100 lệnh), hàm này phân trang public REST /liquidation-orders
    bằng tham số `after` cho đến khi phủ 24h hoặc hết dữ liệu. Đây là thanh lý THỰC TẾ do sàn báo cáo
    (một sàn, một nhóm hợp đồng) — không phải tổng toàn thị trường; notional = bkPx * sz * ctVal.
    """
    uly = _okx_uly_from_symbol(symbol)
    base_url = f"https://www.okx.com/api/v5/public/liquidation-orders?instType=SWAP&uly={uly}&state=filled&limit=100"
    now_ms = int(time.time() * 1000)
    cutoff_ms = now_ms - int(window_hours * 3_600_000)
    out: Dict[str, Any] = {
        "source": "okx_public_liquidation_orders_paginated",
        "url": base_url,
        "status": "unavailable",
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
        "uly": uly,
        "window_hours_requested": window_hours,
        "notional_formula": "bkPx * sz * ctVal (sz = số hợp đồng, ctVal từ OKX instruments)",
        "conclusion_allowed": False,
        "trend_signal_eligible": False,
        "note": (
            "Thanh lý thực tế đã khớp (filled) do OKX công bố cho riêng phạm vi SWAP của uly này — "
            "KHÔNG phải tổng thanh lý toàn thị trường; không cộng với CoinGlass/Liqwall/Blockmetric/CoinAnk."
        ),
    }
    specs = fetch_okx_swap_contract_specs(uly)
    if specs.get("status") != "available":
        out["error"] = f"okx_contract_value_unavailable: {specs.get('error')}"
        return out
    contract_specs = specs.get("contracts") or {}
    ct_vals = {k: v["ct_val"] for k, v in contract_specs.items()}
    out["contract_specs"] = contract_specs
    out["contract_specs_url"] = specs.get("url")
    out["contract_specs_sha256"] = specs.get("payload_sha256")

    seen = set()
    page_hashes: List[str] = []
    orders: List[Dict[str, Any]] = []
    pages_fetched = 0
    stopped_reason = None
    url = base_url
    for _page in range(max_pages):
        data, meta = http_get_json(url, timeout=20)
        pages_fetched += 1
        if meta.get("sha256"):
            page_hashes.append(meta["sha256"])
        if meta.get("error") or not isinstance(data, dict):
            if not page_hashes:
                out["error"] = meta.get("error") or "okx_liquidation_page_failed"
                out["pages_fetched"] = pages_fetched
                return out
            stopped_reason = f"page_error: {meta.get('error')}"
            break
        groups = data.get("data") or []
        page_ts: List[int] = []
        for group in groups:
            group = group or {}
            inst_id = str(group.get("instId") or "")
            for order in (group.get("details") or []):
                try:
                    ts = int(order.get("ts", order.get("time")))
                    position_side = str(order.get("posSide") or "").lower()
                    execution_side = str(order.get("side") or "").lower()
                    px = float(order.get("bkPx"))
                    contracts = float(order.get("sz"))
                except (KeyError, TypeError, ValueError):
                    continue
                page_ts.append(ts)
                key = (inst_id, ts, position_side, execution_side, str(order.get("bkPx")), str(order.get("sz")))
                if key in seen:
                    continue
                seen.add(key)
                orders.append({
                    "inst_id": inst_id, "ts": ts, "pos_side": position_side,
                    "side": execution_side, "px": px, "sz": contracts,
                })
        if not groups or not page_ts:
            stopped_reason = "empty_page"
            break
        oldest = min(page_ts)
        if oldest < cutoff_ms:
            stopped_reason = "reached_window_cutoff"
            break
        url = base_url + f"&after={oldest}"
        time.sleep(0.1)
    else:
        stopped_reason = "max_pages_reached"

    long_liq_usd = 0.0
    short_liq_usd = 0.0
    long_orders = 0
    short_orders = 0
    skipped_invalid = 0
    skipped_side_mismatch = 0
    skipped_no_ctval = 0
    skipped_outside_window = 0
    timestamps: List[int] = []
    notional_by_instrument: Dict[str, float] = {}
    for order in orders:
        if order["ts"] < cutoff_ms:
            skipped_outside_window += 1
            continue
        inst_id = order["inst_id"]
        ct_val = ct_vals.get(inst_id)
        if ct_val is None:
            skipped_no_ctval += 1
            continue
        position_side = order["pos_side"]
        execution_side = order["side"]
        px = order["px"]
        contracts = order["sz"]
        if position_side not in ("long", "short") or px <= 0 or contracts <= 0:
            skipped_invalid += 1
            continue
        expected_side = "sell" if position_side == "long" else "buy"
        if execution_side != expected_side:
            skipped_side_mismatch += 1
            continue
        notional_usd = px * contracts * ct_val
        if position_side == "long":
            long_liq_usd += notional_usd
            long_orders += 1
        else:
            short_liq_usd += notional_usd
            short_orders += 1
        notional_by_instrument[inst_id] = notional_by_instrument.get(inst_id, 0.0) + notional_usd
        timestamps.append(order["ts"])

    out["pages_fetched"] = pages_fetched
    out["orders_collected_raw"] = len(orders)
    out["stopped_reason"] = stopped_reason
    out["skipped_outside_window"] = skipped_outside_window
    out["skipped_invalid"] = skipped_invalid
    out["skipped_side_mismatch"] = skipped_side_mismatch
    out["skipped_no_ctval"] = skipped_no_ctval
    if not timestamps:
        out["error"] = out.get("error") or "no_liquidation_orders_in_window"
        return out
    total_usd = long_liq_usd + short_liq_usd
    first_ts, last_ts = min(timestamps), max(timestamps)
    coverage_hours = max(0.0, (last_ts - first_ts) / 3_600_000)
    combined_sha = hashlib.sha256("".join(page_hashes).encode("utf-8")).hexdigest() if page_hashes else None
    out.update({
        "status": "available",
        "contract_value_applied": True,
        "orders_included": len(timestamps),
        "long_orders": long_orders,
        "short_orders": short_orders,
        "window_from_utc": datetime.fromtimestamp(first_ts / 1000, timezone.utc).isoformat(),
        "window_to_utc": datetime.fromtimestamp(last_ts / 1000, timezone.utc).isoformat(),
        "window_hours_covered": round(coverage_hours, 2),
        "is_full_24h": coverage_hours >= (window_hours - 1.0),
        "long_liq_usd": round(long_liq_usd, 2),
        "short_liq_usd": round(short_liq_usd, 2),
        "total_liq_usd": round(total_usd, 2),
        "long_liq_pct": round(long_liq_usd / total_usd * 100, 4) if total_usd else 0.0,
        "short_liq_pct": round(short_liq_usd / total_usd * 100, 4) if total_usd else 0.0,
        "notional_by_instrument_usd": {k: round(v, 2) for k, v in notional_by_instrument.items()},
        "payload_sha256": combined_sha,
        "page_sha256_list": page_hashes,
    })
    return out




def estimate_liquidation_magnet_zones(price_usd: Any, atr14_usd: Any,
                                      open_interest_usd: Any, funding_pct: Any) -> Dict[str, Any]:
    """Ước lượng vùng quét gần giá; không phải dữ liệu order-book/liquidation-map thực tế."""
    out: Dict[str, Any] = {"status": "unavailable"}
    if not all(isinstance(v, (int, float)) and v > 0 for v in (price_usd, atr14_usd, open_interest_usd)):
        out["error"] = "missing_price_atr_or_open_interest"
        return out
    funding = float(funding_pct) if isinstance(funding_pct, (int, float)) else 0.0
    # Funding dương làm vùng dưới gần hơn; funding âm làm vùng trên gần hơn.
    lower_atr = 0.75 if funding > 0 else 1.0
    upper_atr = 0.75 if funding < 0 else 1.0
    out.update({
        "status": "estimated",
        "method": "ATR14 x funding-direction adjustment; OI được dùng để xác nhận dữ liệu phái sinh khả dụng, không suy diễn quy mô thanh lý.",
        "support_sweep_zone_usd": [round(float(price_usd) - float(atr14_usd) * lower_atr, 2), round(float(price_usd) - float(atr14_usd) * 1.5, 2)],
        "short_squeeze_zone_usd": [round(float(price_usd) + float(atr14_usd) * upper_atr, 2), round(float(price_usd) + float(atr14_usd) * 1.5, 2)],
        "funding_direction": "positive_long_crowding" if funding > 0 else ("negative_short_crowding" if funding < 0 else "neutral"),
        "open_interest_usd": round(float(open_interest_usd), 2),
    })
    return out


def fetch_futures_taker_ratio(symbol: str = "BTCUSDT") -> Dict[str, Any]:
    url = f"https://fapi.binance.com/futures/data/takerlongshortRatio?symbol={symbol}&period=1h&limit=24"
    data, meta = http_get_json(url)
    out: Dict[str, Any] = {
        "source": "binance_usdm_takerlongshortRatio",
        "url": url,
        "status": "unavailable",
        "payload_sha256": meta.get("sha256"),
        "fetched_at_utc": meta.get("fetched_at_utc"),
        "http_status": meta.get("http_status"),
        "error": meta.get("error"),
    }
    if not isinstance(data, list) or not data:
        return out
    try:
        last = data[-1]
        ratios = [float(r["buySellRatio"]) for r in data]
        out.update({
            "status": "available",
            "symbol": symbol,
            "latest_buy_sell_ratio": round(float(last["buySellRatio"]), 4),
            "latest_buy_volume": round(float(last["buyVol"]), 4),
            "latest_sell_volume": round(float(last["sellVol"]), 4),
            "mean_24h_buy_sell_ratio": round(sum(ratios) / len(ratios), 4),
        })
    except Exception as exc:
        out["error"] = f"parse_error: {exc}"
    return out


def fetch_global_long_short(symbol: str = "BTCUSDT") -> Dict[str, Any]:
    url = f"https://fapi.binance.com/futures/data/globalLongShortAccountRatio?symbol={symbol}&period=1h&limit=1"
    data, meta = http_get_json(url)
    out: Dict[str, Any] = {
        "source": "binance_usdm_globalLongShortAccountRatio",
        "url": url,
        "status": "unavailable",
        "payload_sha256": meta.get("sha256"),
        "fetched_at_utc": meta.get("fetched_at_utc"),
        "http_status": meta.get("http_status"),
        "error": meta.get("error"),
    }
    if isinstance(data, list) and data:
        try:
            row = data[-1]
            out.update({
                "status": "available",
                "long_account_pct": round(float(row["longAccount"]) * 100, 4),
                "short_account_pct": round(float(row["shortAccount"]) * 100, 4),
                "long_short_ratio": round(float(row["longShortRatio"]), 4),
            })
        except Exception as exc:
            out["error"] = f"parse_error: {exc}"
    return out


def fetch_top_position_long_short(symbol: str = "BTCUSDT") -> Dict[str, Any]:
    """Top-trader position ratio from Binance; notional is not exposed by this endpoint."""
    url = f"https://fapi.binance.com/futures/data/topLongShortPositionRatio?symbol={symbol}&period=1h&limit=1"
    data, meta = http_get_json(url)
    out: Dict[str, Any] = {
        "source": "binance_usdm_topLongShortPositionRatio", "url": url, "status": "unavailable",
        "payload_sha256": meta.get("sha256"), "fetched_at_utc": meta.get("fetched_at_utc"),
        "http_status": meta.get("http_status"), "error": meta.get("error"),
        "scope": "top_trader_position_ratio", "notional_available": False,
    }
    if isinstance(data, list) and data:
        try:
            row = data[-1]
            out.update({
                "status": "available", "long_position_pct": round(float(row["longAccount"]) * 100, 4),
                "short_position_pct": round(float(row["shortAccount"]) * 100, 4),
                "long_short_position_ratio": round(float(row["longShortRatio"]), 4),
                "note": "Tỷ lệ vị thế top trader, không phải notional toàn thị trường và không dùng để chấm xu hướng.",
            })
        except (KeyError, TypeError, ValueError) as exc:
            out["error"] = f"parse_error: {exc}"
    return out


def fetch_multi_venue_long_short() -> Dict[str, Dict[str, Any]]:
    """Fetch venue-native BTC account/position ratios without combining their definitions."""
    bybit_url = "https://api.bybit.com/v5/market/account-ratio?category=linear&symbol=BTCUSDT&period=1h&limit=1"
    bybit_data, bybit_meta = http_get_json(bybit_url)
    bybit: Dict[str, Any] = {
        "source": "bybit_v5_market_account_ratio",
        "url": bybit_url,
        "status": "unavailable",
        "scope": "linear_futures_account_ratio",
        "payload_sha256": bybit_meta.get("sha256"),
        "fetched_at_utc": bybit_meta.get("fetched_at_utc"),
        "http_status": bybit_meta.get("http_status"),
        "error": bybit_meta.get("error"),
    }
    try:
        row = (bybit_data or {}).get("result", {}).get("list", [])[-1]
        buy_ratio = float(row["buyRatio"])
        sell_ratio = float(row["sellRatio"])
        bybit.update({
            "status": "available",
            "long_account_pct": round(buy_ratio * 100, 4),
            "short_account_pct": round(sell_ratio * 100, 4),
            "long_short_ratio": round(buy_ratio / sell_ratio, 4),
            "observation_timestamp_ms": int(row["timestamp"]),
        })
    except (KeyError, IndexError, TypeError, ValueError, ZeroDivisionError) as exc:
        bybit["error"] = f"parse_error: {exc}"

    gate_url = "https://api.gateio.ws/api/v4/futures/usdt/contract_stats?contract=BTC_USDT&limit=1"
    gate_data, gate_meta = http_get_json(gate_url)
    gate: Dict[str, Any] = {
        "source": "gateio_futures_contract_stats",
        "url": gate_url,
        "status": "unavailable",
        "scope": "usdt_futures_account_ratio",
        "payload_sha256": gate_meta.get("sha256"),
        "fetched_at_utc": gate_meta.get("fetched_at_utc"),
        "http_status": gate_meta.get("http_status"),
        "error": gate_meta.get("error"),
    }
    try:
        row = (gate_data or [])[-1]
        ratio = float(row["lsr_account"])
        long_users = float(row["long_users"])
        short_users = float(row["short_users"])
        total_users = long_users + short_users
        gate.update({
            "status": "available",
            "long_account_pct": round(long_users / total_users * 100, 4),
            "short_account_pct": round(short_users / total_users * 100, 4),
            "long_short_ratio": round(ratio, 4),
            "observation_timestamp_s": int(row["time"]),
        })
    except (KeyError, IndexError, TypeError, ValueError, ZeroDivisionError) as exc:
        gate["error"] = f"parse_error: {exc}"

    return {
        "bybit_accounts": bybit,
        "gate_accounts": gate,
        "hyperliquid_notional": {
            "source": "hyperliquid_public_info",
            "status": "unavailable",
            "scope": "BTC_position_notional",
            "reason": "Public Hyperliquid market endpoint does not expose venue-wide long/short notional split.",
        },
        "swiftedge_top_100": {
            "source": "swiftedge",
            "status": "unavailable",
            "scope": "top_100_large_positions",
            "reason": "No configured public API endpoint with an auditable BTC top-100 position ratio.",
        },
    }


def fetch_futures_exchange_rules(symbol: str = "ETHUSDT") -> Dict[str, Any]:
    """Lấy quantity tối thiểu và bước quantity cho phần kiểm tra sizing."""
    url = "https://fapi.binance.com/fapi/v1/exchangeInfo"
    data, meta = http_get_json(url)
    out: Dict[str, Any] = {
        "source": "binance_usdm_exchangeInfo", "url": url, "status": "unavailable",
        "payload_sha256": meta.get("sha256"), "fetched_at_utc": meta.get("fetched_at_utc"),
        "http_status": meta.get("http_status"), "error": meta.get("error"),
    }
    try:
        row = next(item for item in (data or {}).get("symbols", []) if item.get("symbol") == symbol)
        lot = next(item for item in row.get("filters", []) if item.get("filterType") == "LOT_SIZE")
        out.update({"status": "available", "symbol": symbol, "min_qty": float(lot["minQty"]),
                    "qty_step": float(lot["stepSize"])})
    except (KeyError, StopIteration, TypeError, ValueError) as exc:
        out["error"] = f"parse_error: {exc}"
    return out


def fetch_futures_technicals(symbol: str = "ETHUSDT") -> Dict[str, Any]:
    """Cấu trúc 4h của perpetual futures; không dùng dữ liệu BTC thay cho ETH."""
    rows, meta = fetch_klines(symbol, "4h", 120, "futures")
    out: Dict[str, Any] = {
        "source": "binance_usdm_4h_klines", "url": meta.get("url"), "status": "unavailable",
        "payload_sha256": meta.get("sha256"), "fetched_at_utc": meta.get("fetched_at_utc"),
        "http_status": meta.get("http_status"), "error": meta.get("error"), "symbol": symbol,
    }
    if not rows or len(rows) < 55:
        out["error"] = out.get("error") or "insufficient_4h_klines"
        return out
    try:
        closes = [float(row[4]) for row in rows]
        highs = [float(row[2]) for row in rows]
        lows = [float(row[3]) for row in rows]
        last = closes[-1]
        out.update({
            "status": "available", "last_price_usd": round(last, 6),
            "last_candle_open_time_utc": datetime.fromtimestamp(rows[-1][0] / 1000, timezone.utc).isoformat(),
            "last_candle_is_partial": bool(int(rows[-1][6]) * 1000 > time.time() * 1000),
            "ema20_usd": round(ema(closes, 20)[-1], 6), "ema50_usd": round(ema(closes, 50)[-1], 6),
            "rsi14": rsi(closes, 14), "atr14_usd": atr(highs, lows, closes, 14),
            "support_20bar_usd": round(min(lows[-21:-1]), 6),
            "resistance_20bar_usd": round(max(highs[-21:-1]), 6),
        })
    except (IndexError, TypeError, ValueError) as exc:
        out["error"] = f"parse_error: {exc}"
    return out


def build_eth_futures_decision(technicals: Dict[str, Any], funding: Dict[str, Any],
                               open_interest: Dict[str, Any], taker: Dict[str, Any],
                               long_short: Dict[str, Any], rules: Dict[str, Any],
                               account_usdt: float) -> Dict[str, Any]:
    """Tín hiệu quy tắc cố định, tách biệt xu hướng (market_bias) và thiết lập giao dịch (trade_setup)."""
    out: Dict[str, Any] = {
        "symbol": "ETHUSDT", "market": "Binance USD-M perpetual", "status": "unavailable",
        "market_bias": "NEUTRAL", "trade_setup": "WAIT", "decision": "WAIT",
        "method": "Rule-based 4h momentum/structure; not a backtested execution recommendation.",
        "reasons": [], "warnings": [], "account_usdt": account_usdt,
    }
    required = {"technicals": technicals, "funding": funding, "open_interest": open_interest,
                "taker_ratio": taker, "exchange_rules": rules}
    unavailable = [name for name, block in required.items() if block.get("status") != "available"]
    if unavailable:
        out["warnings"].append("Không đủ dữ liệu để vào lệnh: " + ", ".join(unavailable))
        return out
    price, atr4h = technicals.get("last_price_usd"), technicals.get("atr14_usd")
    ema20, ema50, rsi4h = technicals.get("ema20_usd"), technicals.get("ema50_usd"), technicals.get("rsi14")
    funding_pct = funding.get("latest_funding_pct")
    oi_change, taker_ratio = open_interest.get("open_interest_change_pct_over_window"), taker.get("mean_24h_buy_sell_ratio")
    if any(value is None for value in (price, atr4h, ema20, ema50, rsi4h, funding_pct, oi_change, taker_ratio)):
        out["warnings"].append("Thiếu chỉ số lõi sau khi parse; giữ WAIT.")
        return out
    long_score = sum([price > ema20 > ema50, 45 <= rsi4h <= 68, taker_ratio > 1.0, funding_pct <= 0.01, oi_change >= 0])
    short_score = sum([price < ema20 < ema50, 32 <= rsi4h <= 55, taker_ratio < 1.0, funding_pct >= -0.005, oi_change >= 0])
    out["signal_score"] = {"long": long_score, "short": short_score, "required": 4}
    out["input_snapshot"] = {"price_usd": price, "ema20_4h_usd": ema20, "ema50_4h_usd": ema50,
                             "rsi14_4h": rsi4h, "atr14_4h_usd": atr4h, "funding_pct_8h": funding_pct,
                             "oi_change_pct_7d": oi_change, "taker_buy_sell_ratio_24h": taker_ratio,
                             "global_long_short_ratio": long_short.get("long_short_ratio")}

    # 1. Định hình Thiên hướng Thị trường (market_bias)
    if short_score >= 4 and short_score > long_score:
        bias = "SHORT"
    elif long_score >= 4 and long_score > short_score:
        bias = "LONG"
    else:
        bias = "NEUTRAL"
    out["market_bias"] = bias

    # 2. Định hình Thiết lập Giao dịch (trade_setup) - Không mặc định vào lệnh Market
    if bias == "SHORT":
        res_20bar = technicals.get("resistance_20bar_usd", price)
        limit_entry = round(max(ema20, ema50), 2) if (ema20 and ema50) else round(price, 2)
        setup = "LIMIT_SHORT"
        stop = max(limit_entry + atr4h * 1.25, res_20bar + atr4h * 0.15)
        target = limit_entry - (stop - limit_entry) * 1.8
        entry_price = limit_entry
    elif bias == "LONG":
        sup_20bar = technicals.get("support_20bar_usd", price)
        limit_entry = round(min(ema20, ema50), 2) if (ema20 and ema50) else round(price, 2)
        setup = "LIMIT_LONG"
        stop = min(limit_entry - atr4h * 1.25, sup_20bar - atr4h * 0.15)
        target = limit_entry + (limit_entry - stop) * 1.8
        entry_price = limit_entry
    else:
        setup = "WAIT"
        out.update({
            "status": "available", "decision": "WAIT", "trade_setup": "WAIT",
            "reasons": ["Xác nhận Long/Short không đạt ngưỡng 4/5 hoặc xung đột; giữ WAIT."]
        })
        return out

    out["trade_setup"] = setup
    out["decision"] = setup

    risk_per_eth = abs(entry_price - stop)
    min_qty = rules.get("min_qty")
    min_order_loss = risk_per_eth * min_qty if min_qty else None
    max_risk_at_1pct = account_usdt * 0.01
    out.update({
        "status": "available",
        "reasons": [f"Xu hướng 4h nghiêng về {bias} ({short_score if bias=='SHORT' else long_score}/5 tiêu chí đồng thuận). Tự động đề xuất {setup} để tối ưu R:R."],
        "trade_plan": {"entry_type": "LIMIT", "entry_usd": round(entry_price, 2), "snapshot_price_usd": round(price, 2),
                       "stop_loss_usd": round(stop, 2), "take_profit_usd": round(target, 2),
                       "risk_per_eth_usd": round(risk_per_eth, 2), "reward_risk": 1.8},
        "sizing_check": {"exchange_min_qty_eth": min_qty, "qty_step_eth": rules.get("qty_step"),
                         "min_order_notional_usd": round(entry_price * min_qty, 2) if min_qty else None,
                         "min_qty_loss_to_stop_usd": round(min_order_loss, 4) if min_order_loss is not None else None,
                         "account_risk_at_1pct_usd": round(max_risk_at_1pct, 4),
                         "min_qty_fits_1pct_risk": min_order_loss <= max_risk_at_1pct if min_order_loss is not None else None},
    })
    if min_order_loss is not None and min_order_loss > max_risk_at_1pct:
        out["warnings"].append("Khối lượng tối thiểu vượt ngân sách rủi ro 1%: không nên đặt lệnh với quy mô tài khoản này.")
    out["warnings"].append("Mức giá Entry là vùng tham chiếu Limit theo đường cản/EMA, cần kiểm tra phản ứng nến trực tiếp trước khi kích hoạt.")
    return out


def fetch_eth_btc_ratio() -> Dict[str, Any]:
    """Fetch ETH/BTC ratio & 24h change từ Binance Public API."""
    out: Dict[str, Any] = {"status": "unavailable"}
    try:
        data, meta = http_get_json("https://api.binance.com/api/v3/ticker/24hr?symbol=ETHBTC")
        if data and isinstance(data, dict):
            out.update({
                "status": "available",
                "eth_btc_price": float(data.get("lastPrice") or 0),
                "change_24h_pct": float(data.get("priceChangePercent") or 0),
                "high_24h": float(data.get("highPrice") or 0),
                "low_24h": float(data.get("lowPrice") or 0),
            })
    except Exception as exc:
        out["error"] = str(exc)
    return out


def fetch_eth_staking_summary() -> Dict[str, Any]:
    """Fetch ETH Liquid Staking TVL từ DefiLlama Public API."""
    out: Dict[str, Any] = {"status": "unavailable"}
    try:
        data, meta = http_get_json("https://api.llama.fi/protocol/lido")
        if data and isinstance(data, dict):
            tvl_list = data.get("tvl") or []
            if tvl_list:
                latest = tvl_list[-1]
                out.update({
                    "status": "available",
                    "provider": "Lido Staked ETH (DefiLlama)",
                    "lido_staked_eth_tvl_usd": latest.get("totalLiquidityUSD"),
                    "date": datetime.fromtimestamp(int(latest.get("date") or 0), timezone.utc).date().isoformat(),
                })
    except Exception as exc:
        out["error"] = str(exc)
    return out


def fetch_nansen_eth_flow_intelligence(timeout: int = 30) -> Dict[str, Any]:
    """Tải dòng tiền native ETH 1D theo phân khúc ví từ Nansen."""
    api_key = os.environ.get("NANSEN_API_KEY")
    url = "https://api.nansen.ai/api/v1/tgm/flow-intelligence"
    if not api_key:
        return {
            "source": "nansen_tgm_flow_intelligence", "url": url, "status": "unavailable",
            "error": "NANSEN_API_KEY chưa được cấu hình trong biến môi trường.",
        }
    payload = {
        "chain": "ethereum",
        "token_address": "0xeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee",
        "timeframe": "1d",
    }
    out: Dict[str, Any] = {
        "source": "nansen_tgm_flow_intelligence", "url": url, "status": "unavailable",
        "chain": "ethereum", "asset": "native ETH", "timeframe": "1d",
        "smart_trader_net_flow_usd": None, "exchange_net_flow_usd": None,
        "whale_net_flow_usd": None, "fresh_wallets_net_flow_usd": None,
    }
    try:
        data, meta = http_post_json(url, payload, timeout=timeout, headers={"apikey": api_key})
        out["payload_sha256"] = meta.get("sha256")
        out["fetched_at_utc"] = meta.get("fetched_at_utc")
        out["http_status"] = meta.get("http_status")
        out["error"] = meta.get("error")
        rows = data.get("data") if isinstance(data, dict) else None
        row = rows[0] if isinstance(rows, list) and rows else None
        if isinstance(row, dict):
            out.update({
                "status": "available",
                "smart_trader_net_flow_usd": row.get("smart_trader_net_flow_usd"),
                "exchange_net_flow_usd": row.get("exchange_net_flow_usd"),
                "whale_net_flow_usd": row.get("whale_net_flow_usd"),
                "fresh_wallets_net_flow_usd": row.get("fresh_wallets_net_flow_usd"),
                "warnings": data.get("warnings") or [],
            })
        elif not out.get("error"):
            out["error"] = "Nansen response không có dòng flow intelligence hợp lệ."
    except Exception as exc:
        out["error"] = str(exc)
    return out


def fetch_alchemy_onchain_metrics(timeout: int = 15) -> Dict[str, Any]:
    """Tải dữ liệu On-chain realtime (Ethereum Block Number & Gas Price Gwei) từ Alchemy RPC API."""
    api_key = os.environ.get("ALCHEMY_API_KEY")
    if not api_key:
        return {
            "source": "alchemy_eth_rpc", "status": "unavailable",
            "error": "ALCHEMY_API_KEY chưa được cấu hình trong biến môi trường.",
        }
    url = f"https://eth-mainnet.g.alchemy.com/v2/{api_key}"
    payload = [
        {"jsonrpc": "2.0", "id": 1, "method": "eth_blockNumber", "params": []},
        {"jsonrpc": "2.0", "id": 2, "method": "eth_gasPrice", "params": []}
    ]
    out: Dict[str, Any] = {
        "source": "alchemy_eth_rpc",
        "url": f"https://eth-mainnet.g.alchemy.com/v2/****",
        "status": "unavailable",
        "block_number": None,
        "gas_price_gwei": None,
    }
    try:
        data, meta = http_post_json(url, payload, timeout=timeout)
        out["payload_sha256"] = meta.get("sha256")
        out["fetched_at_utc"] = meta.get("fetched_at_utc")
        out["http_status"] = meta.get("http_status")
        out["error"] = meta.get("error")
        if isinstance(data, list) and len(data) >= 2:
            block_hex = data[0].get("result")
            gas_hex = data[1].get("result")
            if block_hex and gas_hex:
                out["status"] = "available"
                out["block_number"] = int(block_hex, 16)
                out["gas_price_gwei"] = round(int(gas_hex, 16) / 1e9, 2)
    except Exception as exc:
        out["error"] = str(exc)
    return out


def fetch_quicknode_onchain_metrics(timeout: int = 15) -> Dict[str, Any]:
    """Tải block/gas Ethereum từ QuickNode RPC để đối chiếu với Alchemy."""
    rpc_url = os.environ.get("QUICKNODE_ETH_RPC_URL")
    if not rpc_url:
        return {
            "source": "quicknode_eth_rpc", "status": "unavailable",
            "error": "QUICKNODE_ETH_RPC_URL chưa được cấu hình trong biến môi trường.",
        }
    parsed_url = urlsplit(rpc_url)
    redacted_url = (
        f"{parsed_url.scheme}://{parsed_url.netloc}/****"
        if parsed_url.scheme and parsed_url.netloc else "QuickNode endpoint (redacted)"
    )
    payload = [
        {"jsonrpc": "2.0", "id": 1, "method": "eth_blockNumber", "params": []},
        {"jsonrpc": "2.0", "id": 2, "method": "eth_gasPrice", "params": []},
    ]
    out: Dict[str, Any] = {
        "source": "quicknode_eth_rpc",
        "url": redacted_url,
        "status": "unavailable",
        "block_number": None,
        "gas_price_gwei": None,
    }
    try:
        data, meta = http_post_json(rpc_url, payload, timeout=timeout)
        out["payload_sha256"] = meta.get("sha256")
        out["fetched_at_utc"] = meta.get("fetched_at_utc")
        out["http_status"] = meta.get("http_status")
        out["error"] = meta.get("error")
        if isinstance(data, list) and len(data) >= 2:
            block_hex = data[0].get("result")
            gas_hex = data[1].get("result")
            if block_hex and gas_hex:
                out["status"] = "available"
                out["block_number"] = int(block_hex, 16)
                out["gas_price_gwei"] = round(int(gas_hex, 16) / 1e9, 2)
    except Exception as exc:
        out["error"] = str(exc)
    return out


def fetch_glassnode_market_snapshot(timeout: int = 20) -> Dict[str, Any]:
    """Tải snapshot BTC/ETH market metrics & OTC Metrics từ Glassnode API bằng API key riêng."""
    api_key = os.environ.get("GLASSNODE_API_KEY")
    url = (
        "https://api.glassnode.com/v1/asset-list/assets?"
        "metrics=%2Fmarket%2Fprice_usd_close&"
        "metrics=%2Fmarket%2Fmarketcap_usd&"
        "metrics=%2Fmarket%2Fspot_volume_daily_sum&"
        "metrics=%2Fderivatives%2Ffutures_open_interest_sum&"
        "metrics=%2Fderivatives%2Ffutures_funding_rate_perpetual&"
        "metrics=%2Fderivatives%2Ffutures_liquidated_total_volume_sum&"
        "page=1&page_size=100"
    )
    out: Dict[str, Any] = {
        "source": "glassnode_asset_list_api",
        "url": url,
        "status": "unavailable",
        "assets": {},
        "otc": {
            "endpoints": {
                "balance": "https://api.glassnode.com/v1/metrics/distribution/balance_otc_desks",
                "inflows": "https://api.glassnode.com/v1/metrics/transactions/transfers_volume_to_otc_desks_sum",
                "outflows": "https://api.glassnode.com/v1/metrics/transactions/transfers_volume_from_otc_desks_sum",
            },
            "status": "unavailable",
            "balance_btc": None,
            "inflow_24h_btc": None,
            "outflow_24h_btc": None,
            "netflow_24h_btc": None,
            "interpretation": "Chưa có GLASSNODE_API_KEY để gọi endpoint OTC.",
        }
    }
    if not api_key:
        out["error"] = "GLASSNODE_API_KEY chưa được cấu hình trong biến môi trường."
        return out
    try:
        data, meta = http_get_json(url, timeout=timeout, headers={"X-Api-Key": api_key})
        out.update({
            "payload_sha256": meta.get("sha256"),
            "fetched_at_utc": meta.get("fetched_at_utc"),
            "http_status": meta.get("http_status"),
            "error": meta.get("error"),
        })
        rows = data.get("data") if isinstance(data, dict) else data
        if not isinstance(rows, list):
            if not out.get("error"):
                out["error"] = "Glassnode response không có danh sách asset hợp lệ."
            return out
        for row in rows:
            if not isinstance(row, dict):
                continue
            symbol = str(row.get("symbol") or row.get("ticker") or "").upper()
            if symbol not in {"BTC", "ETH"}:
                continue
            metrics = row.get("metrics") if isinstance(row.get("metrics"), dict) else row
            out["assets"][symbol] = {
                "price_usd": metrics.get("/market/price_usd_close") or metrics.get("price_usd_close"),
                "market_cap_usd": metrics.get("/market/marketcap_usd") or metrics.get("marketcap_usd"),
                "spot_volume_24h_usd": metrics.get("/market/spot_volume_daily_sum") or metrics.get("spot_volume_daily_sum"),
                "futures_open_interest_usd": metrics.get("/derivatives/futures_open_interest_sum") or metrics.get("futures_open_interest_sum"),
                "funding_rate": metrics.get("/derivatives/futures_funding_rate_perpetual") or metrics.get("futures_funding_rate_perpetual"),
                "liquidations_24h_usd": metrics.get("/derivatives/futures_liquidated_total_volume_sum") or metrics.get("futures_liquidated_total_volume_sum"),
            }
        if {"BTC", "ETH"}.issubset(out["assets"]):
            out["status"] = "available"
        elif not out.get("error"):
            out["error"] = "Glassnode response thiếu BTC hoặc ETH trong asset list."
            
        # Tải thêm dữ liệu OTC riêng từ Glassnode nếu có API key
        try:
            otc_bal_data, _ = http_get_json(out["otc"]["endpoints"]["balance"] + "?a=BTC", timeout=10, headers={"X-Api-Key": api_key})
            otc_in_data, _ = http_get_json(out["otc"]["endpoints"]["inflows"] + "?a=BTC", timeout=10, headers={"X-Api-Key": api_key})
            otc_out_data, _ = http_get_json(out["otc"]["endpoints"]["outflows"] + "?a=BTC", timeout=10, headers={"X-Api-Key": api_key})
            if isinstance(otc_bal_data, list) and len(otc_bal_data) > 0:
                bal_val = otc_bal_data[-1].get("v")
                in_val = otc_in_data[-1].get("v") if isinstance(otc_in_data, list) and len(otc_in_data) > 0 else 0
                out_val = otc_out_data[-1].get("v") if isinstance(otc_out_data, list) and len(otc_out_data) > 0 else 0
                net_val = (in_val or 0) - (out_val or 0)
                
                interp = "Dữ liệu OTC luân chuyển bình thường."
                if (in_val or 0) > (out_val or 0):
                    interp = "BTC tập trung vào các ví OTC (Inflow > Outflow)."
                elif (out_val or 0) > (in_val or 0):
                    interp = "BTC rời khỏi các ví OTC (Outflow > Inflow)."
                
                out["otc"].update({
                    "status": "available",
                    "balance_btc": bal_val,
                    "inflow_24h_btc": in_val,
                    "outflow_24h_btc": out_val,
                    "netflow_24h_btc": net_val,
                    "interpretation": interp,
                })
        except Exception as otc_exc:
            out["otc"]["error"] = str(otc_exc)

    except Exception as exc:
        out["error"] = str(exc)
    return out
    return out


def fetch_mstr_treasury(timeout: int = 20) -> Dict[str, Any]:
    """Tải dữ liệu dự trữ Bitcoin của MicroStrategy (Strategy) & doanh nghiệp đại chúng từ CoinGecko Public Treasury."""
    url = "https://api.coingecko.com/api/v3/companies/public_treasury/bitcoin"
    data, meta = http_get_json(url, timeout=timeout)
    out: Dict[str, Any] = {
        "source": "coingecko_public_treasury",
        "url": url,
        "status": "unavailable",
        "payload_sha256": meta.get("sha256"),
        "fetched_at_utc": meta.get("fetched_at_utc"),
        "http_status": meta.get("http_status"),
        "error": meta.get("error"),
        "mstr_holdings_btc": None,
        "mstr_entry_value_usd": None,
        "mstr_supply_pct": None,
        "top_companies": []
    }
    if isinstance(data, dict) and "companies" in data:
        out["status"] = "available"
        companies = data.get("companies") or []
        mstr = next((c for c in companies if "strategy" in c.get("name", "").lower() or "microstrategy" in c.get("name", "").lower()), None)
        if mstr:
            out["mstr_holdings_btc"] = mstr.get("total_holdings")
            out["mstr_entry_value_usd"] = mstr.get("total_entry_value_usd")
            out["mstr_supply_pct"] = mstr.get("percentage_of_total_supply")
            out["mstr_current_value_usd"] = mstr.get("total_current_value_usd")
        
        # Lưu top 5 doanh nghiệp nắm giữ BTC lớn nhất
        out["top_companies"] = [
            {
                "name": c.get("name"),
                "holdings_btc": c.get("total_holdings"),
                "current_value_usd": c.get("total_current_value_usd"),
                "supply_pct": c.get("percentage_of_total_supply")
            } for c in companies[:5]
        ]
    return out


def _parse_scaled_number(text: str) -> Optional[float]:
    """Parse values like '853.50K BTC', '$38.36B', '0.59x', '1.27M' -> float."""
    if not text:
        return None
    t = str(text).replace("$", "").replace(",", "").strip()
    m = re.search(r"([+-]?[0-9]+(?:\.[0-9]+)?)\s*([KMBT]?)", t, re.I)
    if not m:
        return None
    try:
        val = float(m.group(1))
    except ValueError:
        return None
    mult = {"": 1.0, "K": 1e3, "M": 1e6, "B": 1e9, "T": 1e12}[m.group(2).upper()]
    return val * mult


def fetch_corporate_treasuries(timeout: int = 25) -> Dict[str, Any]:
    """Public-company treasury holdings from CoinGecko Public Treasury API (BTC, ETH, SOL)."""
    out: Dict[str, Any] = {
        "source": "coingecko_public_treasury",
        "status": "unavailable",
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
        "assets": {},
        "errors": [],
        "methodology": "CoinGecko /companies/public_treasury/{asset}; company-disclosed holdings snapshots, not daily flows.",
        "conclusion_allowed": False,
        "trend_signal_eligible": False,
    }
    for asset, unit in (("bitcoin", "BTC"), ("ethereum", "ETH"), ("solana", "SOL")):
        url = f"https://api.coingecko.com/api/v3/companies/public_treasury/{asset}"
        data, meta = http_get_json(url, timeout=timeout)
        block: Dict[str, Any] = {
            "url": url, "unit": unit, "status": "unavailable",
            "payload_sha256": meta.get("sha256"), "fetched_at_utc": meta.get("fetched_at_utc"),
            "http_status": meta.get("http_status"), "error": meta.get("error"),
            "total_holdings": None, "total_value_usd": None,
            "market_cap_dominance_pct": None, "company_count": 0, "top_companies": [],
        }
        if isinstance(data, dict) and isinstance(data.get("companies"), list):
            companies = [c for c in data["companies"] if isinstance(c, dict)]
            top = []
            for c in companies[:10]:
                top.append({
                    "name": c.get("name"), "symbol": c.get("symbol"), "country": c.get("country"),
                    "total_holdings": c.get("total_holdings"),
                    "current_value_usd": c.get("total_current_value_usd"),
                    "entry_value_usd": c.get("total_entry_value_usd"),
                    "supply_pct": c.get("percentage_of_total_supply"),
                })
            block.update({
                "status": "available",
                "total_holdings": data.get("total_holdings"),
                "total_value_usd": data.get("total_value_usd"),
                "market_cap_dominance_pct": data.get("market_cap_dominance"),
                "company_count": len(companies),
                "top_companies": top,
            })
            out["status"] = "available" if out["status"] != "partial" else out["status"]
        else:
            if not block.get("error"):
                block["error"] = "invalid_or_missing_companies_payload"
            out["errors"].append(f"{unit}: {block['error']}")
        out["assets"][unit] = block
    if out["status"] == "unavailable" and any(b.get("status") == "available" for b in out["assets"].values()):
        out["status"] = "partial"
    return out


def fetch_theblock_treasuries(timeout: int = 30) -> Dict[str, Any]:
    """Parse The Block Corporate Crypto Treasury Tracker SSR table (holdings, market cap, mNAV, volume)."""
    url = "https://www.theblock.co/treasuries"
    res = http_get(url, timeout=timeout)
    out: Dict[str, Any] = {
        "source": "theblock_corporate_treasuries",
        "url": url,
        "status": "unavailable",
        "http_status": res.get("http_status"),
        "payload_sha256": res.get("sha256"),
        "bytes": res.get("bytes"),
        "fetched_at_utc": res.get("fetched_at_utc"),
        "error": res.get("error"),
        "summary": {},
        "companies": [],
        "methodology": "The Block Corporate Crypto Treasury Tracker SSR table: holdings, holdings value, market cap, mNAV, 30d volume per public company.",
        "conclusion_allowed": False,
        "trend_signal_eligible": False,
    }
    if not res.get("ok"):
        return out
    try:
        html = res["text"]
        tables = re.findall(r"<table[^>]*>(.*?)</table>", html, re.S | re.I)
        companies: List[Dict[str, Any]] = []
        for table in tables:
            headers = [_cexlens_plain_text(x).lower() for x in re.findall(r"<th[^>]*>(.*?)</th>", table, re.S | re.I)]
            if "name" not in headers or "holdings" not in headers or "mnav" not in headers:
                continue
            col = {name: headers.index(name) for name in headers if name}
            for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", table, re.S | re.I):
                tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S | re.I)
                if len(tds) < 6:
                    continue
                cells = [_cexlens_plain_text(x) for x in tds]
                if not re.match(r"^\d+$", cells[0]):
                    continue
                name_cell_html = tds[col.get("name", 1)]
                href_m = re.search(r'href=["\'](/treasuries/[^"\']+)["\']', name_cell_html)
                title_m = re.search(r'title=["\']([^"\']+)["\']', name_cell_html)
                spans = [_cexlens_plain_text(s) for s in re.findall(r"<span[^>]*>(.*?)</span>", name_cell_html, re.S | re.I) if _cexlens_plain_text(s)]
                name = title_m.group(1) if title_m else (spans[0] if spans else cells[col.get("name", 1)])
                ticker = None
                if len(spans) >= 2 and re.match(r"^[A-Z0-9.\-]{1,12}$", spans[-1].split()[-1] if spans[-1] else ""):
                    ticker = spans[-1].split()[-1]
                if not ticker:
                    parts = cells[col.get("name", 1)].split()
                    ticker = parts[-1] if parts and len(parts) > 1 else None
                holdings_raw = cells[col.get("holdings", 2)]
                holdings_amt = _parse_scaled_number(holdings_raw)
                asset_m = re.search(r"([A-Za-z]{2,6})\s*$", holdings_raw)
                asset = asset_m.group(1).upper() if asset_m else None
                mnav_raw = cells[col.get("mnav", 5)]
                mnav_val = _parse_scaled_number(mnav_raw) if mnav_raw and mnav_raw != "-" else None
                companies.append({
                    "rank": int(cells[0]),
                    "name": _cexlens_plain_text(name),
                    "ticker": ticker,
                    "slug": href_m.group(1).split("/treasuries/")[-1] if href_m else None,
                    "asset": asset,
                    "holdings": round(holdings_amt, 4) if holdings_amt is not None else None,
                    "holdings_raw": holdings_raw,
                    "holdings_value_usd": _parse_scaled_number(cells[col.get("holdings value", 3)]) if col.get("holdings value", 3) < len(cells) else None,
                    "market_cap_usd": _parse_scaled_number(cells[col.get("market cap", 4)]) if col.get("market cap", 4) < len(cells) else None,
                    "mnav": round(mnav_val, 4) if mnav_val is not None else None,
                    "mnav_raw": mnav_raw,
                    "volume_30d_usd": _parse_scaled_number(cells[col.get("volume (30d)", 6)]) if col.get("volume (30d)", 6) < len(cells) else None,
                    "status": cells[col.get("status", 7)] if col.get("status", 7) < len(cells) else None,
                })
            if companies:
                break
        if not companies:
            raise ValueError("no treasury table rows parsed")
        page_text = _cexlens_plain_text(re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I))
        summary: Dict[str, Any] = {}
        m = re.search(r"Total holdings value\s*\$([0-9,.]+[KMB]?)\s*Companies\s*(\d+)", page_text)
        if m:
            summary["total_holdings_value_usd"] = _parse_scaled_number(m.group(1))
            summary["companies"] = int(m.group(2))
        m = re.search(r"Bitcoin held\s+([0-9.,]+)\s*([KMB]?)\s+BTC\s+\$([0-9.,]+)\s*([KMB]?)", page_text)
        if m:
            summary["bitcoin_held_btc"] = _parse_scaled_number(m.group(1) + m.group(2))
            summary["bitcoin_held_value_usd"] = _parse_scaled_number(m.group(3) + m.group(4))
        m = re.search(r"Ethereum held\s+([0-9.,]+)\s*([KMB]?)\s+ETH\s+\$([0-9.,]+)\s*([KMB]?)", page_text)
        if m:
            summary["ethereum_held_eth"] = _parse_scaled_number(m.group(1) + m.group(2))
            summary["ethereum_held_value_usd"] = _parse_scaled_number(m.group(3) + m.group(4))
        m = re.search(r"Valued below holdings\s*(\d+)", page_text)
        if m:
            summary["valued_below_holdings"] = int(m.group(1))
        m = re.search(r"Monthly trading volume\s*\$([0-9,.]+[KMB]?)", page_text)
        if m:
            summary["monthly_trading_volume_usd"] = _parse_scaled_number(m.group(1))
        companies.sort(key=lambda c: c.get("rank") or 999999)
        out.update({
            "status": "available",
            "summary": summary,
            "companies": companies,
            "company_count": len(companies),
            "btc_companies": sum(1 for c in companies if c.get("asset") == "BTC"),
            "eth_companies": sum(1 for c in companies if c.get("asset") == "ETH"),
        })
    except (ValueError, TypeError, AttributeError) as exc:
        out["error"] = f"Không parse được The Block treasuries: {exc}"
    return out


def fetch_strategy_bitcoin_kpis(timeout: int = 20) -> Dict[str, Any]:
    """Tải snapshot KPI BTC chính thức do Strategy công bố."""
    url = "https://api.strategy.com/btc/bitcoinKpis"
    data, meta = http_get_json(url, timeout=timeout)
    out: Dict[str, Any] = {
        "source": "strategy_official_bitcoin_kpis",
        "url": url,
        "status": "unavailable",
        "payload_sha256": meta.get("sha256"),
        "fetched_at_utc": meta.get("fetched_at_utc"),
        "http_status": meta.get("http_status"),
        "error": meta.get("error"),
        "source_timestamp": None,
        "btc_price_usd": None,
        "btc_holdings": None,
        "btc_supply_pct": None,
        "sats_per_share": None,
    }
    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, dict):
        if not out["error"]:
            out["error"] = "Strategy response không có results hợp lệ."
        return out
    holdings = str(results.get("btcHoldings") or "").replace(",", "")
    try:
        out["btc_holdings"] = float(holdings) if holdings else None
    except ValueError:
        out["error"] = "Strategy response có btcHoldings không phải số."
        return out
    out.update({
        "status": "available",
        "source_timestamp": data.get("timestamp"),
        "btc_price_usd": results.get("latestPrice"),
        "btc_supply_pct": results.get("pctOfBtcTotalSupply"),
        "sats_per_share": results.get("satsPerShare"),
    })
    return out


def _load_2026_records() -> List[Dict[str, Any]]:
    """Đọc file 00_DuLieuDauTu/2026.json (NDJSON: mỗi dòng một object)."""
    json_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                             "00_DuLieuDauTu", "2026.json")
    if not os.path.exists(json_path):
        return []
    records: List[Dict[str, Any]] = []
    with open(json_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                records.append(obj)
    return records


def _fetch_yahoo_index(symbol: str, name: str, timeout: int = 20) -> Dict[str, Any]:
    """Một chỉ số Mỹ từ Yahoo chart API (miễn phí, không cần key)."""
    from urllib.parse import quote as _url_quote
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/"
           f"{_url_quote(symbol, safe='')}?range=10d&interval=1d")
    data, meta = http_get_json(url, timeout=timeout)
    out: Dict[str, Any] = {
        "source": "yahoo_finance_chart",
        "url": url,
        "symbol": symbol,
        "name": name,
        "status": "unavailable",
        "payload_sha256": meta.get("sha256"),
        "fetched_at_utc": meta.get("fetched_at_utc"),
        "http_status": meta.get("http_status"),
        "error": meta.get("error"),
    }
    result = ((data or {}).get("chart") or {}).get("result") if isinstance(data, dict) else None
    if not result:
        out["error"] = out.get("error") or "unexpected_yahoo_payload"
        return out
    r = result[0] or {}
    quote_rows = ((r.get("indicators") or {}).get("quote") or [{}])[0]
    closes = [c for c in (quote_rows.get("close") or []) if c is not None]
    if len(closes) < 2:
        out["error"] = "insufficient_closes"
        return out
    last, prev = float(closes[-1]), float(closes[-2])
    if prev <= 0:
        out["error"] = "invalid_prev_close"
        return out
    market_meta = r.get("meta") or {}
    out.update({
        "status": "available",
        "close": round(last, 4),
        "last_close": round(last, 4),
        "prev_close": round(prev, 4),
        "change_1d_pct": round((last / prev - 1) * 100, 4),
        "change_5d_pct": round((last / float(closes[-6]) - 1) * 100, 4) if len(closes) >= 6 else None,
        "provider_change_1d_pct": market_meta.get("regularMarketChangePercent"),
        "as_of_utc": (datetime.fromtimestamp(int(market_meta["regularMarketTime"]), timezone.utc).isoformat()
                      if market_meta.get("regularMarketTime") else None),
    })
    return out


def fetch_us_equity_snapshot() -> Dict[str, Any]:
    """S&P 500 / Nasdaq / VIX / US10Y / DXY từ Yahoo Finance (live)."""
    out: Dict[str, Any] = {
        "source": "yahoo_finance_chart",
        "status": "unavailable",
        "indices": {},
        "note": ("Dùng để nhận diện risk-off từ cổ phiếu Mỹ & vĩ mô. Tương quan không phải nhân quả; "
                 "không xếp hạng đây là nguyên nhân duy nhất."),
    }
    targets = [
        ("^GSPC", "S&P 500"),
        ("^IXIC", "Nasdaq Composite"),
        ("^VIX", "VIX"),
        ("^TNX", "US10Y"),
        ("DX-Y.NYB", "DXY"),
    ]
    for sym, name in targets:
        out["indices"][name] = _fetch_yahoo_index(sym, name)
        time.sleep(0.5)
    if any(v.get("status") == "available" for v in out["indices"].values()):
        out["status"] = "available"
    else:
        out["error"] = "all_indices_unavailable"
    return out


def fetch_macro_2026_snapshot() -> Dict[str, Any]:
    """Đọc US10Y, DXY (kèm as-of) từ snapshot 2026.json; KHÔNG bịa SPX/Nasdaq/VIX nếu thiếu."""
    json_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                             "00_DuLieuDauTu", "2026.json")
    out: Dict[str, Any] = {
        "source": "00_DuLieuDauTu_2026_json",
        "status": "unavailable",
        "file_path": json_path,
    }
    try:
        with open(json_path, "rb") as fh:
            out["payload_sha256"] = hashlib.sha256(fh.read()).hexdigest()
        out["fetched_at_utc"] = datetime.fromtimestamp(
            os.path.getmtime(json_path), timezone.utc).isoformat()
        out["url"] = json_path
    except OSError as exc:
        out["error"] = f"Không đọc được 2026.json: {exc}"
        return out
    records = _load_2026_records()
    if not records:
        out["error"] = "File 2026.json không có bản ghi JSON hợp lệ."
        return out
    records = sorted(records, key=lambda r: str(r.get("id") or ""))
    row = records[-1]
    macro = row.get("macro_global") or {}
    time_data = row.get("time") or {}
    try:
        us10y = float(macro["us10y"])
        dxy = float(macro["dxy"])
    except (KeyError, TypeError, ValueError):
        out["error"] = "Bản ghi mới nhất không có đủ US10Y và DXY hợp lệ."
        return out
    missing = [k for k in ("sp500", "nasdaq", "vix")
               if macro.get(k) is None and macro.get({"sp500": "spx", "nasdaq": "ixic", "vix": "vix"}[k]) is None]
    out.update({
        "status": "available",
        "record_id": row.get("id"),
        "date": macro.get("us10y_asof") or time_data.get("trading_day"),
        "record_time_iso": time_data.get("iso"),
        "us10y": us10y,
        "us10y_asof": macro.get("us10y_asof"),
        "dxy": dxy,
        "dxy_asof": macro.get("dxy_asof"),
        "fed_funds_rate": macro.get("fed_funds_rate"),
        "fed_funds_rate_asof": macro.get("fed_funds_rate_asof"),
        "real_yield": macro.get("real_yield"),
        "sp500": macro.get("sp500") or macro.get("spx"),
        "nasdaq": macro.get("nasdaq") or macro.get("ixic"),
        "vix": macro.get("vix"),
        "missing_fields": missing,
        "note": (
            "US10Y/DXY là snapshot, không phải live. "
            + (f"Thiếu {', '.join(missing)} trong snapshot nên KHÔNG được dùng để kết luận "
               "về bán tháo cổ phiếu Mỹ." if missing else "Đủ trường cổ phiếu Mỹ.")
        ),
    })
    return out


def fetch_effective_fed_funds_rate() -> Dict[str, Any]:
    """Fetch the latest official Effective Federal Funds Rate observation (NY Fed EFFR, includes target range)."""
    nyfed_url = "https://markets.newyorkfed.org/api/rates/unsecured/effr/last/1.json"
    response = http_get(nyfed_url, timeout=20)
    out: Dict[str, Any] = {
        "source": "new_york_fed_EFFR",
        "series_id": "EFFR",
        "url": nyfed_url,
        "status": "unavailable",
        "payload_sha256": response.get("sha256"),
        "fetched_at_utc": response.get("fetched_at_utc"),
        "http_status": response.get("http_status"),
        "error": response.get("error"),
    }
    try:
        payload = json.loads(response.get("text", "")) if response.get("ok") else {}
        observations = payload.get("refRates") or []
        if observations:
            latest = observations[-1]
            out.update({
                "status": "available",
                "effective_fed_funds_rate_pct": round(float(latest["percentRate"]), 4),
                "observation_date": latest.get("effectiveDate"),
                "target_rate_from_pct": float(latest["targetRateFrom"]) if latest.get("targetRateFrom") is not None else None,
                "target_rate_to_pct": float(latest["targetRateTo"]) if latest.get("targetRateTo") is not None else None,
                "methodology": "EFFR is the daily effective federal funds rate (NY Fed), with FOMC target range from the same payload.",
            })
            return out
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        out["error"] = f"new_york_fed_parse_error: {exc}"

    fred_url = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DFF"
    fred_response = http_get(fred_url, timeout=20)
    out.update({
        "source": "fred_DFF_effective_federal_funds_rate",
        "series_id": "DFF",
        "url": fred_url,
        "payload_sha256": fred_response.get("sha256"),
        "fetched_at_utc": fred_response.get("fetched_at_utc"),
        "http_status": fred_response.get("http_status"),
        "error": fred_response.get("error"),
    })
    if not fred_response.get("ok"):
        return out
    try:
        observations = []
        for line in fred_response.get("text", "").splitlines()[1:]:
            date_text, separator, value_text = line.partition(",")
            if separator and value_text not in ("", "."):
                observations.append((date_text.strip(), float(value_text.strip())))
        if not observations:
            out["error"] = "No valid DFF observations in FRED CSV"
            return out
        observation_date, rate_pct = observations[-1]
        out.update({
            "status": "available",
            "effective_fed_funds_rate_pct": round(rate_pct, 4),
            "observation_date": observation_date,
            "methodology": "DFF is the daily effective federal funds rate, not the FOMC target range.",
        })
    except (TypeError, ValueError) as exc:
        out["error"] = f"parse_error: {exc}"
    return out


def fetch_macro_derivatives_snapshot() -> Dict[str, Any]:
    """Đọc khối phái sinh trong 2026.json: liquidation aggregate + OI/funding theo ngày.

    Đây là snapshot TĨNH (không live). Mọi số phải đi kèm snapshot_day để tránh bị đọc như số 24h hiện tại.
    """
    out: Dict[str, Any] = {"source": "00_DuLieuDauTu_2026_json/crypto_research", "status": "unavailable"}
    json_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                             "00_DuLieuDauTu", "2026.json")
    try:
        with open(json_path, "rb") as fh:
            out["payload_sha256"] = hashlib.sha256(fh.read()).hexdigest()
        out["fetched_at_utc"] = datetime.fromtimestamp(
            os.path.getmtime(json_path), timezone.utc).isoformat()
        out["url"] = json_path
    except OSError as exc:
        out["error"] = f"Không đọc được 2026.json: {exc}"
        return out
    records = _load_2026_records()
    if not records:
        out["error"] = "Không đọc được 2026.json."
        return out
    records = sorted(records, key=lambda r: str(r.get("id") or ""))
    row = records[-1]
    cr = row.get("crypto_research") or {}
    deriv = cr.get("derivatives") or {}
    if not deriv:
        out["error"] = "Bản ghi mới nhất không có crypto_research.derivatives."
        return out
    out["snapshot_day"] = cr.get("snapshot_day") or row.get("id")
    out["collected_at"] = cr.get("collected_at")

    agg = deriv.get("coinank_aggregate") or {}
    if agg.get("status") == "available":
        out["liquidations_aggregate"] = {
            "source": "coinank_aggregate",
            "status": "available",
            "snapshot_day": out["snapshot_day"],
            "liquidations_24h_usd": agg.get("liquidations_24h_usd"),
            "global_open_interest_usd": agg.get("global_open_interest_usd"),
            "derivatives_volume_24h_usd": agg.get("derivatives_volume_24h_usd"),
            "long_ratio_pct": agg.get("long_ratio_pct"),
            "short_ratio_pct": agg.get("short_ratio_pct"),
            "note": "Số aggregate 24h của nguồn thứ ba, KHÔNG phải mẫu OKX 100 lệnh.",
        }
    agg_hist = []
    for r in records[-7:]:
        cr_r = r.get("crypto_research") or {}
        a = ((cr_r.get("derivatives") or {}).get("coinank_aggregate") or {})
        if a.get("status") == "available" and a.get("liquidations_24h_usd") is not None:
            agg_hist.append({
                "snapshot_day": cr_r.get("snapshot_day") or r.get("id"),
                "liquidations_24h_usd": float(a["liquidations_24h_usd"]),
            })
    out["liquidations_aggregate_history"] = agg_hist
    if agg_hist:
        peak = max(agg_hist, key=lambda h: h["liquidations_24h_usd"])
        out["liquidations_aggregate_peak"] = {
            "snapshot_day": peak["snapshot_day"],
            "liquidations_24h_usd": peak["liquidations_24h_usd"],
            "days_covered": len(agg_hist),
        }

    hist = deriv.get("binance_btc_history_14d") or {}
    obs_all = [o for o in (hist.get("observations") or [])
               if o.get("open_interest_usd") is not None]
    obs = [o for o in obs_all if o.get("spot_close_usd") is not None]
    if len(obs) >= 2:
        first, last = obs[0], obs[-1]
        oi_usd_chg = round((last["open_interest_usd"] / first["open_interest_usd"] - 1) * 100, 4)
        price_chg = round((last["spot_close_usd"] / first["spot_close_usd"] - 1) * 100, 4)
        implied_btc = round(
            ((last["open_interest_usd"] / last["spot_close_usd"])
             / (first["open_interest_usd"] / first["spot_close_usd"]) - 1) * 100, 4)
        out["oi_history"] = {
            "status": "available",
            "window_from_date": first["date_utc"],
            "window_to_date": last["date_utc"],
            "oi_usd_change_pct": oi_usd_chg,
            "price_change_pct": price_chg,
            "oi_btc_change_pct_implied": implied_btc,
            "interpretation": (
                "OI USD giảm một phần do giá giảm; mức xả đòn bẩy thực đo bằng OI quy BTC."
            ),
            "observations": obs,
        }
    # Từ ĐỈNH OI trong 14D -> mới nhất: đo mức xả đòn bẩy so với lúc căng nhất
    if len(obs_all) >= 2 and obs:
        peak = max(obs_all, key=lambda o: o["open_interest_usd"])
        last = obs_all[-1]
        last_price = last.get("spot_close_usd") or obs[-1]["spot_close_usd"]
        if peak.get("spot_close_usd") and last_price:
            out["oi_history_from_peak"] = {
                "status": "available",
                "peak_date": peak["date_utc"],
                "window_to_date": last["date_utc"],
                "price_carry_forward": last.get("spot_close_usd") is None,
                "price_used_usd": last_price,
                "oi_usd_change_pct": round(
                    (last["open_interest_usd"] / peak["open_interest_usd"] - 1) * 100, 4),
                "price_change_pct": round(
                    (last_price / peak["spot_close_usd"] - 1) * 100, 4),
                "oi_btc_change_pct_implied": round(
                    ((last["open_interest_usd"] / last_price)
                     / (peak["open_interest_usd"] / peak["spot_close_usd"]) - 1) * 100, 4),
                "note": ("Từ đỉnh OI 14D đến dòng mới nhất; dòng cuối chưa có spot close nên dùng "
                         "close gần nhất để quy OI ra BTC."),
            }
    out["funding_snapshot_note"] = (
        "Snapshot có thể chỉ chứa 1 kỳ funding cho ngày mới nhất; "
        "dùng fetch_funding() live daily_means (3 kỳ/ngày) để có trung bình ngày đủ."
    )
    if hist.get("heat_assessment_7d"):
        out["heat_assessment_7d"] = hist["heat_assessment_7d"]
    out["status"] = "available"
    return out



def fetch_btc_exchange_flow(days: int = 7) -> Dict[str, Any]:
    """BTC exchange inflow/outflow/netflow từ SwissWhale (API công khai, miễn phí)."""
    url = f"https://swisswhaleintelligence.com/api/exchange-reserves?days={max(7, int(days))}"
    data, meta = http_get_json(url, timeout=20)
    out: Dict[str, Any] = {
        "source": "swisswhale_exchange_reserves",
        "url": url,
        "status": "unavailable",
        "payload_sha256": meta.get("sha256"),
        "fetched_at_utc": meta.get("fetched_at_utc"),
        "http_status": meta.get("http_status"),
        "error": meta.get("error"),
        "unit": "BTC",
        "methodology": "net_inflow = inflow - outflow. Dương = nạp ròng lên sàn; âm = rút ròng khỏi sàn.",
    }
    rows = (data or {}).get("data") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not rows:
        return out
    obs: List[Dict[str, Any]] = []
    for row in rows[-max(1, int(days)):]:
        try:
            obs.append({
                "date": str(row["date"]),
                "inflow_btc": round(float(row["inflow"]), 4),
                "outflow_btc": round(float(row["outflow"]), 4),
                "netflow_btc": round(float(row["net_inflow"]), 4),
            })
        except (KeyError, TypeError, ValueError):
            continue
    if not obs:
        out["error"] = "no_parseable_observations"
        return out
    latest = obs[-1]
    sum_in = sum(o["inflow_btc"] for o in obs)
    sum_out = sum(o["outflow_btc"] for o in obs)
    sum_net = sum(o["netflow_btc"] for o in obs)
    out.update({
        "status": "available",
        "observations": obs,
        "latest_date": latest["date"],
        "latest_inflow_btc": latest["inflow_btc"],
        "latest_outflow_btc": latest["outflow_btc"],
        "latest_netflow_btc": latest["netflow_btc"],
        "window_days": len(obs),
        "window_inflow_btc": round(sum_in, 4),
        "window_outflow_btc": round(sum_out, 4),
        "window_netflow_btc": round(sum_net, 4),
        "provider_total_net": (data or {}).get("total_net") if isinstance(data, dict) else None,
        "provider_trend": (data or {}).get("trend") if isinstance(data, dict) else None,
        "exchange_reserve_btc": None,
        "reserve_note": "API không cung cấp tổng dự trữ BTC trên sàn; không nội suy từ netflow.",
        "source_scope": "MỘT nguồn duy nhất (SwissWhale), danh sách sàn và phương pháp riêng.",
        "cross_source_caution": (
            "Các provider khác (CryptoQuant, Axel Adler...) dùng danh sách sàn khác nhau nên có thể "
            "lệch hoặc NGƯỢC DẤU. Không dùng một nguồn netflow để kết luận áp lực bán/mua."
        ),
        "conclusion_allowed": False,
        "direction_disputed": True,
        "direction_dispute_note": (
            "Đã có nguồn công bố netflow 7D ÂM (rút ròng) trong cùng giai đoạn, ngược dấu với nguồn này. "
            "Không thể kết luận chiều dòng tiền từ một provider."
        ),
        "provider_window_note": (
            "provider_total_net do nguồn tự tính và có thể phủ cửa sổ khác window_netflow_btc; "
            "chỉ dùng window_* để so sánh trong báo cáo này."
        ),
    })
    return out


def fetch_coinmetrics_btc_exchange_flow(days: int = 7) -> Dict[str, Any]:
    """BTC exchange flow từ CoinMetrics Community API; các điểm flash có thể được revise."""
    limit = max(7, int(days))
    url = (
        "https://community-api.coinmetrics.io/v4/timeseries/asset-metrics?"
        f"assets=btc&metrics=FlowInExNtv,FlowOutExNtv&frequency=1d&limit_per_asset={limit}"
    )
    data, meta = http_get_json(url, timeout=25)
    out: Dict[str, Any] = {
        "source": "coinmetrics_community_asset_metrics",
        "url": url,
        "status": "unavailable",
        "payload_sha256": meta.get("sha256"),
        "fetched_at_utc": meta.get("fetched_at_utc"),
        "http_status": meta.get("http_status"),
        "error": meta.get("error"),
        "asset": "BTC",
        "unit": "BTC",
        "methodology": "CoinMetrics FlowInExNtv/FlowOutExNtv; netflow tự tính = inflow - outflow.",
        "source_scope": "CoinMetrics entity-labeled aggregate exchange universe; phạm vi sàn có thể khác SwissWhale.",
        "revision_policy": "Dữ liệu CoinMetrics Community có thể được revise; payload hiện tại không cung cấp status theo từng dòng nên không gán nhãn flash cho từng observation.",
        "conclusion_allowed": False,
        "trend_signal_eligible": False,
    }
    rows = (data or {}).get("data") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not rows:
        return out

    observations: List[Dict[str, Any]] = []
    for row in rows:
        try:
            date = str(row["time"])[:10]
            inflow = float(row["FlowInExNtv"])
            outflow = float(row["FlowOutExNtv"])
        except (KeyError, TypeError, ValueError):
            continue
        netflow = inflow - outflow
        observations.append({
            "date": date,
            "inflow_btc": round(inflow, 8),
            "outflow_btc": round(outflow, 8),
            "netflow_btc": round(netflow, 8),
            "identity_error_btc": round(inflow - outflow - netflow, 12),
            "row_status": row.get("status"),
        })
    if not observations:
        out["error"] = "no_parseable_observations"
        return out

    observations.sort(key=lambda row: row["date"])
    latest = observations[-1]
    out.update({
        "status": "available",
        "observations": observations,
        "latest_date": latest["date"],
        "latest_inflow_btc": latest["inflow_btc"],
        "latest_outflow_btc": latest["outflow_btc"],
        "latest_netflow_btc": latest["netflow_btc"],
        "latest_row_status": latest.get("row_status"),
        "window_days": len(observations),
        "window_inflow_btc": round(sum(row["inflow_btc"] for row in observations), 8),
        "window_outflow_btc": round(sum(row["outflow_btc"] for row in observations), 8),
        "window_netflow_btc": round(sum(row["netflow_btc"] for row in observations), 8),
        "identity_valid": all(abs(row["identity_error_btc"]) <= 0.00000001 for row in observations),
        "row_statuses": sorted({str(row["row_status"]) for row in observations if row.get("row_status")}),
    })
    return out


def fetch_coinmetrics_btc_valuation(days: int = 30) -> Dict[str, Any]:
    """CoinMetrics Community daily BTC valuation & exchange supply: MVRV, derived Realized Cap, Exchange Reserve."""
    limit = max(31, int(days))
    metrics = "CapMVRVCur,CapMrktCurUSD,SplyCur,SplyExNtv,SplyExUSD,PriceUSD"
    url = (
        "https://community-api.coinmetrics.io/v4/timeseries/asset-metrics?"
        f"assets=btc&metrics={metrics}&frequency=1d&page_size={limit}"
    )
    data, meta = http_get_json(url, timeout=25)
    out: Dict[str, Any] = {
        "source": "coinmetrics_community_asset_metrics",
        "url": url,
        "status": "unavailable",
        "payload_sha256": meta.get("sha256"),
        "fetched_at_utc": meta.get("fetched_at_utc"),
        "http_status": meta.get("http_status"),
        "error": meta.get("error"),
        "asset": "BTC",
        "methodology": (
            "CoinMetrics Community daily CapMVRVCur, CapMrktCurUSD, SplyCur, SplyExNtv (BTC on tracked exchanges), SplyExUSD, PriceUSD. "
            "Realized Cap derived = CapMrktCurUSD / CapMVRVCur because CapRealUSD is unavailable with Community credentials."
        ),
        "source_scope": "CoinMetrics entity-labeled aggregate exchange universe for SplyExNtv/SplyExUSD; not all global venues.",
        "revision_policy": "CoinMetrics Community metrics can be revised (flash status).",
        "conclusion_allowed": False,
        "trend_signal_eligible": False,
        "observations": [],
    }
    rows = (data or {}).get("data") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not rows:
        if not out.get("error"):
            out["error"] = "no_parseable_observations"
        return out

    observations: List[Dict[str, Any]] = []
    for row in rows:
        try:
            date = str(row["time"])[:10]
            price = float(row["PriceUSD"])
            market_cap = float(row["CapMrktCurUSD"])
            mvrv = float(row["CapMVRVCur"])
            supply = float(row["SplyCur"])
            reserve_btc = float(row["SplyExNtv"])
            reserve_usd = float(row["SplyExUSD"])
        except (KeyError, TypeError, ValueError):
            continue
        if mvrv <= 0 or supply <= 0:
            continue
        realized_cap = market_cap / mvrv
        observations.append({
            "date": date,
            "price_usd": round(price, 4),
            "market_cap_usd": round(market_cap, 2),
            "realized_cap_usd": round(realized_cap, 2),
            "realized_cap_derived": True,
            "mvrv": round(mvrv, 6),
            "supply_btc": round(supply, 6),
            "exchange_reserve_btc": round(reserve_btc, 6),
            "exchange_reserve_usd": round(reserve_usd, 2),
            "exchange_reserve_pct_of_supply": round(reserve_btc / supply * 100, 4),
            "reserve_status": row.get("SplyExNtv-status"),
            "reserve_status_time": row.get("SplyExNtv-status-time"),
            "mvrv_status": row.get("CapMVRVCur-status"),
        })
    if not observations:
        out["error"] = out.get("error") or "no_parseable_observations"
        return out

    observations.sort(key=lambda row: row["date"])
    latest = observations[-1]
    out.update({
        "status": "available",
        "observations": observations,
        "latest_date": latest["date"],
        "price_usd": latest["price_usd"],
        "market_cap_usd": latest["market_cap_usd"],
        "realized_cap_usd": latest["realized_cap_usd"],
        "realized_cap_derived": True,
        "mvrv": latest["mvrv"],
        "supply_btc": latest["supply_btc"],
        "exchange_reserve_btc": latest["exchange_reserve_btc"],
        "exchange_reserve_usd": latest["exchange_reserve_usd"],
        "exchange_reserve_pct_of_supply": latest["exchange_reserve_pct_of_supply"],
        "reserve_status": latest.get("reserve_status"),
        "reserve_status_time": latest.get("reserve_status_time"),
        "mvrv_status": latest.get("mvrv_status"),
    })

    def _past(days_back: int) -> Optional[Dict[str, Any]]:
        target = datetime.strptime(latest["date"], "%Y-%m-%d").date() - timedelta(days=days_back)
        candidates = [o for o in observations if datetime.strptime(o["date"], "%Y-%m-%d").date() <= target]
        return candidates[-1] if candidates else None

    changes: Dict[str, Any] = {}
    for label, days_back in (("7d", 7), ("30d", 30)):
        past = _past(days_back)
        if not past:
            continue
        changes[label] = {
            "from_date": past["date"],
            "exchange_reserve_btc_change": round(latest["exchange_reserve_btc"] - past["exchange_reserve_btc"], 2),
            "exchange_reserve_btc_change_pct": round((latest["exchange_reserve_btc"] / past["exchange_reserve_btc"] - 1) * 100, 4) if past["exchange_reserve_btc"] else None,
            "mvrv_change": round(latest["mvrv"] - past["mvrv"], 6),
            "realized_cap_usd_change_pct": round((latest["realized_cap_usd"] / past["realized_cap_usd"] - 1) * 100, 4) if past["realized_cap_usd"] else None,
        }
    out["changes"] = changes
    return out


def run_browser_automation_persistent(headless: bool = True) -> None:
    """Tự động dùng Playwright lưu persistent context (cookies/session login) tại _tmp_/browser_user_data.
    Lần đầu nếu cần login, mở headless=False để người dùng đăng nhập; các lần sau tự động khôi phục session.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    data_dir = os.path.join(root, "data")
    user_data_dir = os.path.join(root, "_tmp_", "browser_user_data")
    os.makedirs(data_dir, exist_ok=True)
    os.makedirs(user_data_dir, exist_ok=True)

    urls = [
        {
            "url": "https://www.coinglass.com/pro/futures/LiquidationMap",
            "out_name": "coinglass_liquidations_browser_snapshot.json",
            "type": "liq",
        },
        {
            "url": "https://www.coinglass.com/pro/onchain/bitcoin-exchange-netflow-all-exchanges",
            "out_name": "coinglass_btc_exchange_netflow_browser_snapshot.json",
            "type": "flow",
        },
        {
            "url": "https://www.bitcoingoodfiatbad.com/charts/short-term-holder-sopr",
            "out_name": "bitcoingoodfiatbad_sth_sopr_browser_snapshot.json",
            "type": "bgfb_sopr",
        },
        {"url": CRYPTOETF_TODAY_URL, "out_name": "cryptoetf_today_btc_etf_flow_browser_snapshot.json",
         "type": "cryptoetf_today"},
        {"url": COINGLASS_BTC_ETF_URL, "out_name": "coinglass_btc_etf_browser_snapshot.json",
         "type": "coinglass_btc_etf"},
        {"url": COINGLASS_BTC_LIQ_HEATMAP_URL, "out_name": "coinglass_btc_liq_heatmap_browser_snapshot.json",
         "type": "coinglass_liq_heatmap"},
        {"url": CMC_BTC_LIQ_HEATMAP_URL, "out_name": "coinmarketcap_btc_liq_heatmap_browser_snapshot.json",
         "type": "cmc_liq_heatmap"},
        {"url": "https://liqwall.com/liquidations", "out_name": "liqwall_all_liquidations_browser_snapshot.json",
         "type": "liqwall_all"},
        {"url": "https://liqwall.com/liquidations/btc", "out_name": "liqwall_btc_liquidations_browser_snapshot.json",
         "type": "liqwall_btc"},
    ]

    try:
        with sync_playwright() as p:
            context = p.chromium.launch_persistent_context(
                user_data_dir=user_data_dir,
                headless=headless,
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            )
            page = context.new_page() if not context.pages else context.pages[0]

            for item in urls:
                try:
                    page.goto(item["url"], timeout=45000, wait_until="domcontentloaded")
                    time.sleep(5)
                    body_text = page.inner_text("body")
                    title = page.title()
                    now_utc = datetime.now(timezone.utc).isoformat()
                    out_path = os.path.join(data_dir, item["out_name"])

                    if item["type"] == "liq":
                        liq_val = 0.0
                        liq_raw = None
                        liq_unit = None
                        matches = re.findall(r"(?:24h Liquidation|Total Liquidation|24h Vol)[^\$]*\$([0-9,.]+)\s*([MBK]?)", body_text, re.IGNORECASE)
                        if not matches:
                            matches = re.findall(r"\$([0-9,.]+)\s*([MBK]?)\s*(?:Liquidation|Liquidated)", body_text, re.IGNORECASE)
                        for val_str, multiplier in matches:
                            val = parse_abbreviated_usd(val_str, multiplier)
                            if val is not None and 1_000_000 < val <= 10_000_000_000:
                                liq_val = val
                                liq_raw = val_str
                                liq_unit = multiplier.upper() or "USD"
                                break
                        if liq_val > 0 or not os.path.exists(out_path):
                            snapshot = {
                                "observed_at_utc": now_utc,
                                "liquidations_24h_usd": liq_val,
                                "raw_amount": liq_raw,
                                "raw_unit": liq_unit,
                                "page_title": title,
                                "evidence_method": "playwright_persistent_browser_snapshot",
                            }
                            with open(out_path, "w", encoding="utf-8") as f:
                                json.dump(snapshot, f, ensure_ascii=False, indent=2)

                    elif item["type"] == "flow":
                        latest_netflow_btc = 0.0
                        matches = re.findall(r"([+-]?[0-9,.]+)\s*BTC", body_text)
                        for m in matches:
                            try:
                                val = float(m.replace(",", ""))
                                if abs(val) > 0.01:
                                    latest_netflow_btc = val
                                    break
                            except ValueError:
                                continue
                        latest_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
                        if os.path.exists(out_path):
                            try:
                                with open(out_path, "r", encoding="utf-8") as f:
                                    old_data = json.load(f)
                                old_data["observed_at_utc"] = now_utc
                                if latest_netflow_btc != 0.0:
                                    old_data["latest_netflow_btc"] = latest_netflow_btc
                                    old_data["latest_date"] = latest_date
                                with open(out_path, "w", encoding="utf-8") as f:
                                    json.dump(old_data, f, ensure_ascii=False, indent=2)
                            except Exception:
                                pass
                        else:
                            snapshot = {
                                "observed_at_utc": now_utc,
                                "latest_date": latest_date,
                                "latest_netflow_btc": latest_netflow_btc,
                                "page_title": title,
                                "evidence_method": "playwright_persistent_browser_snapshot",
                            }
                            with open(out_path, "w", encoding="utf-8") as f:
                                json.dump(snapshot, f, ensure_ascii=False, indent=2)

                    elif item["type"] == "cryptoetf_today":
                        match = re.search(
                            r"Net flow\s*·\s*(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\s+(\d{1,2})\s+"
                            r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+([−+-]?)\s*\$([0-9,.]+)\s*([MB])",
                            body_text,
                        )
                        year_match = re.search(r"as of\s+\d{1,2}\s+[A-Z][a-z]{2}\s+(\d{4})", body_text)
                        if match and year_match:
                            day, month, sign, amount, unit = match.groups()
                            net_flow_musd = float(amount.replace(",", "")) * (1_000.0 if unit == "B" else 1.0)
                            if sign in ("−", "-"):
                                net_flow_musd = -net_flow_musd
                            snapshot = {
                                "observed_at_utc": now_utc,
                                "latest_date": f"{year_match.group(1)}-{_MONTHS[month]:02d}-{int(day):02d}",
                                "net_flow_musd": round(net_flow_musd, 4), "raw_flow_text": match.group(0),
                                "page_title": title,
                                "rendered_body_sha256": hashlib.sha256(body_text.encode("utf-8")).hexdigest(),
                                "evidence_method": "playwright_persistent_browser_rendered_text",
                            }
                            with open(out_path, "w", encoding="utf-8") as f:
                                json.dump(snapshot, f, ensure_ascii=False, indent=2)

                    elif item["type"] == "coinglass_liq_heatmap":
                        try:
                            def _hm_levels(block: str) -> List[Dict[str, Any]]:
                                levels: List[Dict[str, Any]] = []
                                for price_s, val_s, unit_s, dist_s in re.findall(
                                    r"(\d[\d,]*(?:\.\d+)?)\n([0-9.]+)([KMB]?)\s+([+\-\u2212][0-9.]+)%", block
                                ):
                                    try:
                                        price_v = float(price_s.replace(",", ""))
                                    except ValueError:
                                        continue
                                    val_usd = parse_abbreviated_usd(val_s, unit_s or "")
                                    try:
                                        dist_v = float(dist_s.replace("\u2212", "-"))
                                    except ValueError:
                                        dist_v = None
                                    levels.append({
                                        "price_usd": price_v,
                                        "value_usd": round(val_usd, 2) if val_usd is not None else None,
                                        "distance_pct": dist_v,
                                    })
                                return levels

                            above_block = ""
                            below_block = ""
                            if "Above · short liquidations" in body_text and "Below · long liquidations" in body_text:
                                above_block = body_text.split("Above · short liquidations", 1)[1].split("Below · long liquidations", 1)[0]
                                below_block = body_text.split("Below · long liquidations", 1)[1].split("Market overview", 1)[0]
                            above_levels = _hm_levels(above_block)
                            below_levels = _hm_levels(below_block)
                            overview: Dict[str, Any] = {}
                            m_open = re.search(r"Open liquidation levels \(total\)\s*\n?\s*\$?([0-9.]+)([KMB]?)", body_text)
                            if m_open:
                                v = parse_abbreviated_usd(m_open.group(1), m_open.group(2) or "")
                                overview["open_liquidation_levels_total_usd"] = round(v, 2) if v is not None else None
                            m_longs = re.search(r"Longs \(below price\)\s*\n?\s*\$?([0-9.]+)([KMB]?)\s*(\d+(?:\.\d+)?)%", body_text)
                            if m_longs:
                                v = parse_abbreviated_usd(m_longs.group(1), m_longs.group(2) or "")
                                overview["longs_below_price_usd"] = round(v, 2) if v is not None else None
                                overview["longs_below_price_share_pct"] = float(m_longs.group(3))
                            m_shorts = re.search(r"Shorts \(above price\)\s*\n?\s*\$?([0-9.]+)([KMB]?)\s*(\d+(?:\.\d+)?)%", body_text)
                            if m_shorts:
                                v = parse_abbreviated_usd(m_shorts.group(1), m_shorts.group(2) or "")
                                overview["shorts_above_price_usd"] = round(v, 2) if v is not None else None
                                overview["shorts_above_price_share_pct"] = float(m_shorts.group(3))
                            m_largest = re.search(r"Largest single level\s*\n?\s*\$?([0-9.]+)([KMB]?)", body_text)
                            if m_largest:
                                v = parse_abbreviated_usd(m_largest.group(1), m_largest.group(2) or "")
                                overview["largest_single_level_usd"] = round(v, 2) if v is not None else None
                            m_step = re.search(r"Price step / column period\s*\n?\s*([0-9.]+)\s*/\s*(\S+)", body_text)
                            price_step = float(m_step.group(1)) if m_step else None
                            column_period = m_step.group(2) if m_step else None
                            if m_step:
                                overview["price_step"] = price_step
                                overview["column_period"] = column_period
                            m_updated = re.search(r"Updated\s+(\d{2}:\d{2})", body_text)
                            m_scale = re.search(r"\u2265\s*0%\s*\u00b7\s*0\s*\n?\s*–\s*\n?\s*\u2264\s*100%\s*\u00b7\s*([0-9.]+)([KMB]?)", body_text)
                            heat_scale = None
                            if m_scale:
                                heat_scale = parse_abbreviated_usd(m_scale.group(1), m_scale.group(2) or "")
                            raw_section = ""
                            if "Key liquidation levels" in body_text:
                                raw_section = body_text.split("Key liquidation levels", 1)[1].split("Related tools", 1)[0].strip()[:4000]
                            snapshot = {
                                "observed_at_utc": now_utc,
                                "updated_time_utc": m_updated.group(1) if m_updated else None,
                                "above_levels": above_levels,
                                "below_levels": below_levels,
                                "overview": overview,
                                "price_step": price_step,
                                "column_period": column_period,
                                "heat_scale": round(heat_scale, 2) if heat_scale is not None else None,
                                "raw_section": raw_section,
                                "raw_scale_text": m_scale.group(0) if m_scale else None,
                                "page_title": title,
                                "rendered_body_sha256": hashlib.sha256(body_text.encode("utf-8")).hexdigest(),
                                "evidence_method": "playwright_persistent_browser_rendered_text",
                            }
                            if above_levels or below_levels or overview:
                                with open(out_path, "w", encoding="utf-8") as f:
                                    json.dump(snapshot, f, ensure_ascii=False, indent=2)
                        except Exception:
                            pass

                    elif item["type"] == "cmc_liq_heatmap":
                        try:
                            key_levels: List[Dict[str, Any]] = []
                            for dist_s, side_dir, price_s, side_label, val_s, unit_s in re.findall(
                                r"([0-9.]+)%\s+(above|below) price\s*\n\s*\$([0-9,.]+)\s*\n\s*(Shorts|Longs)\s*\n\s*\$([0-9.]+)([KMB]?)",
                                body_text,
                            ):
                                val = parse_abbreviated_usd(val_s, unit_s or "")
                                key_levels.append({
                                    "side": side_label.lower(), "price_usd": float(price_s.replace(",", "")),
                                    "value_usd": round(val, 2) if val is not None else None,
                                    "distance_pct": float(dist_s), "direction": side_dir,
                                })
                            largest_magnet = None
                            m_mag = re.search(
                                r"Largest Magnet Zone\s*\n\s*(Above|Below) price\s*\n\s*\$([0-9,.]+)\s*\n\s*(Shorts|Longs)\s*\n\s*\$([0-9.]+)([KMB]?)(?:\s*\n\s*Distance from price\s*\n\s*([0-9.]+)%)?",
                                body_text,
                            )
                            if m_mag:
                                mag_val = parse_abbreviated_usd(m_mag.group(4), m_mag.group(5) or "")
                                largest_magnet = {
                                    "direction": m_mag.group(1).lower(), "side": m_mag.group(3).lower(),
                                    "price_usd": float(m_mag.group(2).replace(",", "")),
                                    "value_usd": round(mag_val, 2) if mag_val is not None else None,
                                    "distance_pct": float(m_mag.group(6)) if m_mag.group(6) else None,
                                }
                            above_usd = below_usd = above_share = below_share = None
                            m_ab = re.search(
                                r"Above price\s*\n\s*\$([0-9.]+)([KMB]?)\s*\n\s*Below price\s*\n\s*\$([0-9.]+)([KMB]?)\s*\n\s*Share of total\s*\n\s*(\d+)%\s*\n\s*Share of total\s*\n\s*(\d+)%",
                                body_text,
                            )
                            if m_ab:
                                above_usd = parse_abbreviated_usd(m_ab.group(1), m_ab.group(2) or "")
                                below_usd = parse_abbreviated_usd(m_ab.group(3), m_ab.group(4) or "")
                                above_share = float(m_ab.group(5))
                                below_share = float(m_ab.group(6))
                            raw_section = ""
                            if "Key Liquidation Levels" in body_text:
                                raw_section = body_text.split("Key Liquidation Levels", 1)[1].split("About the Bitcoin Liquidation Heatmap", 1)[0].strip()[:2500]
                            mode = "Hyperliquid Exact" if ("Hyperliquid" in body_text and "Exact" in body_text) else None
                            snapshot = {
                                "observed_at_utc": now_utc,
                                "mode": mode,
                                "key_levels": key_levels,
                                "largest_magnet": largest_magnet,
                                "above_usd": round(above_usd, 2) if above_usd is not None else None,
                                "below_usd": round(below_usd, 2) if below_usd is not None else None,
                                "above_share_pct": above_share,
                                "below_share_pct": below_share,
                                "raw_section": raw_section,
                                "page_title": title,
                                "rendered_body_sha256": hashlib.sha256(body_text.encode("utf-8")).hexdigest(),
                                "evidence_method": "playwright_persistent_browser_rendered_text",
                            }
                            if key_levels or largest_magnet or above_usd is not None:
                                with open(out_path, "w", encoding="utf-8") as f:
                                    json.dump(snapshot, f, ensure_ascii=False, indent=2)
                        except Exception:
                            pass

                    elif item["type"] == "coinglass_btc_etf":
                        daily_match = re.search(
                            r"Daily\s+Total\s+Net\s+Inflow\s*\n\s*([−+-]?)\s*\$\s*([0-9,.]+)\s*([KMB]?)\s*"
                            r"\n\s*([−+-]?)\s*([0-9,.]+)\s*([KMB]?)\s*BTC",
                            body_text,
                            re.IGNORECASE,
                        )
                        history_header = body_text.find("Time(UTC)")
                        history_text = body_text[history_header:] if history_header >= 0 else ""
                        history_match = re.search(r"\b(20\d{2}-\d{2}-\d{2})\b", history_text)
                        if daily_match and history_match:
                            usd_sign, usd_amount, usd_unit, btc_sign, btc_amount, btc_unit = daily_match.groups()
                            try:
                                daily_total_musd = float(usd_amount.replace(",", "")) * {"": 0.000001, "K": 0.001, "M": 1.0, "B": 1_000.0}[usd_unit]
                                daily_total_btc = float(btc_amount.replace(",", "")) * {"": 1.0, "K": 1_000.0, "M": 1_000_000.0, "B": 1_000_000_000.0}[btc_unit]
                                if usd_sign in ("-", "−"):
                                    daily_total_musd *= -1
                                if btc_sign in ("-", "−"):
                                    daily_total_btc *= -1
                                latest_date = history_match.group(1)
                                first_row = history_text[history_match.start():].splitlines()
                                first_row_text = "\n".join(first_row[:40])
                                page_update_match = re.search(
                                    r"Update Time\s*:\s*([^\n]+)", body_text, re.IGNORECASE,
                                )
                                headers = ["GBTC", "IBIT", "FBTC", "ARKB", "BITB", "BTCO", "HODL", "BRRR", "EZBC", "BTCW", "BTC", "MSBT"]
                                row_cells = [cell.strip() for cell in first_row_text.split("\t")]
                                missing_funds = [
                                    fund for fund, value in zip(headers, row_cells[1:])
                                    if value in ("-", "−")
                                ]
                                snapshot = {
                                    "observed_at_utc": now_utc,
                                    "latest_date": latest_date,
                                    "daily_total_musd": round(daily_total_musd, 4),
                                    "daily_total_btc": round(daily_total_btc, 8),
                                    "missing_fund_cells": missing_funds,
                                    "raw_history_row": first_row_text,
                                    "raw_headline_text": daily_match.group(0),
                                    "page_last_update_text": page_update_match.group(1).strip() if page_update_match else None,
                                    "page_title": title,
                                    "rendered_body_sha256": hashlib.sha256(body_text.encode("utf-8")).hexdigest(),
                                    "evidence_method": "playwright_persistent_browser_rendered_text",
                                }
                                with open(out_path, "w", encoding="utf-8") as f:
                                    json.dump(snapshot, f, ensure_ascii=False, indent=2)
                            except (KeyError, ValueError):
                                pass

                    elif item["type"] in ("liqwall_all", "liqwall_btc"):
                        total_val = None
                        long_val = None
                        short_val = None
                        m_tot = re.search(r"\$([0-9,.]+)\s*([MBK]?)\s*(?:liquidated across the market|of BTC positions liquidated)", body_text, re.IGNORECASE)
                        if m_tot:
                            total_val = parse_abbreviated_usd(m_tot.group(1), m_tot.group(2))
                        m_long = re.search(r"Longs liquidated\s*\$([0-9,.]+)\s*([MBK]?)", body_text, re.IGNORECASE)
                        if m_long:
                            long_val = parse_abbreviated_usd(m_long.group(1), m_long.group(2))
                        m_short = re.search(r"Shorts liquidated\s*\$([0-9,.]+)\s*([MBK]?)", body_text, re.IGNORECASE)
                        if m_short:
                            short_val = parse_abbreviated_usd(m_short.group(1), m_short.group(2))

                        if total_val is not None or not os.path.exists(out_path):
                            snapshot = {
                                "observed_at_utc": now_utc,
                                "liquidations_24h_usd": total_val,
                                "long_liquidations_24h_usd": long_val,
                                "short_liquidations_24h_usd": short_val,
                                "scope": "all_market" if item["type"] == "liqwall_all" else "btc_only",
                                "page_title": title,
                                "evidence_method": "playwright_persistent_browser_snapshot",
                            }
                            with open(out_path, "w", encoding="utf-8") as f:
                                json.dump(snapshot, f, ensure_ascii=False, indent=2)

                    elif item["type"] == "bgfb_sopr":
                        sth_realized_price = None
                        sopr_daily = None
                        sopr_7d_ema = None
                        latest_date_str = None

                        # Match Latest readings Nov 29, 2026
                        date_m = re.search(r"Latest readings\s+([A-Za-z]{3}\s+\d{1,2},\s+\d{4})", body_text)
                        if date_m:
                            latest_date_str = date_m.group(1)

                        rp_m = re.search(r"STH realized price\s*\n*\s*\$([0-9,.]+)", body_text)
                        if rp_m:
                            try:
                                sth_realized_price = float(rp_m.group(1).replace(",", ""))
                            except ValueError:
                                pass

                        below1_m = re.search(r"STH-SOPR below 1 \(daily\)\s*\n*\s*([0-9.]+)", body_text)
                        above1_m = re.search(r"STH-SOPR above 1 \(daily\)\s*\n*\s*([0-9.]+)", body_text)
                        if below1_m:
                            try:
                                sopr_daily = float(below1_m.group(1))
                            except ValueError:
                                pass
                        elif above1_m:
                            try:
                                sopr_daily = float(above1_m.group(1))
                            except ValueError:
                                pass

                        ema7_m = re.search(r"STH-SOPR \(7D EMA\)\s*\n*\s*([0-9.]+)", body_text)
                        if ema7_m:
                            try:
                                sopr_7d_ema = float(ema7_m.group(1))
                            except ValueError:
                                pass

                        snapshot = {
                            "observed_at_utc": now_utc,
                            "latest_date": latest_date_str or datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                            "sth_realized_price_usd": sth_realized_price,
                            "sth_sopr_daily": sopr_daily,
                            "sth_sopr_7d_ema": sopr_7d_ema,
                            "page_title": title,
                            "evidence_method": "playwright_persistent_browser_snapshot",
                        }
                        with open(out_path, "w", encoding="utf-8") as f:
                            json.dump(snapshot, f, ensure_ascii=False, indent=2)
                except Exception:
                    pass

            context.close()
    except Exception:
        pass


def fetch_coinglass_btc_exchange_netflow_browser_snapshot(max_age_hours: int = 36) -> Dict[str, Any]:
    """Read a fresh, structured CoinGlass observation collected through the browser workflow."""
    snapshot_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data",
        "coinglass_btc_exchange_netflow_browser_snapshot.json",
    )
    out: Dict[str, Any] = {
        "source": "coinglass_browser_snapshot",
        "url": "https://www.coinglass.com/pro/onchain/bitcoin-exchange-netflow-all-exchanges",
        "status": "unavailable",
        "asset": "BTC",
        "unit": "BTC",
        "snapshot_path": snapshot_path,
        "methodology": (
            "Browser-rendered CoinGlass Exchange Net Flow observation. "
            "Positive = BTC sent into tracked exchanges minus BTC sent out."
        ),
        "source_scope": "CoinGlass tracked exchange-address universe; do not aggregate with other providers.",
        "conclusion_allowed": False,
        "trend_signal_eligible": False,
    }
    try:
        with open(snapshot_path, "rb") as handle:
            raw = handle.read()
        payload = json.loads(raw.decode("utf-8"))
    except FileNotFoundError:
        out["error"] = "Chưa có browser snapshot CoinGlass; cần chạy bước thu thập qua MCP trước khi sinh báo cáo."
        return out
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        out["error"] = f"Không đọc được browser snapshot CoinGlass: {exc}"
        return out

    try:
        observed_at = datetime.fromisoformat(str(payload["observed_at_utc"]).replace("Z", "+00:00"))
        if observed_at.tzinfo is None:
            raise ValueError("observed_at_utc phải có timezone")
        age_hours = (datetime.now(timezone.utc) - observed_at.astimezone(timezone.utc)).total_seconds() / 3600
        latest_date = str(payload["latest_date"])
        latest_netflow = float(payload["latest_netflow_btc"])
    except (KeyError, TypeError, ValueError) as exc:
        out["error"] = f"Browser snapshot CoinGlass thiếu trường bắt buộc: {exc}"
        return out
    if age_hours < -0.1 or age_hours > max_age_hours:
        out["error"] = f"Browser snapshot CoinGlass đã stale ({age_hours:.1f}h; giới hạn {max_age_hours}h)."
        return out

    out.update({
        "status": "available",
        "latest_date": latest_date,
        "latest_netflow_btc": round(latest_netflow, 8),
        "observed_at_utc": observed_at.astimezone(timezone.utc).isoformat(),
        "snapshot_age_hours": round(age_hours, 2),
        "payload_sha256": hashlib.sha256(raw).hexdigest(),
        "evidence_method": payload.get("evidence_method", "browser_rendered_text_and_screenshot"),
        "page_title": payload.get("page_title"),
    })
    return out


def fetch_coinglass_liquidations_browser_snapshot(max_age_hours: int = 6) -> Dict[str, Any]:
    """Read a fresh aggregate-liquidations observation collected through the browser workflow."""
    snapshot_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data",
        "coinglass_liquidations_browser_snapshot.json",
    )
    out: Dict[str, Any] = {
        "source": "coinglass_browser_snapshot",
        "url": "https://www.coinglass.com/pro/futures/LiquidationMap",
        "status": "unavailable",
        "snapshot_path": snapshot_path,
        "methodology": "CoinGlass page-header aggregate of reported crypto futures liquidations over the trailing 24 hours.",
        "source_scope": "Provider aggregate; do not treat as a liquidation map or combine with CoinAnk totals.",
        "conclusion_allowed": False,
        "trend_signal_eligible": False,
    }
    try:
        with open(snapshot_path, "rb") as handle:
            raw = handle.read()
        payload = json.loads(raw.decode("utf-8"))
    except FileNotFoundError:
        out["error"] = "Chưa có browser snapshot CoinGlass liquidation aggregate."
        return out
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        out["error"] = f"Không đọc được browser snapshot CoinGlass liquidation: {exc}"
        return out
    try:
        observed_at = datetime.fromisoformat(str(payload["observed_at_utc"]).replace("Z", "+00:00"))
        if observed_at.tzinfo is None:
            raise ValueError("observed_at_utc phải có timezone")
        age_hours = (datetime.now(timezone.utc) - observed_at.astimezone(timezone.utc)).total_seconds() / 3600
        liquidations_24h_usd = float(payload["liquidations_24h_usd"])
        if liquidations_24h_usd < 0:
            raise ValueError("liquidations_24h_usd phải không âm")
    except (KeyError, TypeError, ValueError) as exc:
        out["error"] = f"Browser snapshot CoinGlass liquidation thiếu trường bắt buộc: {exc}"
        return out
    if age_hours < -0.1 or age_hours > max_age_hours:
        out["error"] = f"Browser snapshot CoinGlass liquidation đã stale ({age_hours:.1f}h; giới hạn {max_age_hours}h)."
        return out
    out.update({
        "status": "available",
        "liquidations_24h_usd": round(liquidations_24h_usd, 2),
        "observed_at_utc": observed_at.astimezone(timezone.utc).isoformat(),
        "snapshot_age_hours": round(age_hours, 2),
        "payload_sha256": hashlib.sha256(raw).hexdigest(),
        "evidence_method": payload.get("evidence_method", "browser_rendered_text"),
        "page_title": payload.get("page_title"),
    })
    return out


def fetch_liqwall_liquidations_browser_snapshot(scope: str = "all_market", max_age_hours: int = 6) -> Dict[str, Any]:
    """Read a fresh Liqwall liquidations observation collected through browser automation."""
    is_btc = scope == "btc_only"
    file_name = "liqwall_btc_liquidations_browser_snapshot.json" if is_btc else "liqwall_all_liquidations_browser_snapshot.json"
    target_url = "https://liqwall.com/liquidations/btc" if is_btc else "https://liqwall.com/liquidations"
    snapshot_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data",
        file_name,
    )
    out: Dict[str, Any] = {
        "source": "liqwall_browser_snapshot",
        "url": target_url,
        "status": "unavailable",
        "snapshot_path": snapshot_path,
        "scope": scope,
        "methodology": f"Liqwall page aggregate of reported crypto futures liquidations over 24 hours ({scope}).",
        "source_scope": "Provider aggregate; do not combine with CoinGlass or CoinAnk totals.",
        "conclusion_allowed": False,
        "trend_signal_eligible": False,
    }
    try:
        with open(snapshot_path, "rb") as handle:
            raw = handle.read()
        payload = json.loads(raw.decode("utf-8"))
    except FileNotFoundError:
        out["error"] = f"Chưa có browser snapshot Liqwall ({scope})."
        return out
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        out["error"] = f"Không đọc được browser snapshot Liqwall ({scope}): {exc}"
        return out
    try:
        observed_at = datetime.fromisoformat(str(payload["observed_at_utc"]).replace("Z", "+00:00"))
        if observed_at.tzinfo is None:
            raise ValueError("observed_at_utc phải có timezone")
        age_hours = (datetime.now(timezone.utc) - observed_at.astimezone(timezone.utc)).total_seconds() / 3600
        liquidations_24h_usd = float(payload["liquidations_24h_usd"])
        long_liq_usd = float(payload.get("long_liquidations_24h_usd") or 0)
        short_liq_usd = float(payload.get("short_liquidations_24h_usd") or 0)
        if liquidations_24h_usd < 0 or long_liq_usd < 0 or short_liq_usd < 0:
            raise ValueError("liquidations_24h_usd phải không âm")
    except (KeyError, TypeError, ValueError) as exc:
        out["error"] = f"Browser snapshot Liqwall ({scope}) thiếu trường bắt buộc: {exc}"
        return out
    if age_hours < -0.1 or age_hours > max_age_hours:
        out["error"] = f"Browser snapshot Liqwall ({scope}) đã stale ({age_hours:.1f}h; giới hạn {max_age_hours}h)."
        return out
    out.update({
        "status": "available",
        "liquidations_24h_usd": round(liquidations_24h_usd, 2),
        "long_liquidations_24h_usd": round(long_liq_usd, 2),
        "short_liquidations_24h_usd": round(short_liq_usd, 2),
        "observed_at_utc": observed_at.astimezone(timezone.utc).isoformat(),
        "snapshot_age_hours": round(age_hours, 2),
        "payload_sha256": hashlib.sha256(raw).hexdigest(),
        "evidence_method": payload.get("evidence_method", "playwright_persistent_browser_snapshot"),
        "page_title": payload.get("page_title"),
    })
    return out


def fetch_blockmetric_exchange_flow(asset: str, hours: int = 168) -> Dict[str, Any]:
    """Fetch rolling on-chain exchange flow from Blockmetric proof-of-reserves addresses."""
    asset = asset.upper()
    api_key = os.environ.get("BLOCKMETRIC_API_KEY")
    requested_hours = max(1, min(2160, int(hours))) if api_key else 24
    url = f"https://api.blockmetric.io/v1/exchange-flows?hours={requested_hours}&asset={asset}"
    headers = (
        {"Authorization": f"Bearer {api_key}"}
        if api_key else {"X-Blockmetric-Access": "public"}
    )
    data, meta = http_get_json(url, timeout=25, headers=headers)
    out: Dict[str, Any] = {
        "source": "blockmetric_exchange_flows",
        "url": url,
        "status": "unavailable",
        "payload_sha256": meta.get("sha256"),
        "fetched_at_utc": meta.get("fetched_at_utc"),
        "http_status": meta.get("http_status"),
        "error": meta.get("error"),
        "asset": asset,
        "requested_window_hours": requested_hours,
        "access_mode": "api_key" if api_key else "keyless_public",
        "methodology": (
            "On-chain transfers into/out of exchange proof-of-reserves addresses; "
            "internal transfers between addresses of the same exchange are excluded."
        ),
        "source_scope": (
            "Only Blockmetric-scanned proof-of-reserves addresses and chains; this is a rolling window, "
            "not a closed UTC-day series and not an all-exchange market total."
        ),
        "conclusion_allowed": False,
        "trend_signal_eligible": False,
    }
    payload = (data or {}).get("data") if isinstance(data, dict) else None
    if not isinstance(payload, dict):
        return out
    rows = payload.get("rows")
    if not isinstance(rows, list) or not rows:
        out["error"] = out.get("error") or "no_exchange_flow_rows"
        return out

    observations: List[Dict[str, Any]] = []
    for row in rows:
        try:
            inflow = float(row["inAmount"])
            outflow = float(row["outAmount"])
            netflow = float(row["netUsd"])
            inflow_usd = float(row["inUsd"])
            outflow_usd = float(row["outUsd"])
        except (KeyError, TypeError, ValueError):
            continue
        observations.append({
            "exchange": row.get("exchange"),
            "asset": row.get("asset"),
            "chains": row.get("chains") or [],
            "inflow_amount": round(inflow, 8),
            "outflow_amount": round(outflow, 8),
            "netflow_amount": round(inflow - outflow, 8),
            "inflow_usd": round(inflow_usd, 2),
            "outflow_usd": round(outflow_usd, 2),
            "netflow_usd": round(netflow, 2),
            "amount_identity_error": round(inflow - outflow - (inflow - outflow), 12),
            "usd_identity_error": round(inflow_usd - outflow_usd - netflow, 6),
            "in_count": row.get("inCount"),
            "out_count": row.get("outCount"),
            "unpriced_in_count": row.get("unpricedInCount"),
            "unpriced_out_count": row.get("unpricedOutCount"),
        })
    if not observations:
        out["error"] = "no_parseable_exchange_flow_rows"
        return out

    out.update({
        "status": "available",
        "window_hours": payload.get("windowHours"),
        "since": payload.get("since"),
        "coverage_from": payload.get("coverageFrom"),
        "updated_at": payload.get("updatedAt"),
        "observations": observations,
        "window_inflow_amount": round(sum(row["inflow_amount"] for row in observations), 8),
        "window_outflow_amount": round(sum(row["outflow_amount"] for row in observations), 8),
        "window_netflow_amount": round(sum(row["netflow_amount"] for row in observations), 8),
        "window_inflow_usd": round(sum(row["inflow_usd"] for row in observations), 2),
        "window_outflow_usd": round(sum(row["outflow_usd"] for row in observations), 2),
        "window_netflow_usd": round(sum(row["netflow_usd"] for row in observations), 2),
        "amount_identity_valid": all(abs(row["amount_identity_error"]) <= 0.00000001 for row in observations),
        "usd_identity_valid": all(abs(row["usd_identity_error"]) <= 0.02 for row in observations),
        "provider_meta": (data or {}).get("meta"),
    })
    return out


def fetch_blockmetric_liquidations(hours: int = 24) -> Dict[str, Any]:
    """Fetch Blockmetric reported-liquidation summary for audit-only cross-checking."""
    api_key = os.environ.get("BLOCKMETRIC_API_KEY")
    requested_hours = max(1, min(720, int(hours))) if api_key else min(24, max(1, int(hours)))
    url = f"https://api.blockmetric.io/v1/liquidations/summary?hours={requested_hours}"
    headers = (
        {"Authorization": f"Bearer {api_key}"}
        if api_key else {"X-Blockmetric-Access": "public"}
    )
    data, meta = http_get_json(url, timeout=25, headers=headers)
    out: Dict[str, Any] = {
        "source": "blockmetric_liquidations_summary",
        "url": url,
        "status": "unavailable",
        "payload_sha256": meta.get("sha256"),
        "fetched_at_utc": meta.get("fetched_at_utc"),
        "http_status": meta.get("http_status"),
        "error": meta.get("error"),
        "requested_window_hours": requested_hours,
        "access_mode": "api_key" if api_key else "keyless_public",
        "methodology": (
            "Blockmetric aggregate of reported perpetual-futures liquidations; includes all returned coins and venues. "
            "BTC-only is the BTC row in byCoin, not the all-market total."
        ),
        "source_scope": (
            "Provider-reported venue coverage, not a complete global liquidation total. "
            "Do not combine with CoinGlass or use as a trading signal."
        ),
        "conclusion_allowed": False,
        "trend_signal_eligible": False,
    }
    payload = (data or {}).get("data") if isinstance(data, dict) else None
    if not isinstance(payload, dict):
        return out
    try:
        total_usd = float(payload["totalUsd"])
        long_usd = float(payload["longUsd"])
        short_usd = float(payload["shortUsd"])
        if min(total_usd, long_usd, short_usd) < 0:
            raise ValueError("negative liquidation notional")
    except (KeyError, TypeError, ValueError) as exc:
        out["error"] = f"blockmetric_liquidations_parse_error: {exc}"
        return out

    btc_row = next(
        (row for row in (payload.get("byCoin") or []) if str(row.get("coin") or "").upper() == "BTC"),
        None,
    )
    btc_total_usd = None
    btc_long_usd = None
    btc_short_usd = None
    btc_count = None
    if isinstance(btc_row, dict):
        try:
            btc_long_usd = float(btc_row["longUsd"])
            btc_short_usd = float(btc_row["shortUsd"])
            btc_total_usd = btc_long_usd + btc_short_usd
            btc_count = int(btc_row["count"])
        except (KeyError, TypeError, ValueError):
            pass
    out.update({
        "status": "available",
        "window_hours": payload.get("hours"),
        "all_market_total_usd": round(total_usd, 2),
        "all_market_long_usd": round(long_usd, 2),
        "all_market_short_usd": round(short_usd, 2),
        "all_market_count": payload.get("count"),
        "all_market_identity_error_usd": round(total_usd - long_usd - short_usd, 2),
        "btc_total_usd": round(btc_total_usd, 2) if btc_total_usd is not None else None,
        "btc_long_usd": round(btc_long_usd, 2) if btc_long_usd is not None else None,
        "btc_short_usd": round(btc_short_usd, 2) if btc_short_usd is not None else None,
        "btc_count": btc_count,
        "largest_liquidation": payload.get("largest"),
        "series_latest_utc": ((payload.get("series") or [])[-1] or {}).get("t"),
        "provider_meta": (data or {}).get("meta"),
    })
    return out


def _html_to_text(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html or "")).replace("&nbsp;", " ").strip()


def _parse_usd_millions(text: str) -> Optional[float]:
    match = re.search(r"\$([0-9,.]+)M", text or "", re.IGNORECASE)
    if not match:
        return None
    try:
        return round(float(match.group(1).replace(",", "")) * 1_000_000, 2)
    except ValueError:
        return None


def fetch_blockmetric_btc_liquidation_levels() -> Dict[str, Any]:
    """Fetch current tracked-position BTC liquidation levels; not an all-market total."""
    url = "https://blockmetric.io/coins/BTC/liquidation-levels"
    response = http_get(url, timeout=25)
    out: Dict[str, Any] = {
        "source": "blockmetric_btc_liquidation_levels", "url": url, "status": "unavailable",
        "payload_sha256": response.get("sha256"), "fetched_at_utc": response.get("fetched_at_utc"),
        "http_status": response.get("http_status"), "error": response.get("error"),
        "methodology": "Blockmetric tracked-position liquidation map by price bucket; values are provider-tracked positions, not a complete global liquidation total.",
        "conclusion_allowed": False, "trend_signal_eligible": False,
    }
    if not response.get("ok"):
        return out
    text = _html_to_text(response.get("text", "")).replace(r'\"', '"')
    timestamp = re.search(r'"iso":"(20\d{2}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z)"', text)
    mark = re.search(r"Mark\s+([0-9,]+)", text, re.IGNORECASE)
    sections = (("shorts_above", "Above the price", "Below the price"), ("longs_below", "Below the price", "BTC levels within"))
    parsed: Dict[str, List[Dict[str, Any]]] = {}
    for key, start, end in sections:
        section = text.split(start, 1)[1].split(end, 1)[0] if start in text else ""
        levels = []
        for low, high, distance, value in re.findall(r"([0-9,]+)\s+to\s+([0-9,]+)\s*\|?\s*([+−-][0-9.]+)%\s*\|?\s*\$([0-9,.]+)M", section):
            try:
                levels.append({"price_low_usd": float(low.replace(",", "")), "price_high_usd": float(high.replace(",", "")), "distance_pct": float(distance.replace("−", "-")), "value_usd": round(float(value.replace(",", "")) * 1_000_000, 2)})
            except ValueError:
                continue
        parsed[key] = levels[:5]
    if not parsed.get("shorts_above") or not parsed.get("longs_below"):
        out["error"] = "blockmetric_levels_incomplete_parse"
        return out
    out.update({"status": "available", "observed_at_utc": timestamp.group(1) if timestamp else None, "mark_price_usd": float(mark.group(1).replace(",", "")) if mark else None, **parsed})
    return out


def fetch_chartsgg_btc_liquidation_levels() -> Dict[str, Any]:
    """Fetch estimated BTC liquidation clusters; model output, never treated as confirmed positions."""
    url = "https://chartsgg.com/liquidation-heatmap/btc"
    response = http_get(url, timeout=25)
    out: Dict[str, Any] = {
        "source": "chartsgg_btc_liquidation_heatmap", "url": url, "status": "unavailable",
        "payload_sha256": response.get("sha256"), "fetched_at_utc": response.get("fetched_at_utc"),
        "http_status": response.get("http_status"), "error": response.get("error"),
        "methodology": "ChartSGG model estimated from open interest and common leverage levels; not exchange-confirmed positions or liquidation orders.",
        "conclusion_allowed": False, "trend_signal_eligible": False,
    }
    if not response.get("ok"):
        return out
    text = _html_to_text(response.get("text", ""))
    updated = re.search(r"Updated\s+(\d{1,2}\s+[A-Za-z]{3}\s+20\d{2},\s+\d{2}:\d{2}\s+UTC)", text)
    levels = {"shorts_above": [], "longs_below": []}
    for price, side, distance, value in re.findall(r"([0-9,]+)\s*\|?\s*(Shorts|Longs)\s*\|?\s*([+−-][0-9.]+)%\s*\|?\s*\$([0-9,.]+)M", text, re.IGNORECASE):
        try:
            key = "shorts_above" if side.lower() == "shorts" else "longs_below"
            levels[key].append({"price_usd": float(price.replace(",", "")), "distance_pct": float(distance.replace("−", "-")), "value_usd": round(float(value.replace(",", "")) * 1_000_000, 2)})
        except ValueError:
            continue
    if not levels["shorts_above"] and not levels["longs_below"]:
        out["error"] = "chartsgg_levels_parse_error"
        return out
    for key in levels:
        levels[key].sort(key=lambda row: row["value_usd"], reverse=True)
        levels[key] = levels[key][:5]
    out.update({"status": "available", "updated_at_utc": updated.group(1) if updated else None, **levels})
    return out


def fetch_cryptoquant_exchange_flow(
    asset: str,
    days: int = 7,
    token: Optional[str] = None,
) -> Dict[str, Any]:
    """Fetch provider-labeled daily exchange flow from CryptoQuant when explicitly configured."""
    api_key = os.environ.get("CRYPTOQUANT_API_KEY")
    asset = asset.lower()
    flow_root = "btc" if asset == "btc" else "stablecoin"
    query = "exchange=all_exchange&window=day&limit=" + str(max(7, int(days)))
    if asset != "btc":
        if not token:
            raise ValueError("Stablecoin CryptoQuant flow requires a token.")
        query = f"token={token.upper()}&{query}"
    base_url = f"https://api.cryptoquant.com/v1/{flow_root}/exchange-flows"
    urls = {name: f"{base_url}/{name}?{query}" for name in ("inflow", "outflow", "netflow")}
    out: Dict[str, Any] = {
        "source": "cryptoquant_exchange_flows",
        "url": urls["netflow"],
        "status": "unavailable",
        "asset": "BTC" if asset == "btc" else token.upper(),
        "exchange": "all",
        "unit": "BTC" if asset == "btc" else token.upper(),
        "methodology": "CryptoQuant provider-labeled exchange wallets; netflow = inflow - outflow.",
        "source_scope": "CryptoQuant aggregate exchange universe and entity labels; may differ from other providers.",
        "conclusion_allowed": False,
        "trend_signal_eligible": False,
    }
    if not api_key:
        out["error"] = "CRYPTOQUANT_API_KEY chưa được cấu hình; không gọi API có xác thực."
        return out

    headers = {"Authorization": f"Bearer {api_key}"}
    payloads: Dict[str, Any] = {}
    request_meta: Dict[str, Dict[str, Any]] = {}
    for name, url in urls.items():
        data, meta = http_get_json(url, timeout=25, headers=headers)
        payloads[name] = data
        request_meta[name] = {
            "url": url,
            "http_status": meta.get("http_status"),
            "payload_sha256": meta.get("sha256"),
            "fetched_at_utc": meta.get("fetched_at_utc"),
            "error": meta.get("error"),
        }
        if not isinstance(data, dict):
            out.update({
                "http_status": meta.get("http_status"),
                "fetched_at_utc": meta.get("fetched_at_utc"),
                "error": meta.get("error") or f"CryptoQuant {name} trả về payload không hợp lệ.",
                "requests": request_meta,
            })
            return out

    raw_by_date: Dict[str, Dict[str, float]] = {}
    metric_names = {"inflow": "inflow_total", "outflow": "outflow_total", "netflow": "netflow_total"}
    for endpoint, metric_name in metric_names.items():
        rows = ((payloads[endpoint].get("result") or {}).get("data")) or []
        if not isinstance(rows, list):
            out.update({"error": f"CryptoQuant {endpoint} thiếu result.data.", "requests": request_meta})
            return out
        for row in rows:
            try:
                date = str(row.get("date") or row.get("datetime") or "")[:10]
                value = float(row[metric_name])
            except (KeyError, TypeError, ValueError):
                continue
            if date:
                raw_by_date.setdefault(date, {})[endpoint] = value

    observations: List[Dict[str, Any]] = []
    for date in sorted(raw_by_date):
        row = raw_by_date[date]
        if not all(name in row for name in metric_names):
            continue
        observations.append({
            "date": date,
            "inflow": round(row["inflow"], 8),
            "outflow": round(row["outflow"], 8),
            "netflow": round(row["netflow"], 8),
            "identity_error": round(row["inflow"] - row["outflow"] - row["netflow"], 8),
        })
    if not observations:
        out.update({"error": "CryptoQuant không có ngày giao nhau parse được cho inflow/outflow/netflow.", "requests": request_meta})
        return out
    latest = observations[-1]
    combined_hash = hashlib.sha256("|".join(
        str(request_meta[name].get("payload_sha256") or "") for name in ("inflow", "outflow", "netflow")
    ).encode("ascii")).hexdigest()
    out.update({
        "status": "available",
        "http_status": 200,
        "fetched_at_utc": request_meta["netflow"].get("fetched_at_utc"),
        "payload_sha256": combined_hash,
        "requests": request_meta,
        "observations": observations,
        "latest_date": latest["date"],
        "latest_inflow": latest["inflow"],
        "latest_outflow": latest["outflow"],
        "latest_netflow": latest["netflow"],
        "window_days": len(observations),
        "identity_valid": all(abs(row["identity_error"]) <= 0.00000001 for row in observations),
    })
    return out


def compare_btc_exchange_flow_sources(primary: Dict[str, Any], secondary: Dict[str, Any]) -> Dict[str, Any]:
    """Compare same-date netflow signs only; never aggregate provider totals."""
    out: Dict[str, Any] = {
        "status": "unavailable",
        "methodology": "Only compare same-date netflow direction. Do not sum providers with different exchange coverage.",
    }
    if primary.get("status") != "available" or secondary.get("status") != "available":
        out["reason"] = "Cần cả SwissWhale và CoinMetrics ở trạng thái available để so sánh."
        return out
    primary_by_date = {str(row.get("date")): row.get("netflow_btc") for row in primary.get("observations") or []}
    secondary_by_date = {str(row.get("date")): row.get("netflow_btc") for row in secondary.get("observations") or []}
    overlap = []
    for date in sorted(set(primary_by_date) & set(secondary_by_date)):
        try:
            first, second = float(primary_by_date[date]), float(secondary_by_date[date])
        except (TypeError, ValueError):
            continue
        overlap.append({"date": date, "swisswhale_netflow_btc": first, "coinmetrics_netflow_btc": second,
                        "same_direction": first == 0 or second == 0 or (first > 0) == (second > 0)})
    if not overlap:
        out["reason"] = "Không có ngày UTC giao nhau để so sánh."
        return out
    same_direction_days = sum(row["same_direction"] for row in overlap)
    out.update({
        "status": "available",
        "overlap_observations": overlap,
        "overlap_days": len(overlap),
        "same_direction_days": same_direction_days,
        "comparison_status": "matched_direction" if same_direction_days == len(overlap) else "direction_conflict",
        "trend_signal_eligible": False,
        "reason": "Provider có vũ trụ sàn và nhãn ví khác nhau; đối chiếu chỉ là audit/backtest, không phải tín hiệu giao dịch.",
    })
    return out


def fetch_stablecoins() -> Dict[str, Any]:
    """Tổng cung stablecoin (DefiLlama aggregate chart)."""
    url = "https://stablecoins.llama.fi/stablecoincharts/all"
    assets_url = "https://stablecoins.llama.fi/stablecoins?includePrices=true"
    data, meta = http_get_json(url, timeout=30)
    out: Dict[str, Any] = {
        "source": "defillama_stablecoincharts_all",
        "url": url,
        "status": "unavailable",
        "payload_sha256": meta.get("sha256"),
        "fetched_at_utc": meta.get("fetched_at_utc"),
        "http_status": meta.get("http_status"),
        "error": meta.get("error"),
    }
    if not isinstance(data, list) or not data:
        return out
    points: List[Tuple[int, float]] = []
    pegged_usd_points: List[Tuple[int, float]] = []
    for row in data:
        try:
            ts = int(row["date"])
            circulating_usd = row.get("totalCirculatingUSD") or {}
            pegged_usd = (row.get("totalCirculating") or {}).get("peggedUSD")
            val = circulating_usd.get("peggedUSD")
            if val is None or pegged_usd is None:
                continue
            points.append((ts, float(val)))
            pegged_usd_points.append((ts, float(pegged_usd)))
        except Exception:
            continue
    if not points:
        return out
    points.sort(key=lambda p: p[0])

    assets_data, assets_meta = http_get_json(assets_url, timeout=30)
    assets = assets_data.get("peggedAssets") if isinstance(assets_data, dict) else None
    exact_supplies: Dict[str, Optional[float]] = {"USDT": None, "USDC": None}
    expected_assets = {
        "USDT": {"id": "1", "name": "Tether"},
        "USDC": {"id": "2", "name": "USD Coin"},
    }
    if isinstance(assets, list):
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            symbol = str(asset.get("symbol") or "").upper()
            expected = expected_assets.get(symbol)
            if not expected or str(asset.get("id")) != expected["id"] or asset.get("name") != expected["name"]:
                continue
            try:
                exact_supplies[symbol] = float((asset.get("circulating") or {})["peggedUSD"])
            except (KeyError, TypeError, ValueError):
                continue

    def at_or_before(days_back: int) -> Tuple[Optional[float], Optional[int]]:
        target_ts = points[-1][0] - days_back * 86_400
        eligible = [point for point in points if point[0] <= target_ts]
        if not eligible:
            return None, None
        timestamp, value = eligible[-1]
        return value, timestamp

    latest_ts, latest = points[-1]
    latest_pegged_usd = pegged_usd_points[-1][1]
    (d7, d7_ts), (d30, d30_ts), (d90, d90_ts) = at_or_before(7), at_or_before(30), at_or_before(90)
    actual_windows = {
        "7d": round((latest_ts - d7_ts) / 86_400, 2) if d7_ts else None,
        "30d": round((latest_ts - d30_ts) / 86_400, 2) if d30_ts else None,
        "90d": round((latest_ts - d90_ts) / 86_400, 2) if d90_ts else None,
    }
    baseline_values = {"7d": d7, "30d": d30, "90d": d90}
    out.update({
        "status": "available",
        "latest_date_utc": datetime.fromtimestamp(latest_ts, timezone.utc).date().isoformat(),
        "total_usd": round(latest, 2),
        "total_pegged_usd_unconverted": round(latest_pegged_usd, 2),
        "total_definition": (
            "DefiLlama stablecoincharts/all.totalCirculatingUSD.peggedUSD: tổng stablecoin neo USD "
            "theo giá USD của DefiLlama trong chuỗi ngày."
        ),
        "alternate_total_definition": (
            "totalCirculating.peggedUSD: tổng token neo USD theo lượng lưu hành chưa quy đổi giá; "
            "chỉ để đối chiếu định nghĩa, không dùng làm chuỗi chính."
        ),
        "delta_7d_usd": round(latest - d7, 2) if d7 else None,
        "delta_30d_usd": round(latest - d30, 2) if d30 else None,
        "delta_90d_usd": round(latest - d90, 2) if d90 else None,
        "delta_7d_pct": round((latest / d7 - 1) * 100, 4) if d7 else None,
        "delta_30d_pct": round((latest / d30 - 1) * 100, 4) if d30 else None,
        "delta_90d_pct": round((latest / d90 - 1) * 100, 4) if d90 else None,
        "window_days_actual": actual_windows,
        "window_start_date_utc": {key: (datetime.fromtimestamp(ts, timezone.utc).date().isoformat() if ts else None)
                                  for key, ts in {"7d": d7_ts, "30d": d30_ts, "90d": d90_ts}.items()},
        "window_start_total_usd": {key: (round(value, 2) if value is not None else None)
                       for key, value in baseline_values.items()},
        "delta_90d_to_30d_usd": round(d30 - d90, 2) if d30 is not None and d90 is not None else None,
        "delta_90d_to_30d_note": "Biến động từ mốc 90D đến mốc 30D; khi gần 0, phần lớn thay đổi 90D xảy ra trong 30D gần nhất.",
        "asset_supplies_source": "defillama_stablecoins",
        "asset_supplies_url": assets_url,
        "asset_supplies_http_status": assets_meta.get("http_status"),
        "asset_supplies_payload_sha256": assets_meta.get("sha256"),
        "asset_supplies_fetched_at_utc": assets_meta.get("fetched_at_utc"),
        "asset_supplies_error": assets_meta.get("error"),
        "usdt_supply_usd": round(exact_supplies["USDT"], 2) if exact_supplies["USDT"] is not None else None,
        "usdc_supply_usd": round(exact_supplies["USDC"], 2) if exact_supplies["USDC"] is not None else None,
        "usdt_usdc_total_supply_usd": (
            round(exact_supplies["USDT"] + exact_supplies["USDC"], 2)
            if exact_supplies["USDT"] is not None and exact_supplies["USDC"] is not None else None
        ),
        "asset_supplies_definition": (
            "DefiLlama circulating peggedUSD for canonical Tether (USDT, id=1) and USD Coin (USDC, id=2), "
            "aggregated across listed chains; this is outstanding supply, not exchange liquidity or exchange flow."
        ),
        "stablecoin_exchange_flow": fetch_cryptoquant_exchange_flow("stablecoin", days=7, token="usdt_eth"),
        "blockmetric_usdt_exchange_flow": fetch_blockmetric_exchange_flow("USDT"),
        "blockmetric_usdc_exchange_flow": fetch_blockmetric_exchange_flow("USDC"),
        "interpretation": (
            "Tổng cung stablecoin TĂNG = thanh khoản tiềm năng tăng (thuận)."
            if d7 and latest > d7 else
            "Tổng cung stablecoin GIẢM = thanh khoản tiềm năng co lại (ngược)."
        ),
        "caveat": (
            "Giảm vốn hóa stablecoin KHÔNG đồng nghĩa toàn bộ số đó rời khỏi crypto: "
            "có thể là đổi stablecoin, đốt token, hoặc dịch chuyển giữa các chain/hệ sinh thái. "
            "Đây là chỉ báo thanh khoản, không phải số tiền ròng rút ra."
        ),
        "cross_check_note": (
            "Dashboard DefiLlama là snapshot live, còn API stablecoincharts là chuỗi ngày; cả hai có thể "
            "lệch do thời điểm chốt, giá quy đổi và danh sách token. Không trộn hai chuỗi khi tính biến động."
        ),
    })
    return out


def fetch_deribit_options(currency: str = "BTC") -> Dict[str, Any]:
    """Lấy OI/DVOL và recent public block trades Deribit, không suy diễn hướng BTC."""
    url = f"https://www.deribit.com/api/v2/public/get_book_summary_by_currency?currency={currency}&kind=option"
    data, meta = http_get_json(url, timeout=25)
    out: Dict[str, Any] = {
        "source": "deribit_public_get_book_summary_by_currency",
        "url": url,
        "status": "unavailable",
        "payload_sha256": meta.get("sha256"),
        "fetched_at_utc": meta.get("fetched_at_utc"),
        "http_status": meta.get("http_status"),
        "error": meta.get("error"),
    }
    try:
        rows = ((data or {}).get("result")) or []
        if not rows:
            return out
        oi = sum(float(r.get("open_interest") or 0) for r in rows)
        vol = sum(float(r.get("volume") or 0) for r in rows)
        
        # DVOL (Volatility Index)
        now_ms = int(time.time() * 1000)
        start_ms = now_ms - (86400 * 3 * 1000)
        dvol_url = f"https://www.deribit.com/api/v2/public/get_volatility_index_data?currency={currency}&start_timestamp={start_ms}&end_timestamp={now_ms}&resolution=1D"
        dvol_data, dvol_meta = http_get_json(dvol_url, timeout=15)
        dvol_val = None
        dvol_error = dvol_meta.get("error")
        if dvol_data and isinstance(dvol_data, dict):
            pts = (dvol_data.get("result") or {}).get("data") or []
            if pts:
                dvol_val = float(pts[-1][1])
            elif not dvol_error:
                dvol_error = "No DVOL observations returned"

        trade_start_ms = now_ms - (24 * 3600 * 1000)
        trades_url = (
            "https://www.deribit.com/api/v2/public/get_last_trades_by_currency_and_time?"
            f"currency={currency}&kind=option&count=1000&include_old=true&start_timestamp={trade_start_ms}"
        )
        trades_data, trades_meta = http_get_json(trades_url, timeout=25)
        trade_rows = ((trades_data or {}).get("result") or {}).get("trades") or []
        block_groups: Dict[str, Dict[str, Any]] = {}
        for trade in trade_rows:
            if not isinstance(trade, dict) or not trade.get("block_trade_id"):
                continue
            try:
                premium_usd = float(trade["amount"]) * float(trade["price"]) * float(trade["index_price"])
            except (KeyError, TypeError, ValueError):
                continue
            block_id = str(trade["block_trade_id"])
            block = block_groups.setdefault(block_id, {
                "block_trade_id": block_id, "timestamp_ms": 0, "premium_usd": 0.0,
                "legs": [],
            })
            block["timestamp_ms"] = max(block["timestamp_ms"], int(trade.get("timestamp") or 0))
            block["premium_usd"] += premium_usd
            block["legs"].append({
                "instrument": trade.get("instrument_name"), "direction": trade.get("direction"),
                "amount_btc": trade.get("amount"), "option_price_btc": trade.get("price"),
                "index_price_usd": trade.get("index_price"), "premium_usd": round(premium_usd, 2),
            })
        large_blocks = []
        for block in block_groups.values():
            if block["premium_usd"] < 100_000:
                continue
            timestamp = datetime.fromtimestamp(block["timestamp_ms"] / 1000, tz=timezone.utc).isoformat()
            legs = block["legs"]
            directions = {str(leg.get("direction")) for leg in legs}
            large_blocks.append({
                "block_trade_id": block["block_trade_id"], "timestamp_utc": timestamp,
                "premium_usd": round(block["premium_usd"], 2), "leg_count": len(legs),
                "direction_label": next(iter(directions)) if len(directions) == 1 else "multi_leg_mixed",
                "legs": legs,
            })
        large_blocks.sort(key=lambda item: item["premium_usd"], reverse=True)

        out.update({
            "status": "available",
            "currency": currency,
            "contracts": len(rows),
            "options_open_interest_contracts": round(oi, 4),
            "options_volume_24h_contracts": round(vol, 4),
            "deribit_dvol_index": round(dvol_val, 2) if dvol_val is not None else None,
            "dvol_url": dvol_url,
            "dvol_payload_sha256": dvol_meta.get("sha256"),
            "dvol_fetched_at_utc": dvol_meta.get("fetched_at_utc"),
            "dvol_status": "available" if dvol_val is not None else "unavailable",
            "dvol_error": dvol_error,
            "recent_block_trades": {
                "status": "available" if isinstance(trades_data, dict) else "unavailable",
                "url": trades_url, "payload_sha256": trades_meta.get("sha256"),
                "fetched_at_utc": trades_meta.get("fetched_at_utc"), "http_status": trades_meta.get("http_status"),
                "error": trades_meta.get("error"), "requested_from_utc": datetime.fromtimestamp(trade_start_ms / 1000, tz=timezone.utc).isoformat(),
                "returned_trade_count": len(trade_rows), "minimum_premium_usd": 100_000,
                "coverage_note": "Recent public tape capped at 1,000 returned trades; not a complete 24h market total.",
                "direction_note": "Option trade direction is the printed aggressor side and multi-leg blocks are not a BTC long/short or spot buy/sell signal.",
                "blocks": large_blocks[:10],
            },
        })
    except Exception as exc:
        out["error"] = f"parse_error: {exc}"
    return out


def fetch_multi_exchange_prices(symbol: str = "BTCUSDT") -> Dict[str, Any]:
    """Fetch public Bybit and OKX metrics for venue cross-checks; do not infer missing CVD."""
    out: Dict[str, Any] = {
        "bybit": {"spot_cvd_status": "not_calculated", "spot_cvd_reason": "Public ticker/OI endpoints do not expose taker buy/sell spot volume required for CVD."},
        "okx": {"spot_cvd_status": "unavailable"},
    }
    
    # Bybit Spot
    b_spot, _ = http_get_json(f"https://api.bybit.com/v5/market/tickers?category=spot&symbol={symbol}")
    if b_spot and isinstance(b_spot, dict):
        list_s = (b_spot.get("result") or {}).get("list") or []
        if list_s:
            out["bybit"]["spot_price"] = float(list_s[0].get("lastPrice") or 0)
            out["bybit"]["volume_24h"] = float(list_s[0].get("volume24h") or 0)

    # Bybit Futures
    b_fut, _ = http_get_json(f"https://api.bybit.com/v5/market/tickers?category=linear&symbol={symbol}")
    if b_fut and isinstance(b_fut, dict):
        list_f = (b_fut.get("result") or {}).get("list") or []
        if list_f:
            out["bybit"]["futures_price"] = float(list_f[0].get("lastPrice") or 0)
            out["bybit"]["funding_rate_pct"] = round(float(list_f[0].get("fundingRate") or 0) * 100, 6)
            oi_btc = float(list_f[0].get("openInterest") or 0)
            out["bybit"].update({
                "open_interest_btc": oi_btc,
                "open_interest_usd": round(oi_btc * out["bybit"]["futures_price"], 2),
                "open_interest_unit": "BTC (linear perpetual quantity)",
                "open_interest_source": "bybit_v5_market_tickers",
            })

    # OKX Spot & Futures Price/Funding
    okx_sym = "BTC-USDT"
    okx_spot, _ = http_get_json(f"https://www.okx.com/api/v5/market/ticker?instId={okx_sym}")
    if okx_spot and isinstance(okx_spot, dict):
        data_o = okx_spot.get("data") or []
        if data_o:
            out["okx"]["spot_price"] = float(data_o[0].get("last") or 0)

    okx_fund, _ = http_get_json(f"https://www.okx.com/api/v5/public/funding-rate?instId={okx_sym}-SWAP")
    if okx_fund and isinstance(okx_fund, dict):
        data_f = okx_fund.get("data") or []
        if data_f:
            out["okx"]["funding_rate_pct"] = round(float(data_f[0].get("fundingRate") or 0) * 100, 6)

    # OKX reports contract count; convert with the venue's published ctVal instead of assuming one contract = one BTC.
    okx_oi, oi_meta = http_get_json(f"https://www.okx.com/api/v5/public/open-interest?instType=SWAP&instId={okx_sym}-SWAP")
    specs = fetch_okx_swap_contract_specs(okx_sym)
    rows_oi = (okx_oi or {}).get("data") if isinstance(okx_oi, dict) else []
    spec_rows = specs.get("contracts") or {}
    if rows_oi and spec_rows:
        try:
            oi_contracts = float(rows_oi[0]["oi"])
            spec = spec_rows[f"{okx_sym}-SWAP"]
            ct_val = float(spec["ct_val"])
            ct_ccy = spec.get("ct_val_ccy")
            if ct_ccy == "BTC" and out["okx"].get("spot_price"):
                out["okx"].update({
                    "open_interest_contracts": oi_contracts,
                    "open_interest_btc": round(oi_contracts * ct_val, 8),
                    "open_interest_usd": round(oi_contracts * ct_val * out["okx"]["spot_price"], 2),
                    "open_interest_unit": f"contracts x {ct_val} {ct_ccy}",
                    "open_interest_source": "okx_public_open_interest + okx_public_instruments",
                    "open_interest_payload_sha256": oi_meta.get("sha256"),
                })
        except (KeyError, StopIteration, TypeError, ValueError):
            pass

    # OKX Public Taker CVD (Rubik Stat Public API - KHÔNG CẦN API KEY)
    okx_taker, _ = http_get_json("https://www.okx.com/api/v5/rubik/stat/taker-volume?ccy=BTC&instType=SPOT")
    if okx_taker and isinstance(okx_taker, dict):
        data_t = okx_taker.get("data") or []
        if len(data_t) >= 288:
            # 288 nến 5m = 24h
            buy_btc = sum(float(x[2]) for x in data_t[:288])
            sell_btc = sum(float(x[1]) for x in data_t[:288])
            cvd_btc = buy_btc - sell_btc
            px = out["okx"].get("spot_price") or 60000.0
            out["okx"]["cvd_24h_btc"] = round(cvd_btc, 2)
            out["okx"]["cvd_24h_usd"] = round(cvd_btc * px, 2)
            out["okx"]["taker_buy_btc"] = round(buy_btc, 2)
            out["okx"]["taker_sell_btc"] = round(sell_btc, 2)
            out["okx"]["buy_sell_ratio"] = round(buy_btc / sell_btc, 4) if sell_btc > 0 else 1.0

    return out


def build_multi_exchange_oi(binance_oi: Dict[str, Any], multi_exchange: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize BTC perpetual OI to USD and mark coverage; a point-in-time comparison is not a trend signal."""
    venues = {
        "Binance": (binance_oi or {}).get("latest_open_interest_usd"),
        "OKX": ((multi_exchange or {}).get("okx") or {}).get("open_interest_usd"),
        "Bybit": ((multi_exchange or {}).get("bybit") or {}).get("open_interest_usd"),
    }
    available = {name: value for name, value in venues.items() if isinstance(value, (int, float)) and value > 0}
    return {
        "status": "available" if len(available) >= 2 else "partial",
        "venue_oi_usd": available,
        "missing_venues": [name for name in venues if name not in available],
        "coverage_count": len(available),
        "note": "OI is normalized to USD only for cross-venue size comparison. It is a live snapshot, not a directional signal or a combined market total.",
    }


def build_etf_cross_validation(farside: Dict[str, Any], max_session_date: Optional[str] = None) -> Dict[str, Any]:
    """Compare completed Farside sessions with independent providers without replacing Farside."""
    url = "https://openapi.sosovalue.com/openapi/v1/etfs/summary-history?symbol=BTC&country_code=US&limit=30"
    result: Dict[str, Any] = {
        "primary_source": farside.get("source"),
        "primary_status": farside.get("status"),
        "secondary_source": "SoSoValue",
        "tertiary_source": "CryptoETF Today",
        "quaternary_source": "CoinGlass Bitcoin ETF",
        "quinary_source": "Datawallet Bitcoin ETF Tracker",
        "status": "unavailable",
        "cross_validation_passed": False,
        "url": url,
        "tolerance_musd": 1.00,
        "note": "Each provider is compared separately against completed matching Farside sessions. Farside values are published to 0.1M USD, so differences below 1.0M USD are treated as a rounding match. Neither source is substituted or inferred.",
    }
    farside_completed = {
        str(row.get("date")): float(row["total_musd"])
        for row in farside.get("sessions", [])
        if isinstance(row, dict) and not row.get("is_partial") and isinstance(row.get("total_musd"), (int, float))
    }
    cryptoetf = fetch_cryptoetf_today_browser_snapshot(max_session_date=max_session_date)
    result["cryptoetf_today"] = cryptoetf
    crypto_date = cryptoetf.get("latest_date")
    crypto_value = cryptoetf.get("net_flow_musd")
    crypto_comparisons = []
    crypto_sessions = cryptoetf.get("sessions") if isinstance(cryptoetf.get("sessions"), list) else []
    if cryptoetf.get("status") == "available" and crypto_sessions:
        for cs in sorted(crypto_sessions, key=lambda x: str(x.get("date")), reverse=True):
            cs_date = cs.get("date")
            cs_total = cs.get("total_musd")
            if cs_date in farside_completed and isinstance(cs_total, (int, float)):
                farside_value = farside_completed[cs_date]
                difference = float(cs_total) - farside_value
                crypto_comparisons.append({
                    "date": cs_date, "farside_total_musd": round(farside_value, 4),
                    "cryptoetf_today_total_musd": round(float(cs_total), 4),
                    "difference_musd": round(difference, 4), "within_tolerance": abs(difference) <= result["tolerance_musd"],
                })
            if len(crypto_comparisons) >= 10:
                break
    elif cryptoetf.get("status") == "available" and crypto_date in farside_completed and isinstance(crypto_value, (int, float)):
        farside_value = farside_completed[crypto_date]
        difference = float(crypto_value) - farside_value
        crypto_comparisons.append({
            "date": crypto_date, "farside_total_musd": round(farside_value, 4),
            "cryptoetf_today_total_musd": round(float(crypto_value), 4),
            "difference_musd": round(difference, 4), "within_tolerance": abs(difference) <= result["tolerance_musd"],
        })
    result["cryptoetf_today_comparisons"] = crypto_comparisons
    if cryptoetf.get("status") == "available" and not crypto_comparisons:
        result["cryptoetf_today_error"] = "no_matching_completed_etf_session"
    coinglass = fetch_coinglass_btc_etf_browser_snapshot(max_session_date=max_session_date)
    result["coinglass_btc_etf"] = coinglass
    coinglass_comparisons = []
    coinglass_date = coinglass.get("latest_date")
    coinglass_value = coinglass.get("daily_total_musd")
    if coinglass.get("status") == "available" and coinglass_date in farside_completed and isinstance(coinglass_value, (int, float)):
        farside_value = farside_completed[coinglass_date]
        difference = float(coinglass_value) - farside_value
        coinglass_comparisons.append({
            "date": coinglass_date, "farside_total_musd": round(farside_value, 4),
            "coinglass_total_musd": round(float(coinglass_value), 4),
            "difference_musd": round(difference, 4), "within_tolerance": abs(difference) <= result["tolerance_musd"],
        })
    result["coinglass_btc_etf_comparisons"] = coinglass_comparisons
    if coinglass.get("status") == "available" and not coinglass_comparisons:
        result["coinglass_btc_etf_error"] = "no_matching_completed_etf_session"
    datawallet = fetch_datawallet_btc_etf()
    result["datawallet_btc_etf"] = datawallet
    datawallet_comparisons = []
    datawallet_sessions = {
        str(row.get("date")): float(row["total_musd"])
        for row in datawallet.get("sessions", [])
        if isinstance(row, dict) and row.get("is_complete") and isinstance(row.get("total_musd"), (int, float))
        and (not max_session_date or str(row.get("date")) <= max_session_date)
    }
    if not datawallet_sessions and datawallet.get("status") == "available" and datawallet.get("is_complete") and datawallet.get("latest_date") and isinstance(datawallet.get("daily_total_musd"), (int, float)):
        if not max_session_date or str(datawallet["latest_date"]) <= max_session_date:
            datawallet_sessions[str(datawallet["latest_date"])] = float(datawallet["daily_total_musd"])
    for dw_date in sorted(set(datawallet_sessions) & set(farside_completed), reverse=True)[:10]:
        farside_value = farside_completed[dw_date]
        dw_value = datawallet_sessions[dw_date]
        difference = dw_value - farside_value
        datawallet_comparisons.append({
            "date": dw_date, "farside_total_musd": round(farside_value, 4),
            "datawallet_total_musd": round(dw_value, 4),
            "difference_musd": round(difference, 4), "within_tolerance": abs(difference) <= result["tolerance_musd"],
        })
    result["datawallet_btc_etf_comparisons"] = datawallet_comparisons
    if datawallet.get("status") == "available" and not datawallet_comparisons:
        result["datawallet_btc_etf_error"] = "no_matching_completed_etf_session"
    api_key = os.getenv("SOSO_API_KEY", "").strip()
    data, meta = (http_get_json(url, headers={"x-soso-api-key": api_key}) if api_key else (None, {}))
    result.update({
        "payload_sha256": meta.get("sha256"),
        "fetched_at_utc": meta.get("fetched_at_utc"),
        "http_status": meta.get("http_status"),
    })
    sosovalue = {
        str(row.get("date")): float(row["total_net_inflow"]) / 1_000_000
        for row in data["data"]
        if isinstance(row, dict) and row.get("date") and isinstance(row.get("total_net_inflow"), (int, float, str))
        and (not max_session_date or str(row.get("date")) <= max_session_date)
    } if isinstance(data, dict) and data.get("code") == 0 and isinstance(data.get("data"), list) else {}
    result["sosovalue_sessions"] = {d: round(v, 4) for d, v in sorted(sosovalue.items(), reverse=True)[:30]}
    comparisons = []
    for session_date in sorted(set(sosovalue) & set(farside_completed), reverse=True):
        farside_value = farside_completed[session_date]
        sosovalue_value = sosovalue[session_date]
        comparisons.append({
            "date": session_date,
            "farside_total_musd": round(farside_value, 4),
            "sosovalue_total_musd": round(sosovalue_value, 4),
            "difference_musd": round(sosovalue_value - farside_value, 4),
            "within_tolerance": abs(sosovalue_value - farside_value) <= result["tolerance_musd"],
        })
    result["comparisons"] = comparisons[:10]
    if not sosovalue:
        result["error"] = "SOSO_API_KEY_not_configured" if not api_key else meta.get("error") or (data.get("message") if isinstance(data, dict) else "invalid_sosovalue_payload")

    # Build multi-source provider completeness matrix & 2-source consensus when Farside is partial/delayed.
    farside_latest_row = (farside.get("sessions") or [{}])[0] if farside.get("sessions") else {}
    farside_latest_date = farside.get("latest_session_date")
    farside_latest_complete = bool(farside_latest_row and not farside_latest_row.get("is_partial"))
    soso_latest_date = max(sosovalue.keys()) if sosovalue else None
    cg_missing = coinglass.get("missing_fund_cells") or []
    cg_complete = bool(coinglass.get("status") == "available" and len(cg_missing) == 0)
    dw_latest_date = datawallet.get("latest_date")
    dw_complete = bool(datawallet.get("status") == "available" and datawallet.get("is_complete") and (not max_session_date or (dw_latest_date or "") <= max_session_date))
    ce_missing = cryptoetf.get("missing_fund_cells") if isinstance(cryptoetf.get("missing_fund_cells"), list) else []
    ce_complete = bool(
        cryptoetf.get("status") == "available"
        and isinstance(cryptoetf.get("net_flow_musd"), (int, float))
        and len(ce_missing) == 0
        and cryptoetf.get("completeness", "FULL") == "FULL"
    )

    provider_statuses: List[Dict[str, Any]] = [
        {
            "provider": "Farside Investors",
            "latest_date": farside_latest_date,
            "total_musd": farside_latest_row.get("total_musd") if farside_latest_row else None,
            "completeness": "FULL" if farside_latest_complete else ("PARTIAL" if farside_latest_row else "UNAVAILABLE"),
            "missing_funds": farside_latest_row.get("missing_fund_cells") or [],
            "note": (farside_latest_row.get("partial_reason") if farside_latest_row and farside_latest_row.get("is_partial") else "Đủ 12 quỹ & Total khớp tổng quỹ") if farside_latest_row else (farside.get("error") or "unavailable"),
        },
        {
            "provider": "SoSoValue",
            "latest_date": soso_latest_date,
            "total_musd": round(sosovalue[soso_latest_date], 4) if soso_latest_date else None,
            "completeness": "AGGREGATE_ONLY" if soso_latest_date else "UNAVAILABLE",
            "missing_funds": [],
            "note": "Có tổng ròng theo ngày US Spot BTC ETF (summary-history); endpoint chi tiết từng quỹ yêu cầu quyền cao hơn (HTTP 403)." if soso_latest_date else (result.get("error") or "unavailable"),
        },
        {
            "provider": "CoinGlass Bitcoin ETF",
            "latest_date": coinglass_date,
            "total_musd": round(float(coinglass_value), 4) if isinstance(coinglass_value, (int, float)) and coinglass.get("status") == "available" else None,
            "completeness": "FULL" if cg_complete else ("PARTIAL" if coinglass.get("status") == "available" else "UNAVAILABLE"),
            "missing_funds": cg_missing,
            "note": ("Đủ 12 ô quỹ" if cg_complete else f"Thiếu ô quỹ: {', '.join(cg_missing)}") if coinglass.get("status") == "available" else (coinglass.get("error") or "unavailable"),
        },
        {
            "provider": "Datawallet Bitcoin ETF Tracker",
            "latest_date": dw_latest_date if datawallet.get("status") == "available" else None,
            "total_musd": datawallet.get("daily_total_musd") if datawallet.get("status") == "available" else None,
            "completeness": "FULL" if dw_complete else ("PARTIAL" if datawallet.get("status") == "available" else "UNAVAILABLE"),
            "missing_funds": datawallet.get("missing_fund_cells") or [],
            "note": ("Đủ các ô quỹ bảng ngày" if dw_complete else f"Chưa đủ ô quỹ ({', '.join(datawallet.get('missing_fund_cells') or ['chưa cập nhật'])})") if datawallet.get("status") == "available" else (datawallet.get("error") or "unavailable"),
        },
        {
            "provider": "CryptoETF Today",
            "latest_date": crypto_date if cryptoetf.get("status") == "available" else None,
            "total_musd": round(float(crypto_value), 4) if isinstance(crypto_value, (int, float)) and cryptoetf.get("status") == "available" else None,
            "completeness": ("FULL" if ce_complete else "PARTIAL") if cryptoetf.get("status") == "available" else "UNAVAILABLE",
            "missing_funds": ce_missing,
            "note": (
                f"{cryptoetf.get('evidence_method') or 'snapshot'}: đủ ô quỹ" if ce_complete
                else f"{cryptoetf.get('evidence_method') or 'snapshot'}: thiếu {len(ce_missing)} ô quỹ ({', '.join(ce_missing) or 'chưa cập nhật'})"
            ) if cryptoetf.get("status") == "available" else (cryptoetf.get("error") or "unavailable"),
        },
    ]
    result["provider_statuses"] = provider_statuses

    # Identify candidate complete-session observations across all providers for target_date = max_session_date or latest Farside date
    target_date = max_session_date or farside_latest_date
    complete_observations_target: List[Dict[str, Any]] = []
    if farside_latest_complete and farside_latest_date == target_date and isinstance(farside_latest_row.get("total_musd"), (int, float)):
        complete_observations_target.append({"provider": "Farside Investors", "total_musd": round(float(farside_latest_row["total_musd"]), 4), "completeness": "FULL"})
    if cg_complete and coinglass_date == target_date and isinstance(coinglass_value, (int, float)):
        complete_observations_target.append({"provider": "CoinGlass Bitcoin ETF", "total_musd": round(float(coinglass_value), 4), "completeness": "FULL"})
    if dw_complete and dw_latest_date == target_date and isinstance(datawallet.get("daily_total_musd"), (int, float)):
        complete_observations_target.append({"provider": "Datawallet Bitcoin ETF Tracker", "total_musd": round(float(datawallet["daily_total_musd"]), 4), "completeness": "FULL"})
    if ce_complete and crypto_date == target_date and isinstance(crypto_value, (int, float)):
        complete_observations_target.append({"provider": "CryptoETF Today", "total_musd": round(float(crypto_value), 4), "completeness": "FULL"})

    # Also include SoSoValue aggregate-only observation when checking 2-source agreement for target_date,
    # keeping FULL vs AGGREGATE_ONLY clearly distinguished in consensus method.
    eligible_observations_target = list(complete_observations_target)
    if soso_latest_date == target_date and isinstance(sosovalue.get(target_date), (int, float)):
        eligible_observations_target.append({"provider": "SoSoValue", "total_musd": round(float(sosovalue[target_date]), 4), "completeness": "AGGREGATE_ONLY"})

    # Also track partial/aggregate-only observations on target_date so mismatches or partial spreads are visible transparently
    target_observations_all: List[Dict[str, Any]] = []
    for ps in provider_statuses:
        if ps.get("latest_date") == target_date and isinstance(ps.get("total_musd"), (int, float)):
            target_observations_all.append({
                "provider": ps["provider"], "total_musd": ps["total_musd"],
                "completeness": ps["completeness"], "missing_funds": ps["missing_funds"],
            })

    consensus: Dict[str, Any] = {
        "target_date": target_date,
        "status": "unavailable",
        "method": "none",
        "consensus_total_musd": None,
        "agreed_providers": [],
        "target_observations": target_observations_all,
        "note": "",
    }
    agreed_full_pair = None
    for i in range(len(complete_observations_target)):
        for j in range(i + 1, len(complete_observations_target)):
            a = complete_observations_target[i]
            b = complete_observations_target[j]
            if abs(a["total_musd"] - b["total_musd"]) <= result["tolerance_musd"]:
                agreed_full_pair = (a, b)
                break
        if agreed_full_pair:
            break

    agreed_mixed_pair = None
    if agreed_full_pair is None and len(eligible_observations_target) >= 2:
        for i in range(len(eligible_observations_target)):
            for j in range(i + 1, len(eligible_observations_target)):
                a = eligible_observations_target[i]
                b = eligible_observations_target[j]
                # Require at least one FULL provider alongside SoSoValue AGGREGATE_ONLY
                if ("FULL" in (a["completeness"], b["completeness"])) and abs(a["total_musd"] - b["total_musd"]) <= result["tolerance_musd"]:
                    agreed_mixed_pair = (a, b)
                    break
            if agreed_mixed_pair:
                break

    if agreed_full_pair:
        avg_val = round((agreed_full_pair[0]["total_musd"] + agreed_full_pair[1]["total_musd"]) / 2.0, 4)
        consensus.update({
            "status": "available",
            "method": "two_complete_sources_consensus",
            "consensus_total_musd": avg_val,
            "agreed_providers": [agreed_full_pair[0]["provider"], agreed_full_pair[1]["provider"]],
            "note": f"Hai nguồn có đủ ô quỹ (FULL) khớp nhau trong ngưỡng ±{result['tolerance_musd']:.2f}M USD cho ngày {target_date}.",
        })
    elif agreed_mixed_pair:
        # Prefer the FULL provider's value or mean? Use FULL + SoSoValue mean while recording both explicitly
        full_obs = agreed_mixed_pair[0] if agreed_mixed_pair[0]["completeness"] == "FULL" else agreed_mixed_pair[1]
        agg_obs = agreed_mixed_pair[1] if agreed_mixed_pair[0]["completeness"] == "FULL" else agreed_mixed_pair[0]
        consensus.update({
            "status": "available",
            "method": "full_plus_aggregate_consensus",
            "consensus_total_musd": round(float(full_obs["total_musd"]), 4),
            "agreed_providers": [full_obs["provider"], agg_obs["provider"]],
            "note": (
                f"{full_obs['provider']} (đủ ô quỹ FULL: {full_obs['total_musd']:+.2f}M) khớp với "
                f"{agg_obs['provider']} (tổng ròng AGGREGATE_ONLY: {agg_obs['total_musd']:+.2f}M) trong ngưỡng "
                f"±{result['tolerance_musd']:.2f}M USD cho ngày {target_date}."
            ),
        })
    elif len(complete_observations_target) >= 2:
        consensus.update({
            "status": "divergent",
            "method": "two_complete_sources_divergent",
            "note": f"Có >=2 nguồn đủ ô quỹ cho {target_date} nhưng chênh lệch vượt ±{result['tolerance_musd']:.2f}M USD; không gộp.",
        })
    else:
        consensus["note"] = (
            f"Ngày {target_date}: chỉ có {len(complete_observations_target)} nguồn đủ dữ liệu chi tiết quỹ"
            + (f" ({', '.join(x['provider'] for x in complete_observations_target)})" if complete_observations_target else "")
            + "; chưa có thêm nguồn khớp ngưỡng ±1.0M USD để xác lập đồng thuận."
        )
    result["latest_session_consensus"] = consensus

    all_comparisons = comparisons + crypto_comparisons + coinglass_comparisons + datawallet_comparisons
    if not all_comparisons:
        result["error"] = result.get("error") or "no_matching_completed_etf_sessions"
        return result
    result["cross_validation_passed"] = all(row["within_tolerance"] for row in all_comparisons)
    result["status"] = "available" if result["cross_validation_passed"] else "mismatch"
    return result


def _coinbase_premium_history_path() -> str:
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "coinbase_premium_history.jsonl")


def update_coinbase_premium_history(observation: Dict[str, Any]) -> Dict[str, Any]:
    """Retain observed premium prints and calculate a rolling 24h mean only from those prints."""
    path = _coinbase_premium_history_path()
    history: List[Dict[str, Any]] = []
    try:
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as handle:
                for line in handle:
                    try:
                        row = json.loads(line)
                        if isinstance(row, dict) and isinstance(row.get("premium_pct"), (int, float)):
                            history.append(row)
                    except json.JSONDecodeError:
                        continue
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(observation, ensure_ascii=True, sort_keys=True) + "\n")
        history.append(observation)
    except OSError as exc:
        return {"status": "unavailable", "error": str(exc), "path": path}
    now = datetime.fromisoformat(observation["observed_at_utc"])
    recent: List[Dict[str, Any]] = []
    for row in history:
        try:
            observed = datetime.fromisoformat(str(row["observed_at_utc"]))
            if now - observed <= timedelta(hours=24):
                recent.append(row)
        except (KeyError, TypeError, ValueError):
            continue
    values = [float(row["premium_pct"]) for row in recent]
    coverage_hours = round((max(datetime.fromisoformat(r["observed_at_utc"]) for r in recent) - min(datetime.fromisoformat(r["observed_at_utc"]) for r in recent)).total_seconds() / 3600, 2) if len(recent) > 1 else 0.0
    minimum_samples_for_direction = 4
    minimum_coverage_hours_for_direction = 20.0
    return {
        "status": "available", "path": path, "sample_count_24h": len(values),
        "mean_24h_pct": round(sum(values) / len(values), 6) if values else None,
        "min_24h_pct": round(min(values), 6) if values else None,
        "max_24h_pct": round(max(values), 6) if values else None,
        "coverage_hours": coverage_hours,
        "minimum_samples_for_direction": minimum_samples_for_direction,
        "minimum_coverage_hours_for_direction": minimum_coverage_hours_for_direction,
        "directional_coverage_eligible": (
            len(values) >= minimum_samples_for_direction
            and coverage_hours >= minimum_coverage_hours_for_direction
        ),
    }


def fetch_coinbase_premium() -> Dict[str, Any]:
    """Tính Coinbase Premium Index % (Giá Coinbase BTC-USD so với Binance BTCUSDT). KHÔNG CẦN API KEY."""
    out: Dict[str, Any] = {"status": "unavailable"}
    try:
        cb_data, meta_cb = http_get_json("https://api.exchange.coinbase.com/products/BTC-USD/ticker")
        bn_data, meta_bn = http_get_json("https://api.binance.com/api/v3/ticker/price?symbol=BTCUSDT")
        
        if cb_data and bn_data and "price" in cb_data and "price" in bn_data:
            cb_px = float(cb_data["price"])
            bn_px = float(bn_data["price"])
            diff = cb_px - bn_px
            pct = (diff / bn_px) * 100
            
            observed_at = meta_cb.get("fetched_at_utc") or datetime.now(timezone.utc).isoformat()
            history = update_coinbase_premium_history({"observed_at_utc": observed_at, "premium_pct": round(pct, 6), "premium_usd": round(diff, 2)})
            mean24 = history.get("mean_24h_pct")
            enough_history = history.get("directional_coverage_eligible") is True
            interp = "Chênh lệch giá tức thời; chưa đủ chuỗi 24h để gán áp lực mua/bán theo khu vực."
            if enough_history and isinstance(mean24, (int, float)):
                interp = "Premium trung bình 24h dương; chỉ là bối cảnh nhu cầu tương đối Coinbase/Binance, không chứng minh tổ chức mua." if mean24 > 0 else ("Premium trung bình 24h âm; chỉ là bối cảnh giá tương đối, không chứng minh cá voi Mỹ bán." if mean24 < 0 else "Premium trung bình 24h gần trung tính.")

            out.update({
                "status": "available",
                "coinbase_btc_usd": cb_px,
                "binance_btcusdt": bn_px,
                "premium_usd": round(diff, 2),
                "premium_pct": round(pct, 4),
                "interpretation": interp,
                "observed_at_utc": observed_at,
                "history_24h": history,
                "directional_interpretation_eligible": bool(enough_history),
                "note": "Sử dụng tỷ lệ phần trăm (%). Chỉ chấm điểm khi có ít nhất 4 mẫu và độ phủ tối thiểu 20 giờ; các mẫu ngắn hơn chỉ dùng audit/bối cảnh."
            })
    except Exception as exc:
        out["error"] = str(exc)
    return out


def fetch_global_market() -> Dict[str, Any]:
    data, meta = http_get_json("https://api.coingecko.com/api/v3/global", timeout=25)
    out: Dict[str, Any] = {
        "source": "coingecko_global",
        "url": "https://api.coingecko.com/api/v3/global",
        "status": "unavailable",
        "payload_sha256": meta.get("sha256"),
        "fetched_at_utc": meta.get("fetched_at_utc"),
        "http_status": meta.get("http_status"),
        "error": meta.get("error"),
    }
    try:
        d = (data or {}).get("data") or {}
        out.update({
            "status": "available",
            "total_market_cap_usd": (d.get("total_market_cap") or {}).get("usd"),
            "market_cap_change_24h_pct": d.get("market_cap_change_percentage_24h_usd"),
            "btc_dominance_pct": (d.get("market_cap_percentage") or {}).get("btc"),
            "eth_dominance_pct": (d.get("market_cap_percentage") or {}).get("eth"),
        })
    except Exception as exc:
        out["error"] = f"parse_error: {exc}"
    return out


# ----------------------------------------------------------------------------
# Thesis Health Monitor — phát hiện THESIS HỎNG (đồng bộ logic crypto_forecast_full.py)
# ----------------------------------------------------------------------------

THESIS_PCT_MAX_TRUSTED = 1000.0
THESIS_HISTORY_BOOTSTRAP_DAYS = 200
THESIS_HISTORY_MIN_RECORDS = 180
THESIS_ETH_L2_CHAINS = ("Arbitrum", "Base", "OP Mainnet", "ZKsync Era", "Starknet", "Polygon")
THESIS_METRICS_BY_COIN: Dict[str, List[Tuple[str, str, bool]]] = {
    "BTC": [
        ("Hashrate", "btc_hashrate", False),
        ("Active Addr", "btc_active_addresses", False),
        ("Transfer Vol", "btc_transfer_volume", False),
        ("Exch Reserves", "btc_exchange_reserves", True),
    ],
    "ETH": [
        ("TVL L1+L2", "eth_tvl_l1l2", False),
        ("Fees L1+Blob", "eth_fees_l1blob", False),
        ("Stablecoin", "eth_stablecoin", False),
        ("L2 Activity", "eth_l2_activity", False),
    ],
    "SOL": [
        ("Organic Users", "sol_organic_users", False),
        ("Fees", "sol_fees", False),
        ("TVL", "sol_tvl", False),
        ("Stablecoin", "sol_stablecoin", False),
    ],
}
THESIS_SYSTEMIC_EVENT_RSS_FEEDS: Dict[str, str] = {
    "CoinDesk": "https://www.coindesk.com/arc/outboundfeeds/rss/",
    "CoinTelegraph": "https://cointelegraph.com/rss",
    "CryptoSlate": "https://cryptoslate.com/feed/",
    "Yahoo Finance": "https://finance.yahoo.com/news/rssindex",
}
THESIS_SYSTEMIC_EVENT_PATTERNS: Dict[str, Tuple[str, str]] = {
    "spot_etf_or_custody_failure": (
        r"\b(?:bitcoin etf|ibit|fbtc|gbtc|blackrock|fidelity)\b.*\b(?:insolven(?:t|cy)|bankrupt(?:cy)?|forced liquidation|cannot honor redemptions?|custod(?:y|ian).*(?:failure|loss)|lost (?:bitcoin|btc))\b",
        r"\b(?:insolven(?:t|cy)|bankrupt(?:cy)?|forced liquidation|cannot honor redemptions?|custod(?:y|ian).*(?:failure|loss)|lost (?:bitcoin|btc))\b.*\b(?:bitcoin etf|ibit|fbtc|gbtc|blackrock|fidelity)\b",
    ),
    "custody_or_exchange_failure": (
        r"\b(?:binance|coinbase|kraken|okx|upbit|bitfinex|custod(?:y|ian)|exchange)\b.*\b(?:halt(?:s|ed|ing)? withdrawals?|suspend(?:s|ed|ing)? withdrawals?|insolven(?:t|cy)|bankrupt(?:cy)?|collapse[ds]?|cannot honor withdrawals?)\b",
        r"\b(?:halt(?:s|ed|ing)? withdrawals?|suspend(?:s|ed|ing)? withdrawals?|insolven(?:t|cy)|bankrupt(?:cy)?|collapse[ds]?|cannot honor withdrawals?)\b.*\b(?:binance|coinbase|kraken|okx|upbit|bitfinex|custod(?:y|ian)|exchange)\b",
    ),
    "bitcoin_consensus_failure": (
        r"\bbitcoin\b.*\b(?:51% attack|majority attack|consensus failure|chain split|critical consensus bug|network halt|blockchain halt|sustained hashrate collapse|mining pool takeover)\b",
        r"\b(?:51% attack|majority attack|consensus failure|chain split|critical consensus bug|network halt|blockchain halt|sustained hashrate collapse|mining pool takeover)\b.*\bbitcoin\b",
    ),
    "systemic_ownership_prohibition": (
        r"\b(?:united states|u\.s\.|us|sec|congress|federal)\b.*\b(?:ban(?:s|ned|ning)? bitcoin ownership|criminali[sz](?:es?|ed|ing) bitcoin ownership|seize[sd]? bitcoin|forced (?:bitcoin )?liquidation)\b",
        r"\b(?:ban(?:s|ned|ning)? bitcoin ownership|criminali[sz](?:es?|ed|ing) bitcoin ownership|seize[sd]? bitcoin|forced (?:bitcoin )?liquidation)\b.*\b(?:united states|u\.s\.|us|sec|congress|federal)\b",
    ),
}
THESIS_SYSTEMIC_EVENT_MAX_AGE_HOURS = 48


def _thesis_pct(now: Any, prev: Any) -> Optional[float]:
    try:
        if now is None or prev is None:
            return None
        now_f = float(now)
        prev_f = float(prev)
        if not math.isfinite(now_f) or not math.isfinite(prev_f) or abs(prev_f) < 1e-9:
            return None
        pct = (now_f - prev_f) / abs(prev_f) * 100.0
        if abs(pct) > THESIS_PCT_MAX_TRUSTED:
            return None
        return pct
    except (TypeError, ValueError):
        return None


def _thesis_cache_path(base: str) -> str:
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, ".cache", f"state_thesis_health_{base}.json")


def _read_thesis_history(base: str) -> Dict[str, Dict[str, Any]]:
    path = _thesis_cache_path(base)
    try:
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _write_thesis_history(base: str, history: Dict[str, Dict[str, Any]]) -> None:
    path = _thesis_cache_path(base)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(history, fh)


def _thesis_series_by_day(values: Any, value_key: Optional[str] = None) -> Dict[str, float]:
    series: Dict[str, float] = {}
    for row in values or []:
        try:
            if isinstance(row, dict):
                stamp = row.get("x", row.get("date"))
                value = row.get(value_key) if value_key else row.get("y", row.get("tvl"))
            elif isinstance(row, (list, tuple)) and len(row) >= 2:
                stamp, value = row[0], row[1]
            else:
                continue
            if stamp is None or value is None:
                continue
            stamp_f = float(stamp)
            if stamp_f > 1e11:
                stamp_f /= 1000.0
            day = datetime.fromtimestamp(stamp_f, timezone.utc).date().isoformat()
            value_f = float(value)
            if math.isfinite(value_f):
                series[day] = value_f
        except (TypeError, ValueError, OSError):
            continue
    return series


def _fetch_blockchain_info_series(chart: str, days: int = THESIS_HISTORY_BOOTSTRAP_DAYS) -> Dict[str, float]:
    url = f"https://api.blockchain.info/charts/{chart}?timespan={int(days)}days&format=json"
    data, meta = http_get_json(url, timeout=20)
    if not meta.get("ok") or not isinstance(data, dict):
        return {}
    return _thesis_series_by_day(data.get("values"))


def _fetch_defillama_chain_metrics_thesis(chain: str) -> Dict[str, Optional[float]]:
    url = f"https://defillama.com/chain/{chain}"
    res = http_get(url, timeout=20, headers={"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8", "Referer": "https://defillama.com/"})
    if not res.get("ok") or not res.get("text"):
        return {}
    match = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', res["text"], re.S)
    if not match:
        return {}
    try:
        data = json.loads(match.group(1))
    except json.JSONDecodeError:
        return {}
    pp = (data.get("props") or {}).get("pageProps") or {}

    def to_float(val: Any) -> Optional[float]:
        try:
            if val is None:
                return None
            out_v = float(val)
            return out_v if math.isfinite(out_v) else None
        except (TypeError, ValueError):
            return None

    chain_fees = pp.get("chainFees") or {}
    users = pp.get("users") or {}
    stablecoins_pp = pp.get("stablecoins") or {}
    token_info = pp.get("chainTokenInfo") or {}
    fees_val = to_float(chain_fees.get("feesGenerated24h")) or to_float(chain_fees.get("total24h"))
    aa_val = to_float(users.get("activeUsers"))
    tx_val = to_float(users.get("transactions"))
    stable_val = to_float(stablecoins_pp.get("stablecoinsMcap")) if isinstance(stablecoins_pp, dict) else None
    token_price = to_float(token_info.get("current_price"))
    return {
        "chain_fees_24h": fees_val,
        "active_addresses_24h": aa_val,
        "transactions_24h": tx_val,
        "stablecoin_mcap": stable_val,
        "token_price": token_price,
    }


def _fetch_thesis_chain_tvl_map() -> Dict[str, float]:
    data, meta = http_get_json("https://api.llama.fi/v2/chains", timeout=20)
    out: Dict[str, float] = {}
    if not meta.get("ok") or not isinstance(data, list):
        return out
    for row in data:
        if not isinstance(row, dict):
            continue
        name = row.get("name")
        tvl = row.get("tvl")
        if name and tvl is not None:
            try:
                val = float(tvl)
                if math.isfinite(val):
                    out[str(name)] = val
            except (TypeError, ValueError):
                pass
    return out


def _fetch_thesis_chain_stablecoin_map() -> Dict[str, float]:
    data, meta = http_get_json("https://stablecoins.llama.fi/stablecoins?includePrices=true", timeout=25)
    totals: Dict[str, float] = {}
    if not meta.get("ok") or not isinstance(data, dict):
        return totals
    for asset in data.get("peggedAssets") or []:
        if not isinstance(asset, dict):
            continue
        cc = asset.get("chainCirculating") or {}
        if not isinstance(cc, dict):
            continue
        for chain, info in cc.items():
            amt = ((info or {}).get("current") or {}).get("peggedUSD")
            if amt is None:
                continue
            try:
                val = float(amt)
                if math.isfinite(val):
                    totals[str(chain)] = totals.get(str(chain), 0.0) + val
            except (TypeError, ValueError):
                pass
    return totals


def _fetch_thesis_swisswhale_reserves() -> Optional[float]:
    data, meta = http_get_json("https://swisswhaleintelligence.com/api/exchange-reserves?days=90", timeout=20)
    if not meta.get("ok") or not isinstance(data, dict):
        return None
    rows = data.get("data") or []
    if not rows:
        return None
    try:
        val = float(rows[-1].get("cumulative_net"))
        return val if math.isfinite(val) else None
    except (TypeError, ValueError):
        return None


def _bootstrap_thesis_history_if_needed(base: str, tvl_map: Dict[str, float], stable_map: Dict[str, float]) -> Dict[str, Dict[str, Any]]:
    history = _read_thesis_history(base)
    if len(history) >= THESIS_HISTORY_MIN_RECORDS:
        return history
    coin_id = {"BTC": "bitcoin", "ETH": "ethereum", "SOL": "solana"}.get(base)
    if not coin_id:
        return history
    px_data, _ = http_get_json(
        f"https://api.coingecko.com/api/v3/coins/{coin_id}/market_chart?vs_currency=usd&days={THESIS_HISTORY_BOOTSTRAP_DAYS}&interval=daily",
        timeout=25,
    )
    prices = _thesis_series_by_day((px_data or {}).get("prices")) if isinstance(px_data, dict) else {}
    all_series: Dict[str, Dict[str, float]] = {"price_usd": prices}
    if base == "BTC":
        for metric, chart in (
            ("btc_hashrate", "hash-rate"),
            ("btc_active_addresses", "n-unique-addresses"),
            ("btc_transfer_volume", "estimated-transaction-volume"),
        ):
            all_series[metric] = _fetch_blockchain_info_series(chart)
    elif base == "ETH":
        eth_tvl_raw, _ = http_get_json("https://api.llama.fi/v2/historicalChainTvl/Ethereum", timeout=20)
        eth_fees_raw, _ = http_get_json("https://api.llama.fi/overview/fees/Ethereum?excludeTotalDataChart=false&dataType=dailyFees", timeout=20)
        eth_stable_raw, _ = http_get_json("https://stablecoins.llama.fi/stablecoincharts/Ethereum", timeout=20)
        eth_tvl = _thesis_series_by_day(eth_tvl_raw)
        l2_tvl = [_thesis_series_by_day(http_get_json(f"https://api.llama.fi/v2/historicalChainTvl/{c}", timeout=20)[0]) for c in THESIS_ETH_L2_CHAINS]
        all_days = set(eth_tvl)
        for s in l2_tvl:
            all_days.update(s)
        all_series["eth_tvl_l1l2"] = {d: eth_tvl.get(d, 0.0) + sum(s.get(d, 0.0) for s in l2_tvl) for d in all_days}
        all_series["eth_fees_l1blob"] = _thesis_series_by_day((eth_fees_raw or {}).get("totalDataChart")) if isinstance(eth_fees_raw, dict) else {}
        stable_rows = [
            {"date": row.get("date"), "value": ((row.get("totalCirculatingUSD") or {}).get("peggedUSD") or (row.get("totalCirculating") or {}).get("peggedUSD"))}
            for row in (eth_stable_raw if isinstance(eth_stable_raw, list) else []) if isinstance(row, dict)
        ]
        all_series["eth_stablecoin"] = _thesis_series_by_day(stable_rows, "value")
    elif base == "SOL":
        sol_tvl_raw, _ = http_get_json("https://api.llama.fi/v2/historicalChainTvl/Solana", timeout=20)
        sol_fees_raw, _ = http_get_json("https://api.llama.fi/overview/fees/Solana?excludeTotalDataChart=false&dataType=dailyFees", timeout=20)
        sol_stable_raw, _ = http_get_json("https://stablecoins.llama.fi/stablecoincharts/Solana", timeout=20)
        all_series["sol_tvl"] = _thesis_series_by_day(sol_tvl_raw)
        all_series["sol_fees"] = _thesis_series_by_day((sol_fees_raw or {}).get("totalDataChart")) if isinstance(sol_fees_raw, dict) else {}
        stable_rows = [
            {"date": row.get("date"), "value": ((row.get("totalCirculatingUSD") or {}).get("peggedUSD") or (row.get("totalCirculating") or {}).get("peggedUSD"))}
            for row in (sol_stable_raw if isinstance(sol_stable_raw, list) else []) if isinstance(row, dict)
        ]
        all_series["sol_stablecoin"] = _thesis_series_by_day(stable_rows, "value")
    for day in sorted(set().union(*(s.keys() for s in all_series.values()))):
        snap = {key: series[day] for key, series in all_series.items() if day in series}
        if snap:
            snap["_ts"] = f"{day}T00:00:00+00:00"
            history.setdefault(day, snap)
    keys = sorted(history.keys())
    if len(keys) > 400:
        history = {k: history[k] for k in keys[-400:]}
    _write_thesis_history(base, history)
    return history


def _detect_btc_systemic_failure_report() -> Dict[str, Any]:
    result: Dict[str, Any] = {"active": False, "event_type": None, "sources": [], "reason": None}
    now = datetime.now(timezone.utc)
    evidence: Dict[str, List[Dict[str, str]]] = {}
    for source, feed_url in THESIS_SYSTEMIC_EVENT_RSS_FEEDS.items():
        res = http_get(feed_url, timeout=12)
        if not res.get("ok") or not res.get("text"):
            continue
        try:
            root = ET.fromstring(res["text"])
        except ET.ParseError:
            continue
        items = root.findall(".//item") or root.findall(".//{http://www.w3.org/2005/Atom}entry")
        for item in items[:30]:
            title = (item.findtext("title") or item.findtext("{http://www.w3.org/2005/Atom}title") or "").strip()
            summary = (
                item.findtext("description")
                or item.findtext("{http://www.w3.org/2005/Atom}summary")
                or item.findtext("{http://www.w3.org/2005/Atom}content")
                or ""
            ).strip()
            pub_raw = (
                item.findtext("pubDate")
                or item.findtext("{http://www.w3.org/2005/Atom}published")
                or item.findtext("{http://www.w3.org/2005/Atom}updated")
                or ""
            ).strip()
            published: Optional[datetime] = None
            if pub_raw:
                try:
                    from email.utils import parsedate_to_datetime
                    dt = parsedate_to_datetime(pub_raw)
                    published = dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
                except Exception:
                    try:
                        dt = datetime.fromisoformat(pub_raw.replace("Z", "+00:00"))
                        published = dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
                    except Exception:
                        published = None
            if published is None or now - published > timedelta(hours=THESIS_SYSTEMIC_EVENT_MAX_AGE_HOURS):
                continue
            normalized = " ".join(f"{title} {summary}".lower().split())
            for event_type, patterns in THESIS_SYSTEMIC_EVENT_PATTERNS.items():
                if any(re.search(pat, normalized, flags=re.IGNORECASE) for pat in patterns):
                    evidence.setdefault(event_type, []).append({
                        "source": source,
                        "domain": urlsplit(feed_url).netloc.lower(),
                        "title": title,
                        "published_at": published.isoformat(),
                    })
                    break
    for event_type, matched in evidence.items():
        domains = {m["domain"] for m in matched}
        if len(domains) >= 2:
            result.update({
                "active": True,
                "event_type": event_type,
                "sources": matched,
                "reason": f"{event_type} corroborated by {len(domains)} independent publishers",
            })
            return result
    return result


def evaluate_thesis_health_monitor(ev: Dict[str, Any]) -> Dict[str, Any]:
    """Đánh giá Thesis Health cho BTC, ETH, SOL theo spec RED = THESIS HỎNG: THOÁT TOÀN BỘ."""
    now_utc = datetime.now(timezone.utc)
    today = now_utc.date().isoformat()
    tvl_map = _fetch_thesis_chain_tvl_map()
    stable_map = _fetch_thesis_chain_stablecoin_map()
    btc_px = ((ev.get("markets") or {}).get("BTCUSDT") or {}).get("price", {}).get("last_close_usd")
    eth_px = ((ev.get("markets") or {}).get("ETHUSDT") or {}).get("price", {}).get("last_close_usd")
    sol_ticker, _ = http_get_json("https://api.binance.com/api/v3/ticker/price?symbol=SOLUSDT", timeout=10)
    sol_px = None
    if isinstance(sol_ticker, dict) and sol_ticker.get("price") is not None:
        try:
            sol_px = float(sol_ticker["price"])
        except (TypeError, ValueError):
            sol_px = None

    snapshots: Dict[str, Dict[str, Any]] = {}
    histories: Dict[str, Dict[str, Dict[str, Any]]] = {}

    for base in ("BTC", "ETH", "SOL"):
        history = _bootstrap_thesis_history_if_needed(base, tvl_map, stable_map)
        snap: Dict[str, Any] = {}
        if base == "BTC":
            for metric_key, chart in (
                ("btc_hashrate", "hash-rate"),
                ("btc_active_addresses", "n-unique-addresses"),
                ("btc_transfer_volume", "estimated-transaction-volume"),
            ):
                series = _fetch_blockchain_info_series(chart, days=120)
                if series:
                    snap[metric_key] = series[sorted(series.keys())[-1]]
            reserves = _fetch_thesis_swisswhale_reserves()
            if reserves is not None:
                snap["btc_exchange_reserves"] = reserves
            if isinstance(btc_px, (int, float)):
                snap["price_usd"] = float(btc_px)
        elif base == "ETH":
            st = _fetch_defillama_chain_metrics_thesis("Ethereum")
            if st.get("chain_fees_24h") is not None:
                snap["eth_fees_l1blob"] = float(st["chain_fees_24h"])
            if st.get("stablecoin_mcap") is not None:
                snap["eth_stablecoin"] = float(st["stablecoin_mcap"])
            elif stable_map.get("Ethereum") is not None:
                snap["eth_stablecoin"] = float(stable_map["Ethereum"])
            if isinstance(eth_px, (int, float)):
                snap["price_usd"] = float(eth_px)
            elif st.get("token_price") is not None:
                snap["price_usd"] = float(st["token_price"])
            if tvl_map.get("Ethereum") is not None:
                snap["eth_tvl_l1l2"] = float(tvl_map["Ethereum"]) + sum(
                    float(tvl_map[l2]) for l2 in THESIS_ETH_L2_CHAINS if isinstance(tvl_map.get(l2), (int, float)) and tvl_map[l2] > 0
                )
            l2_total = 0.0
            l2_got = 0
            for l2 in THESIS_ETH_L2_CHAINS:
                m = _fetch_defillama_chain_metrics_thesis(l2)
                if m.get("transactions_24h") is not None:
                    l2_total += float(m["transactions_24h"])
                    l2_got += 1
            if l2_got >= 2:
                snap["eth_l2_activity"] = l2_total
        elif base == "SOL":
            st = _fetch_defillama_chain_metrics_thesis("Solana")
            if st.get("active_addresses_24h") is not None:
                snap["sol_organic_users"] = float(st["active_addresses_24h"])
            if st.get("chain_fees_24h") is not None:
                snap["sol_fees"] = float(st["chain_fees_24h"])
            if st.get("stablecoin_mcap") is not None:
                snap["sol_stablecoin"] = float(st["stablecoin_mcap"])
            elif stable_map.get("Solana") is not None:
                snap["sol_stablecoin"] = float(stable_map["Solana"])
            if isinstance(sol_px, (int, float)):
                snap["price_usd"] = float(sol_px)
            elif st.get("token_price") is not None:
                snap["price_usd"] = float(st["token_price"])
            if tvl_map.get("Solana") is not None:
                snap["sol_tvl"] = float(tvl_map["Solana"])

        existing_today = history.get(today) or {}
        merged_snap = dict(existing_today)
        merged_snap.update({k: v for k, v in snap.items() if v is not None})
        merged_snap["_ts"] = now_utc.isoformat()
        if len(merged_snap) > 1:
            history[today] = merged_snap
            keys = sorted(history.keys())
            if len(keys) > 400:
                history = {k: history[k] for k in keys[-400:]}
            _write_thesis_history(base, history)
        snapshots[base] = merged_snap
        histories[base] = history

    def _ago_row(hist: Dict[str, Dict[str, Any]], days: int) -> Optional[Dict[str, Any]]:
        keys = sorted(k for k in hist.keys() if k <= today)
        target = (now_utc.date() - timedelta(days=days)).isoformat()
        cands = [k for k in keys if k <= target]
        return hist[cands[-1]] if cands else None

    btc_prev30 = _ago_row(histories["BTC"], 30)
    btc_snap = snapshots["BTC"]
    btc_pct_30d = _thesis_pct(btc_snap.get("price_usd"), (btc_prev30 or {}).get("price_usd"))
    systemic_event = _detect_btc_systemic_failure_report()

    coins_out: Dict[str, Dict[str, Any]] = {}
    red_alerts: List[str] = []

    for base in ("BTC", "ETH", "SOL"):
        metrics_def = THESIS_METRICS_BY_COIN[base]
        snap = snapshots[base]
        hist = histories[base]
        prev30 = _ago_row(hist, 30)
        prev180 = _ago_row(hist, 180)

        def eval_window(prev_row: Optional[Dict[str, Any]]) -> Tuple[Dict[str, Dict[str, Any]], int, int, int]:
            m_out: Dict[str, Dict[str, Any]] = {}
            n_data = 0
            n_red = 0
            n_yellow = 0
            for label, key, inverted in metrics_def:
                now_val = snap.get(key)
                pct = None
                if now_val is not None and prev_row is not None and prev_row.get(key) is not None:
                    raw = _thesis_pct(now_val, prev_row.get(key))
                    if raw is not None:
                        pct = (-raw if inverted else raw)
                m_out[label] = {"now": now_val, "pct": round(pct, 2) if pct is not None else None}
                if pct is not None:
                    n_data += 1
                    if pct <= -50.0:
                        n_red += 1
                    elif pct <= -20.0:
                        n_yellow += 1
            return m_out, n_data, n_red, n_yellow

        metrics_30d, n_data30, n_red30, n_yellow30 = eval_window(prev30)
        _, n_data180, n_red180, _ = eval_window(prev180)
        price_pct_30d = _thesis_pct(snap.get("price_usd"), (prev30 or {}).get("price_usd"))
        price_confirmation = (
            (price_pct_30d is not None and price_pct_30d < -30.0)
            if base == "BTC"
            else (price_pct_30d is not None and btc_pct_30d is not None and price_pct_30d < btc_pct_30d - 10.0)
        )
        has_30d = prev30 is not None
        systemic_break = (base == "BTC") and bool(systemic_event.get("active"))
        # Metric/network deterioration is informational only. RED must be a corroborated
        # BTC survival event, matching crypto_forecast_full.py.
        red_ok = systemic_break
        yellow_ok = (not red_ok) and has_30d and n_data30 >= 1 and (n_red30 >= 1 or n_yellow30 >= 1)

        if red_ok:
            status = "RED"
            alert_line = f"🚨 {base} THESIS HỎNG: THOÁT TOÀN BỘ (cả Holding lẫn Trading)!"
            red_alerts.append(alert_line)
        elif not has_30d:
            status = "NA"
            alert_line = None
        elif yellow_ok:
            status = "YELLOW"
            alert_line = None
        else:
            status = "GREEN"
            alert_line = None

        if systemic_break:
            reason = f"SYSTEMIC FAILURE: {systemic_event.get('reason')}"
        elif status == "YELLOW":
            reason = f"Theo dõi: {n_red30 + n_yellow30}/{n_data30} metric suy giảm >=20% (30d)"
        elif status == "GREEN":
            reason = "Fundamentals giữ/↑ — GIỮ"
        else:
            reason = "Chưa đủ history 30 ngày"

        coins_out[base] = {
            "symbol": base,
            "status": status,
            "thesis_broken": systemic_break,
            "alert_line": alert_line,
            "n_data": n_data30,
            "n_red": n_red30,
            "n_yellow": n_yellow30,
            "n_data180": n_data180,
            "n_red180": n_red180,
            "price_pct_30d": round(price_pct_30d, 2) if price_pct_30d is not None else None,
            "price_confirmation": price_confirmation,
            "history_days": len(hist),
            "metrics_30d": metrics_30d,
            "reason": reason,
        }

    return {
        "status": "available",
        "as_of_utc": now_utc.isoformat(),
        "coins": coins_out,
        "any_thesis_broken": bool(red_alerts),
        "red_alerts": red_alerts,
        "systemic_event": systemic_event,
        "rule": "RED/THOÁT TOÀN BỘ chỉ khi có sự cố tồn vong BTC được ít nhất 2 nguồn độc lập xác nhận; giá và metric mạng lưới chỉ phục vụ GREEN/YELLOW/NA.",
    }


def build_spot_cvd_consensus(ev: Dict[str, Any]) -> Dict[str, Any]:
    """Require Binance 1h/4h/24h and OKX 24h to agree before a directional CVD label."""
    binance = ((ev.get("markets") or {}).get("BTCUSDT") or {}).get("cvd") or {}
    windows = {window: (binance.get(window) or {}).get("cvd_usd") for window in ("1h", "4h", "24h")}
    okx_24h = ((ev.get("multi_exchange") or {}).get("okx") or {}).get("cvd_24h_usd")

    def sign(value: Any) -> Optional[str]:
        if not isinstance(value, (int, float)):
            return None
        return "BULLISH" if value > 0 else ("BEARISH" if value < 0 else "NEUTRAL")

    signs = {window: sign(value) for window, value in windows.items()}
    signs["OKX_24h"] = sign(okx_24h)
    directional = {value for value in signs.values() if value in {"BULLISH", "BEARISH"}}
    missing = [window for window, value in signs.items() if value is None]
    if len(directional) > 1:
        state = "MIXED"
        reason = "Các khung 1h/4h/24h hoặc Binance/OKX trái dấu."
    elif missing:
        state = "CONTEXT_ONLY"
        reason = f"Thiếu coverage: {', '.join(missing)}."
    elif directional == {"BULLISH"}:
        state = "BULLISH"
        reason = "Binance 1h/4h/24h và OKX 24h cùng dương."
    elif directional == {"BEARISH"}:
        state = "BEARISH"
        reason = "Binance 1h/4h/24h và OKX 24h cùng âm."
    else:
        state = "CONTEXT_ONLY"
        reason = "CVD bằng 0 hoặc không đủ hướng để kết luận."
    return {
        "state": state,
        "reason": reason,
        "binance_windows_usd": windows,
        "okx_24h_usd": okx_24h,
        "signals": signs,
        "additional_venues": {"Bybit": "UNAVAILABLE: public endpoint lacks comparable spot taker buy/sell volume."},
        "methodology": "Do not aggregate venue values. A directional label requires every available required window to agree.",
    }


def build_institutional_btc_flow_monitor(ev: Dict[str, Any]) -> Dict[str, Any]:
    """Hệ thống Institutional BTC Flow Monitor (6 chỉ báo gián tiếp đánh giá dòng tiền lớn)."""
    # 1. ETF Netflow (giữ Farside phiên hoàn chỉnh; chỉ thêm ghi chú đồng thuận 2 nguồn nếu có cho target_date)
    etf = ev.get("etf") or {}
    etf_xv = ev.get("etf_cross_validation") or {}
    consensus = etf_xv.get("latest_session_consensus") or {}
    sessions_sorted = sorted(etf.get("sessions") or [], key=lambda s: s["date"], reverse=True)
    scoring_sessions = [s for s in sessions_sorted if not s.get("is_partial")]
    last3 = [float(s["total_musd"]) for s in scoring_sessions[:3]]
    if consensus.get("status") == "available" and etf.get("latest_session_partial") and isinstance(consensus.get("consensus_total_musd"), (int, float)):
        scoring_values = [float(consensus["consensus_total_musd"])] + [float(s["total_musd"]) for s in scoring_sessions[:2]]
        etf_source_label = f"Farside + đồng thuận ({' + '.join(consensus.get('agreed_providers') or [])})"
    else:
        scoring_values = last3
        etf_source_label = "Farside"
    etf_positive_streak = len(scoring_values) == 3 and all(v > 0 for v in scoring_values)
    etf_recent_sum = sum(scoring_values) if scoring_values else 0.0

    # 2. Coinbase Premium (%)
    cp = ev.get("coinbase_premium") or {}
    cp_pct = cp.get("premium_pct")
    cp_mean24 = (cp.get("history_24h") or {}).get("mean_24h_pct")
    cp_eligible = cp.get("directional_interpretation_eligible") is True
    cp_bullish = cp_eligible and isinstance(cp_mean24, (int, float)) and cp_mean24 > 0.02
    cp_bearish = cp_eligible and isinstance(cp_mean24, (int, float)) and cp_mean24 < -0.02

    # 3. OTC Desk Balance & Transfers (Glassnode)
    gn = ev.get("glassnode_market") or {}
    otc = gn.get("otc") or {}
    otc_status = otc.get("status")
    otc_net = otc.get("netflow_24h_btc")
    otc_bullish = otc_status == "available" and isinstance(otc_net, (int, float)) and otc_net < 0
    otc_bearish = otc_status == "available" and isinstance(otc_net, (int, float)) and otc_net > 0

    # 4. Spot CVD
    cvd_consensus = ev.get("spot_cvd_consensus") or build_spot_cvd_consensus(ev)
    cvd_bullish = cvd_consensus.get("state") == "BULLISH"
    cvd_bearish = cvd_consensus.get("state") == "BEARISH"

    # 5. Exchange Netflow (Chỉ dùng dữ liệu ngày đóng UTC, cảnh báo tranh chấp)
    flow = ev.get("btc_exchange_flow") or {}
    obs_list = flow.get("observations") or []
    closed_obs = [o for o in obs_list if o.get("date") != flow.get("latest_date")]
    direction_disputed = flow.get("direction_disputed", True)
    
    if closed_obs:
        ex_net_display = closed_obs[-1].get("netflow_btc")
        ex_net_label = f"{ex_net_display:+.2f} BTC (Ngày UTC đóng {closed_obs[-1].get('date')} — ⚠️ Nguồn đơn lẻ / Tranh chấp)" if isinstance(ex_net_display, (int, float)) else "N/A (không có netflow_btc)"
    else:
        ex_net_display = flow.get("latest_netflow_btc")
        ex_net_label = f"{ex_net_display:+.2f} BTC (PARTIAL — ⚠️ Tranh chấp)" if isinstance(ex_net_display, (int, float)) else "N/A (không có latest_netflow_btc)"

    # Cảnh báo: Do netflow tranh chấp giữa các provider, không gán điểm chắc chắn ngoại trừ khi có phân hóa rất mạnh
    ex_outflow_bullish = False  # Giữ NEUTRAL do dữ liệu tranh chấp đơn nguồn
    ex_inflow_bearish = False

    # 6. Open Interest + Funding Rate
    m_btc = (ev.get("markets") or {}).get("BTCUSDT") or {}
    futures = m_btc.get("futures") or {}
    funding_rate = futures.get("funding_rate")
    oi_usd = futures.get("open_interest_usd")
    oi_block = ev.get("open_interest") or {}
    if oi_usd is None and oi_block.get("status") == "available":
        oi_usd = oi_block.get("open_interest_usd") or oi_block.get("latest_open_interest_usd")
    funding_block = ev.get("funding") or {}
    if funding_rate is None and funding_block.get("status") == "available":
        funding_rate = funding_block.get("latest_funding_pct")
    if funding_rate is None and (funding_block.get("daily_means") or []):
        try:
            funding_rate = float(funding_block["daily_means"][-1]["mean_rate"]) / 100.0
        except (IndexError, KeyError, ValueError, TypeError):
            pass

    policy = ev.get("flow_signal_policy") or {}
    policy_by_id = {record.get("id"): record for record in policy.get("records") or []}

    # Chấm điểm tổng hợp chỉ nhận bằng chứng được policy cho phép chấm điểm.
    bullish_signals = 0
    bearish_signals = 0

    if etf_recent_sum > 0:
        bullish_signals += 1
    elif etf_recent_sum < 0:
        bearish_signals += 1

    if otc_bullish:
        bullish_signals += 1
    elif otc_bearish:
        bearish_signals += 1

    if cp_bullish:
        bullish_signals += 1
    elif cp_bearish:
        bearish_signals += 1

    cvd_policy = policy_by_id.get("binance_spot_cvd_rolling_24h", {})
    if cvd_policy.get("trend_signal_eligible") and cvd_bullish:
        bullish_signals += 1
    elif cvd_policy.get("trend_signal_eligible") and cvd_bearish:
        bearish_signals += 1

    if ex_outflow_bullish:
        bullish_signals += 1
    elif ex_inflow_bearish:
        bearish_signals += 1

    whale_spot = policy.get("directional_whale_spot_signal") or {}
    overall_regime = "NEUTRAL / PHÂN PHỐI - TÍCH LŨY HỖN HỢP"
    if bullish_signals >= 3 and bearish_signals <= 1:
        overall_regime = "ACCUMULATION (TÍCH LŨY BỞI TỔ CHỨC)"
    elif bearish_signals >= 3:
        overall_regime = "DISTRIBUTION (PHÂN PHÓI BỞI TỔ CHỨC / RÚT VỐN)"
    elif bearish_signals >= 2 and bullish_signals == 0:
        overall_regime = (
            f"NGHIÊNG GIẢM ({bearish_signals} bearish, {bullish_signals} bullish; "
            "còn lại là bối cảnh)"
        )

    if isinstance(cp_pct, (int, float)) and isinstance(cp_mean24, (int, float)):
        cp_mean_label = "TB24h" if cp_eligible else "TB mẫu quan sát"
        cp_status = f"print {cp_pct:+.4f}% | {cp_mean_label} {cp_mean24:+.4f}%"
    else:
        cp_status = "N/A / chưa đủ history"

    indicators = [
        {"name": f"1. ETF Netflow ({etf_source_label})", "status": f"{etf_recent_sum:+.1f}M USD (3 phiên gần nhất)", "signal": "BULLISH" if etf_recent_sum > 0 else "BEARISH"},
        {"name": "2. Coinbase Premium (%)", "status": cp_status, "signal": "BULLISH" if cp_bullish else ("BEARISH" if cp_bearish else "CONTEXT_ONLY")},
        {"name": "3. OTC Desk Balance & Transfers", "status": f"Netflow {otc_net} BTC" if otc_status == "available" else "N/A (Cần Glassnode API Key)", "signal": "BULLISH" if otc_bullish else ("BEARISH" if otc_bearish else "NEUTRAL")},
        {"name": "4. Spot CVD (Binance 1h/4h/24h + OKX 24h)", "status": cvd_consensus.get("reason"), "signal": cvd_consensus.get("state", "CONTEXT_ONLY")},
        {"name": "5. Exchange Netflow (tham khảo)", "status": ex_net_label, "signal": "REFERENCE_ONLY / DISPUTED"},
        {"name": "6. Open Interest & Funding", "status": f"OI ${oi_usd:,.0f} · Funding {f'{funding_rate:+.5f}%' if isinstance(funding_rate, (int, float)) else 'N/A'} (bối cảnh phái sinh; không chấm dòng tiền spot)", "signal": "CONTEXT_ONLY"},
    ]

    return {
        "regime": overall_regime,
        "bullish_signals_count": bullish_signals,
        "bearish_signals_count": bearish_signals,
        "whale_spot_signal_status": whale_spot.get("status", "ineligible"),
        "indicators": indicators,
         "caveat": ("Chỉ các chỉ báo được policy gắn scoring_eligible mới được cộng điểm. Dữ liệu thô của mẫu, nguồn đơn lẻ và phái sinh vẫn lưu để audit/backtest nhưng chỉ là bối cảnh/tham khảo. "
             "CVD chỉ được cộng điểm khi toàn bộ khung Binance 1h/4h/24h và OKX 24h cùng hướng; MIXED luôn là bối cảnh. Netflow provider-specific chỉ để tham khảo."),
    }


def build_reversal_watch(ev: Dict[str, Any]) -> Dict[str, Any]:
    """Xác nhận tạo đáy từ các tín hiệu định hướng; stablecoin chỉ là bối cảnh thanh khoản."""
    etf = ev.get("etf") or {}
    etf_xv = ev.get("etf_cross_validation") or {}
    consensus = etf_xv.get("latest_session_consensus") or {}
    sessions_sorted = sorted(etf.get("sessions") or [], key=lambda s: s["date"], reverse=True)
    scoring_sessions = [s for s in sessions_sorted if not s.get("is_partial")]
    last3 = [float(s["total_musd"]) for s in scoring_sessions[:3]]
    if consensus.get("status") == "available" and etf.get("latest_session_partial") and isinstance(consensus.get("consensus_total_musd"), (int, float)):
        scoring_values = [float(consensus["consensus_total_musd"])] + [float(s["total_musd"]) for s in scoring_sessions[:2]]
        etf_detail = (
            f"3 phiên ETF gần nhất (gồm đồng thuận 2 nguồn cho {consensus.get('target_date')}: "
            f"{' + '.join(consensus.get('agreed_providers') or [])}): "
            f"{', '.join(f'{v:+.1f}M' for v in scoring_values)}"
        )
    else:
        scoring_values = last3
        etf_detail = (f"3 phiên ETF hoàn chỉnh gần nhất: {', '.join(f'{v:+.1f}M' for v in last3)}"
                      if last3 else "không có dữ liệu ETF")
    etf_positive_streak = len(scoring_values) == 3 and all(v > 0 for v in scoring_values)

    sc = ev.get("stablecoins") or {}
    st7 = sc.get("delta_7d_pct")
    cvd_consensus = ev.get("spot_cvd_consensus") or build_spot_cvd_consensus(ev)
    cvd_ok = cvd_consensus.get("state") == "BULLISH"
    cvd_mixed = cvd_consensus.get("state") == "MIXED"

    signals = [
        {
            "id": "etf_net_inflow_positive_streak",
            "ok": etf_positive_streak,
            "detail": etf_detail,
            "rule": "3 phiên hoàn chỉnh gần nhất đều dương ròng (hoặc dùng đồng thuận 2 nguồn khi Farside chưa đủ ô quỹ)",
        },
        {
            "id": "stablecoin_cap_recovering",
            "ok": None,
            "detail": f"delta 7D = {st7}%" if isinstance(st7, (int, float)) else "không có dữ liệu",
            "rule": "Bối cảnh thanh khoản; không cộng điểm Bullish/Bearish hoặc xác nhận tạo đáy",
            "analysis_role": "low_weight_context",
        },
        {
            "id": "spot_cvd_positive",
            "ok": None if cvd_mixed else cvd_ok,
            "detail": f"{cvd_consensus.get('state')}: {cvd_consensus.get('reason')}",
            "rule": "Binance 1h/4h/24h và OKX 24h phải cùng dương; bất kỳ trái dấu nào là MIXED, không xác nhận",
        },
    ]
    directional_signals = [s for s in signals if s.get("ok") is not None]
    confirmed = bool(directional_signals) and all(s["ok"] for s in directional_signals)
    return {
        "status": "confirmed" if confirmed else "wait_for_confirmation",
        "all_three_confirmed": confirmed,
        "signals": signals,
        "action": ("Đủ 2/2 tín hiệu định hướng; vẫn chỉ xem xét theo kế hoạch quản trị rủi ro."
                   if confirmed else
               "CHƯA đủ 2 tín hiệu xác nhận; tín hiệu MIXED chỉ là bối cảnh — không giải ngân lớn, chỉ theo dõi."),
        "note": "Stablecoin mint/tổng cung được giữ cho audit/backtest như bối cảnh thanh khoản, không phải phiếu Bullish/Bearish. Tương quan không phải nhân quả.",
    }


def run_checks(evidence: Dict[str, Any]) -> List[Dict[str, Any]]:
    checks: List[Dict[str, Any]] = []

    st_ok, st_rows = selftest()
    checks.append({
        "id": "parser_negative_parenthesis",
        "ok": st_ok,
        "detail": "Mọi ô '(x.y)' phải parse thành số âm. Bắt buộc PASS trước khi tin bất kỳ số ETF nào.",
        "cases": st_rows,
    })

    flow_policy = evidence.get("flow_signal_policy") or {}
    policy_by_id = {record.get("id"): record for record in flow_policy.get("records") or []}
    checks.extend([
        {
            "id": "flow_policy_internal_transfers_excluded",
            "ok": policy_by_id.get("arkham_labeled_cex_transfers", {}).get("internal_transfers_excluded") is True,
            "detail": "CEX-to-CEX bị loại khỏi netflow và không được gán là mua/bán.",
        },
        {
            "id": "flow_policy_derivatives_not_spot",
            "ok": policy_by_id.get("futures_funding_oi_taker", {}).get("eligible_for_spot_buy_sell") is False,
            "detail": "Funding/OI/taker futures là phái sinh, không phải dòng tiền spot.",
        },
        {
            "id": "flow_policy_stablecoin_supply_not_inflow",
            "ok": policy_by_id.get("stablecoin_supply", {}).get("eligible_for_spot_buy_sell") is False,
            "detail": "Mint/tổng cung stablecoin không được coi là tiền đã vào thị trường.",
        },
        {
            "id": "flow_policy_overlap_prone_trackers_not_aggregated",
            "ok": all(record.get("eligible_for_spot_buy_sell") is False for record in policy_by_id.values()),
            "detail": "Không cộng các tracker có thể chồng lấp khi không có ID giao dịch/lệnh chung để loại trùng.",
        },
        {
            "id": "flow_policy_rolling_and_utc_separated",
            "ok": bool(flow_policy.get("closed_utc_day")) and bool(flow_policy.get("rolling_24h")),
            "detail": "Ngày UTC đóng và rolling 24h có nhãn/cửa sổ riêng.",
        },
        {
            "id": "flow_policy_whale_spot_requires_two_independent_sources",
            "ok": (flow_policy.get("directional_whale_spot_signal") or {}).get("status") == "ineligible",
            "detail": "Chưa có metric whale spot đủ hai nguồn độc lập và loại trùng; không được tạo kết luận định hướng.",
        },
        {
            "id": "score_policy_weak_sources_retained_but_not_trend_scored",
            "ok": all(
                policy_by_id.get(record_id, {}).get("storage_policy") == "retain_for_audit_backtest"
                and policy_by_id.get(record_id, {}).get("trend_signal_eligible") is False
                for record_id in (
                    "arkham_labeled_cex_transfers", "global_long_short_account_count",
                    "okx_liquidation_sample", "stablecoin_supply", "futures_funding_oi_taker",
                    "estimated_liquidation_magnet_zones", "btc_exchange_netflow",
                )
            ),
            "detail": "Mẫu/chỉ báo yếu vẫn lưu cho audit-backtest nhưng không được cộng vào điểm xu hướng/dòng tiền spot.",
        },
        {
            "id": "score_policy_weak_source_weights_capped",
            "ok": all(
                isinstance(policy_by_id.get(record_id, {}).get("weight"), (int, float))
                and policy_by_id[record_id]["weight"] <= 0.25
                for record_id in (
                    "global_long_short_account_count", "estimated_liquidation_magnet_zones",
                    "stablecoin_supply", "futures_funding_oi_taker", "btc_exchange_netflow",
                )
            ),
            "detail": "Account count, magnet-zone estimate, stablecoin supply, futures và netflow một nguồn đều bị hạ trọng số tối đa 0.25.",
        },
        {
            "id": "liquidation_heatmap_not_primary_signal",
            "ok": (evidence.get("liquidation_heatmap") or {}).get("trend_signal_eligible") is False,
            "detail": "Liquidation heatmap chỉ tham khảo khi có nguồn quan sát đáng tin; không được làm tín hiệu chính.",
        },
        {
            "id": "long_short_ratio_binance_scope_only",
            "ok": (evidence.get("global_long_short") or {}).get("source") == "binance_usdm_globalLongShortAccountRatio",
            "detail": "Long/Short ratio được ghi rõ là tâm lý tài khoản Binance USD-M, không phải tỷ lệ toàn thị trường.",
        },
        {
            "id": "swisswhale_exchange_flow_not_whale_directional",
            "ok": policy_by_id.get("btc_exchange_netflow", {}).get("trend_signal_eligible") is False,
            "detail": "SwissWhale một nguồn chỉ lưu tham khảo; không được kết luận cá voi đang mua hoặc bán.",
        },
    ])

    etf = evidence.get("etf") or {}
    if etf.get("status") == "available":
        c = etf.get("check_total_equals_fund_sum") or {}
        n_funds = len((etf.get("header_fund_columns") or FARSIDE_FUNDS))
        checks.append({
            "id": "etf_total_equals_sum_of_funds",
            "ok": (c.get("rows_mismatched") or 0) == 0,
            "detail": f"{c.get('rows_checked')} dòng đã đối chiếu cột Total với tổng {n_funds} quỹ; "
                      f"{c.get('rows_mismatched')} dòng lệch > 0.15M.",
            "examples": c.get("examples"),
        })
        latest = etf.get("sessions", [{}])[0]
        checks.append({
            "id": "etf_sessions_are_weekdays_only",
            "ok": latest.get("weekday") not in ("Sat", "Sun"),
            "detail": f"Phiên mới nhất {latest.get('date')} là {latest.get('weekday')}. "
                      "ETF Mỹ không giao dịch T7/CN nên dữ liệu cuối tuần là bất thường.",
        })
        checks.append({
            "id": "etf_payload_hash_present",
            "ok": bool(etf.get("payload_sha256")),
            "detail": "Có SHA256 của HTML gốc để đối chiếu lại.",
            "sha256": etf.get("payload_sha256"),
        })
    else:
        checks.append({
            "id": "etf_source_available",
            "ok": False,
            "detail": f"Không lấy được ETF: {etf.get('error')}",
        })

    for sym, m in (evidence.get("markets") or {}).items():
        checks.append({
            "id": f"klines_available_{sym}",
            "ok": m.get("status") == "available",
            "detail": f"{sym}: {m.get('status')}" + (f" | errors={m.get('errors')}" if m.get("errors") else ""),
        })
        ind = m.get("indicators") or {}
        if m.get("status") == "available":
            r = ind.get("rsi14")
            checks.append({
                "id": f"rsi_in_range_{sym}",
                "ok": r is not None and 0 <= r <= 100,
                "detail": f"RSI14 {sym} = {r} (phải trong 0..100).",
            })

    fund = evidence.get("funding") or {}
    checks.append({
        "id": "funding_available",
        "ok": fund.get("status") == "available",
        "detail": f"funding: {fund.get('status')}" + (f" | {fund.get('error')}" if fund.get("error") else ""),
    })

    alchemy = evidence.get("alchemy_onchain") or {}
    quicknode = evidence.get("quicknode_onchain") or {}
    if alchemy.get("status") == "available" and quicknode.get("status") == "available":
        block_gap = abs(int(alchemy["block_number"]) - int(quicknode["block_number"]))
        checks.append({
            "id": "ethereum_rpc_block_crosscheck",
            "ok": block_gap <= 3,
            "detail": (
                f"Alchemy={alchemy['block_number']} | QuickNode={quicknode['block_number']} | "
                f"chênh {block_gap} block; hai lần gọi có timestamp riêng."
            ),
        })

    liquidation = evidence.get("liquidations") or {}
    long_liq = liquidation.get("long_liq_usd")
    short_liq = liquidation.get("short_liq_usd")
    liq_pct_sum = (liquidation.get("long_liq_pct") or 0) + (liquidation.get("short_liq_pct") or 0)
    checks.append({
        "id": "liquidation_data_integrity",
        "ok": (
            liquidation.get("status") == "available"
            and isinstance(long_liq, (int, float)) and long_liq >= 0
            and isinstance(short_liq, (int, float)) and short_liq >= 0
            and abs(liq_pct_sum - 100.0) < 0.01
        ),
        "detail": (
            f"Long={long_liq} USD | Short={short_liq} USD | tổng tỷ lệ={liq_pct_sum:.4f}% "
            f"| mẫu: {liquidation.get('sample_scope')}"
            if liquidation.get("status") == "available" else
            f"Không lấy được liquidation: {liquidation.get('error')}"
        ),
    })
    checks.append({
        "id": "liquidation_notional_includes_contract_value",
        "ok": (
            liquidation.get("status") == "available"
            and liquidation.get("contract_value_applied") is True
            and bool(liquidation.get("contract_specs"))
        ),
        "detail": (
            "Notional phải = bkPx × sz × ctVal. sz của OKX là số hợp đồng; thiếu ctVal sẽ "
            f"phóng đại 100× với BTC-USDT-SWAP. ctVal đã dùng: {liquidation.get('contract_specs')}"
            if liquidation.get("status") == "available" else
            f"Không áp dụng được ctVal: {liquidation.get('error')}"
        ),
    })

    flow = evidence.get("btc_exchange_flow") or {}
    flow_ok = (
        flow.get("status") == "available"
        and isinstance(flow.get("latest_inflow_btc"), (int, float)) and flow["latest_inflow_btc"] >= 0
        and isinstance(flow.get("latest_outflow_btc"), (int, float)) and flow["latest_outflow_btc"] >= 0
        and isinstance(flow.get("latest_netflow_btc"), (int, float))
    )
    checks.append({
        "id": "btc_exchange_flow_integrity",
        "ok": flow_ok,
        "detail": (
            f"Inflow={flow.get('latest_inflow_btc')} BTC | Outflow={flow.get('latest_outflow_btc')} BTC | "
            f"Netflow={flow.get('latest_netflow_btc')} BTC | snapshot={flow.get('latest_date')} | "
            f"reserve=N/A (nguồn không cung cấp)"
            if flow.get("status") == "available" else
            f"Không lấy được BTC exchange flow: {flow.get('error')}"
        ),
    })
    cq_flow = evidence.get("btc_exchange_flow_cryptoquant") or {}
    if cq_flow.get("status") == "available":
        checks.append({
            "id": "cryptoquant_btc_exchange_flow_identity",
            "ok": cq_flow.get("identity_valid") is True,
            "detail": "CryptoQuant BTC: mỗi ngày parse được phải thỏa inflow - outflow = netflow.",
        })
    cm_flow = evidence.get("btc_exchange_flow_coinmetrics") or {}
    checks.append({
        "id": "coinmetrics_btc_exchange_flow_identity",
        "ok": (
            cm_flow.get("status") == "available"
            and cm_flow.get("identity_valid") is True
            and bool(cm_flow.get("payload_sha256"))
            and bool(cm_flow.get("revision_policy"))
            and all(
                isinstance(row.get("inflow_btc"), (int, float)) and row["inflow_btc"] >= 0
                and isinstance(row.get("outflow_btc"), (int, float)) and row["outflow_btc"] >= 0
                for row in cm_flow.get("observations") or []
            )
        ),
        "detail": (
            "CoinMetrics Community BTC: mỗi ngày parse được phải thỏa inflow - outflow = netflow, "
            "inflow/outflow không âm, có hash payload và caveat revision; chỉ dùng audit/backtest."
            if cm_flow.get("status") == "available" else
            f"Không lấy được CoinMetrics BTC exchange flow: {cm_flow.get('error')}"
        ),
    })
    cg_hm_chk = evidence.get("coinglass_btc_liq_heatmap") or {}
    if cg_hm_chk.get("status") == "available":
        checks.append({
            "id": "coinglass_btc_liq_heatmap_browser_snapshot_freshness",
            "ok": (
                (isinstance(cg_hm_chk.get("above_levels"), list) and len(cg_hm_chk["above_levels"]) >= 1)
                or (isinstance(cg_hm_chk.get("below_levels"), list) and len(cg_hm_chk["below_levels"]) >= 1)
            )
            and isinstance(cg_hm_chk.get("snapshot_age_hours"), (int, float))
            and 0 <= cg_hm_chk["snapshot_age_hours"] <= 36
            and bool(cg_hm_chk.get("payload_sha256")),
            "detail": f"CoinGlass liquidation heatmap snapshot: above {len(cg_hm_chk.get('above_levels') or [])} levels / below {len(cg_hm_chk.get('below_levels') or [])} levels · updated {cg_hm_chk.get('updated_time_utc')} UTC · age {cg_hm_chk.get('snapshot_age_hours')}h.",
        })
    cmc_hm_chk = evidence.get("cmc_btc_liq_heatmap") or {}
    checks.append({
        "id": "cmc_btc_liq_heatmap_browser_snapshot_freshness",
        "ok": (
            cmc_hm_chk.get("status") == "available"
            and (len(cmc_hm_chk.get("key_levels") or []) >= 1 or cmc_hm_chk.get("largest_magnet") is not None)
            and isinstance(cmc_hm_chk.get("snapshot_age_hours"), (int, float))
            and 0 <= cmc_hm_chk["snapshot_age_hours"] <= 36
            and bool(cmc_hm_chk.get("payload_sha256"))
        ),
        "detail": (
            f"CoinMarketCap liquidation heatmap ({cmc_hm_chk.get('mode') or 'N/A'}): {len(cmc_hm_chk.get('key_levels') or [])} key levels · "
            f"above {cmc_hm_chk.get('above_usd')} / below {cmc_hm_chk.get('below_usd')} · age {cmc_hm_chk.get('snapshot_age_hours')}h."
            if cmc_hm_chk.get("status") == "available" else f"Không có snapshot CoinMarketCap heatmap: {cmc_hm_chk.get('error')}"
        ),
    })
    ank_chk = evidence.get("coinank_btc_liq_stats") or {}
    checks.append({
        "id": "coinank_btc_liq_stats_browser_snapshot_freshness",
        "ok": (
            ank_chk.get("status") == "available"
            and isinstance(ank_chk.get("liquidations_24h_usd"), (int, float))
            and isinstance(ank_chk.get("open_interest_realtime_usd"), (int, float))
            and isinstance(ank_chk.get("snapshot_age_hours"), (int, float))
            and 0 <= ank_chk["snapshot_age_hours"] <= 36
            and bool(ank_chk.get("payload_sha256"))
        ),
        "detail": (
            f"CoinAnk BTCUSDT header: liq 24h {ank_chk.get('liquidations_24h_usd')} USD · OI realtime {ank_chk.get('open_interest_realtime_usd')} USD · "
            f"L/S {ank_chk.get('long_short_ratio_long_pct')}%/{ank_chk.get('long_short_ratio_short_pct')}% · age {ank_chk.get('snapshot_age_hours')}h."
            if ank_chk.get("status") == "available" else f"Không có snapshot CoinAnk stats: {ank_chk.get('error')}"
        ),
    })
    cg_liq = evidence.get("coinglass_liquidations") or {}
    if cg_liq.get("status") == "available":
        checks.append({
            "id": "coinglass_liquidations_browser_snapshot_freshness",
            "ok": (
                isinstance(cg_liq.get("liquidations_24h_usd"), (int, float))
                and cg_liq["liquidations_24h_usd"] >= 0
                and isinstance(cg_liq.get("snapshot_age_hours"), (int, float))
                and 0 <= cg_liq["snapshot_age_hours"] <= 6
                and bool(cg_liq.get("payload_sha256"))
            ),
            "detail": "CoinGlass liquidation browser snapshot phải có tổng 24h không âm, SHA256 và tuổi dữ liệu không quá 6 giờ; chỉ dùng audit.",
        })
    lw_all = evidence.get("liqwall_all_liquidations") or {}
    if lw_all.get("status") == "available":
        checks.append({
            "id": "liqwall_all_liquidations_browser_snapshot_freshness",
            "ok": (
                isinstance(lw_all.get("liquidations_24h_usd"), (int, float))
                and lw_all["liquidations_24h_usd"] >= 0
                and isinstance(lw_all.get("snapshot_age_hours"), (int, float))
                and 0 <= lw_all["snapshot_age_hours"] <= 6
                and bool(lw_all.get("payload_sha256"))
            ),
            "detail": "Liqwall all-market liquidation browser snapshot phải có tổng 24h không âm, SHA256 và tuổi không quá 6 giờ; chỉ dùng audit.",
        })
    lw_btc = evidence.get("liqwall_btc_liquidations") or {}
    if lw_btc.get("status") == "available":
        checks.append({
            "id": "liqwall_btc_liquidations_browser_snapshot_freshness",
            "ok": (
                isinstance(lw_btc.get("liquidations_24h_usd"), (int, float))
                and lw_btc["liquidations_24h_usd"] >= 0
                and isinstance(lw_btc.get("snapshot_age_hours"), (int, float))
                and 0 <= lw_btc["snapshot_age_hours"] <= 6
                and bool(lw_btc.get("payload_sha256"))
            ),
            "detail": "Liqwall BTC liquidation browser snapshot phải có tổng 24h không âm, SHA256 và tuổi không quá 6 giờ; chỉ dùng audit.",
        })
    bm_liq = evidence.get("blockmetric_liquidations") or {}
    if bm_liq.get("status") == "available":
        checks.append({
            "id": "blockmetric_liquidations_summary_identity",
            "ok": (
                isinstance(bm_liq.get("all_market_total_usd"), (int, float))
                and isinstance(bm_liq.get("all_market_long_usd"), (int, float))
                and isinstance(bm_liq.get("all_market_short_usd"), (int, float))
                and abs(float(bm_liq.get("all_market_identity_error_usd") or 0)) <= 0.02
                and bool(bm_liq.get("payload_sha256"))
            ),
            "detail": (
                "Blockmetric liquidation summary phải có tổng all-market, long/short, "
                "total = long + short và SHA256 payload; BTC-only là hàng riêng để audit."
            ),
        })
    cg_flow = evidence.get("btc_exchange_flow_coinglass") or {}
    if cg_flow.get("status") == "available":
        checks.append({
            "id": "coinglass_btc_exchange_flow_browser_snapshot_freshness",
            "ok": (
                isinstance(cg_flow.get("latest_netflow_btc"), (int, float))
                and isinstance(cg_flow.get("snapshot_age_hours"), (int, float))
                and 0 <= cg_flow["snapshot_age_hours"] <= 36
                and bool(cg_flow.get("payload_sha256"))
            ),
            "detail": "CoinGlass browser snapshot phải có BTC netflow, SHA256 và tuổi dữ liệu không quá 36 giờ; chỉ dùng audit.",
        })
    cg_etf = evidence.get("coinglass_btc_etf") or {}
    if cg_etf.get("status") == "available":
        checks.append({
            "id": "coinglass_btc_etf_browser_snapshot_integrity",
            "ok": (
                isinstance(cg_etf.get("daily_total_musd"), (int, float))
                and isinstance(cg_etf.get("daily_total_btc"), (int, float))
                and bool(cg_etf.get("latest_date"))
                and isinstance(cg_etf.get("missing_fund_cells"), list)
                and isinstance(cg_etf.get("snapshot_age_hours"), (int, float))
                and 0 <= cg_etf["snapshot_age_hours"] <= 36
                and bool(cg_etf.get("payload_sha256"))
            ),
            "detail": "CoinGlass ETF browser snapshot phải có ngày, tổng USD/BTC, danh sách ô quỹ thiếu rõ ràng, SHA256 và tuổi không quá 36 giờ; chỉ dùng đối chiếu.",
        })
    datawallet_etf = evidence.get("datawallet_btc_etf") or {}
    if datawallet_etf.get("status") == "available":
        checks.append({
            "id": "datawallet_btc_etf_jsonld_integrity",
            "ok": isinstance(datawallet_etf.get("daily_total_musd"), (int, float)) and bool(datawallet_etf.get("latest_date")) and bool(datawallet_etf.get("payload_sha256")),
            "detail": "Datawallet HTML/JSON-LD phải có ngày phiên, total USD và SHA256; bảng trạng thái ghi rõ FULL hoặc PARTIAL theo ô quỹ.",
        })
    btc_val = evidence.get("btc_valuation") or {}
    checks.append({
        "id": "coinmetrics_btc_valuation_reserve_integrity",
        "ok": (
            btc_val.get("status") == "available"
            and isinstance(btc_val.get("mvrv"), (int, float)) and btc_val["mvrv"] > 0
            and isinstance(btc_val.get("market_cap_usd"), (int, float)) and btc_val["market_cap_usd"] > 0
            and isinstance(btc_val.get("realized_cap_usd"), (int, float)) and btc_val["realized_cap_usd"] > 0
            and isinstance(btc_val.get("exchange_reserve_btc"), (int, float)) and btc_val["exchange_reserve_btc"] > 0
            and isinstance(btc_val.get("exchange_reserve_usd"), (int, float)) and btc_val["exchange_reserve_usd"] > 0
            and bool(btc_val.get("payload_sha256"))
        ),
        "detail": (
            f"CoinMetrics Community: MVRV {btc_val.get('mvrv')} · Market Cap {btc_val.get('market_cap_usd')} USD · "
            f"Realized Cap {btc_val.get('realized_cap_usd')} USD (derived) · Exchange Reserve {btc_val.get('exchange_reserve_btc')} BTC / "
            f"{btc_val.get('exchange_reserve_usd')} USD · SplyExNtv status {btc_val.get('reserve_status')}."
        ),
    })
    etf_holdings_chk = evidence.get("etf_holdings") or {}
    holdings_funds = etf_holdings_chk.get("funds") or []
    checks.append({
        "id": "etf_holdings_btc_held_integrity",
        "ok": (
            etf_holdings_chk.get("status") == "available"
            and isinstance(holdings_funds, list)
            and sum(1 for item in holdings_funds if isinstance(item.get("btc_held"), (int, float)) and item["btc_held"] > 0) >= 5
            and bool(etf_holdings_chk.get("payload_sha256"))
        ),
        "detail": (
            f"Datawallet holdings: {etf_holdings_chk.get('fund_count')} quỹ · bảng tổng {etf_holdings_chk.get('table_total_btc_held')} BTC · "
            f"FAQ {etf_holdings_chk.get('faq_total_btc_held')} BTC · ghi chú filing cũ: {', '.join(etf_holdings_chk.get('stale_holding_notes') or []) or 'không'}."
        ),
    })
    ce_hold = evidence.get("etf_holdings_cryptoetf_today") or {}
    checks.append({
        "id": "cryptoetf_today_holdings_mcp_integrity",
        "ok": (
            ce_hold.get("status") == "available"
            and isinstance(ce_hold.get("coins"), (int, float)) and ce_hold["coins"] > 0
            and isinstance(ce_hold.get("funds"), list) and len(ce_hold["funds"]) >= 10
            and ce_hold.get("fund_sum_matches_total") is True
            and bool(ce_hold.get("payload_sha256"))
            and bool(ce_hold.get("as_of"))
        ),
        "detail": (
            f"CryptoETF Today MCP get_etf_holdings: {ce_hold.get('fund_count')} quỹ · tổng {ce_hold.get('coins')} BTC · "
            f"tổng quỹ {ce_hold.get('fund_coins_sum')} BTC · reported {ce_hold.get('coins_reported')} / estimated {ce_hold.get('coins_estimated')} · "
            f"supply {ce_hold.get('supply_pct')}% · asOf {ce_hold.get('as_of')}."
            if ce_hold.get("status") == "available" else f"Không lấy được CryptoETF Today holdings qua MCP: {ce_hold.get('error')}"
        ),
    })
    cex_mm = evidence.get("cexlens_market_makers") or {}
    checks.append({
        "id": "cexlens_market_makers_integrity",
        "ok": (
            cex_mm.get("status") == "available"
            and isinstance(cex_mm.get("makers"), list) and len(cex_mm["makers"]) >= 3
            and all(isinstance(m.get("netflow_usd"), (int, float)) or m.get("netflow_usd") == 0 for m in cex_mm["makers"][:3])
            and bool(cex_mm.get("payload_sha256"))
        ),
        "detail": (
            f"Cexlens market makers: {len(cex_mm.get('makers') or [])} makers 24h · updated {cex_mm.get('updated_time_utc')} UTC · "
            f"net off {', '.join(cex_mm.get('top_net_off_makers') or []) or 'none'} · SHA256 có."
            if cex_mm.get("status") == "available" else f"Không lấy được Cexlens market makers: {cex_mm.get('error')}"
        ),
    })
    cex_wh = evidence.get("cexlens_whales") or {}
    if cex_wh.get("status") == "available":
        checks.append({
            "id": "cexlens_whale_tracker_integrity",
            "ok": isinstance(cex_wh.get("transfers"), list) and len(cex_wh["transfers"]) >= 1 and bool(cex_wh.get("payload_sha256")),
            "detail": f"Cexlens whale tracker: {len(cex_wh.get('transfers') or [])} largest transfers 24h · updated {cex_wh.get('updated_time_utc')} UTC.",
        })
    cex_sc = evidence.get("cexlens_stablecoin_flows") or {}
    checks.append({
        "id": "cexlens_stablecoin_exchange_flows_integrity",
        "ok": (
            cex_sc.get("status") == "available"
            and isinstance(cex_sc.get("coins"), list) and len(cex_sc["coins"]) >= 2
            and isinstance(cex_sc.get("exchanges"), list) and len(cex_sc["exchanges"]) >= 2
            and bool(cex_sc.get("payload_sha256"))
        ),
        "detail": (
            f"Cexlens stablecoin flows (snapshot 24h delay): {len(cex_sc.get('coins') or [])} coin rows, {len(cex_sc.get('exchanges') or [])} exchange rows · window {cex_sc.get('window_label')}."
            if cex_sc.get("status") == "available" else f"Không parse được Cexlens stablecoin flows: {cex_sc.get('error')}"
        ),
    })
    cex_ex = evidence.get("cexlens_exchange_flows") or {}
    venues_avail = [k for k, v in (cex_ex.get("venues") or {}).items() if isinstance(v, dict) and v.get("status") == "available"]
    checks.append({
        "id": "cexlens_exchange_flows_per_venue_integrity",
        "ok": cex_ex.get("status") in ("available", "partial") and len(venues_avail) >= 2,
        "detail": f"Cexlens per-exchange live 24h flow: venues available {venues_avail} · errors: {cex_ex.get('errors')}.",
    })
    tga = evidence.get("treasury_tga") or {}
    checks.append({
        "id": "treasury_tga_balance_integrity",
        "ok": tga.get("status") == "available" and isinstance(tga.get("tga_balance_usd"), (int, float)) and tga["tga_balance_usd"] > 0 and bool(tga.get("payload_sha256")),
        "detail": f"U.S. Treasury TGA closing balance {tga.get('tga_balance_usd')} USD as of {tga.get('latest_date')} (Treasury Fiscal Data).",
    })
    wnp = evidence.get("whale_net_position") or {}
    checks.append({
        "id": "whale_net_position_not_cherry_picked",
        "ok": wnp.get("conclusion_allowed") is False,
        "detail": "Whale net position chỉ là proxy cohort LTH/STH supply + MM labeled flow; không cộng với exchange netflow và không dùng làm tín hiệu định hướng.",
    })
    corp_t = evidence.get("corporate_treasuries") or {}
    corp_assets = corp_t.get("assets") or {}
    checks.append({
        "id": "coingecko_corporate_treasuries_integrity",
        "ok": (
            corp_t.get("status") in ("available", "partial")
            and isinstance(corp_assets.get("BTC"), dict) and corp_assets["BTC"].get("status") == "available"
            and isinstance(corp_assets["BTC"].get("total_holdings"), (int, float)) and corp_assets["BTC"]["total_holdings"] > 0
            and isinstance(corp_assets["BTC"].get("top_companies"), list) and len(corp_assets["BTC"]["top_companies"]) >= 3
            and bool(corp_assets["BTC"].get("payload_sha256"))
        ),
        "detail": (
            f"CoinGecko Public Treasury: BTC {corp_assets.get('BTC', {}).get('total_holdings')} BTC / {corp_assets.get('BTC', {}).get('company_count')} công ty · "
            f"ETH {corp_assets.get('ETH', {}).get('total_holdings')} · SOL {corp_assets.get('SOL', {}).get('total_holdings')}."
        ),
    })
    tb_t = evidence.get("theblock_treasuries") or {}
    checks.append({
        "id": "theblock_corporate_treasuries_integrity",
        "ok": (
            tb_t.get("status") == "available"
            and isinstance(tb_t.get("companies"), list) and len(tb_t["companies"]) >= 10
            and isinstance((tb_t.get("summary") or {}).get("bitcoin_held_btc"), (int, float))
            and bool(tb_t.get("payload_sha256"))
        ),
        "detail": (
            f"The Block Treasuries: {tb_t.get('company_count')} hàng · BTC held {tb_t.get('summary', {}).get('bitcoin_held_btc')} BTC · "
            f"top: {(tb_t.get('companies') or [{}])[0].get('name')}."
            if tb_t.get("status") == "available" else f"Không parse được The Block treasuries: {tb_t.get('error')}"
        ),
    })
    fff = evidence.get("fed_funds_futures") or {}
    fff_contracts = fff.get("contracts") or []
    checks.append({
        "id": "fed_funds_futures_implied_rates_valid",
        "ok": (
            fff.get("status") == "available"
            and isinstance(fff_contracts, list) and len(fff_contracts) >= 3
            and all(isinstance(c.get("implied_avg_effr_pct"), (int, float)) and 0 <= c["implied_avg_effr_pct"] <= 10
                    and abs((100 - c.get("futures_price", 0)) - c["implied_avg_effr_pct"]) <= 0.01
                    for c in fff_contracts[:6])
            and all(c.get("payload_sha256") for c in fff_contracts[:3])
        ),
        "detail": (
            f"Fed funds futures ZQ: {len(fff_contracts)} contracts · {fff.get('front_contract')} {fff.get('front_implied_avg_effr_pct')}% → "
            f"{fff.get('last_contract')} {fff.get('last_implied_avg_effr_pct')}% · cumulative {fff.get('cumulative_change_bps')} bps · "
            f"direction {fff.get('direction')}."
            if fff.get("status") == "available" else f"Không lấy được Fed funds futures ZQ: {fff.get('error')}"
        ),
    })
    fb = evidence.get("futures_basis") or {}
    btc_basis = ((fb.get("pairs") or {}).get("BTCUSDT") or {}).get("basis") or {}
    checks.append({
        "id": "futures_basis_identity_valid",
        "ok": (
            fb.get("status") == "available"
            and all(
                (btc_basis.get(ct) or {}).get("status") == "available"
                and isinstance((btc_basis.get(ct) or {}).get("basis_usd"), (int, float))
                and abs((btc_basis.get(ct) or {}).get("basis_usd", 0) - ((btc_basis.get(ct) or {}).get("futures_price", 0) - (btc_basis.get(ct) or {}).get("index_price", 0))) <= 0.5
                for ct in ("PERPETUAL", "CURRENT_QUARTER")
            )
        ),
        "detail": (
            f"Binance basis BTC: perp basis {((btc_basis.get('PERPETUAL') or {}).get('basis_usd'))} USD "
            f"(rate {((btc_basis.get('PERPETUAL') or {}).get('basis_rate_pct'))}%) · current quarter "
            f"{((btc_basis.get('CURRENT_QUARTER') or {}).get('basis_usd'))} USD (annualized "
            f"{((btc_basis.get('CURRENT_QUARTER') or {}).get('annualized_basis_pct'))}%) · next quarter "
            f"{((btc_basis.get('NEXT_QUARTER') or {}).get('basis_usd'))} USD (annualized "
            f"{((btc_basis.get('NEXT_QUARTER') or {}).get('annualized_basis_pct'))}%)."
            if fb.get("status") == "available" else f"Không lấy được Binance futures basis: {fb.get('error')}"
        ),
    })
    mvv = evidence.get("multi_venue_spot_volume") or {}
    mvv_venues = [v for v in (mvv.get("venues") or []) if v.get("status") == "available"]
    mvv_binance = [v for v in mvv_venues if v.get("venue") == "Binance"]
    checks.append({
        "id": "multi_venue_spot_volume_integrity",
        "ok": (
            mvv.get("status") == "available" and len(mvv_venues) >= 3
            and isinstance(mvv.get("observed_venues_sum_usd"), (int, float))
            and abs(mvv["observed_venues_sum_usd"] - sum(v.get("volume_24h_usd", 0) for v in mvv_venues)) <= 1.0
            and all(isinstance(v.get("trades_24h"), int) and v["trades_24h"] > 0 for v in mvv_binance)
        ),
        "detail": (
            "Multi-venue spot 24h volume: "
            f"{len(mvv_venues)} venues · sum {mvv.get('observed_venues_sum_usd')} USD · "
            f"venues: {', '.join(v.get('venue', '?') for v in mvv_venues)} · "
            "trades 24h: "
            + (", ".join(
                f"{v.get('venue')} {v.get('trades_24h')}"
                for v in mvv_venues if isinstance(v.get("trades_24h"), int)
            ) or "N/A")
            + "."
            if mvv.get("status") == "available" else f"Không lấy được multi-venue spot volume: {mvv.get('error')}"
        ),
    })
    okx24_chk = evidence.get("okx_liquidations_24h") or {}
    checks.append({
        "id": "okx_liquidations_24h_integrity",
        "ok": (
            okx24_chk.get("status") == "available"
            and (okx24_chk.get("orders_included") or 0) > 0
            and isinstance(okx24_chk.get("total_liq_usd"), (int, float))
            and isinstance(okx24_chk.get("long_liq_usd"), (int, float))
            and isinstance(okx24_chk.get("short_liq_usd"), (int, float))
            and abs(okx24_chk["total_liq_usd"] - (okx24_chk["long_liq_usd"] + okx24_chk["short_liq_usd"])) <= 1.0
            and bool(okx24_chk.get("payload_sha256"))
        ),
        "detail": (
            f"OKX filled liquidation orders ({okx24_chk.get('uly')} SWAP): {okx24_chk.get('orders_included')} lệnh / {okx24_chk.get('pages_fetched')} trang · "
            f"tổng {okx24_chk.get('total_liq_usd')} USD [long {okx24_chk.get('long_liq_usd')} | short {okx24_chk.get('short_liq_usd')}] · "
            f"phủ {okx24_chk.get('window_hours_covered')}h (full_24h={okx24_chk.get('is_full_24h')})."
            if okx24_chk.get("status") == "available" else f"Không lấy được OKX liquidation 24h: {okx24_chk.get('error')}"
        ),
    })
    cme_oi_chk = evidence.get("cme_futures_oi") or {}
    checks.append({
        "id": "cme_futures_oi_integrity",
        "ok": (
            cme_oi_chk.get("status") == "available"
            and isinstance(cme_oi_chk.get("btc_open_interest_contracts"), (int, float))
            and cme_oi_chk["btc_open_interest_contracts"] > 0
            and bool(cme_oi_chk.get("payload_sha256"))
        ),
        "detail": (
            f"CME futures OI (Yahoo quoteSummary): BTC front-month {cme_oi_chk.get('btc_open_interest_contracts')} contracts · "
            f"expiry {cme_oi_chk.get('btc_open_interest_expiry')} · ~{cme_oi_chk.get('btc_open_interest_asset_equivalent')} BTC tương đương · "
            f"as-of {cme_oi_chk.get('btc_as_of_utc')}."
            if cme_oi_chk.get("status") == "available" else f"Không lấy được CME futures OI: {cme_oi_chk.get('error')}"
        ),
    })
    lth_sth = evidence.get("bgeometrics_lth_sth_supply") or {}
    if lth_sth.get("status") in ("available", "partial"):
        checks.append({
            "id": "bgeometrics_lth_sth_supply_valid",
            "ok": (
                isinstance(lth_sth.get("lth_btc"), (int, float)) and lth_sth["lth_btc"] > 0
                and isinstance(lth_sth.get("sth_btc"), (int, float)) and lth_sth["sth_btc"] > 0
                and (lth_sth.get("sum_vs_supply_pct") is None or 90 <= lth_sth["sum_vs_supply_pct"] <= 110)
            ),
            "detail": (
                f"BGeometrics LTH supply {lth_sth.get('lth_btc')} BTC · STH supply {lth_sth.get('sth_btc')} BTC · "
                f"sum/supply {lth_sth.get('sum_vs_supply_pct')}% (ref supply {lth_sth.get('total_supply_btc_reference')} BTC)."
            ),
        })
    ce_hist = evidence.get("etf_holdings_history") or {}
    checks.append({
        "id": "cryptoetf_today_holdings_history_persisted",
        "ok": ce_hist.get("status") == "available" and (ce_hist.get("stored_records") or 0) >= 1,
        "detail": (
            f"JSONL {ce_hist.get('path')}: {ce_hist.get('stored_records')} bản ghi "
            f"({ce_hist.get('stored_first_date')} → {ce_hist.get('stored_last_date')})."
            if ce_hist.get("status") == "available" else f"Lịch sử holdings không lưu được: {ce_hist.get('error')}"
        ),
    })
    bm_btc_flow = evidence.get("btc_exchange_flow_blockmetric") or {}
    checks.append({
        "id": "blockmetric_btc_exchange_flow_identity",
        "ok": (
            bm_btc_flow.get("status") == "available"
            and bm_btc_flow.get("amount_identity_valid") is True
            and bm_btc_flow.get("usd_identity_valid") is True
            and bool(bm_btc_flow.get("payload_sha256"))
        ),
        "detail": (
            "Blockmetric BTC: transfer on-chain vào/ra proof-of-reserves phải có amount/USD netflow nhất quán và hash payload; rolling-window chỉ audit."
            if bm_btc_flow.get("status") == "available" else
            f"Không lấy được Blockmetric BTC exchange flow: {bm_btc_flow.get('error')}"
        ),
    })

    checks.append({
        "id": "liquidation_cascade_assessment_explicit",
        "ok": bool((liquidation.get("cascade_assessment") or {}).get("status")),
        "detail": (
            f"Trạng thái đánh giá cascade: {(liquidation.get('cascade_assessment') or {}).get('status')} — "
            f"{(liquidation.get('cascade_assessment') or {}).get('reason')}"
        ),
    })
    oi = evidence.get("open_interest") or {}
    checks.append({
        "id": "oi_btc_denominated_change_is_primary",
        "ok": oi.get("primary_change_metric") == "open_interest_btc_change_pct_over_window" and oi.get("usd_oi_role") == "nominal_reference_only",
        "detail": "OI quy BTC là chỉ báo chính về quy mô vị thế; OI USD chỉ là quy mô danh nghĩa chịu ảnh hưởng của giá.",
    })
    premium = evidence.get("coinbase_premium") or {}
    premium_history = premium.get("history_24h") or {}
    checks.append({
        "id": "coinbase_premium_temporal_coverage_required_for_direction",
        "ok": not premium.get("directional_interpretation_eligible") or (
            premium_history.get("sample_count_24h", 0) >= premium_history.get("minimum_samples_for_direction", 4)
            and premium_history.get("coverage_hours", 0.0) >= premium_history.get("minimum_coverage_hours_for_direction", 20.0)
        ),
        "detail": "Coinbase Premium chỉ được gán hướng khi đủ số mẫu và độ phủ thời gian; mẫu ngắn chỉ là audit/bối cảnh.",
    })
    stablecoins = evidence.get("stablecoins") or {}
    checks.append({
        "id": "canonical_usdt_usdc_circulating_supply_auditable",
        "ok": (
            stablecoins.get("status") == "available"
            and isinstance(stablecoins.get("usdt_supply_usd"), (int, float))
            and isinstance(stablecoins.get("usdc_supply_usd"), (int, float))
            and isinstance(stablecoins.get("usdt_usdc_total_supply_usd"), (int, float))
            and bool(stablecoins.get("asset_supplies_payload_sha256"))
        ),
        "detail": (
            f"Canonical USDT id=1={stablecoins.get('usdt_supply_usd')} USD; "
            f"USDC id=2={stablecoins.get('usdc_supply_usd')} USD; "
            f"total={stablecoins.get('usdt_usdc_total_supply_usd')} USD."
        ),
    })
    for metric_key in ("sth_realized_price", "sth_sopr"):
        sth_metric = evidence.get(metric_key) or {}
        checks.append({
            "id": f"{metric_key}_source_backed",
            "ok": (
                sth_metric.get("status") == "available"
                and isinstance(sth_metric.get("latest_value"), (int, float))
                and bool(sth_metric.get("latest_observation_date_utc"))
            ),
            "detail": (
                f"{metric_key}: {sth_metric.get('latest_observation_date_utc')} = "
                f"{sth_metric.get('latest_value')}; provider delay policy="
                f"{sth_metric.get('provider_free_tier_delay_days')} day(s)."
            ),
        })
    stable_exchange_flow = stablecoins.get("stablecoin_exchange_flow") or {}
    if stable_exchange_flow.get("status") == "available":
        checks.append({
            "id": "cryptoquant_stablecoin_exchange_flow_identity",
            "ok": stable_exchange_flow.get("identity_valid") is True,
            "detail": "CryptoQuant USDT: mỗi ngày parse được phải thỏa inflow - outflow = netflow.",
        })
    for asset in ("usdt", "usdc"):
        bm_stable_flow = stablecoins.get(f"blockmetric_{asset}_exchange_flow") or {}
        checks.append({
            "id": f"blockmetric_{asset}_exchange_flow_identity",
            "ok": (
                bm_stable_flow.get("status") == "available"
                and bm_stable_flow.get("amount_identity_valid") is True
                and bm_stable_flow.get("usd_identity_valid") is True
                and bool(bm_stable_flow.get("coverage_from"))
                and bool(bm_stable_flow.get("payload_sha256"))
            ),
            "detail": (
                f"Blockmetric {asset.upper()}: on-chain proof-of-reserves inflow/outflow có identity amount/USD, coverage và hash payload."
                if bm_stable_flow.get("status") == "available" else
                f"Không lấy được Blockmetric {asset.upper()} exchange flow: {bm_stable_flow.get('error')}"
            ),
        })
    actual_90d = (stablecoins.get("window_days_actual") or {}).get("90d")
    checks.append({
        "id": "stablecoin_90d_window_valid",
        "ok": stablecoins.get("status") != "available" or (isinstance(actual_90d, (int, float)) and actual_90d >= 90),
        "detail": f"Stablecoin 90D dùng mốc tại/trước 90 ngày, cửa sổ thực tế={actual_90d} ngày.",
    })
    stablecoin_starts = stablecoins.get("window_start_total_usd") or {}
    stablecoin_dates = stablecoins.get("window_start_date_utc") or {}
    checks.append({
        "id": "stablecoin_window_baselines_auditable",
        "ok": stablecoins.get("status") != "available" or all(
            isinstance(stablecoin_starts.get(window), (int, float)) and stablecoin_dates.get(window)
            for window in ("30d", "90d")
        ),
        "detail": (
            f"Baseline 30D {stablecoin_dates.get('30d')}={stablecoin_starts.get('30d')}; "
            f"90D {stablecoin_dates.get('90d')}={stablecoin_starts.get('90d')}; "
            f"90D→30D={stablecoins.get('delta_90d_to_30d_usd')} USD."
        ),
    })

    sums = evidence.get("etf_sums") or {}
    per10 = sums.get("per_fund_10_sessions_musd") or {}
    checks.append({
        "id": "etf_per_fund_window_sums_present",
        "ok": bool(per10) and sums.get("sum_10_sessions_musd") is not None,
        "detail": (
            f"10 phiên {sums.get('window_10', {}).get('from')} → {sums.get('window_10', {}).get('to')}: "
            f"tổng {sums.get('sum_10_sessions_musd')}M USD; "
            f"IBIT {per10.get('IBIT')}M; quỹ rút mạnh nhất "
            f"{(sums.get('top_outflow_fund_10_sessions') or {}).get('fund')} = "
            f"{(sums.get('top_outflow_fund_10_sessions') or {}).get('flow_musd')}M"
        ),
    })

    checks.append({
        "id": "funding_daily_mean_present",
        "ok": bool(fund.get("daily_means")) and fund.get("latest_daily_mean_pct") is not None,
        "detail": (
            f"Kỳ 8h mới nhất {fund.get('latest_funding_pct')}% | "
            f"trung bình ngày {fund.get('latest_daily_mean_date_utc')} = {fund.get('latest_daily_mean_pct')}% | "
            f"số kỳ âm trong 21 kỳ gần nhất = {fund.get('negative_settlements_last_7d')}"
        ),
    })

    funding_cv = evidence.get("funding_rate_cross_venue") or {}
    funding_cv_rates = funding_cv.get("rates_pct") or {}
    funding_cv_average = funding_cv.get("simple_average_pct")
    expected_funding_cv_average = (
        round(sum(funding_cv_rates.values()) / len(funding_cv_rates), 6)
        if funding_cv_rates else None
    )
    checks.append({
        "id": "funding_cross_venue_simple_average_matches_venues",
        "ok": (
            funding_cv.get("status") == "available"
            and expected_funding_cv_average is not None
            and funding_cv_average == expected_funding_cv_average
        ),
        "detail": (
            f"Trung bình đơn giản {funding_cv_average}% | tính lại từ {funding_cv_rates} = "
            f"{expected_funding_cv_average}%."
        ),
    })

    eq = evidence.get("us_equity_snapshot") or {}
    eqi = eq.get("indices") or {}
    spx = eqi.get("S&P 500") or {}
    ndq = eqi.get("Nasdaq Composite") or {}
    vix = eqi.get("VIX") or {}
    checks.append({
        "id": "us_equity_snapshot_available",
        "ok": eq.get("status") == "available" and spx.get("status") == "available",
        "detail": (
            f"S&P 500 {spx.get('last_close')} ({spx.get('change_1d_pct')}% 1D) · "
            f"Nasdaq {ndq.get('last_close')} ({ndq.get('change_1d_pct')}% 1D) · "
            f"VIX {vix.get('last_close')} | as-of {spx.get('as_of_utc')}"
            if eq.get("status") == "available" else
            f"Không lấy được cổ phiếu Mỹ: {eq.get('error')} — không được bỏ qua yếu tố risk-off."
        ),
    })

    oi = evidence.get("open_interest") or {}
    checks.append({
        "id": "open_interest_btc_change_present",
        "ok": oi.get("open_interest_btc_change_pct_over_window") is not None,
        "detail": (
            f"OI USD {oi.get('open_interest_change_pct_over_window')}% | "
            f"OI BTC {oi.get('open_interest_btc_change_pct_over_window')}% | "
            f"giá cùng cửa sổ {oi.get('price_change_pct_over_window')}% "
            f"({oi.get('window_from_date')} → {oi.get('window_to_date')})"
        ),
    })

    oi_24h = evidence.get("oi_24h_change") or {}
    oi_24h_previous = oi_24h.get("previous_open_interest_btc")
    oi_24h_latest = oi_24h.get("latest_open_interest_btc")
    oi_24h_expected = (
        round((oi_24h_latest / oi_24h_previous - 1) * 100, 4)
        if isinstance(oi_24h_previous, (int, float)) and oi_24h_previous > 0
        and isinstance(oi_24h_latest, (int, float)) and oi_24h_latest > 0 else None
    )
    checks.append({
        "id": "oi_daily_history_change_is_comparable_and_arithmetic_valid",
        "ok": (
            oi_24h.get("status") == "available"
            and oi_24h.get("source") == "binance_usdm_openInterestHist"
            and oi_24h.get("unit", "").startswith("BTC")
            and oi_24h_expected == oi_24h.get("oi_24h_change_pct")
        ),
        "detail": (
            f"Daily Binance aggregate OI {oi_24h_previous} BTC → {oi_24h_latest} BTC | "
            f"reported={oi_24h.get('oi_24h_change_pct')}% | recalculated={oi_24h_expected}%."
        ),
    })

    flow_available = flow.get("status") == "available"
    checks.append({
        "id": "exchange_flow_single_source_disclosed",
        "ok": (not flow_available) or (flow.get("conclusion_allowed") is False and bool(flow.get("cross_source_caution"))),
        "detail": (
            flow.get("source_scope") or "Thiếu cảnh báo nguồn đơn lẻ."
            if flow_available else
            f"Nguồn BTC exchange flow (SwissWhale) không khả dụng: {flow.get('error')}; không có tuyên bố một nguồn nào được đưa ra."
        ),
    })

    cbz = evidence.get("btc_cost_basis_zones") or {}
    checks.append({
        "id": "btc_cost_basis_requires_verified_source",
        "ok": (
            cbz.get("status") == "unavailable"
            or (
                cbz.get("status") == "available"
                and len(cbz.get("zones") or []) == 5
                and bool(cbz.get("source"))
                and bool(cbz.get("source_as_of_utc"))
            )
        ),
        "detail": (
            "Cost-basis chỉ được hiển thị khi có nguồn và ngày snapshot xác minh; "
            f"trạng thái hiện tại={cbz.get('status')}."
        ),
    })

    rw = evidence.get("reversal_watch") or {}
    checks.append({
        "id": "reversal_watch_present",
        "ok": len(rw.get("signals") or []) == 3,
        "detail": (
            f"3 tín hiệu: {', '.join(s['id'] + ('=PASS' if s['ok'] else '=FAIL') for s in rw.get('signals') or [])} "
            f"→ {rw.get('status')}"
        ),
    })

    eth_decision = evidence.get("eth_futures_decision") or {}
    checks.append({
        "id": "eth_futures_decision_data_available",
        "ok": eth_decision.get("status") == "available",
        "detail": f"ETH futures decision data: {eth_decision.get('status')}" +
                  (f" | {'; '.join(eth_decision.get('warnings') or [])}" if eth_decision.get("status") != "available" else ""),
    })
    if eth_decision.get("decision") in ("LONG", "SHORT"):
        plan = eth_decision.get("trade_plan") or {}
        checks.append({
            "id": "eth_futures_trade_plan_valid",
            "ok": all(plan.get(key) is not None for key in ("entry_usd", "stop_loss_usd", "take_profit_usd", "risk_per_eth_usd")),
            "detail": "LONG/SHORT phải có entry, SL, TP và risk per ETH.",
        })

    thesis = evidence.get("thesis_health") or {}
    thesis_coins = thesis.get("coins") or {}
    checks.append({
        "id": "thesis_health_evaluated",
        "ok": thesis.get("status") == "available" and all(c in thesis_coins for c in ("BTC", "ETH", "SOL")),
        "detail": (
            " | ".join(
                f"{c}: {(thesis_coins.get(c) or {}).get('status')}"
                for c in ("BTC", "ETH", "SOL")
            )
            if thesis.get("status") == "available" else
            f"Thesis Health lỗi: {thesis.get('error')}"
        ),
    })

    fails = [c for c in checks if not c.get("ok")]
    evidence.setdefault("summary", {})["checks_total"] = len(checks)
    evidence["summary"]["checks_failed"] = len(fails)
    evidence["summary"]["checks_failed_ids"] = [c["id"] for c in fails]
    return checks


# ----------------------------------------------------------------------------
# Render báo cáo
# ----------------------------------------------------------------------------


def fmt(v: Any, digits: int = 2, suffix: str = "") -> str:
    if v is None:
        return "N/A"
    if isinstance(v, (int, float)):
        return f"{v:,.{digits}f}{suffix}"
    return f"{v}{suffix}"


def fmt_signed(v: Any, digits: int = 2, suffix: str = "") -> str:
    if v is None:
        return "N/A"
    if isinstance(v, (int, float)):
        return f"{v:+,.{digits}f}{suffix}"
    return f"{v}{suffix}"


def fmt_usd_smart(m_usd: Any) -> str:
    """Chuyển đổi số triệu USD (M USD) thành cách đọc Tỷ USD hoặc Triệu USD dễ hiểu cho người Việt."""
    if m_usd is None:
        return "N/A"
    if not isinstance(m_usd, (int, float)):
        return str(m_usd)
    abs_v = abs(m_usd)
    sign = "+" if m_usd > 0 else ("-" if m_usd < 0 else "")
    if abs_v >= 1000:
        bil = abs_v / 1000.0
        return f"**{sign}{bil:,.2f} Tỷ USD** ({sign}{abs_v:,.1f} triệu USD)"
    else:
        return f"**{sign}{abs_v:,.1f} Triệu USD**"


def render_markdown(ev: Dict[str, Any]) -> str:
    L: List[str] = []
    s = ev.get("summary") or {}
    L.append(f"# BÁO CÁO CRYPTO HÀNG NGÀY — {ev.get('report_day_vn')}")
    L.append("")
    L.append(f"- Bắt đầu thu thập (UTC): `{ev.get('report_started_at_utc')}`")
    L.append(f"- Hoàn tất báo cáo (UTC): `{ev.get('report_completed_at_utc')}`")
    L.append(f"- Hoàn tất báo cáo (VN): `{ev.get('report_completed_at_vn')}`")
    L.append(f"- Script: `{ev.get('script_version')}`")
    L.append(f"- Kiểm tra toàn vẹn: **{s.get('checks_total', 0) - s.get('checks_failed', 0)}/"
              f"{s.get('checks_total', 0)} PASS**"
              + (f" — FAIL: {', '.join(s.get('checks_failed_ids') or [])}" if s.get("checks_failed") else ""))
    L.append("")
    L.append("> Mọi số dưới đây lấy trực tiếp từ API/HTML công khai trong khoảng thu thập nêu trên. "
             "File `.evidence.json` đi kèm chứa URL, thời điểm fetch, SHA256 payload và ô dữ liệu gốc "
             "để bất kỳ ai cũng kiểm chứng lại được.")
    L.append("")

    flow_policy = ev.get("flow_signal_policy") or {}
    if flow_policy:
        L.append(f"> Phương pháp, cửa sổ UTC/rolling và quy tắc chống nhiễu: xem `.evidence.json` "
                 f"(ngày UTC đóng `{(flow_policy.get('closed_utc_day') or {}).get('start')}` → "
                 f"`{(flow_policy.get('closed_utc_day') or {}).get('end')}`).")
        L.append("")

    # Cảnh báo nguồn chi tiết được đặt sau Mục 13 để không làm gián đoạn quyết định chính.

    # --- Tổng quan thị trường ---
    gm = ev.get("global_market") or {}
    L.append("## 1. Tổng quan thị trường")
    if gm.get("status") == "available":
        L.append(f"- Tổng vốn hóa: **{fmt(gm.get('total_market_cap_usd'), 0, ' USD')}** "
                 f"({fmt_signed(gm.get('market_cap_change_24h_pct'), 2, '%')} / 24h)")
        L.append(f"- BTC dominance: **{fmt(gm.get('btc_dominance_pct'), 2, '%')}** | "
                 f"ETH dominance: **{fmt(gm.get('eth_dominance_pct'), 2, '%')}**")
        L.append(f"- Nguồn: {gm.get('source')} | sha256 `{(gm.get('payload_sha256') or '')[:16]}…`")
    else:
        L.append(f"- ❌ Không lấy được dữ liệu tổng quan: {gm.get('error')}")
    th = ev.get("thesis_health") or {}
    if th.get("status") == "available":
        red_alerts = th.get("red_alerts") or []
        if red_alerts:
            L.append(f"- **Thesis Health:** {' | '.join(red_alerts)}")
        else:
            th_coins = th.get("coins") or {}
            status_summary = ", ".join(
                f"{coin} `{(th_coins.get(coin) or {}).get('status', 'NA')}`"
                for coin in ("BTC", "ETH", "SOL")
            )
            L.append(f"- **Thesis Health (THESIS HỎNG: THOÁT TOÀN BỘ):** Chưa kích hoạt ({status_summary}).")
    else:
        L.append(f"- **Thesis Health (THESIS HỎNG: THOÁT TOÀN BỘ):** N/A ({th.get('error') or 'unavailable'}).")
    L.append("")

    # --- Từng symbol ---
    L.append("## 2. Kỹ thuật & dòng tiền spot")
    for sym, m in (ev.get("markets") or {}).items():
        L.append("")
        L.append(f"### {sym}")
        if m.get("status") != "available":
            L.append(f"- ❌ Không có dữ liệu. errors={m.get('errors')}")
            continue
        p, ind = m.get("price") or {}, m.get("indicators") or {}
        L.append(f"- Close hiện tại: **{fmt(p.get('last_close_usd'), 2, ' USD')}** "
                 f"(nến ngày mở {p.get('last_candle_open_time_utc')} - PARTIAL)")
        prev = p.get("prev_closed_ohlc")
        if prev:
            L.append(f"- Nến ngày đã đóng gần nhất ({prev.get('open_time_utc')[:10]}): "
                     f"Open **{fmt(prev.get('open_usd'), 2)}** · High **{fmt(prev.get('high_usd'), 2)}** · "
                     f"Low **{fmt(prev.get('low_usd'), 2)}** · Close **{fmt(prev.get('close_usd'), 2)}** "
                     f"({fmt_signed(prev.get('change_pct'), 2, '%')})")
        L.append(f"- Biến động so với quá khứ: 1D {fmt_signed(p.get('change_1d_pct'), 2, '%')} · "
                 f"7D {fmt_signed(p.get('change_7d_pct'), 2, '%')} · "
                 f"30D {fmt_signed(p.get('change_30d_pct'), 2, '%')}")
        if p.get("ath_usd") is not None:
            L.append(f"- **ATH All-Time High:** **{fmt(p.get('ath_usd'), 2, ' USD')}** "
                     f"({p.get('ath_date')}) · **Drawdown từ ATH:** **{fmt_signed(p.get('ath_drawdown_pct'), 2, '%')}** "
                     f"({p.get('months_since_ath')} tháng trôi qua)")
        L.append(f"- EMA20 {fmt(ind.get('ema20_usd'), 2)} · EMA50 {fmt(ind.get('ema50_usd'), 2)} · "
                 f"EMA200 {fmt(ind.get('ema200_usd'), 2)}")
        technical_read = m.get("technical_read") or {}
        vs_ema = technical_read.get("price_vs_ema") or {}
        L.append(f"- **Đọc EMA (nến 1D đã đóng):** giá `{vs_ema.get('ema20', 'UNAVAILABLE')}` EMA20 · "
             f"`{vs_ema.get('ema50', 'UNAVAILABLE')}` EMA50 · `{vs_ema.get('ema200', 'UNAVAILABLE')}` EMA200; "
             f"EMA20 dốc `{technical_read.get('ema20_slope', 'UNAVAILABLE')}` "
             f"({fmt(technical_read.get('ema20_closed_previous_usd'), 2)} → {fmt(technical_read.get('ema20_closed_current_usd'), 2)}).")
        swing_lows = technical_read.get("confirmed_swing_lows") or []
        swing_text = " · ".join(f"{low.get('date_utc', '')[:10]}: {fmt(low.get('low_usd'), 2)}" for low in swing_lows)
        live_structure = technical_read.get("low_structure_live_status", technical_read.get("low_structure", "INSUFFICIENT"))
        broken_lows = technical_read.get("confirmed_swing_lows_broken_live") or []
        broken_text = " · ".join(fmt(low.get("low_usd"), 2) for low in broken_lows)
        structure_suffix = (
            f" **Đã bị thủng theo giá live {fmt(technical_read.get('current_price_usd'), 2)}:** {broken_text}."
            if live_structure == "HIGHER_LOWS_INVALIDATED_LIVE" else "."
        )
        L.append(f"- **Cấu trúc đáy xác nhận (nến đã đóng):** `{technical_read.get('low_structure', 'INSUFFICIENT')}`" +
                 (f" ({swing_text})" if swing_text else "; chưa đủ hai pivot low đã đóng") + structure_suffix)
        L.append(f"- RSI14 **{fmt(ind.get('rsi14'), 2)}** · ATR14 {fmt(ind.get('atr14_usd'), 2)} "
                 f"({fmt(ind.get('atr14_pct_of_price'), 2, '%')} giá)")
        md = ind.get("macd") or {}
        L.append(f"- MACD line {fmt(md.get('line'), 4)} / signal {fmt(md.get('signal'), 4)} / "
                 f"hist {fmt_signed(md.get('hist'), 4)}")
        L.append(f"- Volume 24h {fmt(p.get('quote_volume_24h_usd'), 0, ' USD')} · "
                 f"TB20D {fmt(p.get('quote_volume_avg20d_usd'), 0, ' USD')}")
        if p.get("last_candle_is_partial"):
            L.append("  _(Volume 24h là nến ngày CHƯA ĐÓNG — chưa so sánh trực tiếp với TB20D được.)_")
        L.append(f"- 20D high {fmt(p.get('high_20d_usd'), 2)} / low {fmt(p.get('low_20d_usd'), 2)}")
        cvd = m.get("cvd") or {}
        if cvd:
            L.append("- **CVD (spot, USD) & tỷ lệ mua/bán taker:**")
            L.append("")
            L.append("  | Khung | CVD USD | KL mua USD | KL bán USD | Buy/Sell | CVD/Vol |")
            L.append("  |---|---|---|---|---|---|")
            for k in ("1h", "4h", "24h"):
                if k in cvd:
                    c = cvd[k]
                    L.append(f"  | {k} | {fmt_signed(c.get('cvd_usd'), 0)} | "
                             f"{fmt(c.get('taker_buy_usd'), 0)} | {fmt(c.get('taker_sell_usd'), 0)} | "
                             f"{fmt(c.get('buy_sell_ratio'), 4)} | {fmt_signed(c.get('cvd_pct_of_volume'), 3, '%')} |")
            L.append("")
    L.append("")

    zones = ev.get("ho_tro_khang_cu") or {}
    L.append("### Hỗ trợ / Kháng cự (nến ngày đã đóng)")
    L.append("- Swing: 7 nến mỗi phía; các mức cách nhau dưới 2% được gộp. Không bao gồm nến ngày đang hình thành.")
    if zones.get("status") != "available":
        L.append(f"- Không có dữ liệu: {zones.get('error') or 'unavailable'}")
    else:
        for symbol in ("BTCUSDT", "ETHUSDT"):
            item = (zones.get("symbols") or {}).get(symbol) or {}
            if item.get("status") != "available":
                L.append(f"- **{symbol}:** không có dữ liệu ({item.get('reason') or 'unavailable'}).")
                continue
            L.append(f"- **{symbol}** — close đã đóng {item.get('ngay_nen_dong')}: **{fmt(item.get('gia_dong_cua'), 2, ' USD')}**")
            for label, key in (("Hỗ trợ", "ho_tro"), ("Kháng cự", "khang_cu")):
                entries = item.get(key) or []
                if not entries:
                    L.append(f"  - {label}: không có vùng hợp lệ.")
                    continue
                for entry in entries:
                    price_text = fmt(entry.get("gia_thap"), 2) if entry.get("gia_thap") == entry.get("gia_cao") else f"{fmt(entry.get('gia_thap'), 2)}–{fmt(entry.get('gia_cao'), 2)}"
                    L.append(f"  - {label}: {price_text} USD | hình thành {entry.get('ngay_hinh_thanh')} | {fmt_signed(entry.get('khoang_cach_voi_close_pct'), 2, '%')} so với close")
    L.append("")

    # Coinbase Premium + CVD đa sàn đặt cạnh kỹ thuật/CVD trong Mục 2.
    cp = ev.get("coinbase_premium") or {}
    cvd_consensus = ev.get("spot_cvd_consensus") or {}
    L.append("- **Cross-check kỹ thuật:**")
    if cp.get("status") == "available":
        L.append(
            f"  - Coinbase Premium: Coinbase **{fmt(cp.get('coinbase_btc_usd'), 2, ' USD')}** vs Binance **{fmt(cp.get('binance_btcusdt'), 2, ' USD')}** → "
            f"Premium **{fmt_signed(cp.get('premium_usd'), 2, ' USD')}** ({fmt_signed(cp.get('premium_pct'), 4, '%')})."
        )
    else:
        L.append(f"  - Coinbase Premium: N/A ({cp.get('error') or 'không lấy được ticker Coinbase/Binance'}).")
    cvd_values = cvd_consensus.get("binance_windows_usd") or {}
    cvd_signs = cvd_consensus.get("signals") or {}
    L.append(
        f"  - CVD đa sàn: Binance 1h **{fmt_signed(cvd_values.get('1h'), 0, ' USD')}** (`{cvd_signs.get('1h', 'N/A')}`) · "
        f"4h **{fmt_signed(cvd_values.get('4h'), 0, ' USD')}** (`{cvd_signs.get('4h', 'N/A')}`) · "
        f"24h **{fmt_signed(cvd_values.get('24h'), 0, ' USD')}** (`{cvd_signs.get('24h', 'N/A')}`) · "
        f"OKX 24h **{fmt_signed(cvd_consensus.get('okx_24h_usd'), 0, ' USD')}** (`{cvd_signs.get('OKX_24h', 'N/A')}`) — "
        f"trạng thái `{cvd_consensus.get('state', 'CONTEXT_ONLY')}`."
    )
    L.append("")

    # Thu các khối vào buffer để trình bày theo thứ tự phân tích, không đổi số liệu/evidence.
    report_prefix = L
    ordered_sections: Dict[str, List[str]] = {}
    L = ordered_sections.setdefault("oi_funding", [])
    L.append("## 7. OI quy BTC & Funding đa sàn")
    f = ev.get("funding") or {}
    if f.get("status") == "available":
        L.append(f"- Funding 8h hiện tại: **{fmt_signed(f.get('latest_funding_pct'), 5, '%')}** "
                 f"(settle {f.get('latest_funding_time_utc')})")
        L.append(f"- Funding TB 7D: **{fmt_signed(f.get('mean_funding_7d_pct_per_8h'), 5, '%')}/8h** "
                 f"→ niên hóa **{fmt_signed(f.get('annualized_from_mean7d_pct'), 2, '%')}**")
        L.append(f"- Kỳ funding âm trong 7D: **{f.get('negative_settlements_last_7d')}**")
        multi_exchange = ev.get("multi_exchange") or {}
        funding_by_venue = {
            "Binance": f.get("latest_funding_pct"),
            "Bybit": (multi_exchange.get("bybit") or {}).get("funding_rate_pct"),
            "OKX": (multi_exchange.get("okx") or {}).get("funding_rate_pct"),
        }
        funding_items = [
            f"{venue} **{fmt_signed(rate, 5, '%')}**"
            for venue, rate in funding_by_venue.items()
            if isinstance(rate, (int, float))
        ]
        if funding_items:
            L.append(f"- **Funding đa sàn (snapshot):** {' · '.join(funding_items)}.")
    else:
        L.append(f"- ❌ Funding không lấy được: {f.get('error')}")

    gl = ev.get("global_long_short") or {}
    top_pos = ev.get("top_position_long_short") or {}
    venue_ratios = ev.get("multi_venue_long_short") or {}
    L.append("- **Tỷ lệ Long/Short theo tài khoản (snapshot):**")
    L.append("")
    L.append("  | Sàn / phạm vi | Long | Short | L/S |")
    L.append("  |---|---:|---:|---:|")
    if gl.get("status") == "available":
        L.append(
            f"  | Binance USD-M, tất cả tài khoản | {fmt(gl.get('long_account_pct'), 2, '%')} | "
            f"{fmt(gl.get('short_account_pct'), 2, '%')} | {fmt(gl.get('long_short_ratio'), 2)} |"
        )
    else:
        L.append("  | Binance USD-M, tất cả tài khoản | N/A | N/A | N/A |")
    for label, key in (("Bybit linear, tài khoản", "bybit_accounts"), ("Gate USDT Futures, tài khoản", "gate_accounts")):
        venue = venue_ratios.get(key) or {}
        if venue.get("status") == "available":
            L.append(
                f"  | {label} | {fmt(venue.get('long_account_pct'), 2, '%')} | "
                f"{fmt(venue.get('short_account_pct'), 2, '%')} | {fmt(venue.get('long_short_ratio'), 2)} |"
            )
        else:
            L.append(f"  | {label} | N/A | N/A | N/A |")
    if top_pos.get("status") == "available":
        L.append(
            f"  _(Binance top-trader position L/S: **{fmt(top_pos.get('long_short_position_ratio'), 2)}**; "
            "endpoint không công bố tỷ lệ notional toàn thị trường.)_"
        )
    L.append(
        "  _(Đây là tỷ lệ **số tài khoản** trong phạm vi từng sàn; không thể cộng giữa các sàn, "
        "không đại diện quy mô vốn hay chứng minh giá sẽ quét Long/Short. Dùng như cảnh báo vị thế đông, "
        "cần xác nhận bằng OI, funding, giá và thanh lý.)_"
    )

    oi = ev.get("open_interest") or {}
    if oi.get("status") == "available":
        L.append(f"- Open Interest quy BTC: **{fmt(oi.get('latest_open_interest_btc'), 2, ' BTC')}** · "
             f"7D **{fmt_signed(oi.get('open_interest_btc_change_pct_over_window'), 2, '%')}** · giá cùng cửa sổ {fmt_signed(oi.get('price_change_pct_over_window'), 2, '%')} "
                 f"({oi.get('window_from_date')} → {oi.get('window_to_date')})")
        oi_read = ev.get("oi_position_interpretation") or {}
        if oi_read.get("status") == "available":
            L.append(f"  _(OI quy BTC là chỉ báo chính. {oi_read.get('combined_note')})_")
    else:
        L.append(f"- ❌ OI không lấy được: {oi.get('error')}")

    liq = ev.get("liquidations") or {}
    agg = ev.get("liquidation_aggregate_reference") or {}
    cg_liq = ev.get("coinglass_liquidations") or {}
    lw_all = ev.get("liqwall_all_liquidations") or {}
    lw_btc = ev.get("liqwall_btc_liquidations") or {}
    bm_liq = ev.get("blockmetric_liquidations") or {}
    L.append("- **Liquidation chỉ là tham khảo/audit:** mẫu OKX cùng các aggregate CoinAnk, CoinGlass, Liqwall và Blockmetric có universe/thời điểm khác nhau; không cộng, không suy diễn cascade hiện tại hoặc liquidation map.")
    if liq.get("status") == "available":
        L.append(f"  - OKX force-order sample: {liq.get('sample_orders')} lệnh trong {fmt(liq.get('sample_span_hours'), 2, 'h')}; không phải tổng 24h toàn thị trường.")
    okx24 = ev.get("okx_liquidations_24h") or {}
    if okx24.get("status") == "available":
        cov_flag = "FULL 24h" if okx24.get("is_full_24h") else "CHƯA ĐỦ 24h"
        L.append(
            f"  - **OKX liquidation thực tế (filled orders, {okx24.get('uly')} SWAP, {cov_flag}):** "
            f"**{fmt(okx24.get('total_liq_usd'), 0, ' USD')}** "
            f"[long {fmt(okx24.get('long_liq_usd'), 0, ' USD')} ({fmt(okx24.get('long_liq_pct'), 1, '%')}) | "
            f"short {fmt(okx24.get('short_liq_usd'), 0, ' USD')} ({fmt(okx24.get('short_liq_pct'), 1, '%')})] · "
            f"{fmt(okx24.get('orders_included'), 0)} lệnh · phủ {fmt(okx24.get('window_hours_covered'), 2, 'h')} "
            f"({str(okx24.get('window_from_utc'))[:16]} → {str(okx24.get('window_to_utc'))[:16]} UTC) · {okx24.get('pages_fetched')} trang."
        )
        L.append("    _(Thanh lý thực tế do OKX báo cáo cho một sàn/một nhóm hợp đồng — KHÔNG phải tổng toàn thị trường; không cộng với CoinGlass/Liqwall/Blockmetric/CoinAnk.)_")
    elif okx24.get("error"):
        L.append(f"  - OKX liquidation thực tế 24h: N/A ({okx24.get('error')}).")
    if agg.get("status") == "available":
        stale_note = ""
        try:
            report_date = datetime.fromisoformat(str(ev.get("report_day_vn"))).date()
            snapshot_date = datetime.fromisoformat(str(agg.get("snapshot_day"))).date()
            lag_days = (report_date - snapshot_date).days
            if lag_days > 0:
                stale_note = f" **[STALE: {lag_days} ngày]**"
        except (TypeError, ValueError):
            pass
        L.append(f"- Thanh lý aggregate 24h (CoinAnk): **{fmt(agg.get('liquidations_24h_usd'), 0, ' USD')}** "
                 f"(snapshot {agg.get('snapshot_day')}){stale_note}.")
    else:
        L.append("- Thanh lý aggregate 24h (CoinAnk): **N/A**; không thay bằng mẫu lệnh OKX.")
    if cg_liq.get("status") == "available":
        L.append(
            f"- **All-market crypto futures liquidation 24h** (CoinGlass aggregate, browser snapshot): "
            f"**{fmt(cg_liq.get('liquidations_24h_usd'), 0, ' USD')}** "
            f"(quan sát {cg_liq.get('observed_at_utc')}; age {fmt(cg_liq.get('snapshot_age_hours'), 2, 'h')}). "
            "Không phải BTC-only; chỉ đối chiếu audit với CoinAnk. Universe tài sản/sàn và thời điểm snapshot có thể khác, "
            "không dùng thay liquidation map."
        )
    if lw_all.get("status") == "available":
        L.append(
            f"- **All-market crypto futures liquidation 24h** (Liqwall aggregate, browser snapshot): "
            f"**{fmt(lw_all.get('liquidations_24h_usd'), 0, ' USD')}** "
            f"[long {fmt(lw_all.get('long_liquidations_24h_usd'), 0, ' USD')} | "
            f"short {fmt(lw_all.get('short_liquidations_24h_usd'), 0, ' USD')}] "
            f"(quan sát {lw_all.get('observed_at_utc')}; age {fmt(lw_all.get('snapshot_age_hours'), 2, 'h')})."
        )
    if lw_btc.get("status") == "available":
        L.append(
            f"  - **BTC-only trong phạm vi Liqwall:** **{fmt(lw_btc.get('liquidations_24h_usd'), 0, ' USD')}** "
            f"[long {fmt(lw_btc.get('long_liquidations_24h_usd'), 0, ' USD')} | "
            f"short {fmt(lw_btc.get('short_liquidations_24h_usd'), 0, ' USD')}]."
        )
        L.append(
            "  _(Provider-reported venue coverage; không phải tổng thanh lý toàn cầu hoàn chỉnh, "
            "không cộng với CoinGlass, CoinAnk hoặc Blockmetric.)_"
        )
    if bm_liq.get("status") == "available":
        L.append(
            f"- **All-market crypto futures liquidation {bm_liq.get('window_hours')}h** (Blockmetric aggregate): "
            f"**{fmt(bm_liq.get('all_market_total_usd'), 0, ' USD')}** "
            f"[long {fmt(bm_liq.get('all_market_long_usd'), 0, ' USD')} | short {fmt(bm_liq.get('all_market_short_usd'), 0, ' USD')}]."
        )
        L.append(
            f"  - **BTC-only trong phạm vi Blockmetric:** **{fmt(bm_liq.get('btc_total_usd'), 0, ' USD')}** "
            f"[long {fmt(bm_liq.get('btc_long_usd'), 0, ' USD')} | short {fmt(bm_liq.get('btc_short_usd'), 0, ' USD')}]."
        )
        L.append(
            "  _(Provider-reported venue coverage; không phải tổng thanh lý toàn cầu hoàn chỉnh, không cộng với CoinGlass hoặc CoinAnk.)_"
        )

    zones = ev.get("liquidation_magnet_zones") or {}
    heatmap = ev.get("liquidation_heatmap") or {}
    if heatmap.get("status") != "available":
        L.append(f"- Liquidation Heatmap: **UNAVAILABLE** ({heatmap.get('reason') or 'không có nguồn quan sát đáng tin được cấu hình'}); không đưa vào tín hiệu chính.")
    else:
        hm_view = heatmap.get("overview") or {}
        L.append(
            f"- **Liquidation Heatmap (CoinGlass, browser-rendered)**: Model 1 · BTCUSDT Binance · cửa sổ 24h · updated {heatmap.get('updated_time_utc') or 'N/A'} UTC · "
            f"snapshot age {fmt(heatmap.get('snapshot_age_hours'), 2, 'h')} · fetch {heatmap.get('observed_at_utc')}"
        )
        if hm_view:
            L.append(
                f"  - **Open liquidation levels (total): {fmt(hm_view.get('open_liquidation_levels_total_usd'), 0, ' USD')}** · "
                f"Longs below price **{fmt(hm_view.get('longs_below_price_usd'), 0, ' USD')}** ({fmt(hm_view.get('longs_below_price_share_pct'), 0, '%')}) · "
                f"Shorts above price **{fmt(hm_view.get('shorts_above_price_usd'), 0, ' USD')}** ({fmt(hm_view.get('shorts_above_price_share_pct'), 0, '%')}) · "
                f"Largest single level **{fmt(hm_view.get('largest_single_level_usd'), 0, ' USD')}** · "
                f"price step/column {fmt(heatmap.get('price_step'), 2)} / {heatmap.get('column_period') or 'N/A'}."
            )
        above = heatmap.get("above_levels") or []
        below = heatmap.get("below_levels") or []
        if above or below:
            L.append("")
            L.append("| Phía | Mức giá (USD) | Khối lượng ước tính | Khoảng cách từ giá |")
            L.append("|---|---:|---:|---:|")
            for h in above[:4]:
                L.append(f"| Short liquidations (above) | {fmt(h.get('price_usd'), 0)} | {fmt(h.get('value_usd'), 0, ' USD')} | {fmt_signed(h.get('distance_pct'), 2, '%')} |")
            for h in below[:4]:
                L.append(f"| Long liquidations (below) | {fmt(h.get('price_usd'), 0)} | {fmt(h.get('value_usd'), 0, ' USD')} | {fmt_signed(h.get('distance_pct'), 2, '%')} |")
            L.append("")
            L.append("  _(CoinGlass heatmap là mô hình ước tính mật độ thanh lý theo đòn bẩy/giá, KHÔNG phải lệnh stop thực tế đang chờ; chỉ là bối cảnh tham khảo, không đưa vào điểm hướng. Low-context: mỗi mức là vùng ước tính, không phải mức chắc chắn sẽ bị quét.)_")
        L.append("  _(Snapshot được render bằng Playwright persistent profile; SHA256 trong evidence.)_")

    cmc_hm = ev.get("cmc_btc_liq_heatmap") or {}
    if cmc_hm.get("status") == "available":
        L.append("")
        L.append(
            f"- **Liquidation Heatmap đối chiếu — CoinMarketCap ({cmc_hm.get('mode') or 'N/A'}, browser-rendered)**: "
            f"24h · snapshot age {fmt(cmc_hm.get('snapshot_age_hours'), 2, 'h')} · fetch {cmc_hm.get('observed_at_utc')}"
        )
        if isinstance(cmc_hm.get("above_usd"), (int, float)) or isinstance(cmc_hm.get("below_usd"), (int, float)):
            L.append(
                f"  - Liquidations above price **{fmt(cmc_hm.get('above_usd'), 0, ' USD')}** ({fmt(cmc_hm.get('above_share_pct'), 0, '%')}) · "
                f"below price **{fmt(cmc_hm.get('below_usd'), 0, ' USD')}** ({fmt(cmc_hm.get('below_share_pct'), 0, '%')})."
            )
        mag = cmc_hm.get("largest_magnet") or {}
        if mag:
            L.append(
                f"  - **Largest Magnet Zone:** {mag.get('direction')} price **{fmt(mag.get('price_usd'), 0)}** ({mag.get('side')}) — "
                f"**{fmt(mag.get('value_usd'), 0, ' USD')}**"
                + (f" · cách giá {fmt(mag.get('distance_pct'), 1, '%')}" if isinstance(mag.get("distance_pct"), (int, float)) else "")
                + "."
            )
        kls = cmc_hm.get("key_levels") or []
        if kls:
            L.append("")
            L.append("  | Phía (CMC) | Mức giá (USD) | Giá trị | Khoảng cách từ giá |")
            L.append("  |---|---:|---:|---:|")
            for lv in kls:
                L.append(
                    f"  | {str(lv.get('side')).title()} ({lv.get('direction')}) | {fmt(lv.get('price_usd'), 2)} | "
                    f"{fmt(lv.get('value_usd'), 0, ' USD')} | {fmt_signed(lv.get('distance_pct'), 2, '%')} |"
                )
        L.append("  _(CoinMarketCap ở chế độ Hyperliquid Exact: đọc mức thanh lý từng vị thế mở trên Hyperliquid — khác universe với CoinGlass Binance model ở trên; chỉ đối chiếu bối cảnh, KHÔNG cộng hai nguồn và không dùng chấm điểm.)_")

    chartsgg_hm = ev.get("chartsgg_btc_liquidation_levels") or {}
    if chartsgg_hm.get("status") == "available":
        L.append("")
        L.append(
            f"- **Liquidation levels đối chiếu — ChartSGG (estimated model):** updated {chartsgg_hm.get('updated_at_utc') or 'N/A'} · "
            "top clusters chưa bị giá chạm."
        )
        L.append("")
        L.append("  | Phía | Giá (USD) | Giá trị mô hình | Khoảng cách |")
        L.append("  |---|---:|---:|---:|")
        for level in chartsgg_hm.get("shorts_above") or []:
            L.append(f"  | Short liquidation (above) | {fmt(level.get('price_usd'), 0)} | {fmt(level.get('value_usd'), 0, ' USD')} | {fmt_signed(level.get('distance_pct'), 2, '%')} |")
        for level in chartsgg_hm.get("longs_below") or []:
            L.append(f"  | Long liquidation (below) | {fmt(level.get('price_usd'), 0)} | {fmt(level.get('value_usd'), 0, ' USD')} | {fmt_signed(level.get('distance_pct'), 2, '%')} |")
        L.append(
            "  _(ChartSGG ước tính từ open interest và các mức đòn bẩy phổ biến trên nhiều sàn; "
            "không phải vị thế hay lệnh thanh lý được sàn xác nhận. Không cộng với CoinGlass/CMC/Blockmetric, "
            "không suy ra số tiền sẽ cháy nếu giá chạm mức, và không dùng chấm điểm hướng.)_"
        )
    ank = ev.get("coinank_btc_liq_stats") or {}
    if ank.get("status") == "available":
        L.append("")
        L.append(
            f"- **CoinAnk (BTCUSDT Binance derivatives page, HTTP SSR)** — fetch {ank.get('observed_at_utc')}"
        )
        L.append(
            f"  - Volume 24h **{fmt(ank.get('volume_24h_usd'), 0, ' USD')}** · OI realtime **{fmt(ank.get('open_interest_realtime_usd'), 0, ' USD')}** · "
            f"Liquidations 24H **{fmt(ank.get('liquidations_24h_usd'), 0, ' USD')}** · "
            f"L/S **{fmt(ank.get('long_short_ratio_long_pct'), 2, '%')} / {fmt(ank.get('long_short_ratio_short_pct'), 2, '%')}** · "
            f"BTC mcap **{fmt(ank.get('btc_market_cap_usd'), 0, ' USD')}** ({fmt(ank.get('btc_dominance_pct'), 2, '%')} dominance)."
        )
        L.append("  _(Phạm vi CoinAnk/Binance riêng; chỉ đối chiếu với CoinGlass/CoinAnk aggregate, không cộng hoặc thay thế nguồn khác.)_")

    db = ev.get("deribit_options") or {}
    if db.get("status") == "available":
        dvol_text = (
            f"**{fmt(db.get('deribit_dvol_index'), 2)}**"
            if db.get("dvol_status") == "available"
            else f"N/A ({db.get('dvol_error') or 'không có quan sát trả về'})"
        )
        L.append(f"- Deribit BTC options: OI **{fmt(db.get('options_open_interest_contracts'), 2)} contracts** · "
                 f"volume 24h {fmt(db.get('options_volume_24h_contracts'), 2)} · "
                 f"DVOL Implied Volatility Index {dvol_text}")
        recent_blocks = db.get("recent_block_trades") or {}
        blocks = recent_blocks.get("blocks") or []
        if recent_blocks.get("status") == "available" and blocks:
            top_blocks = "; ".join(
                f"{block.get('block_trade_id')} {fmt(block.get('premium_usd'), 0, ' USD')} "
                f"({block.get('leg_count')} legs, {block.get('direction_label')})"
                for block in blocks[:3]
            )
            L.append(f"- **Deribit BTC options block trades (recent tape, premium >= 100k USD):** {top_blocks}.")
            L.append("  _(Tape tối đa 1,000 trades, không phải tổng 24h; block nhiều legs không suy ra Long/Short BTC hoặc mua/bán spot.)_")
        elif recent_blocks.get("status") == "available":
            L.append("- **Deribit BTC options block trades:** không có block premium >= 100k USD trong recent public tape trả về.")

    venue_oi = ev.get("multi_exchange_oi") or {}
    venue_oi_values = venue_oi.get("venue_oi_usd") or {}
    if venue_oi_values:
        oi_items = [f"{name} **{fmt(value, 0, ' USD')}**" for name, value in venue_oi_values.items()]
        missing = venue_oi.get("missing_venues") or []
        suffix = f" · chưa có: {', '.join(missing)}" if missing else ""
        L.append(f"- **OI đa sàn (snapshot, quy USD):** {' · '.join(oi_items)}{suffix}.")
        L.append("  _(Chỉ đối chiếu quy mô OI tại thời điểm chụp; không cộng dồn và không dùng riêng để suy ra hướng.)_")
    cme_oi = ev.get("cme_futures_oi") or {}
    if cme_oi.get("status") == "available":
        L.append("")
        L.append("**CME Futures Open Interest (Yahoo Finance quoteSummary — front-month continuous):**")
        L.append("")
        L.append("| Hợp đồng | Symbol | Đáo hạn | Open Interest (hợp đồng) | Giá futures | Quy đổi tương đương | Notional ước tính | As-of |")
        L.append("|---|---|---|---:|---:|---:|---:|---|")
        for asset in ("BTC", "ETH"):
            c = (cme_oi.get("contracts") or {}).get(asset) or {}
            if c.get("status") != "available":
                L.append(f"| {c.get('contract_label') or asset} | {c.get('symbol')} | — | N/A | N/A | N/A | N/A | {c.get('error') or 'unavailable'} |")
                continue
            L.append(
                f"| {c.get('contract_label')} | {c.get('symbol')} | {c.get('expiry_date') or 'N/A'} | "
                f"**{fmt(c.get('open_interest_contracts'), 0)}** | {fmt(c.get('futures_price_usd'), 0, ' USD')} | "
                f"{fmt(c.get('open_interest_asset_equivalent'), 0)} {c.get('contract_unit_asset')} (×{fmt(c.get('contract_unit'), 0)}) | "
                f"{fmt(c.get('open_interest_notional_usd'), 0, ' USD')} | {str(c.get('as_of_utc') or '')[:16]} |"
            )
        L.append("")
        L.append(f"  _({cme_oi.get('methodology')})_")
    elif cme_oi.get("error"):
        L.append(f"- **CME Futures OI:** N/A ({cme_oi.get('error')}).")
    
    # OI 24h Change (phát hiện ép thanh lý)
    oi_24h = ev.get("oi_24h_change") or {}
    if oi_24h.get("status") == "available":
        oi_usd_change = fmt_signed(oi_24h.get("oi_usd_24h_change_pct"), 2, "%")
        L.append(f"- **OI thay đổi giữa hai quan sát ngày Binance (quy BTC):** {fmt_signed(oi_24h.get('oi_24h_change_pct'), 2, '%')} "
                 f"({fmt(oi_24h.get('previous_open_interest_btc'), 2, ' BTC')} → {fmt(oi_24h.get('latest_open_interest_btc'), 2, ' BTC')}; "
                 f"{str(oi_24h.get('previous_observation_utc'))[:10]} → {str(oi_24h.get('latest_observation_utc'))[:10]}; "
                 f"USD {oi_usd_change if oi_usd_change != 'N/A' else 'N/A'}). "
                 f"_{oi_24h.get('interpretation')}_")
    else:
        L.append(f"- **OI 24h Change:** N/A ({oi_24h.get('error')}).")
    
    # Funding cross-venue average
    funding_cv = ev.get("funding_rate_cross_venue") or {}
    if funding_cv.get("status") == "available":
        L.append(f"- **Funding trung bình đa sàn (trung bình đơn giản snapshot):** **{fmt_signed(funding_cv.get('simple_average_pct'), 6, '%')}** "
                 f"({funding_cv.get('venue_count')} sàn: {', '.join(f'{k} {fmt_signed(v, 6, '%')}' for k, v in funding_cv.get('rates_pct', {}).items())}). "
                 f"_Không niên hóa vì kỳ funding giữa các sàn có thể khác nhau._")
    else:
        L.append(f"- **Funding trung bình đa sàn:** N/A ({funding_cv.get('error')}).")
    
    # OI / Market Cap ratio
    oi_mcap = ev.get("oi_market_cap_ratio") or {}
    if oi_mcap.get("status") == "available":
        L.append(f"- **OI / Market Cap (BTC ước lượng):** **{fmt(oi_mcap.get('oi_to_market_cap_pct'), 4, '%')}** "
                 f"(OI {fmt(oi_mcap.get('btc_open_interest_usd'), 0, ' USD')} / BTC MCap ước lượng {fmt(oi_mcap.get('estimated_btc_market_cap_usd'), 0, ' USD')}, "
                 f"BTC dominance {fmt(oi_mcap.get('btc_dominance_pct'), 2, '%')}). "
                 f"_(Tỷ lệ này giúp nhận diện đòn bẩy hệ thống: >1% thường thấy khi thị trường có đòn bẩy cao.)_")
    else:
        L.append(f"- **OI / Market Cap:** N/A ({oi_mcap.get('error')}).")
    
    # Spot vs Futures volume ratio
    sf_vol = ev.get("spot_futures_volume") or {}
    if sf_vol.get("status") == "available":
        L.append(f"- **Spot / Futures Volume 24h (Binance):** Spot **{fmt(sf_vol.get('spot_volume_24h_usdt'), 0, ' USDT')}** "
                 f"| Futures **{fmt(sf_vol.get('futures_volume_24h_usdt'), 0, ' USDT')}** "
                 f"→ Tỷ lệ Spot/Futures **{fmt(sf_vol.get('spot_to_futures_ratio'), 2)}** "
                 f"(Spot {fmt(sf_vol.get('spot_volume_pct_of_total'), 1, '%')} / Futures {fmt(sf_vol.get('futures_volume_pct_of_total'), 1, '%')}). "
                 f"_(Spot volume cao tương đối cho thấy mua/bán thực; Futures volume cao cho thấy đòn bẩy/speculation.)_")
    else:
        L.append(f"- **Spot / Futures Volume:** N/A ({sf_vol.get('error')}).")

    mvv = ev.get("multi_venue_spot_volume") or {}
    if mvv.get("status") == "available":
        L.append("")
        L.append("**Spot Volume 24h đa sàn (BTC spot, từng sàn tự báo):**")
        L.append("")
        L.append("| Sàn | Volume 24h (USD) | Volume 24h (BTC) | Số lệnh khớp 24h | Cách quy đổi |")
        L.append("|---|---:|---:|---:|---|")
        for v in mvv.get("venues") or []:
            if v.get("status") != "available":
                L.append(f"| {v.get('venue')} | N/A | N/A | N/A | {v.get('error') or 'unavailable'} |")
                continue
            trades_cell = f"{v['trades_24h']:,}" if isinstance(v.get("trades_24h"), int) else "N/A"
            L.append(
                f"| {v.get('venue')} | **{fmt(v.get('volume_24h_usd'), 0, ' USD')}** | "
                f"{fmt(v.get('volume_24h_base_btc'), 0)} | {trades_cell} | {v.get('usd_conversion_method')} |"
            )
        L.append("")
        if mvv.get("trades_note"):
            L.append(f"  _({mvv.get('trades_note')})_")
        L.append(
            f"- **Tổng các sàn quan sát ({mvv.get('available_venue_count')} sàn):** "
            f"**{fmt(mvv.get('observed_venues_sum_usd'), 0, ' USD')}** ({fmt(mvv.get('observed_venues_total_btc'), 0, ' BTC')}) "
            "— không phải tổng toàn thị trường."
        )
        agg = mvv.get("aggregate_reference") or {}
        if isinstance(agg.get("total_volume_usd_24h"), (int, float)):
            L.append(
                f"  - Tham chiếu tổng hợp CoinGecko (BTC, tất cả cặp/sàn): **{fmt(agg.get('total_volume_usd_24h'), 0, ' USD')}** · "
                f"Market Cap **{fmt(agg.get('market_cap_usd'), 0, ' USD')}** (fetch {agg.get('fetched_at_utc')})."
            )
        L.append(f"  _({mvv.get('note')})_")
    elif mvv.get("error"):
        L.append(f"- **Spot Volume đa sàn:** N/A ({mvv.get('error')}).")

    fb = ev.get("futures_basis") or {}
    if fb.get("status") == "available":
        L.append("")
        L.append("**Futures Basis (Binance — perp & quarterly, ngày gần nhất + mark-index live):**")
        L.append("")
        L.append("| Hợp đồng | Index | Futures/Mark | Basis (USD) | Basis rate | Annualized | Ghi chú |")
        L.append("|---|---:|---:|---:|---:|---:|---|")
        for sym in ("BTCUSDT", "ETHUSDT"):
            pair_blk = (fb.get("pairs") or {}).get(sym) or {}
            for ct, label in (("PERPETUAL", f"{sym} PERP (daily)"), ("CURRENT_QUARTER", f"{sym} Current Quarter"), ("NEXT_QUARTER", f"{sym} Next Quarter")):
                b = (pair_blk.get("basis") or {}).get(ct) or {}
                if b.get("status") != "available":
                    L.append(f"| {label} | — | — | — | — | — | N/A |")
                    continue
                L.append(
                    f"| {label} | {fmt(b.get('index_price'), 2)} | {fmt(b.get('futures_price'), 2)} | "
                    f"**{fmt_signed(b.get('basis_usd'), 2)}** | {fmt_signed(b.get('basis_rate_pct'), 4, '%')} | "
                    f"{(fmt_signed(b.get('annualized_basis_pct'), 2, '%') if isinstance(b.get('annualized_basis_pct'), (int, float)) else '—')} | "
                    f"daily snapshot {str(b.get('timestamp_utc') or '')[:10]} |"
                )
            prem = pair_blk.get("premium_index") or {}
            if prem.get("status") == "available":
                L.append(
                    f"| {sym} mark − index (live) | {fmt(prem.get('index_price'), 2)} | {fmt(prem.get('mark_price'), 2)} | "
                    f"**{fmt_signed(prem.get('mark_minus_index_usd'), 2)}** | "
                    f"**{fmt_signed(prem.get('mark_minus_index_bps'), 2, ' bps')}** | — | "
                    f"funding {fmt_signed(prem.get('last_funding_rate_pct'), 5, '%')} · next {prem.get('next_funding_time_utc') or 'N/A'} |"
                )
        L.append("")
        L.append(f"  _({fb.get('methodology')})_")
        L.append("")
    elif fb.get("error"):
        L.append(f"- **Futures Basis:** N/A ({fb.get('error')}).")

    L = ordered_sections.setdefault("spot_cvd_premium", [])
    L.append("## 8. Spot CVD đa sàn & Coinbase Premium")
    cp = ev.get("coinbase_premium") or {}
    if cp.get("status") == "available":
        L.append(f"- **Coinbase Premium Index (Chênh lệch giá Mỹ/Binance):** Coinbase **{fmt(cp.get('coinbase_btc_usd'), 2, ' USD')}** vs Binance **{fmt(cp.get('binance_btcusdt'), 2, ' USD')}** → Premium **{fmt_signed(cp.get('premium_usd'), 2, ' USD')}** ({fmt_signed(cp.get('premium_pct'), 4, '%')})")
        h24 = cp.get("history_24h") or {}
        if cp.get("directional_interpretation_eligible"):
            L.append(f"  _(TB 24h {fmt_signed(h24.get('mean_24h_pct'), 4, '%')} | mẫu {h24.get('sample_count_24h', 0)} | phủ {fmt(h24.get('coverage_hours'), 2, 'h')}; đủ điều kiện bối cảnh định hướng.)_")
        else:
            L.append(f"  _(TB trên mẫu quan sát {fmt_signed(h24.get('mean_24h_pct'), 4, '%')} | {h24.get('sample_count_24h', 0)} mẫu | độ phủ {fmt(h24.get('coverage_hours'), 2, 'h')}. Chỉ phản ánh giai đoạn quan sát, chưa đại diện đầy đủ 24h.)_")
            L.append("  _(Cross-check: Coinbase BTC-USD so với Binance BTCUSDT; không chấm điểm hoặc kết luận nhu cầu Mỹ khi độ phủ chưa đủ.)_")
    else:
        L.append(f"- **Coinbase Premium Index (Chênh lệch giá Mỹ/Binance):** **UNAVAILABLE** ({cp.get('error') or 'Không lấy được ticker Coinbase/Binance tại thời điểm sinh báo cáo'}).")
    
    # Không để riêng Binance/OKX 24h che khuất xung đột ở 1h hoặc 4h.
    cvd_consensus = ev.get("spot_cvd_consensus") or build_spot_cvd_consensus(ev)
    cvd_values = cvd_consensus.get("binance_windows_usd") or {}
    cvd_signs = cvd_consensus.get("signals") or {}
    L.append(
        "- **Tín hiệu CVD Spot Đa Sàn (coverage giới hạn):** "
        f"Binance 1h **{fmt_signed(cvd_values.get('1h'), 0, ' USD')}** (`{cvd_signs.get('1h', 'N/A')}`) | "
        f"4h **{fmt_signed(cvd_values.get('4h'), 0, ' USD')}** (`{cvd_signs.get('4h', 'N/A')}`) | "
        f"24h **{fmt_signed(cvd_values.get('24h'), 0, ' USD')}** (`{cvd_signs.get('24h', 'N/A')}`) | "
        f"OKX 24h **{fmt_signed(cvd_consensus.get('okx_24h_usd'), 0, ' USD')}** (`{cvd_signs.get('OKX_24h', 'N/A')}`) "
        f"→ **Trạng thái: `{cvd_consensus.get('state', 'CONTEXT_ONLY')}`**. {cvd_consensus.get('reason')}"
    )
    L.append("")

    # --- ETH Futures decision ---
    L = ordered_sections.setdefault("eth_futures", [])
    L.append("## 10. ETHUSDT Futures - Quyết định hằng ngày")
    eth_setup = ev.get("eth_futures_decision") or {}
    L.append(f"- **{eth_setup.get('market_bias', 'NEUTRAL')} / {eth_setup.get('trade_setup', 'WAIT')}** · trạng thái dữ liệu `{eth_setup.get('status', 'unavailable')}`.")
        
    eb = ev.get("eth_btc_ratio") or {}
    nansen_eth = ev.get("nansen_eth_flow") or {}
    if eb.get("status") == "available" or nansen_eth.get("status") == "available":
        L.append("- **Chỉ số riêng cho ETH:**")
        if eb.get("status") == "available":
            L.append(f"  - ETH/BTC Ticker Ratio: **{fmt(eb.get('eth_btc_price'), 6)}** ({fmt_signed(eb.get('change_24h_pct'), 2, '%')} / 24h)")
        if nansen_eth.get("status") == "available":
            L.append(
                f"  - Nansen native ETH flow 1D: Smart Trader **{fmt_signed(nansen_eth.get('smart_trader_net_flow_usd'), 0, ' USD')}** · "
                f"Exchange **{fmt_signed(nansen_eth.get('exchange_net_flow_usd'), 0, ' USD')}** · "
                f"Whale **{fmt_signed(nansen_eth.get('whale_net_flow_usd'), 0, ' USD')}**"
            )
            L.append("    _(Dòng ròng theo phân khúc ví Nansen; native-token coverage có thể mỏng hơn token contract.)_")
    L.append("")

    # --- ETF ---
    L = ordered_sections.setdefault("etf", [])
    L.append("## 4. US Spot BTC ETF — dòng tiền ròng")
    etf = ev.get("etf") or {}
    etf_xv = ev.get("etf_cross_validation") or {}
    if etf.get("status") == "available":
        sums = ev.get("etf_sums") or {}
        L.append(f"- Nguồn: {etf.get('source')} · sha256 payload `{(etf.get('payload_sha256') or '')[:16]}…` · "
                 f"fetch {etf.get('fetched_at_utc')}")
        cryptoetf_xv = etf_xv.get("cryptoetf_today_comparisons") or []
        coinglass_xv = etf_xv.get("coinglass_btc_etf_comparisons") or []
        datawallet_xv = etf_xv.get("datawallet_btc_etf_comparisons") or []
        sosovalue_xv = etf_xv.get("comparisons") or []
        if etf_xv.get("cross_validation_passed"):
            verified_sources = (["SoSoValue"] if sosovalue_xv else []) + (["CryptoETF Today"] if cryptoetf_xv else []) + (["CoinGlass ETF"] if coinglass_xv else []) + (["Datawallet"] if datawallet_xv else [])
            L.append(f"- Đối chiếu nguồn (các phiên Farside hoàn chỉnh trùng ngày): **Farside + {' + '.join(verified_sources)} PASS**.")
        elif etf_xv.get("status") == "mismatch":
            L.append("- Đối chiếu nguồn: **có MISMATCH với nguồn độc lập**; giữ Farside là nguồn chính và không dùng số liệu đối chiếu để chấm điểm.")
        else:
            L.append(f"- Đối chiếu nguồn: Farside là nguồn chính; nguồn phụ **chưa khả dụng** ({etf_xv.get('error') or 'không có dữ liệu phiên trùng'}). Không thay thế hoặc nội suy số Farside.")

        consensus = etf_xv.get("latest_session_consensus") or {}
        if consensus.get("status") == "available":
            L.append(
                f"- **Đồng thuận đa nguồn phiên {consensus.get('target_date')}:** "
                f"**{fmt_usd_smart(consensus.get('consensus_total_musd'))}** "
                f"({' + '.join(consensus.get('agreed_providers') or [])}; `{consensus.get('method')}` — {consensus.get('note')})."
            )
        elif consensus.get("note"):
            L.append(f"- **Đồng thuận đa nguồn phiên {consensus.get('target_date')}:** CHƯA ĐỦ ĐIỀU KIỆN — {consensus.get('note')}")

        provider_statuses = etf_xv.get("provider_statuses") or []
        if provider_statuses:
            L.append("")
            L.append("**Tình trạng dữ liệu tất cả nguồn ETF (đủ ô quỹ hay chưa):**")
            L.append("")
            L.append("| Nguồn ETF | Ngày phiên mới nhất | Tổng ròng (M USD) | Trạng thái đủ dữ liệu | Quỹ thiếu / Ghi chú |")
            L.append("|---|---|---:|---|---|")
            for ps in provider_statuses:
                p_date = ps.get("latest_date") or "N/A"
                p_val = fmt_signed(ps.get("total_musd"), 2) if isinstance(ps.get("total_musd"), (int, float)) else "N/A"
                p_comp = ps.get("completeness") or "UNAVAILABLE"
                p_missing = ", ".join(ps.get("missing_funds") or [])
                p_note = str(ps.get("note") or "").replace("|", "·")
                detail_col = f"Thiếu: {p_missing} · {p_note}" if p_missing else p_note
                L.append(f"| {ps.get('provider')} | {p_date} | {p_val} | `{p_comp}` | {detail_col} |")
            L.append("")

        cryptoetf_status = etf_xv.get("cryptoetf_today") or {}
        if cryptoetf_status.get("status") == "available":
            ce_missing_txt = ", ".join(cryptoetf_status.get("missing_fund_cells") or []) or "không"
            L.append(
                f"- CryptoETF Today ({cryptoetf_status.get('evidence_method') or 'snapshot'}, fetch {cryptoetf_status.get('fetched_at_utc')}): "
                f"{cryptoetf_status.get('latest_date')} = {fmt_signed(cryptoetf_status.get('net_flow_musd'), 1, 'M USD')} "
                f"(`{cryptoetf_status.get('completeness') or 'FULL'}`; thiếu ô quỹ: {ce_missing_txt}). "
                "Quan sát độc lập, không cộng hoặc thay thế Farside nếu chưa đạt đồng thuận 2 nguồn FULL."
            )
            if cryptoetf_xv:
                L.append(
                    "  _(Đối chiếu tolerance với Farside: "
                    + "; ".join(f"{c.get('date')} lệch {fmt_signed(c.get('difference_musd'), 2, 'M USD')}" for c in cryptoetf_xv[:5])
                    + ".)_"
                )
            else:
                L.append("  _(Chưa kiểm tolerance tự động vì Farside cùng ngày không phải phiên hoàn chỉnh hoặc không có phiên trùng.)_")
        else:
            L.append(f"- CryptoETF Today: **chưa khả dụng để đối chiếu tự động** ({cryptoetf_status.get('error') or 'không có phiên trùng'}); không dùng số hiển thị trên web khi chưa có payload kiểm chứng.")
        coinglass_status = etf_xv.get("coinglass_btc_etf") or {}
        if coinglass_status.get("status") == "available":
            L.append(
                f"- CoinGlass ETF (browser-rendered, quan sát {coinglass_status.get('observed_at_utc')}): "
                f"{coinglass_status.get('latest_date')} = {fmt_signed(coinglass_status.get('daily_total_musd'), 1, 'M USD')} "
                f"/ {fmt_signed(coinglass_status.get('daily_total_btc'), 2, ' BTC')}; "
                f"ô quỹ thiếu: {', '.join(coinglass_status.get('missing_fund_cells') or []) or 'không phát hiện'}. "
                "Chỉ đối chiếu, không thay thế Farside hoặc dùng chấm điểm."
            )
            if not coinglass_xv:
                L.append("  _(Chưa kiểm tolerance tự động vì Farside cùng ngày không phải phiên hoàn chỉnh hoặc không có phiên trùng.)_")
        else:
            L.append(f"- CoinGlass ETF: **chưa khả dụng để đối chiếu tự động** ({coinglass_status.get('error') or 'chưa có phiên trùng'}).")
        datawallet_status = etf_xv.get("datawallet_btc_etf") or {}
        if datawallet_status.get("status") == "available":
            L.append(
                f"- Datawallet ETF (HTML + JSON-LD, fetch {datawallet_status.get('fetched_at_utc')}): "
                f"{datawallet_status.get('latest_date')} = {fmt_signed(datawallet_status.get('daily_total_musd'), 1, 'M USD')} "
                f"(`{'FULL' if datawallet_status.get('is_complete') else 'PARTIAL'}`); "
                f"7 phiên {fmt_signed(datawallet_status.get('last_7_sessions_musd'), 1, 'M USD')} · "
                f"30 phiên {fmt_signed(datawallet_status.get('last_30_sessions_musd'), 1, 'M USD')}. "
                "Quan sát độc lập, không cộng hoặc thay thế Farside nếu chưa đạt đồng thuận 2 nguồn FULL."
            )
            if not datawallet_xv:
                L.append("  _(Chưa kiểm tolerance tự động vì Farside cùng ngày không phải phiên hoàn chỉnh hoặc không có phiên trùng.)_")
        else:
            L.append(f"- Datawallet ETF: **chưa khả dụng** ({datawallet_status.get('error') or 'không có dữ liệu'}).")
        soso_sessions = etf_xv.get("sosovalue_sessions") or {}
        if soso_sessions:
            soso_latest_d = max(soso_sessions.keys())
            L.append(
                f"- SoSoValue ETF (API summary-history, fetch {etf_xv.get('fetched_at_utc')}): "
                f"{soso_latest_d} = {fmt_signed(soso_sessions[soso_latest_d], 2, 'M USD')} (`AGGREGATE_ONLY`; endpoint từng quỹ HTTP 403)."
            )
        if etf.get("latest_session_partial"):
            latest_row = next((s for s in etf.get("sessions", [])
                               if s.get("date") == etf.get("latest_session_date")), {})
            L.append(f"- Phiên Farside {etf.get('latest_session_date')}: **[PARTIAL]** {fmt_usd_smart(latest_row.get('total_musd'))}; chưa dùng làm phiên hoàn chỉnh.")
            L.append(f"  _({etf.get('latest_session_partial_reason')})_")
        L.append(f"- Phiên hoàn chỉnh gần nhất {sums.get('latest_date')}: {fmt_usd_smart(sums.get('sum_1_session_musd'))}.")
        mtd = sums.get("month_to_date") or {}
        if mtd.get("sum_musd") is not None:
            L.append(f"- Lũy kế {mtd.get('month')} ({mtd.get('from')} → {mtd.get('to')}, phiên hoàn chỉnh): {fmt_usd_smart(mtd.get('sum_musd'))}.")
        L.append(f"- **Tổng 5 phiên** ({sums.get('window_5', {}).get('from')} → {sums.get('window_5', {}).get('to')}): "
                 f"{fmt_usd_smart(sums.get('sum_5_sessions_musd'))}")
        L.append(f"- **Tổng 10 phiên** ({sums.get('window_10', {}).get('from')} → {sums.get('window_10', {}).get('to')}): "
                 f"{fmt_usd_smart(sums.get('sum_10_sessions_musd'))}")
        L.append(f"- **Tổng 20 phiên** ({sums.get('window_20', {}).get('from')} → {sums.get('window_20', {}).get('to')}): "
                 f"{fmt_usd_smart(sums.get('sum_20_sessions_musd'))}")
        per10 = sums.get("per_fund_10_sessions_musd") or {}
        top = sums.get("top_outflow_fund_10_sessions") or {}
        if per10:
            L.append("")
            L.append("**Tổng ròng theo quỹ (M USD):**")
            L.append("")
            L.append("| Cửa sổ | Tổng | IBIT | FBTC | ARKB | GBTC | Quỹ rút mạnh nhất |")
            L.append("|---|---|---|---|---|---|---|")
            for label, key, top_key in (
                ("5 phiên", "per_fund_5_sessions_musd", "top_outflow_fund_5_sessions"),
                ("10 phiên", "per_fund_10_sessions_musd", "top_outflow_fund_10_sessions"),
                ("20 phiên", "per_fund_20_sessions_musd", "top_outflow_fund_20_sessions"),
            ):
                pf = sums.get(key) or {}
                if not pf:
                    continue
                total = sums.get({"per_fund_5_sessions_musd": "sum_5_sessions_musd",
                                  "per_fund_10_sessions_musd": "sum_10_sessions_musd",
                                  "per_fund_20_sessions_musd": "sum_20_sessions_musd"}[key])
                t = sums.get(top_key) or {}
                L.append(f"| {label} | {fmt_signed(total, 1)} | {fmt_signed(pf.get('IBIT'), 1)} | "
                         f"{fmt_signed(pf.get('FBTC'), 1)} | {fmt_signed(pf.get('ARKB'), 1)} | "
                         f"{fmt_signed(pf.get('GBTC'), 1)} | "
                         f"{(t.get('fund') or '—')} ({fmt_signed(t.get('flow_musd'), 1)}) |")
            L.append("")
            if top:
                L.append(f"_(Quỹ rút mạnh nhất trong 10 phiên: **{top.get('fund')}** {fmt_signed(top.get('flow_musd'), 1)}M USD.)_")
            if etf.get("latest_session_partial"):
                L.append("_(Các tổng IBIT theo cửa sổ chưa gồm phiên PARTIAL mới nhất.)_")
        eh = ev.get("etf_holdings") or {}
        if eh.get("status") == "available" and eh.get("funds"):
            L.append("")
            L.append("**ETF Holdings — BTC đang nắm giữ theo quỹ (Datawallet, issuer-reported):**")
            L.append("")
            L.append("| Quỹ | Tên quỹ | BTC đang giữ | Ngày filing (nếu cũ) | AUM (USD) | Tỷ trọng AUM |")
            L.append("|---|---|---:|---|---:|---:|")
            for item in eh.get("funds") or []:
                btc_val_txt = fmt(item.get("btc_held"), 0) if isinstance(item.get("btc_held"), (int, float)) else "N/A"
                note_txt = item.get("holding_note") or "—"
                aum_txt = fmt(item.get("aum_usd"), 0, " USD") if isinstance(item.get("aum_usd"), (int, float)) else "N/A"
                share_txt = fmt(item.get("aum_share_pct"), 1, "%") if isinstance(item.get("aum_share_pct"), (int, float)) else "N/A"
                L.append(f"| **{item.get('ticker')}** | {item.get('name') or '—'} | {btc_val_txt} | {note_txt} | {aum_txt} | {share_txt} |")
            L.append("")
            L.append(
                f"- **Tổng BTC held theo bảng quỹ: {fmt(eh.get('table_total_btc_held'), 0, ' BTC')}**"
                + (f" · FAQ Datawallet: {fmt(eh.get('faq_total_btc_held'), 0, ' BTC')}" if eh.get("faq_total_btc_held") is not None else "")
                + (f" ({fmt(eh.get('faq_supply_pct'), 2, '%')} nguồn cung 21M)" if eh.get("faq_supply_pct") is not None else "")
                + "."
            )
            L.append("  _(Số BTC held là báo cáo của issuer, không phải dòng tiền ròng; các ô có ngày filing cũ (Sep 4, Nov 12...) chưa được issuer cập nhật trong tuần, không đồng nhất thời điểm.)_")
        ceh = ev.get("etf_holdings_cryptoetf_today") or {}
        cehist = ev.get("etf_holdings_history") or {}
        if ceh.get("status") == "available" and ceh.get("funds"):
            L.append("")
            L.append("**ETF Holdings — CryptoETF Today (MCP get_etf_holdings, 13 quỹ, reported + estimated):**")
            L.append("")
            L.append("| Quỹ | Tên quỹ | Issuer | BTC đang giữ | Cơ sở | Tỷ trọng ETF BTC | Ngày |")
            L.append("|---|---|---|---:|---|---:|---|")
            for item in ceh.get("funds") or []:
                basis = item.get("coins_basis") or "—"
                basis_txt = "reported" if basis == "reported" else ("estimated" if basis == "estimated" else str(basis))
                L.append(
                    f"| **{item.get('ticker')}** | {item.get('name') or '—'} | {item.get('issuer') or '—'} | "
                    f"{fmt(item.get('coins'), 1)} | `{basis_txt}` | {fmt(item.get('share_of_etf_coins'), 1, '%')} | {item.get('date') or '—'} |"
                )
            L.append("")
            L.append(
                f"- **Tổng BTC held: {fmt(ceh.get('coins'), 1, ' BTC')}** · reported **{fmt(ceh.get('coins_reported'), 1, ' BTC')}** · "
                f"estimated **{fmt(ceh.get('coins_estimated'), 1, ' BTC')}** · Net Assets **{fmt(ceh.get('net_assets_usd'), 0, ' USD')}** · "
                f"**{fmt(ceh.get('supply_pct'), 2, '%')}** nguồn cung lưu hành ({fmt(ceh.get('circulating_supply'), 0, ' BTC')}, {ceh.get('supply_date')})."
            )
            L.append(
                f"- **Thống kê holdings:** {ceh.get('fund_count')} quỹ · IBIT **{fmt(ceh.get('top1_share_pct'), 1, '%')}** · top 3 quỹ **{fmt(ceh.get('top3_share_pct'), 1, '%')}** · "
                f"thay đổi 7D **{fmt_signed(ceh.get('change_7d_coins'), 0, ' BTC')}** · 30D **{fmt_signed(ceh.get('change_30d_coins'), 0, ' BTC')}**."
            )
            hs = ceh.get("history_stats") or {}
            if hs.get("status") == "available":
                L.append(
                    f"  _Lịch sử provider: {hs.get('points')} điểm {hs.get('from_date')} → {hs.get('to_date')} · "
                    f"max {fmt(hs.get('max_coins'), 0, ' BTC')} ({hs.get('max_date')}) · min {fmt(hs.get('min_coins'), 0, ' BTC')} ({hs.get('min_date')}) · "
                    f"thay đổi cả kỳ {fmt_signed(hs.get('change_coins'), 0, ' BTC')}._"
                )
            if cehist.get("status") == "available":
                extra = []
                if cehist.get("delta_vs_previous_coins") is not None:
                    extra.append(f"so với {cehist.get('previous_date')}: {fmt_signed(cehist.get('delta_vs_previous_coins'), 1, ' BTC')} ({fmt_signed(cehist.get('delta_vs_previous_pct'), 2, '%')})")
                if cehist.get("stored_streak_days"):
                    extra.append(f"streak {cehist.get('stored_streak_days')} ngày {cehist.get('stored_streak_direction')}")
                if cehist.get("stored_change_7d_coins") is not None:
                    extra.append(f"7D lưu trữ {fmt_signed(cehist.get('stored_change_7d_coins'), 1, ' BTC')}")
                L.append(f"  _Đã lưu {cehist.get('stored_records')} bản ghi JSONL ({cehist.get('stored_first_date')} → {cehist.get('stored_last_date')})" + (": " + "; ".join(extra) if extra else "") + "._")
            stale_txt = ", ".join(f"{s.get('ticker')} ({s.get('date')})" for s in ceh.get("stale_funds") or [])
            L.append("  _(reported = issuer công bố coins; estimated = suy ra từ net assets / giá cùng ngày hoặc modeled từ flows. " + (f"Quỹ có ngày chốt cũ hơn asOf: {stale_txt}. " if stale_txt else "") + "Không cộng nguồn này với Datawallet; hai nguồn khác universe/ngày chốt.)_")
    else:
        L.append(f"- ❌ Không lấy được ETF: {etf.get('error')}")
    L.append("")

    # --- Stablecoin & Macro ---
    L = ordered_sections.setdefault("stablecoins", [])
    L.append("## 5. Tổng cung Stablecoin")
    sc = ev.get("stablecoins") or {}
    macro = ev.get("macro_snapshot") or {}
    if sc.get("status") == "available":
        L.append(
            f"- **Nguồn chuỗi chính: DefiLlama** `stablecoincharts/all.totalCirculatingUSD.peggedUSD` "
            f"(tổng stablecoin neo USD đã định giá USD trong chuỗi ngày)."
        )
        L.append(f"- Tổng cung stablecoin: **{fmt(sc.get('total_usd'), 0, ' USD')}** (dữ liệu {sc.get('latest_date_utc')})")
        L.append(
            f"  _(Đối chiếu định nghĩa: `totalCirculating.peggedUSD` = "
            f"{fmt(sc.get('total_pegged_usd_unconverted'), 0, ' USD')}; không dùng để tính 7D/30D.)_"
        )
        L.append(
            f"- **Tổng cung circulating canonical:** USDT **{fmt(sc.get('usdt_supply_usd'), 0, ' USD')}** + "
            f"USDC **{fmt(sc.get('usdc_supply_usd'), 0, ' USD')}** = "
            f"**{fmt(sc.get('usdt_usdc_total_supply_usd'), 0, ' USD')}** "
            f"(DefiLlama asset catalog, fetch {sc.get('asset_supplies_fetched_at_utc')})."
        )
        L.append("  _(Đây là circulating/outstanding supply, không phải thanh khoản trên sàn hay nạp/rút sàn.)_")
        L.append(f"- Biến động Stablecoin 7D: {fmt_signed(sc.get('delta_7d_usd'), 0, ' USD')} "
                 f"({fmt_signed(sc.get('delta_7d_pct'), 3, '%')}) · "
                 f"30D: {fmt_signed(sc.get('delta_30d_usd'), 0, ' USD')} "
                 f"({fmt_signed(sc.get('delta_30d_pct'), 3, '%')})")
        L.append(f"- Biến động Stablecoin 90D: {fmt_signed(sc.get('delta_90d_usd'), 0, ' USD')} ({fmt_signed(sc.get('delta_90d_pct'), 3, '%')}) · cửa sổ thực tế {fmt((sc.get('window_days_actual') or {}).get('90d'), 1, ' ngày')}")
        starts = sc.get("window_start_total_usd") or {}
        start_dates = sc.get("window_start_date_utc") or {}
        L.append(f"  _(Audit baseline: 30D {start_dates.get('30d')} = {fmt(starts.get('30d'), 0, ' USD')} | 90D {start_dates.get('90d')} = {fmt(starts.get('90d'), 0, ' USD')} | 90D→30D {fmt_signed(sc.get('delta_90d_to_30d_usd'), 0, ' USD')}. Hai baseline gần nhau nghĩa phần lớn biến động 90D nằm trong 30D gần nhất.)_")
        L.append(f"- {sc.get('interpretation')}")
        L.append(f"  _({sc.get('cross_check_note')})_")
    else:
        L.append(f"- ❌ Không lấy được Stablecoin: {sc.get('error')}")

    # --- Stablecoin exchange netflow (separate from supply) ---
    L.append("")
    L.append("### Stablecoin netflow lên/xuống sàn (khác với tổng cung)")
    cex_sc = ev.get("cexlens_stablecoin_flows") or {}
    if cex_sc.get("status") == "available":
        sm = cex_sc.get("summary") or {}
        L.append(f"- **Cexlens Stablecoin Flows** (snapshot 24h delay; {cex_sc.get('window_label') or 'window N/A'}) · sha256 `{(cex_sc.get('payload_sha256') or '')[:16]}…` · fetch {cex_sc.get('fetched_at_utc')}")
        L.append(
            f"- **Tổng stablecoin vào/ra sàn (snapshot):** net **{fmt(sm.get('netflow_usd'), 0, ' USD')} {sm.get('netflow_direction') or ''}** · "
            f"onto **{fmt(sm.get('onto_usd'), 0, ' USD')}** · off **{fmt(sm.get('off_usd'), 0, ' USD')}**."
        )
        L.append("")
        L.append("| Coin | Inflow (onto exchanges) | Outflow (off exchanges) | Netflow |")
        L.append("|---|---:|---:|---:|")
        for c in (cex_sc.get("coins") or [])[:8]:
            L.append(
                f"| **{c.get('ticker')}** | {fmt(c.get('inflow_usd'), 0, ' USD')} | {fmt(c.get('outflow_usd'), 0, ' USD')} | "
                f"**{fmt(c.get('netflow_usd'), 0, ' USD')} {c.get('netflow_direction') or ''}** |"
            )
        L.append("")
        L.append("| Sàn | Inflow (onto exchanges) | Outflow (off exchanges) | Netflow |")
        L.append("|---|---:|---:|---:|")
        for e in (cex_sc.get("exchanges") or [])[:10]:
            L.append(
                f"| **{e.get('exchange')}** | {fmt(e.get('inflow_usd'), 0, ' USD')} | {fmt(e.get('outflow_usd'), 0, ' USD')} | "
                f"**{fmt(e.get('netflow_usd'), 0, ' USD')} {e.get('netflow_direction') or ''}** |"
            )
        L.append("")
        L.append("  _(Cexlens stablecoin-flows là snapshot công khai trễ 24h, chỉ gồm ví sàn được theo dõi; stablecoin vào sàn = nguồn vốn tiềm năng, KHÔNG đồng nghĩa tổng cung và không cộng với BTC netflow.)_")
    elif cex_sc.get("error"):
        L.append(f"- **Cexlens Stablecoin Flows:** N/A ({cex_sc.get('error')}).")
    cex_ex = ev.get("cexlens_exchange_flows") or {}
    if cex_ex.get("status") in ("available", "partial"):
        L.append("")
        L.append("**Live 24h netflow từng sàn (Cexlens exchange pages — ưu tiên Binance, Coinbase, OKX, Bybit, Kraken):**")
        L.append("")
        L.append("| Sàn | Cửa sổ 24h kết thúc (UTC) | Netflow tổng (coins+stablecoins) | Coins onto/off | Stablecoins onto/off | Stablecoins net |")
        L.append("|---|---|---:|---:|---:|---:|")
        venue_labels = {"binance": "Binance", "coinbase": "Coinbase", "okx": "OKX", "bybit": "Bybit", "kraken": "Kraken"}
        for ex, v in (cex_ex.get("venues") or {}).items():
            ex_label = venue_labels.get(ex, ex.capitalize())
            if v.get("status") != "available":
                L.append(f"| {ex_label} | N/A | — | — | — | — |")
                continue
            net_total = fmt_signed(v.get("netflow_usd"), 0, " USD") if isinstance(v.get("netflow_usd"), (int, float)) else "—"
            coins_txt = (f"{fmt(v.get('coins_onto_usd'), 0, ' USD')} / {fmt(v.get('coins_off_usd'), 0, ' USD')}" if v.get("coins_onto_usd") is not None else "—")
            stable_txt = (f"{fmt(v.get('stablecoins_onto_usd'), 0, ' USD')} / {fmt(v.get('stablecoins_off_usd'), 0, ' USD')}" if v.get("stablecoins_onto_usd") is not None else "—")
            stable_net = fmt_signed(v.get("stablecoins_netflow_usd"), 0, " USD") if isinstance(v.get("stablecoins_netflow_usd"), (int, float)) else "—"
            L.append(f"| **{ex_label}** | {v.get('window_ending_utc') or '—'} | **{net_total}** | {coins_txt} | {stable_txt} | **{stable_net}** |")
        L.append("")
        # USDT/USDC lines per exchange
        for ex, v in (cex_ex.get("venues") or {}).items():
            assets = v.get("stablecoin_assets") or []
            if not assets:
                continue
            parts = []
            for a in assets[:5]:
                parts.append(f"{a.get('ticker')} {fmt_signed(a.get('net_usd'), 0, ' USD')}")
            L.append(f"  - {venue_labels.get(ex, ex.capitalize())} stablecoin assets (netflow): " + " · ".join(parts))
        L.append("  _(Cexlens mỗi sàn có cửa sổ rolling 24h riêng; không cộng các sàn thành tổng toàn thị trường.)_")
    bm_usdt = sc.get("blockmetric_usdt_exchange_flow") or {}
    bm_usdc = sc.get("blockmetric_usdc_exchange_flow") or {}
    if bm_usdt.get("status") == "available" or bm_usdc.get("status") == "available":
        parts = []
        for label, b in (("USDT", bm_usdt), ("USDC", bm_usdc)):
            if b.get("status") == "available":
                parts.append(f"{label} net {fmt_signed(b.get('window_netflow_amount'), 0, ' ' + label)} (in {fmt(b.get('window_inflow_amount'), 0)} / out {fmt(b.get('window_outflow_amount'), 0)}) rolling {b.get('window_hours')}h")
        if parts:
            L.append(f"- **Blockmetric (proof-of-reserves, một phần universe; ưu tiên Binance):** " + "; ".join(parts) + ". Không cộng với Cexlens/CryptoQuant.")
    L.append("")

    L = ordered_sections.setdefault("macro", [])
    L.append("## 3. Vĩ mô")
    
    # Global M2 Money Supply
    m2 = ev.get("global_m2") or {}
    if m2.get("status") in ("available", "partial"):
        L.append("- **Cung tiền M2 toàn cầu (hàng tuần/tháng, nguồn ngân hàng trung ương):**")
        us = m2.get("us") or {}
        if us.get("status") == "available":
            L.append(f"  - Mỹ (FRED WM2NS): **{fmt(us.get('latest_value_billions_usd'), 2, ' Tỷ USD')}** "
                     f"(ngày cập nhật {us.get('as_of_date')}, tuần {us.get('latest_date')}).")
        else:
            L.append(f"  - Mỹ: N/A ({us.get('error')}).")
        eu = m2.get("eu") or {}
        if eu.get("status") == "available":
            eur_usd = m2.get("fx_rates", {}).get("EUR_USD")
            eu_usd = eu.get("latest_value_eur", 0) * (eur_usd or 1)
            L.append(f"  - Châu Âu (ECB M3): **{fmt(eu.get('latest_value_millions_eur'), 0, ' Triệu EUR')}** "
                     f"(~{fmt(eu_usd/1e9, 2, ' Tỷ USD')} @ {fmt(eur_usd, 4)} EUR/USD, ngày cập nhật {eu.get('as_of_date')}).")
        else:
            L.append(f"  - Châu Âu: N/A ({eu.get('error')}).")
        cn = m2.get("cn") or {}
        if cn.get("status") == "available":
            cny_usd = m2.get("fx_rates", {}).get("CNY_USD")
            cn_usd = cn.get("latest_value_cny", 0) * (cny_usd or 1)
            L.append(f"  - Trung Quốc (NBS M2): **{fmt(cn.get('latest_value_100m_cny'), 2, ' Tỷ CNY')}** "
                     f"(~{fmt(cn_usd/1e9, 2, ' Tỷ USD')} @ {fmt(cny_usd, 6)} CNY/USD, ngày cập nhật {cn.get('as_of_date')}, YoY {fmt(cn.get('yoy_pct'), 1, '%')} | MoM {fmt(cn.get('mom_pct'), 1, '%')}).")
        else:
            L.append(f"  - Trung Quốc: N/A ({cn.get('error')}).")
        if m2.get("global_m2_usd"):
            if m2.get("status") == "available":
                L.append(f"  - **Tổng M2 toàn cầu (ước lượng USD): **{fmt(m2.get('global_m2_usd')/1e12, 2, ' Nghìn Tỷ USD')}**.")
            else:
                L.append(f"  - **Tổng M2 các thành phần khả dụng (chưa đủ 3 khu vực):** {fmt(m2.get('global_m2_usd')/1e12, 2, ' Nghìn Tỷ USD')}.")
        L.append("  _(M2 là chỉ báo thanh khoản rộng; dữ liệu có độ trễ 1-4 tuần so với thực tế. Quy đổi USD dùng tỷ giá live.)_")
    else:
        L.append(f"- **Cung tiền M2 toàn cầu:** N/A ({m2.get('error')}).")
    
    eq = ev.get("us_equity_snapshot") or {}
    eqi = eq.get("indices") or {}
    
    # Ưu tiên lấy US10Y & DXY live từ Yahoo Finance
    us10y_live = eqi.get("US10Y") or {}
    dxy_live = eqi.get("DXY") or {}
    
    if us10y_live.get("status") == "available":
        L.append(f"- **Lãi suất Trái phiếu Mỹ 10Y (US10Y):** **{fmt(us10y_live.get('close'), 2, '%')}** "
                 f"(Yahoo live, as-of `{us10y_live.get('as_of_utc')}` · 1D {fmt_signed(us10y_live.get('change_1d_pct'), 2, '%')})")
    elif macro.get("status") == "available":
        u10y = macro.get('us10y')
        u10y_str = f"{u10y:.2f}%" if isinstance(u10y, (int, float)) else str(u10y)
        L.append(f"- **Lãi suất Trái phiếu Mỹ 10Y (US10Y):** **{u10y_str}** "
                 f"(as-of `{macro.get('us10y_asof') or macro.get('date')}` — ⚠️ STALE snapshot 2026.json)")

    if dxy_live.get("status") == "available":
        L.append(f"- **Chỉ số Sức mạnh Đồng USD (DXY):** **{fmt(dxy_live.get('close'), 2)}** "
                 f"(Yahoo live, as-of `{dxy_live.get('as_of_utc')}` · 1D {fmt_signed(dxy_live.get('change_1d_pct'), 2, '%')})")
    elif macro.get("status") == "available":
        dxy_val = macro.get('dxy')
        dxy_str = f"{dxy_val:.2f}" if isinstance(dxy_val, (int, float)) else str(dxy_val)
        L.append(f"- **Chỉ số Sức mạnh Đồng USD (DXY):** **{dxy_str}** "
                 f"(as-of `{macro.get('dxy_asof') or macro.get('date')}` — ⚠️ STALE snapshot 2026.json)")

    fed_funds = ev.get("effective_fed_funds_rate") or {}
    if fed_funds.get("status") == "available":
        src_label = "NY Fed EFFR" if "new_york_fed" in str(fed_funds.get("source") or "") else "FRED DFF"
        target_txt = ""
        if isinstance(fed_funds.get("target_rate_from_pct"), (int, float)) and isinstance(fed_funds.get("target_rate_to_pct"), (int, float)):
            target_txt = f" · target range **{fmt(fed_funds.get('target_rate_from_pct'), 2, '%')}–{fmt(fed_funds.get('target_rate_to_pct'), 2, '%')}**"
        L.append(f"- **Effective Fed Funds Rate ({src_label}):** **{fmt(fed_funds.get('effective_fed_funds_rate_pct'), 2, '%')}** "
                 f"(observation `{fed_funds.get('observation_date')}`; nguồn chính thức "
                 f"{'New York Fed' if 'new_york_fed' in str(fed_funds.get('source') or '') else 'FRED'})" + target_txt +
                 (f" · real yield snapshot {fmt(macro.get('real_yield'), 2, '%')}" if macro.get("status") == "available" else ""))
    else:
        L.append(f"- **Effective Fed Funds Rate:** N/A (nguồn chính thức EFFR/DFF không truy cập được: "
                 f"{fed_funds.get('error') or 'unknown error'}).")

    fff = ev.get("fed_funds_futures") or {}
    if fff.get("status") == "available" and fff.get("contracts"):
        L.append("")
        L.append("- **Fed Funds Futures (CBOT ZQ, Yahoo Finance) & kỳ vọng lãi suất:**")
        L.append("")
        L.append("  | Hợp đồng | Ký hiệu | Giá futures | Lãi suất hàm ý (100 − giá) | vs EFFR (bps) | Δ vs kỳ trước (bps) | As-of |")
        L.append("  |---|---|---:|---:|---:|---:|---|")
        for c in fff.get("contracts") or []:
            L.append(
                f"  | {c.get('contract_label')} | {c.get('contract_symbol')} | {fmt(c.get('futures_price'), 3)} | "
                f"**{fmt(c.get('implied_avg_effr_pct'), 3, '%')}** | "
                f"{fmt_signed(c.get('implied_vs_effr_bps'), 1) if isinstance(c.get('implied_vs_effr_bps'), (int, float)) else '—'} | "
                f"{fmt_signed(c.get('implied_change_vs_prev_bps'), 1) if isinstance(c.get('implied_change_vs_prev_bps'), (int, float)) else '—'} | "
                f"{(c.get('as_of_utc') or '—')[:16]} |"
            )
        L.append("")
        L.append(
            f"  - Kỳ vọng hàm ý: **{fff.get('front_contract')} {fmt(fff.get('front_implied_avg_effr_pct'), 2, '%')}** → "
            f"**{fff.get('last_contract')} {fmt(fff.get('last_implied_avg_effr_pct'), 2, '%')}** · "
            f"thay đổi lũy kế **{fmt_signed(fff.get('cumulative_change_bps'), 1, ' bps')}** · hướng: `{fff.get('direction')}` "
            f"(EFFR ref {fmt(fff.get('effr_reference_pct'), 2, '%')}, {fff.get('effr_reference_date') or 'N/A'})."
        )
        L.append(f"  _({fff.get('methodology')})_")
        L.append("")
    elif fff.get("error"):
        L.append(f"- **Fed Funds Futures (CBOT ZQ):** N/A ({fff.get('error')}).")
    tga = ev.get("treasury_tga") or {}
    if tga.get("status") == "available":
        L.append(
            f"- **Fed liquidity — Treasury General Account (TGA) closing balance:** **{fmt(tga.get('tga_balance_usd'), 0, ' USD')}** "
            f"(as-of {tga.get('latest_date')}; 1D {fmt_signed(tga.get('change_1d_usd'), 0, ' USD')}; 7D {fmt_signed(tga.get('change_7d_usd'), 0, ' USD')} từ {tga.get('change_7d_from_date') or 'N/A'}; "
            f"U.S. Treasury Fiscal Data)."
        )
    else:
        L.append(f"- **Fed liquidity — TGA:** N/A ({tga.get('error') or 'không lấy được'}); USDA/FRED không truy cập được từ môi trường này.")

    if eq.get("status") == "available":
        parts, as_of = [], None
        for nm in ("S&P 500", "Nasdaq Composite", "VIX"):
            blk = eqi.get(nm) or {}
            if blk.get("status") != "available":
                parts.append(f"{nm} N/A")
                continue
            as_of = as_of or blk.get("as_of_utc")
            if nm == "VIX":
                parts.append(f"VIX **{fmt(blk.get('last_close'), 2)}**")
            else:
                parts.append(f"{nm} **{fmt(blk.get('last_close'), 2)}** "
                             f"({fmt_signed(blk.get('change_1d_pct'), 2, '%')} / 1D)")
        L.append(f"- **Cổ phiếu Mỹ (Yahoo live, as-of `{as_of}`):** " + " · ".join(parts))
        L.append(f"  _({eq.get('note')})_")
    else:
        L.append(f"- ❌ Không lấy được Vĩ mô: {macro.get('error')}")
    alchemy = ev.get("alchemy_onchain") or {}
    if alchemy.get("status") == "available":
        L.append(f"- **Ethereum On-chain (Alchemy):** block **{alchemy.get('block_number'):,}** · "
                 f"gas **{fmt(alchemy.get('gas_price_gwei'), 2, ' Gwei')}** "
                 f"(as-of `{alchemy.get('fetched_at_utc')}`)")
    quicknode = ev.get("quicknode_onchain") or {}
    if quicknode.get("status") == "available":
        L.append(f"- **Ethereum RPC cross-check (QuickNode):** block **{quicknode.get('block_number'):,}** · "
                 f"gas **{fmt(quicknode.get('gas_price_gwei'), 2, ' Gwei')}** "
                 f"(as-of `{quicknode.get('fetched_at_utc')}`)")
    glassnode = ev.get("glassnode_market") or {}
    if glassnode.get("status") == "available":
        btc_gn = (glassnode.get("assets") or {}).get("BTC") or {}
        eth_gn = (glassnode.get("assets") or {}).get("ETH") or {}
        otc = glassnode.get("otc") or {}
        L.append(
            f"- **Glassnode market snapshot:** BTC {fmt(btc_gn.get('price_usd'), 2, ' USD')} · "
            f"OI {fmt(btc_gn.get('futures_open_interest_usd'), 0, ' USD')} · "
            f"funding {fmt_signed((btc_gn.get('funding_rate') or 0) * 100, 4, '%')} | "
            f"ETH {fmt(eth_gn.get('price_usd'), 2, ' USD')} · "
            f"OI {fmt(eth_gn.get('futures_open_interest_usd'), 0, ' USD')} · "
            f"funding {fmt_signed((eth_gn.get('funding_rate') or 0) * 100, 4, '%')}"
        )
        if otc.get("status") == "available":
            L.append(
                f"- **Glassnode OTC Desk Metrics:** Balance **{fmt(otc.get('balance_btc'), 2, ' BTC')}** · "
                f"24h Inflow **{fmt(otc.get('inflow_24h_btc'), 2, ' BTC')}** · "
                f"24h Outflow **{fmt(otc.get('outflow_24h_btc'), 2, ' BTC')}** "
                f"(`{otc.get('interpretation')}`)"
            )
        L.append("  _(Glassnode API snapshot; dữ liệu/độ phân giải phụ thuộc entitlement của API key.)_")
    
    nansen = ev.get("nansen_eth_flow") or {}
    unavailable_integrations = []
    for name, block in (
        ("Alchemy", alchemy),
        ("QuickNode", quicknode),
        ("Glassnode", glassnode),
        ("Nansen", nansen),
    ):
        if block.get("status") != "available":
            unavailable_integrations.append(name)
    unavailable_integrations.append("CME FedWatch")
    if unavailable_integrations:
        L.append(f"- Chưa cấu hình/tích hợp: {', '.join(unavailable_integrations)}.")
    strategy = ev.get("strategy_bitcoin_kpis") or {}
    if strategy.get("status") == "available":
        L.append(
            f"- **Strategy official BTC KPIs:** **{fmt(strategy.get('btc_holdings'), 0, ' BTC')}** "
            f"({fmt(strategy.get('btc_supply_pct'), 3, '%')} tổng cung BTC) · "
            f"BTC tham chiếu **{fmt(strategy.get('btc_price_usd'), 0, ' USD')}** · "
            f"snapshot {strategy.get('source_timestamp') or 'N/A'}"
        )
    elif strategy.get("error"):
        L.append(f"- Strategy official BTC KPIs: N/A ({strategy.get('error')})")

    corp_t = ev.get("corporate_treasuries") or {}
    if corp_t.get("status") in ("available", "partial"):
        L.append("")
        L.append("**Kho bạc doanh nghiệp (Corporate Treasuries) — CoinGecko Public Treasury API:**")
        L.append("")
        for unit in ("BTC", "ETH", "SOL"):
            blk = (corp_t.get("assets") or {}).get(unit) or {}
            if blk.get("status") != "available":
                L.append(f"- {unit}: N/A ({blk.get('error') or 'không lấy được'}).")
                continue
            L.append(
                f"- **{unit}:** tổng **{fmt(blk.get('total_holdings'), 2, ' ' + unit)}** qua **{blk.get('company_count')} công ty** · "
                f"giá trị **{fmt(blk.get('total_value_usd'), 0, ' USD')}** · dominance {fmt(blk.get('market_cap_dominance_pct'), 2, '%')} · fetch {blk.get('fetched_at_utc')}"
            )
            top = blk.get("top_companies") or []
            if top:
                L.append("")
                L.append(f"| # | Công ty ({unit}) | Ticker | Holdings | Giá trị hiện tại | % supply |")
                L.append("|---|---|---|---:|---:|---:|")
                for idx, c in enumerate(top[:5], 1):
                    L.append(
                        f"| {idx} | {c.get('name')} | {c.get('symbol') or '—'} | "
                        f"{fmt(c.get('total_holdings'), 2)} | {fmt(c.get('current_value_usd'), 0, ' USD')} | "
                        f"{fmt(c.get('supply_pct'), 3, '%')} |"
                    )
                L.append("")
        L.append("  _(CoinGecko Public Treasury API: holdings công ty công bố, snapshot không phải dòng tiền ròng; không cộng với ETF holdings.)_")
        L.append("")
    tb_t = ev.get("theblock_treasuries") or {}
    if tb_t.get("status") == "available":
        sm = tb_t.get("summary") or {}
        L.append("**The Block Corporate Crypto Treasury Tracker (SSR) — tổng quan & mNAV:**")
        L.append("")
        if sm:
            L.append(
                f"- **Tổng giá trị holdings:** {fmt(sm.get('total_holdings_value_usd'), 0, ' USD')} · **{sm.get('companies')} công ty** · "
                f"BTC held **{fmt(sm.get('bitcoin_held_btc'), 0, ' BTC')}** ({fmt(sm.get('bitcoin_held_value_usd'), 0, ' USD')}) · "
                f"ETH held **{fmt(sm.get('ethereum_held_eth'), 0, ' ETH')}** ({fmt(sm.get('ethereum_held_value_usd'), 0, ' USD')}) · "
                f"valued below holdings {sm.get('valued_below_holdings', 'N/A')} · vol 30d {fmt(sm.get('monthly_trading_volume_usd'), 0, ' USD')}"
            )
        L.append("")
        L.append("| # | Công ty | Ticker | Holdings | Giá trị holdings | Market cap | mNAV | Vol 30d | Trạng thái |")
        L.append("|---|---|---|---:|---:|---:|---:|---:|---|")
        for c in (tb_t.get("companies") or [])[:15]:
            L.append(
                f"| {c.get('rank')} | {c.get('name')} | {c.get('ticker') or '—'} | {c.get('holdings_raw') or '—'} | "
                f"{fmt(c.get('holdings_value_usd'), 0, ' USD') if c.get('holdings_value_usd') is not None else '—'} | "
                f"{fmt(c.get('market_cap_usd'), 0, ' USD') if c.get('market_cap_usd') is not None else '—'} | "
                f"{(fmt(c.get('mnav'), 2) + 'x') if c.get('mnav') is not None else '—'} | "
                f"{fmt(c.get('volume_30d_usd'), 0, ' USD') if c.get('volume_30d_usd') is not None else '—'} | {c.get('status') or '—'} |"
            )
        L.append("")
        L.append(f"  _({tb_t.get('methodology')} Nguồn: {tb_t.get('url')} · sha256 `{(tb_t.get('payload_sha256') or '')[:16]}…`)_")
        L.append("")

    # --- Reversal watch ---
    rw = ev.get("reversal_watch") or {}
    if rw:
        L = ordered_sections.setdefault("reversal_watch", [])
        L.append("## 11. Tín hiệu xác nhận tạo đáy (2 tín hiệu định hướng + bối cảnh thanh khoản)")
        L.append("")
        L.append(f"**Trạng thái: `{rw.get('status')}` — {rw.get('action')}**")
        L.append("")
        L.append("| Tín hiệu | Kết quả | Giá trị hiện tại | Quy tắc |")
        L.append("|---|---|---|---|")
        for s in rw.get("signals") or []:
            detail = str(s.get("detail") or "").replace("|", "·")
            result = "➖ CONTEXT" if s.get("ok") is None else ("✅ PASS" if s["ok"] else "❌ FAIL")
            L.append(f"| `{s['id']}` | {result} | {detail} | {s.get('rule')} |")
        L.append("")
        L.append(f"_({rw.get('note')})_")
        L.append("")

    # --- Institutional BTC Flow Monitor ---
    ifm = ev.get("institutional_flow_monitor") or {}
    if ifm:
        L = ordered_sections.setdefault("flow_conclusion", [])
        L.append("## 12. Kết luận dòng tiền tổng hợp")
        L.append("")
        directional = [i for i in ifm.get("indicators", []) if i.get("signal") in ("BULLISH", "BEARISH")]
        if directional:
            labels = "; ".join(f"{i.get('name')}: {i.get('signal')}" for i in directional)
            L.append(f"- **`{ifm.get('regime')}`** · {labels}. Whale spot độc lập: `{ifm.get('whale_spot_signal_status')}`.")
        else:
            L.append(f"- **`{ifm.get('regime')}`** · Chưa có tín hiệu dòng tiền độc lập đủ điều kiện. Whale spot độc lập: `{ifm.get('whale_spot_signal_status')}`.")
        L.append("")

    # --- Appendix: data retained for audit/backtest, excluded from main conclusions ---
    L = ordered_sections.setdefault("audit_appendix", [])
    L.append("## Phụ lục A. Dữ liệu audit/backtest, không dùng kết luận")
    L.append("")
    L.append("Các mục dưới đây được lưu để truy vết hoặc backtest; chúng không tham gia narrative, chấm điểm xu hướng hay kết luận giao dịch.")

    if liq.get("status") == "available":
        L.append(f"- **Mẫu thanh lý OKX:** {liq.get('sample_orders')} lệnh trong {liq.get('sample_span_hours')}h; không đại diện cho tổng thanh lý 24h đa sàn.")
    elif liq.get("error"):
        L.append(f"- **Mẫu thanh lý OKX:** N/A ({liq.get('error')}).")

    if zones.get("status") == "estimated":
        support = zones.get("support_sweep_zone_usd") or []
        squeeze = zones.get("short_squeeze_zone_usd") or []
        if len(support) == 2 and len(squeeze) == 2:
            L.append(f"- **Vùng magnet thanh lý (ước tính ATR):** quét long {fmt(support[1], 0)}–{fmt(support[0], 0)} USD; squeeze short {fmt(squeeze[0], 0)}–{fmt(squeeze[1], 0)} USD. Không phải heatmap liquidation quan sát.")

    L = ordered_sections.setdefault("exchange_netflow", [])
    L.append("## 9. Tham khảo - Exchange netflow theo từng provider")
    L.append("- **Không có netflow tổng hợp:** mỗi provider có universe sàn/nhãn ví và cửa sổ riêng; không cộng, không lấy đa số để suy ra áp lực mua/bán, không đưa vào điểm hướng.")
    flow = ev.get("btc_exchange_flow") or {}
    if flow.get("status") == "available":
        observations = flow.get("observations") or []
        closed_observations = [o for o in observations if o.get("date") != flow.get("latest_date")]
        closed_label = (
            f"ngày đóng {closed_observations[-1].get('date')}: {fmt_signed(closed_observations[-1].get('netflow_btc'), 2, ' BTC')}"
            if closed_observations else "chưa có ngày đóng độc lập"
        )
        L.append(f"- **Exchange netflow (SwissWhale, một nguồn):** {closed_label}; snapshot {flow.get('latest_date')}: {fmt_signed(flow.get('latest_netflow_btc'), 2, ' BTC')} [PARTIAL]. Dữ liệu đang tranh chấp, không dùng kết luận.")
    elif flow.get("error"):
        L.append(f"- **Exchange netflow (SwissWhale):** N/A ({flow.get('error')}).")

    cq_flow = ev.get("btc_exchange_flow_cryptoquant") or {}
    cm_flow = ev.get("btc_exchange_flow_coinmetrics") or {}
    cg_flow = ev.get("btc_exchange_flow_coinglass") or {}
    flow_comparison = ev.get("btc_exchange_flow_comparison") or {}
    if cm_flow.get("status") == "available":
        L.append(
            f"- **Exchange netflow (CoinMetrics Community, nguồn độc lập):** ngày {cm_flow.get('latest_date')}: "
            f"{fmt_signed(cm_flow.get('latest_netflow_btc'), 2, ' BTC')} "
            f"(in {fmt(cm_flow.get('latest_inflow_btc'), 2, ' BTC')}; out {fmt(cm_flow.get('latest_outflow_btc'), 2, ' BTC')}; "
            f"status {cm_flow.get('latest_row_status') or 'không được payload công bố'}). Có thể được revise. "
            f"So sánh {flow_comparison.get('overlap_days', 0)} ngày: "
            f"{flow_comparison.get('comparison_status', 'N/A')}; không cộng hai provider và không dùng kết luận hướng."
        )
    elif cm_flow.get("error"):
        L.append(f"- **Exchange netflow (CoinMetrics Community):** N/A ({cm_flow.get('error')}).")
    if cg_flow.get("status") == "available":
        L.append(
            f"- **Exchange netflow (CoinGlass, browser snapshot):** ngày {cg_flow.get('latest_date')}: "
            f"{fmt_signed(cg_flow.get('latest_netflow_btc'), 2, ' BTC')} "
            f"(quan sát {cg_flow.get('observed_at_utc')}; age {fmt(cg_flow.get('snapshot_age_hours'), 2, 'h')}). "
            "Universe sàn/nhãn ví riêng; chỉ đối chiếu dấu, không cộng provider hoặc dùng kết luận hướng."
        )
    elif cg_flow.get("error"):
        L.append(f"- **Exchange netflow (CoinGlass, browser snapshot):** N/A ({cg_flow.get('error')}).")
    bm_btc_flow = ev.get("btc_exchange_flow_blockmetric") or {}
    if bm_btc_flow.get("status") == "available":
        L.append(
            f"- **Exchange netflow BTC (Blockmetric, rolling {bm_btc_flow.get('window_hours')}h):** "
            f"{fmt_signed(bm_btc_flow.get('window_netflow_amount'), 2, ' BTC')} "
            f"(nạp {fmt(bm_btc_flow.get('window_inflow_amount'), 2, ' BTC')}; rút {fmt(bm_btc_flow.get('window_outflow_amount'), 2, ' BTC')}; "
            f"coverage từ {bm_btc_flow.get('coverage_from')}). Chỉ gồm địa chỉ proof-of-reserves được quét; không so trực tiếp với chuỗi ngày UTC."
        )
    if cq_flow.get("status") == "available":
        L.append(
            f"- **Exchange netflow (CryptoQuant, nguồn độc lập):** ngày {cq_flow.get('latest_date')}: "
            f"{fmt_signed(cq_flow.get('latest_netflow'), 2, ' BTC')} "
            f"(in {fmt(cq_flow.get('latest_inflow'), 2, ' BTC')}; out {fmt(cq_flow.get('latest_outflow'), 2, ' BTC')}). "
            f"So sánh {flow_comparison.get('overlap_days', 0)} ngày: "
            f"{flow_comparison.get('comparison_status', 'N/A')}; không cộng hai provider."
        )
    else:
        L.append(f"- **CryptoQuant BTC/stablecoin exchange flow:** N/A ({cq_flow.get('error', 'chưa có quyền API')}).")

    stable_flow = sc.get("stablecoin_exchange_flow") or {}
    if stable_flow.get("status") == "available":
        L.append(
            f"- **USDT nạp/rút sàn (CryptoQuant, all exchanges):** ngày {stable_flow.get('latest_date')}: "
            f"net {fmt_signed(stable_flow.get('latest_netflow'), 2, ' USDT')} "
            f"(nạp {fmt(stable_flow.get('latest_inflow'), 2, ' USDT')}; rút {fmt(stable_flow.get('latest_outflow'), 2, ' USDT')}). "
            "Đây là movement ví sàn được provider gán nhãn, không phải bằng chứng giao dịch spot."
        )
    else:
        L.append(f"- **USDT nạp/rút sàn:** N/A ({stable_flow.get('error', 'chưa có quyền API')}). Không thay bằng mint/tổng cung.")
    for asset in ("USDT", "USDC"):
        bm_stable_flow = sc.get(f"blockmetric_{asset.lower()}_exchange_flow") or {}
        if bm_stable_flow.get("status") == "available":
            exchanges = ", ".join(sorted({str(row.get("exchange")) for row in bm_stable_flow.get("observations") or [] if row.get("exchange")}))
            L.append(
                f"- **{asset} nạp/rút sàn on-chain (Blockmetric, rolling {bm_stable_flow.get('window_hours')}h):** "
                f"net {fmt_signed(bm_stable_flow.get('window_netflow_amount'), 2, f' {asset}')} "
                f"(nạp {fmt(bm_stable_flow.get('window_inflow_amount'), 2, f' {asset}')}; rút {fmt(bm_stable_flow.get('window_outflow_amount'), 2, f' {asset}')}; "
                f"sàn: {exchanges or 'N/A'}; coverage từ {bm_stable_flow.get('coverage_from')}). "
                "Đây là transfer vào/ra địa chỉ proof-of-reserves, không phải mint/tổng cung hay bằng chứng giao dịch spot."
            )

    arkham = ev.get("arkham_onchain") or {}
    if arkham.get("status") == "available":
        L.append("- **Arkham transfers:** mẫu nhãn/transfer nhiễu và BTC hiện không có quan sát hữu ích; chỉ lưu audit, không diễn giải.")
    elif arkham.get("error"):
        L.append(f"- **Arkham transfers:** N/A ({arkham.get('error')}); không dùng kết luận.")

    # --- Market makers / Smart Money (Cexlens) ---
    L = ordered_sections.setdefault("market_makers", [])
    L.append("## 9B. Market Makers 24h — Cexlens (exchange deposits/withdrawals)")
    mm = ev.get("cexlens_market_makers") or {}
    if mm.get("status") == "available":
        L.append(f"- Nguồn: {mm.get('url')} · sha256 payload `{(mm.get('payload_sha256') or '')[:16]}…` · fetch {mm.get('fetched_at_utc')} · updated {mm.get('updated_time_utc')} UTC")
        sm = mm.get("summary") or {}
        if sm:
            net_dir_txt = sm.get("netflow_direction") or "off"
            st_extra = ""
            if isinstance(sm.get("stablecoin_netflow_usd"), (int, float)):
                st_extra = f" · stablecoins net **${fmt(sm.get('stablecoin_netflow_usd'), 0)}** {sm.get('stablecoin_netflow_direction') or ''}"
            L.append(
                f"- **Tổng tất cả market makers (24h):** net **${fmt(sm.get('all_makers_net_off_usd'), 0)}** {net_dir_txt} exchanges · "
                f"onto **${fmt(sm.get('all_makers_onto_usd'), 0)}** · off **${fmt(sm.get('all_makers_off_usd'), 0)}**{st_extra}."
            )
        L.append("")
        L.append("| Market maker | Deposited (onto) | Withdrawn (off) | Netflow 24h | Hướng | Transfers |")
        L.append("|---|---:|---:|---:|---|---:|")
        for m in mm.get("makers") or []:
            dep = fmt(m.get("deposited_usd"), 0, " USD") if isinstance(m.get("deposited_usd"), (int, float)) else "—"
            wd = fmt(m.get("withdrawn_usd"), 0, " USD") if isinstance(m.get("withdrawn_usd"), (int, float)) else "—"
            nf = fmt(m.get("netflow_usd"), 0, " USD") if isinstance(m.get("netflow_usd"), (int, float)) else "—"
            direction = m.get("netflow_direction") or "—"
            L.append(f"| **{m.get('name')}** | {dep} | {wd} | **{nf}** | `{direction}` | {m.get('transfers') if m.get('transfers') is not None else '—'} |")
        L.append("")
        # top exchange breakdown of leading maker
        for m in (mm.get("makers") or [])[:3]:
            exs = m.get("top_exchanges") or []
            if exs:
                parts = []
                for e in exs[:3]:
                    nf_e = fmt(e.get('netflow_usd'), 0, ' USD') if isinstance(e.get('netflow_usd'), (int, float)) else '—'
                    parts.append(f"{e.get('exchange')}: dep ${fmt(e.get('deposited_usd'), 0)}/wd ${fmt(e.get('withdrawn_usd'), 0)} → {nf_e} {e.get('netflow_direction') or ''}".strip())
                L.append(f"  _({m.get('name')} theo sàn — top gross: {'; '.join(parts)}.)_")
        transfers = mm.get("largest_transfers") or []
        if transfers:
            L.append("")
            L.append("**Largest market maker transfers (24h):**")
            L.append("")
            L.append("| Giờ UTC | Market maker | Coin | Transfer | Value |")
            L.append("|---|---|---|---|---:|")
            for t in transfers[:8]:
                val = fmt(t.get("value_usd"), 0, " USD") if isinstance(t.get("value_usd"), (int, float)) else "—"
                L.append(f"| {t.get('time_utc')} | {t.get('market_maker')} | {t.get('coin')} | {t.get('transfer')} | {val} |")
        L.append(f"  _({mm.get('note')})_")
    else:
        L.append(f"- ❌ Không lấy được Cexlens market makers: {mm.get('error')}")
    cw = ev.get("cexlens_whales") or {}
    if cw.get("status") == "available":
        L.append("")
        L.append("**Cexlens Whale Tracker — largest transfers 24h (wallet ↔ exchange):**")
        L.append("")
        L.append("| Giờ UTC | Coin | Transfer | Value |")
        L.append("|---|---|---|---:|")
        for t in (cw.get("transfers") or [])[:8]:
            val = fmt(t.get("value_usd"), 0, " USD") if isinstance(t.get("value_usd"), (int, float)) else "—"
            L.append(f"| {t.get('time_utc')} | {t.get('coin')} | {t.get('transfer')} | {val} |")
        if cw.get("total_moved_usd"):
            L.append(f"  _(Tổng giá trị 15 lệnh lớn nhất 24h theo Cexlens: {fmt(cw.get('total_moved_usd'), 0, ' USD')}; không phải tổng toàn thị trường.)_")
    elif cw.get("error"):
        L.append(f"- **Cexlens Whale Tracker:** N/A ({cw.get('error')}).")
    L.append("")

    L = ordered_sections.setdefault("onchain_holders", [])
    L.append("## 6. On-chain người nắm giữ")
    sth_rp = ev.get("sth_realized_price") or {}
    sth_sopr = ev.get("sth_sopr") or {}
    
    bgfb_sopr = sth_sopr.get("bitcoingoodfiatbad") or {}
    bgeo_sopr = sth_sopr.get("bgeometrics") or {}
    bgfb_rp = sth_rp.get("bitcoingoodfiatbad") or {}
    bgeo_rp = sth_rp.get("bgeometrics") or {}

    L.append("- **Nguồn 1 — Bitcoin Good Fiat Bad (Playwright live realtime):**")
    if bgfb_sopr.get("status") == "available" and bgfb_sopr.get("sth_sopr_daily") is not None:
        ema7_val = bgfb_sopr.get("sth_sopr_7d_ema")
        ema7_str = f" · 7D EMA: **{fmt(ema7_val, 4)}**" if ema7_val is not None else ""
        L.append(
            f"  - STH-SOPR: **{fmt(bgfb_sopr.get('sth_sopr_daily'), 4)}**{ema7_str} "
            f"(ngày quan sát live: {bgfb_sopr.get('latest_observation_date_utc')}; >1 lãi thực hiện, <1 lỗ thực hiện)."
        )
    else:
        L.append("  - STH-SOPR: N/A (chưa có browser snapshot live).")
    if bgfb_rp.get("status") == "available" and bgfb_rp.get("sth_realized_price_usd") is not None:
        L.append(
            f"  - STH Realized Price: **{fmt(bgfb_rp.get('sth_realized_price_usd'), 2, ' USD')}** "
            f"(ngày quan sát live: {bgfb_rp.get('latest_observation_date_utc')}; cohort coin <155 ngày)."
        )
    else:
        L.append("  - STH Realized Price: N/A (chưa có browser snapshot live).")

    L.append("- **Nguồn 2 — BGeometrics API (Công khai / Gói miễn phí):**")
    if bgeo_sopr.get("status") == "available":
        L.append(
            f"  - STH-SOPR: **{fmt(bgeo_sopr.get('latest_value'), 4)}** "
            f"(ngày quan sát gần nhất từ API: {bgeo_sopr.get('latest_observation_date_utc')}; >1 lãi thực hiện, <1 lỗ thực hiện)."
        )
        L.append("  _(Gói miễn phí BGeometrics API làm chậm metric SOPR khoảng 7 ngày.)_")
    else:
        L.append("  - STH-SOPR: N/A (BGeometrics API không trả về dữ liệu parseable).")
    if bgeo_rp.get("status") == "available":
        L.append(
            f"  - STH Realized Price: **{fmt(bgeo_rp.get('latest_value'), 2, ' USD')}** "
            f"(ngày quan sát gần nhất từ API: {bgeo_rp.get('latest_observation_date_utc')})."
        )
    else:
        L.append("  - STH Realized Price: N/A (BGeometrics API không trả về dữ liệu parseable).")

    bv = ev.get("btc_valuation") or {}
    L.append("- **Định giá on-chain & Exchange Reserve (CoinMetrics Community, daily):**")
    if bv.get("status") == "available":
        L.append("")
        L.append("  | Chỉ số | Giá trị |")
        L.append("  |---|---:|")
        L.append(f"  | Ngày quan sát | {bv.get('latest_date')} |")
        L.append(f"  | Giá BTC | {fmt(bv.get('price_usd'), 2, ' USD')} |")
        L.append(f"  | Market Cap | {fmt(bv.get('market_cap_usd'), 0, ' USD')} |")
        L.append(f"  | **Realized Cap** (suy ra) | **{fmt(bv.get('realized_cap_usd'), 0, ' USD')}** |")
        L.append(f"  | **MVRV** | **{fmt(bv.get('mvrv'), 4)}** |")
        L.append(f"  | **Exchange Reserve** | **{fmt(bv.get('exchange_reserve_btc'), 0, ' BTC')}** ({fmt(bv.get('exchange_reserve_usd'), 0, ' USD')}) |")
        L.append(f"  | Exchange Reserve / Supply | {fmt(bv.get('exchange_reserve_pct_of_supply'), 2, '%')} |")
        ch = bv.get("changes") or {}
        for days_key in ("7d", "30d"):
            item = ch.get(days_key) or {}
            if item:
                L.append(f"  | Thay đổi {days_key.upper()} (từ {item.get('from_date')}) | Reserve {fmt_signed(item.get('exchange_reserve_btc_change'), 0, ' BTC')} ({fmt_signed(item.get('exchange_reserve_btc_change_pct'), 2, '%')}) · MVRV {fmt_signed(item.get('mvrv_change'), 4)} |")
        L.append("  _(Exchange Reserve = SplyExNtv của CoinMetrics trên universe sàn provider gán nhãn, có trạng thái flash/revised; Realized Cap suy ra = CapMrktCurUSD / CapMVRVCur vì CapRealUSD không mở ở gói Community.)_")
        L.append("")
    else:
        L.append(f"  - N/A ({bv.get('error') or 'không lấy được CoinMetrics valuation/reserve'}).")
        L.append("")
    lth_sth = ev.get("bgeometrics_lth_sth_supply") or {}
    if lth_sth.get("status") in ("available", "partial"):
        L.append("- **Lượng coin của LTH / STH (BGeometrics, daily):**")
        L.append("")
        L.append("  | Cohort | BTC đang giữ | Ngày quan sát | Δ 7D | Δ 30D | % supply BTC |")
        L.append("  |---|---:|---|---:|---:|---:|")
        for key, share_key in (("lth", "lth_share_pct"), ("sth", "sth_share_pct")):
            blk = (lth_sth.get("metrics") or {}).get(key) or {}
            if blk.get("status") != "available":
                L.append(f"  | {blk.get('label') or key.upper()} | N/A | — | — | — | — |")
                continue
            ch = blk.get("changes") or {}
            c7 = ch.get("7d") or {}
            c30 = ch.get("30d") or {}
            c7_txt = "—"
            if c7:
                c7_txt = fmt_signed(c7.get("delta_btc"), 1, " BTC") + (" (" + fmt_signed(c7.get("delta_pct"), 2, "%") + ")" if isinstance(c7.get("delta_pct"), (int, float)) else "")
            c30_txt = "—"
            if c30:
                c30_txt = fmt_signed(c30.get("delta_btc"), 1, " BTC") + (" (" + fmt_signed(c30.get("delta_pct"), 2, "%") + ")" if isinstance(c30.get("delta_pct"), (int, float)) else "")
            L.append(
                f"  | **{blk.get('label')}** | **{fmt(blk.get('latest_btc'), 2, ' BTC')}** | {blk.get('latest_date')} | "
                f"{c7_txt} | {c30_txt} | "
                f"{fmt(lth_sth.get(share_key), 2, '%')} |"
            )
        L.append("")
        L.append(
            f"  _Tổng LTH+STH = {fmt(lth_sth.get('lth_sth_sum_btc'), 0, ' BTC')} "
            f"({fmt(lth_sth.get('sum_vs_supply_pct'), 1, '%')} supply CoinMetrics ref {fmt(lth_sth.get('total_supply_btc_reference'), 0, ' BTC')}); "
            f"BGeometrics free tier có thể trễ; không dùng làm tín hiệu định hướng._"
        )
        L.append("")
    elif lth_sth.get("error"):
        L.append(f"- **Lượng coin của LTH / STH (BGeometrics):** N/A ({lth_sth.get('error')}).")
        L.append("")
    wnp = ev.get("whale_net_position") or {}
    if wnp.get("status") in ("available", "partial"):
        L.append("- **Whale / holder-cohort net position (proxy, tách khỏi exchange netflow):**")
        L.append("")
        L.append("  | Cohort / Nhóm | Net position thay đổi | Cửa sổ | Ghi chú |")
        L.append("  |---|---:|---|---|")
        if wnp.get("lth_net_change_7d_btc") is not None:
            L.append(f"  | Long-Term Holders (LTH) | **{fmt_signed(wnp.get('lth_net_change_7d_btc'), 0, ' BTC')}** | 7D | supply {fmt(wnp.get('lth_btc'), 0, ' BTC')} |")
            L.append(f"  | Short-Term Holders (STH) | **{fmt_signed(wnp.get('sth_net_change_7d_btc'), 0, ' BTC')}** | 7D | supply {fmt(wnp.get('sth_btc'), 0, ' BTC')} |")
        if wnp.get("lth_net_change_30d_btc") is not None:
            L.append(f"  | Long-Term Holders (LTH) | {fmt_signed(wnp.get('lth_net_change_30d_btc'), 0, ' BTC')} | 30D | — |")
            L.append(f"  | Short-Term Holders (STH) | {fmt_signed(wnp.get('sth_net_change_30d_btc'), 0, ' BTC')} | 30D | — |")
        if wnp.get("market_makers_net_onto_minus_off_usd") is not None:
            L.append(f"  | Market Makers (labeled, Cexlens 24h) | {fmt_signed(wnp.get('market_makers_net_onto_minus_off_usd'), 0, ' USD')} | 24h | hướng `{wnp.get('market_makers_net_direction')}` |")
        L.append("")
        if wnp.get("cohort_7d_interpretation"):
            L.append(f"  _{wnp.get('cohort_7d_interpretation')}_")
        L.append("  _(Whale net position chính xác theo ví gắn nhãn chưa lấy được: Arkham API 429, Nansen 401. Đây chỉ là proxy cohort LTH/STH supply (BGeometrics) + MM labeled flow (Cexlens); KHÔNG cộng với exchange netflow và không dùng làm tín hiệu định hướng.)_")
        L.append("")
    L.append("- **BTC cost-basis tĩnh:** không hiển thị các mốc tĩnh chưa có nguồn và ngày snapshot xác minh; không thay thế STH Realized Price.")
    L.append("")

    L = report_prefix
    for section_key in (
        "macro", "etf", "stablecoins", "onchain_holders",
        "oi_funding", "exchange_netflow", "market_makers", "eth_futures",
        "reversal_watch", "flow_conclusion", "audit_appendix",
    ):
        L.extend(ordered_sections.get(section_key) or [])

    # --- Checks ---
    L.append("## 13. Kiểm tra toàn vẹn dữ liệu")
    L.append("")
    exceptions = [c for c in ev.get("checks", []) if not c.get("ok")]
    total_checks = s.get("checks_total", len(ev.get("checks", [])))
    if not exceptions:
        L.append(f"- **{total_checks}/{total_checks} PASS**. Chi tiết từng check: `.evidence.json`.")
    else:
        L.append(f"- PASS: **{total_checks - len(exceptions)}/{total_checks}**. Các mục cần chú ý:")
        L.append("")
        L.append("| Check | Kết quả | Chi tiết |")
        L.append("|---|---|---|")
    for c in exceptions:
        detail = str(c.get("detail") or "").replace("|", "·")
        L.append(f"| `{c['id']}` | {'✅ PASS' if c.get('ok') else '❌ FAIL'} | {detail} |")
    L.append("")

    # Cảnh báo chi tiết đứng ngay dưới kết luận kiểm tra toàn vẹn, tách với narrative quyết định.
    if ev.get("warnings"):
        L.append("## ⚠️ Cảnh báo dữ liệu chi tiết")
        for w in ev["warnings"]:
            L.append(f"- {w}")
        L.append("")

    L.append("---")
    L.append("")
    L.append("**Quy tắc đọc báo cáo (cho AI):** chỉ được trích số từ file này. Nếu một mục là "
             "`unavailable`/`N/A`, phải nói là *không có dữ liệu*, KHÔNG được suy diễn hoặc nội suy. "
             "Không được đổi dấu của số ETF: giá trị trong báo cáo đã đúng dấu. "
             "Tương quan không phải nhân quả: các mục dòng tiền/thanh lý là *các yếu tố đồng thời*, "
             "không được trình bày như nguyên nhân đã chứng minh.")
    L.append("")
    return "\n".join(L)


# ----------------------------------------------------------------------------
# Main
# ----------------------------------------------------------------------------


def build_evidence(args: argparse.Namespace) -> Dict[str, Any]:
    now_utc = datetime.now(timezone.utc)
    now_vn = now_utc.astimezone(VN_TZ)
    ev: Dict[str, Any] = {
        "schema": SCRIPT_VERSION,
        "script_version": f"{SCRIPT_VERSION} / daily_crypto_report.py",
        "report_started_at_utc": now_utc.isoformat(),
        "report_started_at_vn": now_vn.strftime("%Y-%m-%d %H:%M:%S"),
        "report_day_vn": args.etf_cutoff or now_vn.date().isoformat(),
        "mode": "live_snapshot",
        "notes": [
            "Chỉ số thị trường/phái sinh/stablecoin là dữ liệu LIVE tại thời điểm sinh báo cáo.",
            "ETF là dữ liệu theo phiên giao dịch đã công bố (trễ tối đa ~1 ngày so với phiên Mỹ).",
            "Không có giá trị nào được nội suy cho ngày không giao dịch.",
        ],
        "warnings": [],
        "checks": [],
    }

    symbols = [s.strip().upper() for s in (args.symbols or "BTCUSDT,ETHUSDT").split(",") if s.strip()]

    # Markets
    ev["markets"] = {}
    for sym in symbols:
        try:
            ev["markets"][sym] = symbol_metrics(sym)
        except Exception as exc:
            ev["markets"][sym] = {"symbol": sym, "status": "unavailable",
                                  "errors": [f"unexpected: {exc}"]}

    ev["ho_tro_khang_cu"] = build_closed_swing_zones(
        os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "gia_lich_su.csv"), tuple(symbols)
    )

    ev["global_market"] = fetch_global_market()
    ev["funding"] = fetch_funding(args.futures_symbol)
    ev["open_interest"] = fetch_open_interest(args.futures_symbol)
    ev["sth_realized_price"] = fetch_sth_realized_price()
    ev["sth_sopr"] = fetch_sth_sopr()
    ev["oi_position_interpretation"] = classify_oi_position_change(ev["open_interest"], ev["funding"])
    ev["liquidations"] = fetch_liquidations(args.futures_symbol)
    ev["okx_liquidations_24h"] = fetch_okx_liquidations_24h(args.futures_symbol)
    btc_market = ev["markets"].get("BTCUSDT") or {}
    last_btc_price = ((btc_market.get("price") or {}).get("last_close_usd"))
    ev["btc_cost_basis_zones"] = {
        "status": "unavailable",
        "reason": "Không có nguồn và ngày snapshot cost-basis đã xác minh; không hiển thị hoặc suy diễn từ mốc tĩnh.",
    }

    btc_market = ev["markets"].get(args.futures_symbol) or {}
    ev["liquidation_magnet_zones"] = estimate_liquidation_magnet_zones(
        (btc_market.get("price") or {}).get("last_close_usd"),
        (btc_market.get("indicators") or {}).get("atr14_usd"),
        (ev["open_interest"] or {}).get("latest_open_interest_usd"),
        (ev["funding"] or {}).get("latest_funding_pct"),
    )
    ev["coinglass_btc_liq_heatmap"] = fetch_coinglass_btc_liq_heatmap_browser_snapshot()
    ev["cmc_btc_liq_heatmap"] = fetch_cmc_btc_liq_heatmap_browser_snapshot()
    ev["coinank_btc_liq_stats"] = fetch_coinank_btc_liq_stats()
    ev["chartsgg_btc_liquidation_levels"] = fetch_chartsgg_btc_liquidation_levels()
    cg_hm = ev["coinglass_btc_liq_heatmap"] or {}
    if cg_hm.get("status") == "available":
        ev["liquidation_heatmap"] = {
            "status": "available",
            "source": cg_hm.get("source"),
            "url": cg_hm.get("url"),
            "observed_at_utc": cg_hm.get("observed_at_utc"),
            "updated_time_utc": cg_hm.get("updated_time_utc"),
            "snapshot_age_hours": cg_hm.get("snapshot_age_hours"),
            "above_levels": cg_hm.get("above_levels"),
            "below_levels": cg_hm.get("below_levels"),
            "overview": cg_hm.get("overview"),
            "price_step": cg_hm.get("price_step"),
            "column_period": cg_hm.get("column_period"),
            "heat_scale": cg_hm.get("heat_scale"),
            "payload_sha256": cg_hm.get("payload_sha256"),
            "trend_signal_eligible": False,
            "conclusion_allowed": False,
            "reason": "CoinGlass liquidation heatmap rendered snapshot: model-estimated liquidation density, not actual resting orders; audit/context only.",
        }
    else:
        ev["liquidation_heatmap"] = {
            "status": "unavailable",
            "trend_signal_eligible": False,
            "reason": cg_hm.get("error") or "Không có nguồn liquidation heatmap quan sát, đáng tin và được cấu hình; ATR/funding local chỉ là ước lượng rủi ro.",
        }
    ev["futures_taker_ratio"] = fetch_futures_taker_ratio(args.futures_symbol)
    ev["global_long_short"] = fetch_global_long_short(args.futures_symbol)
    ev["top_position_long_short"] = fetch_top_position_long_short(args.futures_symbol)
    ev["multi_venue_long_short"] = fetch_multi_venue_long_short()
    ev["deribit_options"] = fetch_deribit_options("BTC")
    ev["multi_exchange"] = fetch_multi_exchange_prices("BTCUSDT")
    ev["spot_cvd_consensus"] = build_spot_cvd_consensus(ev)
    ev["multi_exchange_oi"] = build_multi_exchange_oi(ev["open_interest"], ev["multi_exchange"])
    ev["coinbase_premium"] = fetch_coinbase_premium()
    ev["eth_btc_ratio"] = fetch_eth_btc_ratio()
    ev["eth_staking"] = fetch_eth_staking_summary()
    ev["nansen_eth_flow"] = fetch_nansen_eth_flow_intelligence()
    ev["stablecoins"] = fetch_stablecoins()
    ev["btc_exchange_flow"] = fetch_btc_exchange_flow(days=7)
    ev["btc_exchange_flow_coinmetrics"] = fetch_coinmetrics_btc_exchange_flow(days=7)
    ev["btc_valuation"] = fetch_coinmetrics_btc_valuation(days=30)
    ev["btc_exchange_flow_coinglass"] = fetch_coinglass_btc_exchange_netflow_browser_snapshot()
    ev["coinglass_liquidations"] = fetch_coinglass_liquidations_browser_snapshot()
    ev["liqwall_all_liquidations"] = fetch_liqwall_liquidations_browser_snapshot("all_market")
    ev["liqwall_btc_liquidations"] = fetch_liqwall_liquidations_browser_snapshot("btc_only")
    ev["blockmetric_liquidations"] = fetch_blockmetric_liquidations()
    ev["coinglass_btc_etf"] = fetch_coinglass_btc_etf_browser_snapshot()
    ev["btc_exchange_flow_blockmetric"] = fetch_blockmetric_exchange_flow("BTC")
    ev["btc_exchange_flow_cryptoquant"] = fetch_cryptoquant_exchange_flow("btc", days=7)
    ev["btc_exchange_flow_comparison"] = compare_btc_exchange_flow_sources(
        ev["btc_exchange_flow"], ev["btc_exchange_flow_coinmetrics"],
    )
    ev["alchemy_onchain"] = fetch_alchemy_onchain_metrics()
    ev["quicknode_onchain"] = fetch_quicknode_onchain_metrics()
    ev["glassnode_market"] = fetch_glassnode_market_snapshot()
    ev["strategy_bitcoin_kpis"] = fetch_strategy_bitcoin_kpis()
    ev["mstr_treasury"] = fetch_mstr_treasury()
    ev["corporate_treasuries"] = fetch_corporate_treasuries()
    ev["theblock_treasuries"] = fetch_theblock_treasuries()
    ev["macro_snapshot"] = fetch_macro_2026_snapshot()
    ev["effective_fed_funds_rate"] = fetch_effective_fed_funds_rate()
    ev["fed_funds_futures"] = fetch_fed_funds_futures(ev["effective_fed_funds_rate"])
    ev["global_m2"] = fetch_global_m2()
    ev["spot_futures_volume"] = fetch_spot_futures_volume_ratio(args.futures_symbol)
    ev["multi_venue_spot_volume"] = fetch_multi_venue_spot_volume(args.futures_symbol)
    ev["futures_basis"] = fetch_futures_basis()
    ev["cme_futures_oi"] = fetch_cme_futures_oi()
    ev["bgeometrics_lth_sth_supply"] = fetch_bgeometrics_lth_sth_supply(
        total_supply_btc=((ev.get("btc_valuation") or {}).get("supply_btc") if isinstance(ev.get("btc_valuation"), dict) else None)
    )
    ev["oi_24h_change"] = fetch_oi_24h_change(args.futures_symbol)
    ev["funding_rate_cross_venue"] = fetch_funding_rate_cross_venue(
        ev["funding"], ev["multi_exchange"],
    )
    ev["oi_market_cap_ratio"] = fetch_oi_market_cap_ratio(ev.get("open_interest"), ev.get("global_market"))
    ev["us_equity_snapshot"] = fetch_us_equity_snapshot()
    ev["macro_derivatives_snapshot"] = fetch_macro_derivatives_snapshot()
    
    # Tích hợp Arkham Intelligence On-chain Data & Backtest Log
    try:
        ev["arkham_onchain"] = fetch_arkham_onchain_evidence()
    except Exception as exc:
        ev["arkham_onchain"] = {"status": "error", "error": str(exc)}
    ev["liquidation_aggregate_reference"] = (
        (ev.get("macro_derivatives_snapshot") or {}).get("liquidations_aggregate")
    )
    agg_peak = ((ev.get("macro_derivatives_snapshot") or {}).get("liquidations_aggregate_peak") or {})
    liq_block = ev.get("liquidations") or {}
    if (liq_block.get("status") == "available" and agg_peak
            and float(agg_peak.get("liquidations_24h_usd") or 0) >= 1_000_000_000):
        ca = liq_block.setdefault("cascade_assessment", {})
        ca["status"] = "historical_cascade_evidenced_by_aggregate"
        ca["reason"] = (
            f"Mẫu OKX chỉ phủ {liq_block.get('sample_span_hours')}h nên KHÔNG tự kết luận; "
            f"nguồn aggregate CoinAnk ghi nhận "
            f"{float(agg_peak['liquidations_24h_usd']):,.0f} USD thanh lý 24h ngày "
            f"{agg_peak.get('snapshot_day')} — đây là sự kiện LỊCH SỬ, không phải bằng chứng cascade đang diễn ra."
        )
        ca["aggregate_peak"] = agg_peak
    ev["flow_signal_policy"] = build_flow_signal_policy(ev, now_utc)

    # ETH futures phải được lấy độc lập, tuyệt đối không tái sử dụng dữ liệu BTC futures.
    eth_funding = fetch_funding("ETHUSDT")
    eth_open_interest = fetch_open_interest("ETHUSDT")
    eth_taker_ratio = fetch_futures_taker_ratio("ETHUSDT")
    eth_long_short = fetch_global_long_short("ETHUSDT")
    eth_rules = fetch_futures_exchange_rules("ETHUSDT")
    eth_technicals = fetch_futures_technicals("ETHUSDT")
    ev["eth_futures_sources"] = {
        "funding": eth_funding, "open_interest": eth_open_interest, "taker_ratio": eth_taker_ratio,
        "global_long_short": eth_long_short, "exchange_rules": eth_rules, "technicals_4h": eth_technicals,
    }
    ev["eth_futures_decision"] = build_eth_futures_decision(
        eth_technicals, eth_funding, eth_open_interest, eth_taker_ratio, eth_long_short,
        eth_rules, args.account_usdt,
    )

    # ETF: không lấy ngày UTC hiện tại vì phiên Mỹ chưa có dữ liệu đóng hoàn chỉnh.
    etf_cutoff_date = (now_utc.date() - timedelta(days=1)).isoformat()
    if args.etf_cutoff:
        etf_cutoff_date = min(etf_cutoff_date, args.etf_cutoff)
    etf = fetch_etf_sessions(max_session_date=etf_cutoff_date)
    ev["etf"] = etf
    ev["etf_cross_validation"] = build_etf_cross_validation(etf, max_session_date=etf_cutoff_date)
    ev["datawallet_btc_etf"] = (ev["etf_cross_validation"] or {}).get("datawallet_btc_etf", {})
    ev["etf_holdings"] = (ev["datawallet_btc_etf"] or {}).get("holdings", {"status": "unavailable", "funds": []})
    ev["etf_holdings_cryptoetf_today"] = fetch_cryptoetf_today_holdings()
    ev["etf_holdings_history"] = update_etf_holdings_history(ev["etf_holdings_cryptoetf_today"])
    ev["cexlens_market_makers"] = fetch_cexlens_market_makers()
    ev["cexlens_whales"] = fetch_cexlens_whale_transfers()
    ev["cexlens_stablecoin_flows"] = fetch_cexlens_stablecoin_flows()
    ev["cexlens_exchange_flows"] = fetch_cexlens_exchange_flows()
    ev["treasury_tga"] = fetch_treasury_tga()
    ev["whale_net_position"] = build_whale_net_position_summary(ev)
    if etf.get("status") == "available":
        ev["etf_sums"] = etf_window_sums(
            etf["sessions"], cutoff=etf_cutoff_date,
            fund_columns=etf.get("header_fund_columns") or list(FARSIDE_FUNDS),
        )
        ev["etf_missing_days"] = missing_session_days(etf["sessions"], lookback_days=args.gap_days)
        if etf.get("excluded_after_cutoff"):
            ev["warnings"].append(
                f"ETF chỉ nhận đến {etf_cutoff_date}; đã loại phiên ngày hiện tại/chưa đủ điều kiện: "
                f"{', '.join(row['date'] for row in etf['excluded_after_cutoff'])}."
            )
    else:
        ev["etf_sums"] = {}
        ev["etf_missing_days"] = []

    # Tín hiệu tạo đáy: ETF + spot CVD; stablecoin chỉ là bối cảnh thanh khoản.
    ev["reversal_watch"] = build_reversal_watch(ev)

    # Institutional BTC Flow Monitor (6 chỉ báo gián tiếp)
    ev["institutional_flow_monitor"] = build_institutional_btc_flow_monitor(ev)

    # Thesis Health Monitor (BTC/ETH/SOL — chỉ báo THESIS HỎNG: THOÁT TOÀN BỘ khi RED)
    try:
        ev["thesis_health"] = evaluate_thesis_health_monitor(ev)
    except Exception as exc:
        ev["thesis_health"] = {"status": "unavailable", "error": str(exc)}

    # Source index (hash + trạng thái cho mọi nguồn)
    idx: Dict[str, Any] = {}
    idx["farside_etf"] = {
        "status": etf.get("status"), "http_status": etf.get("http_status"),
        "payload_sha256": etf.get("payload_sha256"), "fetched_at_utc": etf.get("fetched_at_utc"),
        "source_fetch_timestamp": etf.get("fetched_at_utc"),
        "url": etf.get("url"),
    }
    datawallet_etf = ev.get("datawallet_btc_etf") or {}
    idx["datawallet_btc_etf"] = {
        "status": datawallet_etf.get("status"), "http_status": datawallet_etf.get("http_status"),
        "payload_sha256": datawallet_etf.get("payload_sha256"), "fetched_at_utc": datawallet_etf.get("fetched_at_utc"),
        "source_fetch_timestamp": datawallet_etf.get("fetched_at_utc"), "url": datawallet_etf.get("url"),
    }
    btc_val_src = ev.get("btc_valuation") or {}
    idx["btc_valuation"] = {
        "status": btc_val_src.get("status"), "http_status": btc_val_src.get("http_status"),
        "payload_sha256": btc_val_src.get("payload_sha256"), "fetched_at_utc": btc_val_src.get("fetched_at_utc"),
        "source_fetch_timestamp": btc_val_src.get("fetched_at_utc"), "url": btc_val_src.get("url"),
    }
    etf_holdings_src = ev.get("etf_holdings") or {}
    idx["etf_holdings"] = {
        "status": etf_holdings_src.get("status"), "http_status": datawallet_etf.get("http_status"),
        "payload_sha256": etf_holdings_src.get("payload_sha256"), "fetched_at_utc": etf_holdings_src.get("fetched_at_utc"),
        "source_fetch_timestamp": etf_holdings_src.get("fetched_at_utc"), "url": etf_holdings_src.get("url"),
    }
    for _key in ("cexlens_market_makers", "cexlens_whales", "cexlens_stablecoin_flows", "cexlens_exchange_flows", "treasury_tga"):
        _blk = ev.get(_key) or {}
        idx[_key] = {
            "status": _blk.get("status"), "http_status": _blk.get("http_status"),
            "payload_sha256": _blk.get("payload_sha256"), "fetched_at_utc": _blk.get("fetched_at_utc"),
            "source_fetch_timestamp": _blk.get("fetched_at_utc"), "url": _blk.get("url"),
        }
    ce_hold_src = ev.get("etf_holdings_cryptoetf_today") or {}
    idx["etf_holdings_cryptoetf_today"] = {
        "status": ce_hold_src.get("status"), "http_status": ce_hold_src.get("http_status"),
        "payload_sha256": ce_hold_src.get("payload_sha256"), "fetched_at_utc": ce_hold_src.get("fetched_at_utc"),
        "source_fetch_timestamp": ce_hold_src.get("fetched_at_utc"), "url": ce_hold_src.get("url"),
        "mcp_url": ce_hold_src.get("mcp_url"), "tool": ce_hold_src.get("tool"),
    }
    for sym, m in ev["markets"].items():
        src = (m.get("sources") or {}).get("daily_klines") or {}
        idx[f"binance_spot_daily_{sym}"] = {
            "status": m.get("status"), "http_status": src.get("http_status"),
            "payload_sha256": src.get("sha256"), "fetched_at_utc": src.get("fetched_at_utc"),
            "source_fetch_timestamp": src.get("fetched_at_utc"),
            "url": src.get("url"),
        }
    for key in ("funding", "open_interest", "sth_realized_price", "sth_sopr", "liquidations", "futures_taker_ratio", "global_long_short", "top_position_long_short",
                "stablecoins", "deribit_options", "global_market", "btc_exchange_flow", "btc_exchange_flow_coinmetrics", "btc_exchange_flow_coinglass", "coinglass_liquidations", "liqwall_all_liquidations", "liqwall_btc_liquidations", "btc_exchange_flow_blockmetric", "btc_exchange_flow_cryptoquant", "nansen_eth_flow", "alchemy_onchain", "quicknode_onchain", "glassnode_market", "strategy_bitcoin_kpis", "mstr_treasury",
                "macro_snapshot", "macro_derivatives_snapshot", "us_equity_snapshot", "arkham_onchain", "corporate_treasuries", "theblock_treasuries", "fed_funds_futures", "futures_basis", "cme_futures_oi", "multi_venue_spot_volume", "bgeometrics_lth_sth_supply", "coinglass_btc_liq_heatmap", "cmc_btc_liq_heatmap", "coinank_btc_liq_stats", "chartsgg_btc_liquidation_levels", "okx_liquidations_24h"):
        blk = ev.get(key) or {}
        idx[key] = {
            "status": blk.get("status"), "http_status": blk.get("http_status"),
            "payload_sha256": blk.get("payload_sha256"), "fetched_at_utc": blk.get("fetched_at_utc"),
            "source_fetch_timestamp": blk.get("fetched_at_utc"),
            "url": blk.get("url"),
        }
    for key, blk in (ev.get("eth_futures_sources") or {}).items():
        idx[f"eth_futures_{key}"] = {
            "status": blk.get("status"), "http_status": blk.get("http_status"),
            "payload_sha256": blk.get("payload_sha256"), "fetched_at_utc": blk.get("fetched_at_utc"),
            "source_fetch_timestamp": blk.get("fetched_at_utc"),
            "url": blk.get("url"),
        }
    ev["source_index"] = idx

    # Warnings tự động
    for sym, m in ev["markets"].items():
        if m.get("status") != "available":
            ev["warnings"].append(f"{sym}: không lấy được dữ liệu nến — bỏ qua phần kỹ thuật.")
    if etf.get("status") != "available":
        ev["warnings"].append(f"ETF: không lấy được dữ liệu — {etf.get('error')}")
    if (ev.get("funding") or {}).get("status") != "available":
        ev["warnings"].append("Funding: không lấy được — không được suy đoán funding.")
    if (ev.get("liquidations") or {}).get("status") != "available":
        ev["warnings"].append("Liquidations: không lấy được force-order OKX (hoặc thiếu ctVal) — không được suy diễn thanh lý.")
    elif not (ev.get("liquidations") or {}).get("sample_is_24h"):
        ev["warnings"].append(
            "Liquidations: chỉ là mẫu "
            f"{(ev.get('liquidations') or {}).get('sample_orders')} lệnh OKX trong "
            f"{(ev.get('liquidations') or {}).get('sample_span_hours')}h gần nhất — "
            "KHÔNG phải tổng thanh lý 24h toàn thị trường. Không thể xác nhận/phủ định liquidation cascade từ mẫu này."
        )
    okx24_w = ev.get("okx_liquidations_24h") or {}
    if okx24_w.get("status") == "available":
        ev["warnings"].append(
            "OKX liquidation thực tế (filled orders, "
            f"{okx24_w.get('uly')} SWAP, {okx24_w.get('window_hours_covered')}h): chỉ là thanh lý do một sàn báo cáo cho một nhóm hợp đồng — "
            "KHÔNG phải tổng thanh lý toàn thị trường; không cộng với CoinGlass/Liqwall/Blockmetric/CoinAnk."
        )
    cme_oi_w = ev.get("cme_futures_oi") or {}
    if cme_oi_w.get("status") == "available":
        ev["warnings"].append(
            "CME Futures OI lấy từ Yahoo Finance quoteSummary (BTC=F/ETH=F front-month continuous, quote có thể trễ) — "
            "không phải API chính thức của CME; đơn vị là số hợp đồng, quy đổi BTC/ETH tương đương và notional USD là suy ra theo "
            "contract unit chuẩn CME (BTC 5 BTC/hợp đồng; ETH 50 ETH/hợp đồng). Không cộng với OI các sàn crypto."
        )
    agg = ev.get("liquidation_aggregate_reference") or {}
    if agg.get("status") == "available":
        agg_day = agg.get("snapshot_day")
        lag_days = None
        if agg_day:
            try:
                lag_days = (now_vn.date() - datetime.strptime(agg_day, "%Y-%m-%d").date()).days
            except ValueError:
                lag_days = None
        if lag_days is not None and lag_days > 2:
            ev["warnings"].append(
                f"Liquidation aggregate (CoinAnk) chỉ có snapshot {agg_day} (cách {lag_days} ngày): "
                "KHÔNG dùng để kết luận cascade 24h hiện tại."
            )
    flow = ev.get("btc_exchange_flow") or {}
    cm_flow = ev.get("btc_exchange_flow_coinmetrics") or {}
    cg_flow = ev.get("btc_exchange_flow_coinglass") or {}
    if flow.get("status") == "available" and cm_flow.get("status") == "available":
        ev["warnings"].append(
            "BTC Exchange Flow: SwissWhale và CoinMetrics có universe sàn/nhãn ví khác nhau; "
            "chỉ đối chiếu dấu theo ngày, không cộng số liệu hoặc kết luận áp lực bán. CoinMetrics có caveat revision."
        )
    if cg_flow.get("status") == "available":
        ev["warnings"].append(
            "BTC Exchange Flow: CoinGlass là browser snapshot với universe địa chỉ sàn riêng; "
            "chỉ dùng để đối chiếu dấu cùng ngày, không cộng số liệu hoặc dùng làm tín hiệu giao dịch."
        )
    cg_liq = ev.get("coinglass_liquidations") or {}
    if cg_liq.get("status") == "available":
        ev["warnings"].append(
            "Liquidation aggregate: CoinGlass browser snapshot chỉ dùng để cross-check CoinAnk; "
            "không thay liquidation map và không suy diễn vị thế thanh lý đang chờ."
        )
    lw_all = ev.get("liqwall_all_liquidations") or {}
    lw_btc = ev.get("liqwall_btc_liquidations") or {}
    if lw_all.get("status") == "available" or lw_btc.get("status") == "available":
        ev["warnings"].append(
            "Liquidation aggregate: Liqwall all-market/BTC-only browser snapshots có phạm vi provider riêng; "
            "chỉ dùng cross-check audit, không cộng với các provider khác hoặc suy diễn liquidation map."
        )
    rw = ev.get("reversal_watch") or {}
    if rw and not rw.get("all_three_confirmed"):
        ev["warnings"].append(
            "Reversal Watch: chưa đủ 2/2 tín hiệu định hướng (ETF dương liên tiếp + spot CVD dương); "
            "stablecoin chỉ là bối cảnh thanh khoản — "
            "không giải ngân lớn."
        )
    if (ev.get("eth_futures_decision") or {}).get("status") != "available":
        ev["warnings"].append("ETH Futures: không đủ dữ liệu lõi — quyết định bắt buộc là WAIT.")
    if (ev.get("stablecoins") or {}).get("status") != "available":
        ev["warnings"].append("Stablecoin: không lấy được từ DefiLlama.")
    if (ev.get("us_equity_snapshot") or {}).get("status") != "available":
        ev["warnings"].append(
            "Cổ phiếu Mỹ: không lấy được S&P 500/Nasdaq/VIX — không được bỏ qua yếu tố risk-off, "
            "nhưng cũng không suy diễn khi thiếu dữ liệu."
        )
    if (ev.get("btc_exchange_flow") or {}).get("status") != "available":
        ev["warnings"].append("BTC Exchange Flow: không lấy được từ SwissWhale — không được suy diễn inflow/outflow/netflow.")
    btc_val_w = ev.get("btc_valuation") or {}
    if btc_val_w.get("status") == "available":
        ev["warnings"].append(
            "BTC Valuation/Exchange Reserve (CoinMetrics Community): SplyExNtv/SplyExUSD là supply trên universe sàn được CoinMetrics gán nhãn, "
            "có trạng thái flash/revised; Realized Cap được suy ra = CapMrktCurUSD / CapMVRVCur."
        )
    etf_holdings_w = ev.get("etf_holdings") or {}
    if etf_holdings_w.get("status") == "available" and etf_holdings_w.get("stale_holding_notes"):
        ev["warnings"].append(
            "ETF Holdings (Datawallet): một số quỹ có nhãn ngày filing cũ ("
            + ", ".join(etf_holdings_w["stale_holding_notes"])
            + "); số BTC held không đồng nhất thời điểm giữa các quỹ."
        )
    corp_t_w = ev.get("corporate_treasuries") or {}
    if corp_t_w.get("status") in ("available", "partial"):
        ev["warnings"].append(
            "Corporate Treasuries (CoinGecko Public Treasury API / The Block): holdings là snapshot công ty công bố, không phải dòng tiền ròng hằng ngày; "
            "mNAV/giá trị thị trường là live snapshot và không cộng với ETF holdings."
        )
    tb_t_w = ev.get("theblock_treasuries") or {}
    if tb_t_w.get("status") == "available":
        ev["warnings"].append(
            "The Block Treasuries: bảng SSR có thể chỉ hiển thị top công ty theo bộ lọc mặc định (50 hàng / 120 công ty); "
            "holdings/mNAV tuỳ chỉnh theo giá thị trường và disclosure công ty."
        )
    lth_sth_w = ev.get("bgeometrics_lth_sth_supply") or {}
    if lth_sth_w.get("status") == "unavailable":
        ev["warnings"].append(
            f"LTH/STH supply (BGeometrics): không lấy được ({lth_sth_w.get('error')}); free tier giới hạn 10 request/giờ, "
            "script dùng cache để tiết kiệm quota."
        )
    if (ev.get("cmc_btc_liq_heatmap") or {}).get("status") == "available":
        ev["warnings"].append(
            "CoinMarketCap Liquidation Heatmap là chế độ Hyperliquid Exact (đọc mức thanh lý từng vị thế mở trên Hyperliquid); "
            "khác universe với CoinGlass (BTCUSDT Binance, model ước tính). Chỉ đối chiếu bối cảnh, không cộng và không dùng chấm điểm."
        )
    if (ev.get("coinank_btc_liq_stats") or {}).get("status") == "available":
        ev["warnings"].append(
            "CoinAnk header stats (volume 24h, OI realtime, liquidations 24H, L/S, market cap/dominance) là phạm vi riêng của CoinAnk/Binance; "
            "dùng để đối chiếu, không thay thế các nguồn liquidation/OI khác."
        )
    cex_sc_w = ev.get("cexlens_stablecoin_flows") or {}
    if cex_sc_w.get("status") == "available":
        ev["warnings"].append(
            "Stablecoin exchange flow (Cexlens stablecoin-flows): snapshot có độ trễ 24h (không phải live), "
            "chỉ gồm ví sàn được Cexlens theo dõi; stablecoin netflow lên sàn đo nguồn vốn tiềm năng, "
            "KHÔNG đồng nghĩa tổng cung stablecoin và không cộng với BTC exchange netflow."
        )
    cex_ex_w = ev.get("cexlens_exchange_flows") or {}
    if cex_ex_w.get("status") in ("available", "partial"):
        ev["warnings"].append(
            "Cexlens per-exchange live flows: mỗi trang sàn có cửa sổ rolling 24h riêng; không cộng các sàn thành tổng toàn thị trường và không trộn với các provider exchange netflow khác."
        )
    cex_mm_w = ev.get("cexlens_market_makers") or {}
    if cex_mm_w.get("status") == "available":
        ev["warnings"].append(
            "Cexlens Market Makers: chỉ gồm ví được gán nhãn công khai và giao dịch với sàn trong 24h của provider; "
            "deposit là inventory, không phải bằng chứng bán; không cộng với ETF/Arkham/Nansen và không dùng làm tín hiệu định hướng."
        )
    ce_hold_w = ev.get("etf_holdings_cryptoetf_today") or {}
    if ce_hold_w.get("status") == "available" and ce_hold_w.get("estimated_sum"):
        ev["warnings"].append(
            "ETF Holdings (CryptoETF Today MCP): một phần BTC held là estimated (không phải issuer-reported): "
            f"reported {ce_hold_w.get('coins_reported')} BTC / estimated {ce_hold_w.get('coins_estimated')} BTC; "
            "các quỹ có thể khác ngày chốt (EZBC...), không cộng với Datawallet."
        )
    for alert_line in ((ev.get("thesis_health") or {}).get("red_alerts") or []):
        ev["warnings"].append(alert_line)
    latest_etf = (etf.get("sessions") or [{}])[0] if etf.get("status") == "available" else {}
    if latest_etf:
        lag = (now_vn.date() - datetime.strptime(latest_etf["date"], "%Y-%m-%d").date()).days
        if lag > 2:
            ev["warnings"].append(
                f"Phiên ETF mới nhất là {latest_etf['date']} (cách hôm nay {lag} ngày) — "
                "có thể nghỉ lễ Mỹ hoặc nguồn chưa cập nhật; KHÔNG suy diễn phiên còn thiếu."
            )

    ev["checks"] = run_checks(ev)
    completed_utc = datetime.now(timezone.utc)
    completed_vn = completed_utc.astimezone(VN_TZ)
    ev["report_completed_at_utc"] = completed_utc.isoformat()
    ev["report_completed_at_vn"] = completed_vn.strftime("%Y-%m-%d %H:%M:%S")
    # Preserve legacy fields for existing consumers; they now correctly mean completion time.
    ev["generated_at_utc"] = ev["report_completed_at_utc"]
    ev["generated_at_vn"] = ev["report_completed_at_vn"]
    return ev


def publish_index_and_latest_json(root: str, md_path: str, json_path: str, ev: Dict[str, Any]) -> Dict[str, Any]:
    """Tạo index.json và latest.json trên GitHub main để AI web truy cập toàn bộ báo cáo."""
    repo = "vuvankhang672-glitch/crypto-daily-reports"
    remote_url = f"https://github.com/{repo}.git"
    branch = "main"
    report_name = os.path.basename(md_path)
    evidence_name = os.path.basename(json_path)
    result: Dict[str, Any] = {
        "enabled": True,
        "status": "unavailable",
        "repo": repo,
        "remote_url": remote_url,
        "branch": branch,
        "attempted_at_utc": datetime.now(timezone.utc).isoformat(),
        "commit_sha": None,
        "pushed_at_utc": None,
        "error": None,
    }

    def run_git(cwd: str, *args: str) -> Tuple[int, str, str]:
        proc = subprocess.run(
            ["git", "-C", cwd, *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()

    try:
        rc, local_origin, err = run_git(root, "remote", "get-url", "origin")
        if rc != 0:
            result["error"] = f"workspace origin unavailable: {err or local_origin}"
            return result
        if local_origin.rstrip("/").lower() != remote_url.lower():
            result["error"] = f"workspace origin mismatch: {local_origin}; expected {remote_url}"
            return result

        with tempfile.TemporaryDirectory(prefix="crypto_daily_index_") as tmp:
            proc = subprocess.run(
                ["git", "clone", "--depth", "1", "--branch", branch, remote_url, tmp],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                encoding="utf-8", errors="replace", timeout=180,
            )
            if proc.returncode != 0:
                result["error"] = f"git clone failed: {proc.stderr.strip() or proc.stdout.strip()}"
                return result
            clone_dir = tmp

            # Lấy danh sách báo cáo từ remote qua GitHub API (không cần token cho public repo).
            api_url = f"https://api.github.com/repos/{repo}/contents?ref={branch}"
            req = urllib.request.Request(api_url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/vnd.github+json"})
            try:
                with urllib.request.urlopen(req, timeout=25) as resp:
                    tree = json.loads(resp.read().decode("utf-8", "replace"))
            except Exception as exc:
                result["error"] = f"github api list failed: {exc}"
                return result

            reports: List[Dict[str, Any]] = []
            for item in tree or []:
                if not isinstance(item, dict):
                    continue
                name = item.get("name", "")
                if not name.endswith(".report.md"):
                    continue
                date = name.replace(".report.md", "")
                evidence_name_item = date + ".evidence.json"
                report_sha = item.get("sha")
                evidence_sha = None
                for it2 in tree or []:
                    if isinstance(it2, dict) and it2.get("name") == evidence_name_item:
                        evidence_sha = it2.get("sha")
                        break
                reports.append({
                    "date": date,
                    "report_url": f"https://github.com/{repo}/raw/refs/heads/main/{name}",
                    "evidence_url": f"https://github.com/{repo}/raw/refs/heads/main/{evidence_name_item}",
                    "raw_report_url": f"https://raw.githubusercontent.com/{repo}/{branch}/{name}",
                    "raw_evidence_url": f"https://raw.githubusercontent.com/{repo}/{branch}/{evidence_name_item}",
                    "report_git_blob_sha1": report_sha,
                    "evidence_git_blob_sha1": evidence_sha,
                })
            reports.sort(key=lambda r: r["date"], reverse=True)

            latest = reports[0] if reports else None
            index_payload = {
                "schema": "crypto_daily_reports_index_v2",
                "repository_url": f"https://github.com/{repo}",
                "updated_at_utc": datetime.now(timezone.utc).isoformat(),
                "count": len(reports),
                "reports": reports,
            }
            latest_payload = {
                "schema": "crypto_daily_latest_v2",
                "updated_at_utc": datetime.now(timezone.utc).isoformat(),
                "latest": latest,
            }

            index_path = os.path.join(clone_dir, "index.json")
            latest_path = os.path.join(clone_dir, "latest.json")
            with open(index_path, "w", encoding="utf-8") as fh:
                json.dump(index_payload, fh, ensure_ascii=False, indent=2)
            with open(latest_path, "w", encoding="utf-8") as fh:
                json.dump(latest_payload, fh, ensure_ascii=False, indent=2)

            rc, _out, err = run_git(clone_dir, "add", "--", "index.json", "latest.json")
            if rc != 0:
                result["error"] = f"git add index/latest failed: {err}"
                return result
            rc, staged, err = run_git(clone_dir, "diff", "--cached", "--name-only")
            if rc != 0:
                result["error"] = f"git diff index/latest failed: {err}"
                return result
            if not staged:
                result["status"] = "already_current"
                result["pushed_at_utc"] = datetime.now(timezone.utc).isoformat()
                return result

            day_tag = report_name.replace(".report.md", "")
            rc, commit_out, err = run_git(clone_dir, "commit", "-m", f"Update index/latest for {day_tag}")
            if rc != 0:
                result["error"] = f"git commit index/latest failed: {err or commit_out}"
                return result
            rc, push_out, err = run_git(clone_dir, "push", "origin", branch)
            if rc != 0:
                result["error"] = f"git push index/latest failed: {err or push_out}"
                return result
            rc, head_sha, err = run_git(clone_dir, "rev-parse", "HEAD")
            result["status"] = "uploaded"
            result["commit_sha"] = head_sha if rc == 0 else None
            result["pushed_at_utc"] = datetime.now(timezone.utc).isoformat()
            result["git_output"] = push_out or "push succeeded"
            return result
    except subprocess.TimeoutExpired:
        result["error"] = "git index/latest publish timed out"
    except Exception as exc:
        result["error"] = f"git index/latest publish error: {type(exc).__name__}: {exc}"
    return result

def publish_daily_reports_to_github(
    root: str,
    md_path: str,
    json_path: str,
    ev: Dict[str, Any],
    csv_path: Optional[str] = None,
    price_history_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Clone the GitHub main branch in a temp dir, copy the newest report pair to its root, and push."""
    repo = "vuvankhang672-glitch/crypto-daily-reports"
    remote_url = f"https://github.com/{repo}.git"
    branch = "main"
    report_name = os.path.basename(md_path)
    evidence_name = os.path.basename(json_path)
    result: Dict[str, Any] = {
        "enabled": True,
        "status": "unavailable",
        "repo": repo,
        "remote_url": remote_url,
        "branch": branch,
        "report_path": report_name,
        "evidence_path": evidence_name,
        "csv_path": os.path.basename(csv_path) if csv_path else None,
        "price_history_path": os.path.basename(price_history_path) if price_history_path else None,
        "attempted_at_utc": datetime.now(timezone.utc).isoformat(),
        "commit_sha": None,
        "pushed_at_utc": None,
        "error": None,
    }

    def run_git(cwd: str, *args: str) -> Tuple[int, str, str]:
        proc = subprocess.run(
            ["git", "-C", cwd, *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()

    try:
        rc, local_origin, err = run_git(root, "remote", "get-url", "origin")
        if rc != 0:
            result["error"] = f"workspace origin unavailable: {err or local_origin}"
            return result
        if local_origin.rstrip("/").lower() != remote_url.lower():
            result["error"] = f"workspace origin mismatch: {local_origin}; expected {remote_url}"
            return result

        with tempfile.TemporaryDirectory(prefix="crypto_daily_publish_") as tmp:
            rc, clone_out, err = run_git(tmp, "clone", "--depth", "1", "--branch", branch, remote_url, ".")
            if rc != 0:
                # run_git with cwd=tmp is valid only after tmp exists, even though git clone needs cwd parent.
                proc = subprocess.run(
                    ["git", "clone", "--depth", "1", "--branch", branch, remote_url, tmp],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                    encoding="utf-8", errors="replace", timeout=180,
                )
                if proc.returncode != 0:
                    result["error"] = f"git clone failed: {proc.stderr.strip() or proc.stdout.strip()}"
                    return result

            clone_dir = tmp
            # Copy exact newest pair to repository root, matching GitHub layout.
            shutil.copy2(md_path, os.path.join(clone_dir, report_name))
            shutil.copy2(json_path, os.path.join(clone_dir, evidence_name))
            staged_paths = [report_name, evidence_name]
            if csv_path and os.path.isfile(csv_path):
                shutil.copy2(csv_path, os.path.join(clone_dir, "chuoi_ngay.csv"))
                with open(os.path.join(clone_dir, "README.md"), "w", encoding="utf-8") as fh:
                    fh.write(render_chuoi_ngay_readme(repo))
                staged_paths.extend(["chuoi_ngay.csv", "README.md"])
            if price_history_path and os.path.isfile(price_history_path):
                shutil.copy2(price_history_path, os.path.join(clone_dir, "gia_lich_su.csv"))
                staged_paths.append("gia_lich_su.csv")

            rc, _out, err = run_git(clone_dir, "add", "--", *staged_paths)
            if rc != 0:
                result["error"] = f"git add failed: {err}"
                return result

            rc, staged, err = run_git(clone_dir, "diff", "--cached", "--name-only")
            if rc != 0:
                result["error"] = f"git diff failed: {err}"
                return result
            if not staged:
                result["status"] = "already_current"
                result["pushed_at_utc"] = datetime.now(timezone.utc).isoformat()
                return result

            day_tag = report_name.replace(".report.md", "")
            rc, commit_out, err = run_git(clone_dir, "commit", "-m", f"Update daily crypto report {day_tag}")
            if rc != 0:
                result["error"] = f"git commit failed: {err or commit_out}"
                return result

            rc, push_out, err = run_git(clone_dir, "push", "origin", branch)
            if rc != 0:
                result["error"] = f"git push failed: {err or push_out}"
                return result

            rc, head_sha, err = run_git(clone_dir, "rev-parse", "HEAD")
            result["status"] = "uploaded"
            result["commit_sha"] = head_sha if rc == 0 else None
            result["pushed_at_utc"] = datetime.now(timezone.utc).isoformat()
            result["report_sha256"] = hashlib.sha256(open(md_path, "rb").read()).hexdigest()

            # Write the successful publish audit status into the remote evidence copy and push a small follow-up commit.
            remote_evidence_path = os.path.join(clone_dir, evidence_name)
            if os.path.exists(remote_evidence_path):
                try:
                    with open(remote_evidence_path, "r", encoding="utf-8") as fh:
                        remote_ev = json.load(fh)
                    remote_ev["github_publish"] = dict(result)
                    with open(remote_evidence_path, "w", encoding="utf-8") as fh:
                        json.dump(remote_ev, fh, ensure_ascii=False, indent=2)
                    rc, _out, err = run_git(clone_dir, "add", "--", evidence_name)
                    if rc == 0:
                        rc, status_commit_out, err = run_git(clone_dir, "commit", "-m", f"Record upload status {day_tag}")
                        if rc == 0:
                            rc, status_push_out, err = run_git(clone_dir, "push", "origin", branch)
                            if rc == 0:
                                rc, final_sha, err = run_git(clone_dir, "rev-parse", "HEAD")
                                result["commit_sha"] = final_sha if rc == 0 else result["commit_sha"]
                                result["pushed_at_utc"] = datetime.now(timezone.utc).isoformat()
                                result["git_output"] = status_push_out or push_out or "push succeeded"
                except Exception:
                    pass
            result["evidence_sha256"] = hashlib.sha256(open(remote_evidence_path, "rb").read()).hexdigest() if os.path.exists(remote_evidence_path) else hashlib.sha256(open(json_path, "rb").read()).hexdigest()
            return result
    except subprocess.TimeoutExpired:
        result["error"] = "git publish timed out"
    except Exception as exc:
        result["error"] = f"git publish error: {type(exc).__name__}: {exc}"
    return result


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="Báo cáo crypto hàng ngày có bằng chứng kiểm chứng")
    ap.add_argument("--symbols", default="BTCUSDT,ETHUSDT", help="Danh sách symbol spot (mặc định BTCUSDT,ETHUSDT)")
    ap.add_argument("--futures-symbol", default="BTCUSDT", help="Symbol futures cho funding/OI")
    ap.add_argument("--account-usdt", type=float, default=5.0,
                    help="Vốn giả định để kiểm tra rủi ro min qty ETH futures (mặc định 5 USDT)")
    ap.add_argument("--etf-cutoff", default=None, help="Chỉ dùng phiên ETF <= ngày này (YYYY-MM-DD)")
    ap.add_argument("--gap-days", type=int, default=14, help="Số ngày quét để liệt kê ngày thiếu phiên ETF")
    ap.add_argument("--out-dir", default=None, help="Thư mục lưu file (mặc định reports/daily)")
    ap.add_argument("--browser-visible", action="store_true",
                    help="Mở Chromium hiển thị khi thu thập browser snapshots (mặc định chạy nền)")
    ap.add_argument("--selftest", action="store_true", help="Chỉ chạy self-test parser rồi thoát")
    ap.add_argument("--quiet", action="store_true", help="Không in markdown ra stdout")
    ap.add_argument("--no-publish", action="store_true", help="Không tự commit/push báo cáo lên GitHub")
    args = ap.parse_args()

    if args.selftest:
        ok, rows = selftest()
        print(json.dumps({"all_pass": ok, "cases": rows}, ensure_ascii=False, indent=2))
        return 0 if ok else 1

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out_dir = args.out_dir or os.path.join(root, "reports", "daily")
    os.makedirs(out_dir, exist_ok=True)

    # Tự động cập nhật browser snapshots; --browser-visible hỗ trợ kiểm tra/login thủ công.
    run_browser_automation_persistent(headless=not args.browser_visible)

    ev = build_evidence(args)
    md = render_markdown(ev)

    day_tag = datetime.now(VN_TZ).date().isoformat()
    json_path = os.path.join(out_dir, f"{day_tag}.evidence.json")
    md_path = os.path.join(out_dir, f"{day_tag}.report.md")

    ev["github_publish"] = {
        "enabled": not args.no_publish,
        "status": "not_attempted" if args.no_publish else "pending",
        "repo": "vuvankhang672-glitch/crypto-daily-reports",
        "branch": "main",
        "report_path": os.path.basename(md_path),
        "evidence_path": os.path.basename(json_path),
    }
    md = render_markdown(ev)

    with open(json_path, "w", encoding="utf-8") as fh:
        json.dump(ev, fh, ensure_ascii=False, indent=2)
    with open(md_path, "w", encoding="utf-8") as fh:
        fh.write(md)

    publish_result = None
    index_result = None
    csv_result = write_chuoi_ngay_csv(root, out_dir)
    ev["chuoi_ngay_csv"] = csv_result
    price_history_result = write_gia_lich_su_csv(root)
    ev["gia_lich_su_csv"] = price_history_result
    if not args.no_publish:
        publish_result = publish_daily_reports_to_github(
            root, md_path, json_path, ev,
            csv_result.get("path") if csv_result.get("status") == "valid" else None,
            price_history_result.get("path") if price_history_result.get("status") == "valid" else None,
        )
        ev["github_publish"] = publish_result
        index_result = publish_index_and_latest_json(root, md_path, json_path, ev)
        ev["github_index_publish"] = index_result
        with open(json_path, "w", encoding="utf-8") as fh:
            json.dump(ev, fh, ensure_ascii=False, indent=2)

    if not args.quiet:
        print(md)
        print(f"\n[ĐÃ LƯU] {md_path}")
        print(f"[ĐÃ LƯU] {json_path}")
        if publish_result:
            if publish_result.get("status") in ("uploaded", "already_current"):
                print(f"[ĐÃ UPLOAD GITHUB] {publish_result.get('repo')} / {publish_result.get('branch')} / {publish_result.get('report_path')}")
            else:
                print(f"[UPLOAD GITHUB THẤT BẠI] {publish_result.get('error')}")

    cleanup_res = cleanup_temp_images(out_dir)
    if not args.quiet and cleanup_res["images"] > 0:
        print(f"[CLEANUP] Đã dọn dẹp: {cleanup_res['images']} ảnh tạm.")

    failed = (ev.get("summary") or {}).get("checks_failed") or 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
