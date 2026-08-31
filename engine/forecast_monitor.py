"""
FORECAST MONITOR (Phase 4.7 - Pure Monitoring Layer)
======================================================
KHONG thay doi forecast engine, model, learning, champion, ensemble.
Chi ghi nhan thay doi giua 2 lan forecast lien tiep.

Output:
  - outputs/forecast_snapshot.csv  (append-only history)
  - outputs/forecast_monitor_report.md  (latest comparison)

Checks:
  1. Direction change (TANG/GIAM/NGANG)
  2. Amplitude change > 20%
  3. Champion change
  4. Weight change > 10%
  5. Current price move > 1%
  6. Auto infer root cause
"""
import os
import json
import logging
import numpy as np
import pandas as pd
from datetime import datetime
from typing import Dict, Optional, Any

logger = logging.getLogger('forecast_monitor')

OUTPUTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'outputs')
SNAPSHOT_FILE = os.path.join(OUTPUTS_DIR, 'forecast_snapshot.csv')
REPORT_FILE = os.path.join(OUTPUTS_DIR, 'forecast_monitor_report.md')

SNAPSHOT_COLUMNS = [
    'timestamp', 'coin', 'current_price', 'direction', 'amplitude',
    'w1_price', 'w2_price', 'w3_price', 'w4_price', 'w5_price', 'w6_price', 'w7_price', 'w8_price',
    'lgb_weight', 'cb_weight', 'xgb_weight', 'arima_weight',
    'champion_key', 'champion_name', 'champion_dir_acc', 'champion_mape', 'champion_sharpe',
    'data_hash',
]


def _calc_amplitude(arr) -> float:
    if len(arr) < 2 or arr[0] == 0:
        return 0.0
    return float((arr[-1] - arr[0]) / abs(arr[0]) * 100)


def _weights_from_ensemble(weights: dict) -> dict:
    """Normalize weights dict — handles both {'lgb':0.25,...} and {'weights': {...}}."""
    w = weights or {}
    if 'weights' in w and isinstance(w['weights'], dict):
        w = w['weights']
    safe = {k: float(w.get(k, 0)) for k in ['lgb', 'cb', 'xgb', 'arima']}
    total = sum(safe.values()) or 1.0
    return {k: v / total for k, v in safe.items()}


def _read_last_snapshot(coin: str) -> Optional[dict]:
    """Read the most recent snapshot for a given coin."""
    if not os.path.exists(SNAPSHOT_FILE):
        return None
    try:
        df = pd.read_csv(SNAPSHOT_FILE)
        if df.empty:
            return None
        sub = df[df['coin'] == coin].sort_values('timestamp')
        if sub.empty:
            return None
        return sub.iloc[-1].to_dict()
    except Exception:
        return None


def _append_snapshot(row: dict):
    """Append one snapshot row to CSV."""
    os.makedirs(OUTPUTS_DIR, exist_ok=True)
    write_header = not os.path.exists(SNAPSHOT_FILE)
    try:
        df = pd.DataFrame([row])
        df.to_csv(SNAPSHOT_FILE, mode='a', header=write_header, index=False)
    except Exception as e:
        logger.debug("Failed to append snapshot: %s", e)


# ── Comparison logic ──

def _check_direction_change(prev: dict, curr: dict) -> Optional[dict]:
    d_old = prev.get('direction', 'NGANG')
    d_new = curr.get('direction', 'NGANG')
    if d_old != d_new:
        return {'type': 'direction_changed', 'old': d_old, 'new': d_new}
    return None


def _check_amplitude_change(prev: dict, curr: dict) -> Optional[dict]:
    a_old = float(prev.get('amplitude', 0))
    a_new = float(curr.get('amplitude', 0))
    if a_old == 0 and a_new == 0:
        return None
    if a_old == 0:
        pct_change = 999.0
    else:
        pct_change = abs((a_new - a_old) / abs(a_old)) * 100
    if pct_change > 20:
        return {'type': 'amplitude_changed', 'old': round(a_old, 4), 'new': round(a_new, 4), 'change_pct': round(pct_change, 1)}
    return None


