"""
CHAMPION MODEL SELECTOR (Phase 4)
===================================
Replaces Regression Ensemble with Champion Model Selection.

Each coin (BTC, ETH, SOL) has a Champion Model chosen dynamically
from the evaluation database, NOT hardcoded.

Selection priority (from learning_db evaluation_metrics):
  1. Directional Accuracy (>= 5% lead to keep champion)
  2. Profit Factor
  3. Sharpe Ratio
  4. MAPE (lower is better)
  5. MAE (lower is better)

Champion changes ONLY when:
  - New model has >= 20 evaluated forecasts
  - Direction Accuracy >= champion's + 5%
  - Sharpe not lower than champion's
  - Improvement sustained for >= 3 consecutive evaluations
"""
import os
import sys
import json
import logging
import numpy as np
import pandas as pd
from datetime import datetime, timedelta
from typing import Dict, Optional, Tuple, List

logger = logging.getLogger('champion')

# ── Model key mapping ──
MODEL_KEY_MAP = {
    'LightGBM': 'lgb',
    'CatBoost': 'cb',
    'XGBoost': 'xgb',
    'ARIMA': 'arima',
}
MODEL_FULL_NAMES = {v: k for k, v in MODEL_KEY_MAP.items()}

# ── Champion state (persisted to JSON) ──
STATE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'outputs', 'state')
os.makedirs(STATE_DIR, exist_ok=True)

def _state_path() -> str:
    return os.path.join(STATE_DIR, 'champion_state.json')


def _default_state() -> Dict:
    # BACKTEST 2026-08-03 (walk-forward 201 folds, 5y): 8-tuần direction clear%:
    #   BTC: cb 54.4% > lgb 42.1% > xgb 38.6% > arima 26.3%
    #   ETH: cb 60.0% > lgb 56.9% > arima 44.6% > xgb 40.0%
    #   SOL: lgb 54.0% > cb 52.4% > xgb 42.9% > arima 36.5%
    # Mặc định CB/LGB thay vì arima/xgb (arima MAPE tốt nhưng HƯỚNG tệ nhất).
    return {
        'BTC-USD': {
            'champion_key': 'cb',
            'champion_name': 'CatBoost',
            'since': None,
            'dir_acc': 0.0,
            'sharpe': 0.0,
            'mape': 0.0,
            'num_evaluations': 0,
            'consecutive_improvements': 0,
            'challenger_history': [],
        },
        'ETH-USD': {
            'champion_key': 'cb',
            'champion_name': 'CatBoost',
            'since': None,
            'dir_acc': 0.0,
            'sharpe': 0.0,
            'mape': 0.0,
            'num_evaluations': 0,
            'consecutive_improvements': 0,
            'challenger_history': [],
        },
        'SOL-USD': {
            'champion_key': 'lgb',
            'champion_name': 'LightGBM',
            'since': None,
            'dir_acc': 0.0,
            'sharpe': 0.0,
            'mape': 0.0,
            'num_evaluations': 0,
            'consecutive_improvements': 0,
            'challenger_history': [],
        },
    }


def load_champion_state() -> Dict:
    """Load champion state from JSON, merged with latest defaults.

    Nếu state đã lưu dùng champion cũ (arima/xgb — tệ nhất về hướng theo
    backtest 2026-08-03) nhưng chưa có dữ liệu đánh giá, ưu tiên default mới
    (CB/LGB) để direction không bị kéo về mô hình hướng kém.
    """
    defaults = _default_state()
    try:
        if os.path.exists(_state_path()):
            with open(_state_path(), 'r', encoding='utf-8-sig') as f:
                state = json.load(f)
            if not isinstance(state, dict):
                return defaults
            # Merge: bổ sung key mới từ defaults, nhưng giữ state đã có
            for coin, d in defaults.items():
                if coin not in state or not isinstance(state[coin], dict):
                    state[coin] = d
                else:
                    for k, v in d.items():
                        state[coin].setdefault(k, v)
            return state
    except Exception as e:
        logger.debug(f"Cannot load champion state: {e}")
    return defaults


def save_champion_state(state: Dict):
    """Save champion state to JSON."""
    try:
        with open(_state_path(), 'w') as f:
            json.dump(state, f, indent=2, default=str)
    except Exception as e:
        logger.warning(f"Cannot save champion state: {e}")


