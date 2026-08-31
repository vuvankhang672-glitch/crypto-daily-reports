"""
MODEL LEADERBOARD (SPEC v2.1 - Learning Layer)
================================================
Tu dong sinh bang xep hang theo: Coin, Timeframe, Market Regime.
Moi coin co leaderboard rieng.
"""
import os
import json
import warnings
import numpy as np
import pandas as pd
from typing import Dict, List, Optional, Tuple
from collections import defaultdict
warnings.filterwarnings('ignore')

import learning_db as db
from dynamic_weights import compute_weights_from_predictions

ENSEMBLE_MODELS = ['lgb', 'cb', 'xgb', 'arima']
MODEL_NAMES = {'lgb': 'LightGBM', 'cb': 'CatBoost', 'xgb': 'XGBoost', 'arima': 'ARIMA'}
MODEL_FULL_NAMES = {'lgb': 'LightGBM', 'cb': 'CatBoost', 'xgb': 'XGBoost', 'arima': 'ARIMA'}


def compute_leaderboard_ranking(
    coin: str,
    market_regime: str = None,
    lookback_days: int = 90
) -> List[Dict]:
    """Compute model rankings based on composite score.

    Score formula:
      composite = dir_acc * 0.30 + (1 - mape_norm) * 0.25 + win_rate * 0.25 + weight_score * 0.20

    Returns sorted list:
      [
        {'rank': 1, 'model': 'LightGBM', 'key': 'lgb',
         'direction_accuracy': 0.85, 'mape': 3.2, 'score': 85.0,
         'win_rate': 0.69, 'stars': '⭐⭐⭐'},
        ...
      ]
    """
    scores = {}
    for mk in ENSEMBLE_MODELS:
        model_name = MODEL_NAMES.get(mk, mk.upper())
        metrics = db.compute_metrics(
            coin=coin, model_name=model_name,
            market_regime=market_regime,
            period_days=lookback_days
        )

        if not metrics:
            scores[mk] = 0
            continue

        dir_acc = metrics.get('direction_accuracy', 0.5)
        mape = metrics.get('mape', 10)
        win_rate = metrics.get('win_rate', 0.5)

        # Normalize MAPE (lower is better): 1/(1+mape/10)
        mape_norm = 1.0 / (1.0 + mape / 10.0)

        # Composite score (0-100)
        score = (
            dir_acc * 0.35 +
            mape_norm * 0.30 +
            win_rate * 0.35
        ) * 100
        scores[mk] = round(score, 1)

    # Sort by score descending
    ranked = sorted(scores.items(), key=lambda x: -x[1])

    # Build leaderboard entries
    leaderboard = []
    for rank, (mk, score) in enumerate(ranked, 1):
        model_name = MODEL_NAMES.get(mk, mk.upper())
        metrics = db.compute_metrics(coin=coin, model_name=model_name,
                                      market_regime=market_regime,
                                      period_days=lookback_days)

        # Stars
        if score >= 80:
            stars = '⭐⭐⭐'
        elif score >= 60:
            stars = '⭐⭐'
        else:
            stars = '⭐'

        entry = {
            'rank': rank,
            'model': model_name,
            'key': mk,
            'score': score,
            'stars': stars,
            'direction_accuracy': round(metrics.get('direction_accuracy', 0) * 100, 1) if metrics else 0,
            'mape': metrics.get('mape', None),
            'win_rate': round(metrics.get('win_rate', 0) * 100, 1) if metrics else 0,
            'mae': metrics.get('mae', None),
            'rmse': metrics.get('rmse', None),
        }
        leaderboard.append(entry)

    return leaderboard


def generate_leaderboard(
    coin: str,
    lookback_days: int = 90,
    save: bool = True
) -> Dict:
    """Generate full leaderboard for a coin, split by regime.

    Returns:
        {
            'coin': 'BTC-USD',
            'overall': [...],
            'bull': [...],
            'bear': [...],
            'sideway': [...],
        }
    """
    result = {'coin': coin, 'generated_at': pd.Timestamp.now().isoformat()}

    # Overall (no regime filter)
    result['overall'] = compute_leaderboard_ranking(coin, market_regime=None, lookback_days=lookback_days)

    # Per regime
    for regime in ('bull', 'bear', 'sideway'):
        regime_lb = compute_leaderboard_ranking(coin, market_regime=regime, lookback_days=lookback_days)
        result[regime] = regime_lb if regime_lb else []

    # Save to DB
    if save:
        try:
            db.save_leaderboard(coin, result['overall'], market_regime=None)
            for regime in ('bull', 'bear', 'sideway'):
                if result[regime]:
                    db.save_leaderboard(coin, result[regime], market_regime=regime)
        except Exception:
            pass

    return result


def print_leaderboard(lb: Dict) -> str:
    """Format leaderboard as readable string."""
    lines = [f"📊 LEADERBOARD: {lb['coin']}", "=" * 50]

    for regime_name, regime_key in [('OVERALL', 'overall'), ('BULL', 'bull'),
                                      ('BEAR', 'bear'), ('SIDEWAY', 'sideway')]:
        entries = lb.get(regime_key, [])
        if not entries:
            continue
        lines.append(f"\n{'─'*40}")
        lines.append(f"  {regime_name}")
        lines.append(f"{'─'*40}")
        lines.append(f"  {'Rank':<5} {'Model':<12} {'Score':<8} {'Dir%':<8} {'MAPE':<8} {'Win%':<8}")
        lines.append(f"  {'─'*45}")
        for e in entries:
            mape_str = f"{e['mape']:.1f}" if e['mape'] else 'N/A'
            lines.append(f"  {e['rank']:<5} {e['model']:<12} {e['score']:<8} "
                          f"{e['direction_accuracy']:<8} {mape_str:<8} {e['win_rate']:<8}")
            lines.append(f"       {e['stars']}")

    return '\n'.join(lines)