def _check_champion_change(prev: dict, curr: dict) -> Optional[dict]:
    c_old = prev.get('champion_key', '')
    c_new = curr.get('champion_key', '')
    if c_old and c_new and c_old != c_new:
        return {
            'type': 'champion_changed',
            'old': c_old,
            'new': c_new,
            'old_name': prev.get('champion_name', ''),
            'new_name': curr.get('champion_name', ''),
            'old_dir_acc': prev.get('champion_dir_acc', 'N/A'),
            'new_dir_acc': curr.get('champion_dir_acc', 'N/A'),
            'old_mape': prev.get('champion_mape', 'N/A'),
            'new_mape': curr.get('champion_mape', 'N/A'),
            'old_sharpe': prev.get('champion_sharpe', 'N/A'),
            'new_sharpe': curr.get('champion_sharpe', 'N/A'),
        }
    return None


def _check_weight_change(prev: dict, curr: dict, threshold_pct: float = 10.0) -> list:
    changes = []
    for mk in ['lgb', 'cb', 'xgb', 'arima']:
        wk = f'{mk}_weight'
        w_old = float(prev.get(wk, 0))
        w_new = float(curr.get(wk, 0))
        if w_old == 0 and w_new == 0:
            continue
        if w_old == 0:
            rel = 999.0
        else:
            rel = abs((w_new - w_old) / max(w_old, 0.001)) * 100
        if rel > threshold_pct:
            changes.append({'model': mk, 'old': round(w_old, 4), 'new': round(w_new, 4), 'change_pct': round(rel, 1)})
    return changes


def _check_price_move(prev: dict, curr: dict, threshold_pct: float = 1.0) -> Optional[dict]:
    p_old = float(prev.get('current_price', 0))
    p_new = float(curr.get('current_price', 0))
    if p_old <= 0 or p_new <= 0:
        return None
    pct = (p_new - p_old) / p_old * 100
    if abs(pct) >= threshold_pct:
        return {'type': 'price_moved', 'old': round(p_old, 2), 'new': round(p_new, 2), 'pct': round(pct, 2)}
    return None


def _infer_root_cause(changes: list, coin: str) -> str:
    """Auto infer why forecast changed."""
    if not changes:
        return "No significant change detected."

    dir_change = any(c.get('type') == 'direction_changed' for c in changes)
    amp_change = any(c.get('type') == 'amplitude_changed' for c in changes)
    price_move = any(c.get('type') == 'price_moved' for c in changes)
    weight_changes = [c for c in changes if c.get('type') is None and 'model' in c]
    champion_change = any(c.get('type') == 'champion_changed' for c in changes)

    lines = []

    if dir_change:
        reasons = []
        if price_move:
            d = next(c for c in changes if c.get('type') == 'price_moved')
            reasons.append(f"current price moved {d['pct']:+.2f}% (${d['old']} -> ${d['new']})")
        if champion_change:
            d = next(c for c in changes if c.get('type') == 'champion_changed')
            reasons.append(f"champion changed: {d['old']} -> {d['new']}")
        if weight_changes:
            models = ', '.join(f"{w['model']}={w['old']}->{w['new']}" for w in weight_changes)
            reasons.append(f"weights updated: {models}")

        if reasons:
            cause = '; '.join(reasons)
            if any('champion' in r for r in reasons) or any('weights' in r for r in reasons) or any('price' in r for r in reasons):
                lines.append(f"Direction changed because {cause}.")
                lines.append("NOT BUG — expected behavior due to market/configuration change.")
            else:
                lines.append(f"Direction changed: {cause}.")
                lines.append("POSSIBLE BUG — no clear external trigger found.")
        else:
            lines.append("Direction changed but price unchanged, weights unchanged, champion unchanged.")
            lines.append("=> POSSIBLE BUG")
    else:
        if price_move:
            d = next(c for c in changes if c.get('type') == 'price_moved')
            lines.append(f"Price moved {d['pct']:+.2f}% but direction stable — forecast responding correctly.")
            lines.append("NOT BUG")
        if amp_change:
            lines.append("Amplitude changed due to normal model variation.")
            lines.append("NOT BUG")
        if champion_change:
            lines.append("Champion changed but direction consistent — smooth transition.")
            lines.append("NOT BUG")
        if weight_changes and not dir_change:
            lines.append("Weights adjusted without direction flip — normal behavior.")
            lines.append("NOT BUG")

    if not lines:
        lines.append("No anomaly detected.")

    return '\n'.join(lines)