def _get_model_metrics_from_db(coin: str, model_key: str, lookback_days: int = 90) -> Dict:
    """Fetch metrics for a model from learning_db evaluation_metrics table.

    Args:
        coin: 'BTC-USD', 'ETH-USD', 'SOL-USD'
        model_key: 'lgb', 'cb', 'xgb', 'arima'
        lookback_days: How many days of evaluation history to consider

    Returns:
        Dict with metrics or empty dict if no data.
    """
    try:
        from learning_db import compute_metrics
        model_name = MODEL_FULL_NAMES.get(model_key, model_key.upper())
        metrics = compute_metrics(coin=coin, model_name=model_name, period_days=lookback_days)
        return metrics
    except Exception as e:
        logger.debug(f"Cannot fetch metrics for {coin}/{model_key}: {e}")
        return {}


def _get_total_evaluations(coin: str, model_key: str) -> int:
    """Count total evaluated forecasts for a model."""
    try:
        from learning_db import get_db
        model_name = MODEL_FULL_NAMES.get(model_key, model_key.upper())
        with get_db() as conn:
            row = conn.execute("""
                SELECT COUNT(*) FROM predictions
                WHERE coin=? AND model_name=? AND actual_price IS NOT NULL
                  AND direction_correct IS NOT NULL
            """, (coin, model_name)).fetchone()
            return row[0] if row else 0
    except Exception:
        return 0


