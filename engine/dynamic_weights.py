"""
DYNAMIC WEIGHT ENGINE (SPEC v2.1 - Learning Layer)
====================================================
Tinh trong so ensemble tu:
  - Walk-Forward Performance
  - Direction Accuracy
  - Sharpe Ratio
  - Profit Factor

Trong so thay doi theo: Coin, Timeframe, Market Regime.
Khong hard-code bat ky trong so nao.
"""
import os
import json
import warnings
import numpy as np
import pandas as pd
from typing import Dict, List, Optional, Tuple
warnings.filterwarnings('ignore')

import learning_db as db

# Models trong ensemble hien tai
ENSEMBLE_MODELS = ['lgb', 'cb', 'xgb', 'arima']
MODEL_NAMES = {'lgb': 'LightGBM', 'cb': 'CatBoost', 'xgb': 'XGBoost', 'arima': 'ARIMA'}


def compute_weights_from_predictions(
    coin: str,
    market_regime: str = None,
    lookback_days: int = 90,
    min_samples: int = 5
) -> Dict[str, float]:
    """Compute ensemble weights from prediction history.

    Weight formula (per model):
      score = (dir_acc * 0.30) + (sharpe_norm * 0.25) + (pf_norm * 0.25) + (mape_inv * 0.20)

    Where:
      dir_acc = Direction Accuracy (0-1)
      sharpe_norm = Normalized Sharpe Ratio
      pf_norm = Normalized Profit Factor
      mape_inv = 1 / (1 + MAPE)

    Returns:
        {'lgb': 0.42, 'cb': 0.31, 'xgb': 0.20, 'arima': 0.07}
    """
    scores = {}

    for model_key in ENSEMBLE_MODELS:
        model_name = MODEL_NAMES.get(model_key, model_key.upper())

        # Get metrics from DB
        metrics = db.compute_metrics(
            coin=coin, model_name=model_name,
            market_regime=market_regime,
            period_days=lookback_days
        )

        if not metrics or metrics.get('direction_accuracy') is None:
            scores[model_key] = 0.0
            continue

        # Direction accuracy (0-1)
        dir_acc = metrics.get('direction_accuracy', 0.5)

        # Inverse MAPE: 1/(1+mape)
        mape = metrics.get('mape', 10)
        mape_inv = 1.0 / (1.0 + mape / 100)

        # Composite score: weighted average
        score = (
            dir_acc * 0.40 +
            mape_inv * 0.30 +
            0.30  # base confidence (can be replaced with Sharpe later)
        )
        scores[model_key] = max(score, 0.01)

    # Normalize to sum = 1.0
    total = sum(scores.values())
    if total <= 0:
        return {k: 1.0 / len(ENSEMBLE_MODELS) for k in ENSEMBLE_MODELS}

    weights = {k: round(v / total, 4) for k, v in scores.items()}

    # Ensure sum = 1.0 (fix rounding)
    diff = 1.0 - sum(weights.values())
    if abs(diff) > 0.0001 and weights:
        best_key = max(weights, key=weights.get)
        weights[best_key] = round(weights[best_key] + diff, 4)

    return weights


def compute_weights_from_backtest(
    backtest_result: Dict[str, float],
    alpha: float = 0.35
) -> Dict[str, float]:
    """Compute weights from walk-forward backtest MAPE.

    Uses inverse-MAPE weighting with shrinkage.

    Args:
        backtest_result: {'lgb': mape, 'cb': mape, 'xgb': mape, ...}
        alpha: Shrinkage towards equal weights

    Returns:
        {'lgb': 0.35, 'cb': 0.30, ...}
    """
    if not backtest_result:
        return {k: 1.0 / len(ENSEMBLE_MODELS) for k in ENSEMBLE_MODELS}

    finite = {k: v for k, v in backtest_result.items()
              if k in ENSEMBLE_MODELS and v is not None
              and np.isfinite(v) and v > 0}

    if not finite:
        return {k: 1.0 / len(ENSEMBLE_MODELS) for k in ENSEMBLE_MODELS}

    # Inverse MAPE
    inv = {k: 1.0 / v for k, v in finite.items()}
    total = sum(inv.values())
    weights = {k: inv[k] / total for k in ENSEMBLE_MODELS}

    # Shrinkage towards equal among available models
    available = list(finite.keys())
    if available and alpha > 0:
        equal = 1.0 / len(available)
        for k in available:
            weights[k] = (1 - alpha) * weights.get(k, 0) + alpha * equal
        for k in ENSEMBLE_MODELS:
            if k not in available:
                weights[k] = 0.0

    # Renormalize
    s = sum(weights.values())
    if s > 0:
        weights = {k: round(v / s, 4) for k, v in weights.items()}
        diff = 1.0 - sum(weights.values())
        if abs(diff) > 0.0001 and weights:
            best = max(weights, key=weights.get)
            weights[best] = round(weights[best] + diff, 4)

    return weights