# ── Report generation ──

def _build_report(
    coin: str,
    prev: Optional[dict],
    curr: dict,
    changes: list,
    weight_changes: list,
    tag: str
) -> str:
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    lines = [
        f"# Forecast Monitor Report — {coin}",
        f"**Generated:** {now}",
        f"**Status:** {tag}",
        '',
        '---',
        '## Summary',
        f'| Metric | Value |',
        f'|--------|-------|',
        f'| Direction | {curr.get("direction", "N/A")} |',
        f'| Amplitude | {curr.get("amplitude", 0):.4f}% |',
        f'| Current Price | ${curr.get("current_price", 0):.2f} |',
        f'| Champion | {curr.get("champion_name", "N/A")} ({curr.get("champion_key", "")}) |',
        f'| Weights | LGB={float(curr.get("lgb_weight",0))*100:.0f}% CB={float(curr.get("cb_weight",0))*100:.0f}% XGB={float(curr.get("xgb_weight",0))*100:.0f}% ARIMA={float(curr.get("arima_weight",0))*100:.0f}% |',
        '',
    ]

    # Direction
    dir_chg = [c for c in changes if c.get('type') == 'direction_changed']
    if dir_chg:
        d = dir_chg[0]
        lines.append('---')
        lines.append('## Direction')
        lines.append(f'| | Old | New |')
        lines.append(f'|---|-----|-----|')
        lines.append(f'| Direction | {d["old"]} | {d["new"]} |')
        lines.append('')

    # Amplitude
    amp_chg = [c for c in changes if c.get('type') == 'amplitude_changed']
    if amp_chg:
        a = amp_chg[0]
        lines.append('---')
        lines.append('## Amplitude')
        lines.append(f'| | Old | New | Diff |')
        lines.append(f'|---|-----|-----|------|')
        lines.append(f'| Amplitude | {a["old"]:.4f}% | {a["new"]:.4f}% | {a["change_pct"]:.1f}% |')
        lines.append('')

    # Weights
    if weight_changes:
        lines.append('---')
        lines.append('## Weights')
        lines.append(f'| Model | Old | New | Change |')
        lines.append(f'|-------|-----|-----|--------|')
        for w in weight_changes:
            lines.append(f'| {w["model"].upper()} | {w["old"]*100:.1f}% | {w["new"]*100:.1f}% | {w["change_pct"]:.1f}% |')
        lines.append('')

    # Champion
    champ_chg = [c for c in changes if c.get('type') == 'champion_changed']
    if champ_chg:
        c = champ_chg[0]
        lines.append('---')
        lines.append('## Champion')
        lines.append(f'| | Old | New |')
        lines.append(f'|---|-----|-----|')
        lines.append(f'| Model | {c["old"]} | {c["new"]} |')
        lines.append(f'| DirAcc | {c["old_dir_acc"]} | {c["new_dir_acc"]} |')
        lines.append(f'| MAPE | {c["old_mape"]} | {c["new_mape"]} |')
        lines.append(f'| Sharpe | {c["old_sharpe"]} | {c["new_sharpe"]} |')
        lines.append('')

    # Price
    price_chg = [c for c in changes if c.get('type') == 'price_moved']
    if price_chg:
        p = price_chg[0]
        lines.append('---')
        lines.append('## Current Price')
        lines.append(f'| | Old | New | Change |')
        lines.append(f'|---|-----|-----|--------|')
        lines.append(f'| Price | ${p["old"]:.2f} | ${p["new"]:.2f} | {p["pct"]:+.2f}% |')
        lines.append('')

    # Root cause
    lines.append('---')
    lines.append('## Root Cause Analysis')
    cause = _infer_root_cause(changes, coin)
    lines.append(cause)
    lines.append('')

    # All raw changes
    lines.append('---')
    lines.append('## All Detected Changes')
    if changes or weight_changes:
        for c in changes + [{'type': 'weight', **w} for w in weight_changes]:
            lines.append(f'- **{c.get("type", "unknown")}**')
    else:
        lines.append('No changes detected — first snapshot or identical forecast.')
    lines.append('')

    return '\n'.join(lines)