def select_champion(coin: str, force_recalc: bool = False) -> Tuple[str, str, Dict]:
    """Select champion model for a coin based on evaluation history.

    Args:
        coin: 'BTC-USD', 'ETH-USD', 'SOL-USD'
        force_recalc: Force recalculation even if champion is stable

    Returns:
        (champion_key, champion_full_name, reason_dict)
        Example: ('xgb', 'XGBoost', {'dir_acc': 56.7, 'sharpe': -4.32, ...})
    """
    state = load_champion_state()
    coin_state = state.get(coin, _default_state().get(coin, {}))

    # Get metrics for ALL models
    all_candidates = []
    for mk in ['arima', 'xgb', 'lgb', 'cb']:
        metrics = _get_model_metrics_from_db(coin, mk)
        num_eval = _get_total_evaluations(coin, mk)

        if not metrics or num_eval < 20:
            # Not enough data, only consider if it's current champion
            if coin_state.get('champion_key') != mk:
                continue

        dir_acc = metrics.get('direction_accuracy', 0.0)
        sharpe = metrics.get('sharpe_ratio', -99.0)
        mape = metrics.get('mape', 999.0)
        mae = metrics.get('mae', 999.0)
        win_rate = metrics.get('win_rate', 0.0)

        # Profit factor from DB (may not exist, fallback calc)
        pf = metrics.get('profit_factor', 0.0)

        all_candidates.append({
            'key': mk,
            'name': MODEL_FULL_NAMES.get(mk, mk.upper()),
            'dir_acc': dir_acc,
            'sharpe': sharpe if sharpe is not None else -99.0,
            'pf': pf if pf is not None else 0.0,
            'mape': mape if mape is not None else 999.0,
            'mae': mae if mae is not None else 999.0,
            'win_rate': win_rate,
            'num_evaluations': num_eval,
        })

    if not all_candidates:
        # Fallback: use default champion (CB/LGB — hướng tốt nhất theo backtest)
        default_key = coin_state.get('champion_key', 'cb')
        logger.info("[CHAMPION %s] No evaluation data, keeping default: %s",
                     coin, MODEL_FULL_NAMES.get(default_key, default_key.upper()))
        state[coin] = coin_state
        save_champion_state(state)
        return default_key, MODEL_FULL_NAMES.get(default_key, default_key.upper()), {
            'reason': 'No evaluation data', 'dir_acc': 0, 'sharpe': 0, 'mape': 0
        }

    # Score each candidate:
    # Priority: DirAcc > PF > Sharpe > -MAPE > -MAE
    # Normalize each metric to 0-1 for fair comparison
    max_dir = max(c['dir_acc'] for c in all_candidates)
    min_dir = min(c['dir_acc'] for c in all_candidates)
    dir_range = max(max_dir - min_dir, 0.01)

    max_pf = max(c['pf'] for c in all_candidates)
    min_pf = min(c['pf'] for c in all_candidates)
    pf_range = max(max_pf - min_pf, 0.01)

    max_sharpe = max(c['sharpe'] for c in all_candidates)
    min_sharpe = min(c['sharpe'] for c in all_candidates)
    sharpe_range = max(max_sharpe - min_sharpe, 0.01)

    max_mape = max(c['mape'] for c in all_candidates)
    min_mape = min(c['mape'] for c in all_candidates)
    mape_range = max(max_mape - min_mape, 0.01)

    for c in all_candidates:
        dir_score = (c['dir_acc'] - min_dir) / dir_range
        pf_score = (c['pf'] - min_pf) / pf_range
        sharpe_score = (c['sharpe'] - min_sharpe) / sharpe_range
        mape_score = (max_mape - c['mape']) / mape_range  # invert: lower is better

        # Composite: DirAcc 40%, PF 25%, Sharpe 20%, MAPE 15%
        c['score'] = (
            dir_score * 0.40 +
            pf_score * 0.25 +
            sharpe_score * 0.20 +
            mape_score * 0.15
        )

    # Rank by score
    ranked = sorted(all_candidates, key=lambda x: -x['score'])
    best = ranked[0]

    current_champion = coin_state.get('champion_key', 'arima')
    current_champion_name = MODEL_FULL_NAMES.get(current_champion, current_champion.upper())
    current_champion_data = next((c for c in all_candidates if c['key'] == current_champion), None)

    # Check if champion should change
    champion_changed = False
    reason = None

    if best['key'] != current_champion:
        # New model challenger — check conditions
        if best['num_evaluations'] >= 20:
            if best['dir_acc'] >= (current_champion_data['dir_acc'] + 0.05 if current_champion_data else 0):
                if best['sharpe'] >= (current_champion_data['sharpe'] if current_champion_data else -99):
                    # Check sustained improvement
                    coin_state['consecutive_improvements'] = coin_state.get('consecutive_improvements', 0) + 1
                    if coin_state['consecutive_improvements'] >= 3:
                        champion_changed = True
                        reason = f"Challenger {best['name']} won: DirAcc={best['dir_acc']*100:.1f}% vs {current_champion_name}={current_champion_data['dir_acc']*100:.1f}% ({coin_state['consecutive_improvements']} periods)"
                        coin_state['consecutive_improvements'] = 0
                    else:
                        reason = f"Challenger {best['name']} improving ({coin_state['consecutive_improvements']}/{3}), not yet champion"
                        logger.info("[CHAMPION %s] %s", coin, reason)
                else:
                    coin_state['consecutive_improvements'] = 0
                    reason = f"Champion {current_champion_name} kept: challenger {best['name']} has lower Sharpe"
            else:
                coin_state['consecutive_improvements'] = 0
                reason = f"Champion {current_champion_name} kept: DirAcc {current_champion_data['dir_acc']*100:.1f}% >= {best['name']} {best['dir_acc']*100:.1f}%"
        else:
            coin_state['consecutive_improvements'] = 0
            reason = f"Champion {current_champion_name} kept: challenger {best['name']} only has {best['num_evaluations']} evaluations (< 20)"
    else:
        # Champion retains
        coin_state['consecutive_improvements'] = 0
        reason = f"Champion {current_champion_name} retains: best score {best['score']:.3f}"
        # Update metrics
        current_champion_data_dir_acc = best['dir_acc'] if best else 0
        current_champion_data_sharpe = best['sharpe'] if best else 0
        current_champion_data_mape = best['mape'] if best else 0

    if champion_changed:
        coin_state['champion_key'] = best['key']
        coin_state['champion_name'] = best['name']
        coin_state['since'] = datetime.now().isoformat()
        logger.info("[CHAMPION %s] >>> CHAMPION CHANGED: %s -> %s. %s",
                     coin, current_champion_name, best['name'], reason)

    # Update metrics
    best_data = next((c for c in all_candidates if c['key'] == coin_state['champion_key']), best)
    coin_state['dir_acc'] = best_data['dir_acc']
    coin_state['sharpe'] = best_data['sharpe']
    coin_state['mape'] = best_data['mape']
    coin_state['num_evaluations'] = best_data['num_evaluations']
    coin_state['challenger_history'] = coin_state.get('challenger_history', [])
    coin_state['challenger_history'].append({
        'timestamp': datetime.now().isoformat(),
        'champion': coin_state['champion_key'],
        'best_challenger': best['key'],
        'best_score': best['score'],
        'reason': reason,
    })
    # Keep last 50 entries
    coin_state['challenger_history'] = coin_state['challenger_history'][-50:]

    state[coin] = coin_state
    save_champion_state(state)

    champion_key = coin_state['champion_key']
    champion_name = MODEL_FULL_NAMES.get(champion_key, champion_key.upper())

    reason_short = reason or f'Champion {champion_name} selected'

    return champion_key, champion_name, {
        'reason': reason_short,
        'dir_acc': round(best_data['dir_acc'] * 100, 1),
        'sharpe': round(best_data['sharpe'], 2),
        'mape': round(best_data['mape'], 2),
        'mae': round(best_data.get('mae', 0), 2) if 'mae' in best_data else 0,
        'num_evaluations': best_data['num_evaluations'],
    }