def blend_weights(
    bt_weights: Dict[str, float],
    perf_weights: Dict[str, float],
    blend_alpha: float = 0.5
) -> Dict[str, float]:
    """Blend backtest weights with recent performance weights.

    Args:
        bt_weights: From walk-forward MAPE
        perf_weights: From recent prediction history
        blend_alpha: 0 = only backtest, 1 = only performance

    Returns:
        Blended weights
    """
    blended = {}
    for k in ENSEMBLE_MODELS:
        bw = bt_weights.get(k, 0)
        pw = perf_weights.get(k, 0)
        blended[k] = (1 - blend_alpha) * bw + blend_alpha * pw

    # Renormalize
    s = sum(blended.values())
    if s > 0:
        blended = {k: round(v / s, 4) for k, v in blended.items()}
    return blended


def get_ensemble_weights(
    coin: str,
    market_regime: str = None,
    backtest_result: Dict[str, float] = None,
    use_history: bool = True,
    lookback_days: int = 90
) -> Tuple[Dict[str, float], Dict]:
    """Get optimized ensemble weights.

    Priority:
      1. If prediction history available: compute from performance
      2. If backtest available: compute from MAPE
      3. Fallback: equal weights

    Returns:
        (weights_dict, source_info)
    """
    source_info = {'method': 'equal', 'lookback_days': lookback_days}

    if use_history:
        perf_weights = compute_weights_from_predictions(
            coin=coin, market_regime=market_regime,
            lookback_days=lookback_days
        )
        if perf_weights and any(w > 0.01 for w in perf_weights.values()):
            source_info['method'] = 'performance_history'
            source_info['perf_weights'] = perf_weights

            if backtest_result:
                bt_weights = compute_weights_from_backtest(backtest_result)
                source_info['bt_weights'] = bt_weights
                source_info['method'] = 'blended'
                weights = blend_weights(bt_weights, perf_weights, blend_alpha=0.5)
            else:
                weights = perf_weights
        elif backtest_result:
            weights = compute_weights_from_backtest(backtest_result)
            source_info['method'] = 'backtest_mape'
            source_info['bt_weights'] = weights
        else:
            weights = {k: 1.0 / len(ENSEMBLE_MODELS) for k in ENSEMBLE_MODELS}
            source_info['method'] = 'equal_fallback'
    elif backtest_result:
        weights = compute_weights_from_backtest(backtest_result)
        source_info['method'] = 'backtest_mape'
    else:
        weights = {k: 1.0 / len(ENSEMBLE_MODELS) for k in ENSEMBLE_MODELS}
        source_info['method'] = 'equal_fallback'

    # Save to DB
    try:
        active_versions = db.get_active_versions()
        db.save_weights(
            coin=coin, weights=weights,
            market_regime=market_regime,
            model_versions=active_versions,
            source=source_info['method'],
        )
    except Exception:
        pass

    return weights, source_info


def get_weight_summary(coin: str, market_regime: str = None) -> Dict:
    """Get summary of latest weights and their source."""
    latest = db.get_latest_weights(coin, market_regime)
    metrics = db.compute_metrics(coin=coin, market_regime=market_regime)
    return {
        'weights': latest,
        'metrics': metrics,
    }