# ── Public entry point ──

def run_forecast_monitor(
    coin: str,
    current_price: float,
    direction: str,
    edf: 'pd.DataFrame',
    weights: dict,
    champion_key: str,
    champion_name: str,
    champion_reason: dict,
    data_hash: str,
    force_report: bool = False,
) -> str:
    """Run post-forecast monitoring. Called from crypto_forecast_full.py.

    Args:
        coin: Symbol (BTC-USD, ETH-USD, SOL-USD)
        current_price: Latest close price
        direction: Final direction (TANG/GIAM/NGANG)
        edf: Ensemble DataFrame with yhat (8 weeks)
        weights: Production weights dict
        champion_key: e.g. 'arima', 'xgb'
        champion_name: e.g. 'ARIMA', 'XGBoost'
        champion_reason: Dict from select_champion
        data_hash: Data fingerprint string
        force_report: Always regenerate report even if no changes

    Returns:
        Status tag: 'PASS' | 'WARNING' | 'BUG'
    """
    if edf is None or edf.empty:
        return 'PASS'

    # Extract 8 prices
    prices = edf['yhat'].astype(float).values[:8]
    if len(prices) < 2:
        return 'PASS'

    amplitude = _calc_amplitude(prices)
    w = _weights_from_ensemble(weights) if isinstance(weights, dict) else {'lgb': 0.25, 'cb': 0.25, 'xgb': 0.25, 'arima': 0.25}

    champ_reason = champion_reason or {}
    champ_da = champ_reason.get('dir_acc', 'N/A')
    champ_mape = champ_reason.get('mape', 'N/A')
    champ_sharpe = champ_reason.get('sharpe', 'N/A')

    # Build current snapshot row
    curr = {
        'timestamp': datetime.now().isoformat(),
        'coin': coin,
        'current_price': round(float(current_price), 2) if np.isfinite(current_price) else 0,
        'direction': direction,
        'amplitude': round(amplitude, 4),
        'lgb_weight': round(w.get('lgb', 0), 4),
        'cb_weight': round(w.get('cb', 0), 4),
        'xgb_weight': round(w.get('xgb', 0), 4),
        'arima_weight': round(w.get('arima', 0), 4),
        'champion_key': champion_key,
        'champion_name': champion_name,
        'champion_dir_acc': champ_da,
        'champion_mape': champ_mape,
        'champion_sharpe': champ_sharpe,
        'data_hash': str(data_hash),
    }
    for i in range(8):
        v = float(prices[i]) if i < len(prices) and np.isfinite(prices[i]) else 0.0
        curr[f'w{i+1}_price'] = round(v, 2)

    # Read previous snapshot
    prev = _read_last_snapshot(coin)

    # Append current
    _append_snapshot(curr)

    # Compare
    changes = []
    weight_change_list = []

    if prev is not None and prev.get('data_hash') != curr.get('data_hash'):
        dc = _check_direction_change(prev, curr)
        if dc:
            changes.append(dc)

        ac = _check_amplitude_change(prev, curr)
        if ac:
            changes.append(ac)

        cc = _check_champion_change(prev, curr)
        if cc:
            changes.append(cc)

        wc = _check_weight_change(prev, curr)
        weight_change_list = wc

        pm = _check_price_move(prev, curr)
        if pm:
            changes.append(pm)

    # Determine status
    dir_changed = any(c.get('type') == 'direction_changed' for c in changes)
    amp_big = any(c.get('type') == 'amplitude_changed' for c in changes)
    price_moved = any(c.get('type') == 'price_moved' for c in changes)
    champion_changed = any(c.get('type') == 'champion_changed' for c in changes)
    weights_changed = len(weight_change_list) > 0

    if dir_changed and not price_moved and not champion_changed and not weights_changed:
        tag = 'BUG'
    elif dir_changed or amp_big or champion_changed or weights_changed or price_moved:
        tag = 'WARNING'
    else:
        tag = 'PASS'

    # Generate report if any changes or forced
    if changes or weight_change_list or force_report or tag != 'PASS':
        try:
            report = _build_report(coin, prev, curr, changes, weight_change_list, tag)
            os.makedirs(OUTPUTS_DIR, exist_ok=True)
            # Write coin-specific report
            report_path = os.path.join(OUTPUTS_DIR, f'forecast_monitor_report_{coin.replace("-","")}.md')
            with open(report_path, 'w', encoding='utf-8') as f:
                f.write(report)
            # Also write a combined summary if all 3 coins exist
            _write_combined_summary_if_ready()
        except Exception as e:
            logger.debug("Failed to write monitor report: %s", e)

    if tag in ('WARNING', 'BUG'):
        logger.info("[MONITOR %s] Status=%s changes=%d weight_changes=%d",
                     coin, tag, len(changes), len(weight_change_list))

    return tag