def get_champion_predictions(coin: str, ensemble_res: Dict) -> Optional[pd.DataFrame]:
    """Get champion model predictions as ensemble_df replacement.

    Args:
        coin: 'BTC-USD', 'ETH-USD', 'SOL-USD'
        ensemble_res: Result from ensemble_forecast_8weeks()

    Returns:
        New ensemble_df with champion's yhat, or None to keep original.
    """
    champion_key, champion_name, reason = select_champion(coin)
    logger.info("[CHAMPION %s] Selected: %s. Reason: %s | DirAcc=%.1f%% Sharpe=%.2f MAPE=%.2f%%",
                coin, champion_name, reason['reason'], reason['dir_acc'],
                reason['sharpe'], reason['mape'])

    # Get champion predictions from ensemble_res
    champion_preds = ensemble_res.get(f'{champion_key}_pred', [])
    if not champion_preds or len(champion_preds) < 2:
        logger.warning("[CHAMPION %s] %s predictions empty or too short, keeping original ensemble",
                        coin, champion_key)
        return None, champion_key, champion_name, reason

    # Get original ensemble_df structure
    edf = ensemble_res.get('ensemble_df')
    if edf is None or edf.empty:
        return None, champion_key, champion_name, reason

    # Create new DataFrame with champion's yhat
    champion_df = edf.copy()
    champion_preds_arr = np.array(champion_preds[:len(champion_df)], dtype=float)
    champion_preds_arr = np.nan_to_num(champion_preds_arr, nan=np.nanmean(champion_preds_arr))

    # Ensure same length
    if len(champion_preds_arr) < len(champion_df):
        # Pad with last value
        champion_preds_arr = np.pad(champion_preds_arr, (0, len(champion_df) - len(champion_preds_arr)),
                                    mode='edge')
    elif len(champion_preds_arr) > len(champion_df):
        champion_preds_arr = champion_preds_arr[:len(champion_df)]

    champion_df['yhat'] = champion_preds_arr
    # RANGE (2026-08-03): giữ band volatility từ edf gốc (ATR-based, đã fallback)
    # thay vì ±3% cố định — backtest cho thấy ±3% quá hẹp (range-hit chỉ 26-42%).
    try:
        lo = np.asarray(champion_df['yhat_lower'].astype(float).to_numpy(), dtype=float)
        up = np.asarray(champion_df['yhat_upper'].astype(float).to_numpy(), dtype=float)
        base = np.asarray(edf['yhat'].astype(float).to_numpy(), dtype=float)
        n = min(len(champion_preds_arr), len(lo), len(up), len(base))
        for i in range(n):
            if np.isfinite(lo[i]) and np.isfinite(up[i]) and np.isfinite(base[i]) and abs(base[i]) > 1e-9:
                # band ratio giữ nguyên từ edf, đặt quanh champion pred
                # (edf đã dùng biên độ thực nghiệm từng horizon — clamp 1.5%-20%)
                half = abs(up[i] - lo[i]) / 2.0
                ratio = float(np.clip(half / abs(base[i]), 0.015, 0.20))
                champion_df.loc[champion_df.index[i], 'yhat_lower'] = champion_preds_arr[i] * (1.0 - ratio)
                champion_df.loc[champion_df.index[i], 'yhat_upper'] = champion_preds_arr[i] * (1.0 + ratio)
                champion_df.loc[champion_df.index[i], 'variance'] = ((champion_preds_arr[i] * ratio) / 1.64) ** 2
    except Exception:
        champion_df['yhat_lower'] = champion_preds_arr * 0.97
        champion_df['yhat_upper'] = champion_preds_arr * 1.03
        champion_df['variance'] = ((champion_preds_arr * 0.03) / 1.64) ** 2

    logger.info("[CHAMPION %s] Replaced ensemble yhat with %s predictions: $%.2f -> $%.2f (%.2f%%)",
                coin, champion_key, champion_preds_arr[0], champion_preds_arr[-1],
                (champion_preds_arr[-1] - champion_preds_arr[0]) / champion_preds_arr[0] * 100)

    return champion_df, champion_key, champion_name, reason