def _write_combined_summary_if_ready():
    """Write combined report if all 3 coins have snapshots and at least one report exists."""
    try:
        # Check if all 3 coins have at least 2 snapshots (prev + curr)
        if not os.path.exists(SNAPSHOT_FILE):
            return
        df = pd.read_csv(SNAPSHOT_FILE)
        if df.empty:
            return
        coin_counts = df.groupby('coin').size().to_dict()
        expected = {'BTC-USD', 'ETH-USD', 'SOL-USD'}
        if not expected.issubset(coin_counts.keys()):
            return

        tags = []
        now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        lines = [
            f'# Forecast Monitor — Combined Summary',
            f'**Generated:** {now}',
            '',
            '| Coin | Direction | Amplitude | Price | Champion | Status |',
            '|------|-----------|-----------|-------|----------|--------|',
        ]
        for sym in ['BTC-USD', 'ETH-USD', 'SOL-USD']:
            sub = df[df['coin'] == sym].sort_values('timestamp')
            if sub.empty:
                continue
            last = sub.iloc[-1]
            # Read coin-specific report for status
            rp = os.path.join(OUTPUTS_DIR, f'forecast_monitor_report_{sym.replace("-","")}.md')
            status = 'PASS'
            if os.path.exists(rp):
                with open(rp, encoding='utf-8') as f:
                    content = f.read()
                if '**Status:** BUG' in content:
                    status = 'BUG'
                elif '**Status:** WARNING' in content:
                    status = 'WARNING'
            d = last.get('direction', 'N/A')
            amp = last.get('amplitude', 0)
            pr = last.get('current_price', 0)
            ch = last.get('champion_name', 'N/A')
            lines.append(f'| {sym} | {d} | {amp:.2f}% | ${float(pr):.2f} | {ch} | {status} |')
            tags.append(status)

        if 'BUG' in tags:
            combined_tag = 'BUG'
        elif 'WARNING' in tags:
            combined_tag = 'WARNING'
        else:
            combined_tag = 'PASS'

        lines.append('')
        lines.append(f'**Overall Status:** {combined_tag}')
        lines.append('')

        combined_path = os.path.join(OUTPUTS_DIR, 'forecast_monitor_report.md')
        with open(combined_path, 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines))

    except Exception as e:
        logger.debug("Combined summary error: %s", e)
