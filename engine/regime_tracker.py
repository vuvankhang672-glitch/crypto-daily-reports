"""
MARKET REGIME TRACKER (SPEC v2.1 - Learning Layer)
===================================================
Nhan dien: Bull, Bear, Sideway.
Luu regime vao Performance Database.
"""
import os
import json
import warnings
import numpy as np
import pandas as pd
from datetime import datetime, date
from typing import Dict, Optional, List, Tuple
warnings.filterwarnings('ignore')

from learning_db import save_regime, get_recent_regimes


def detect_regime(dfw: pd.DataFrame) -> Dict:
    """Detect market regime from weekly OHLCV data.

    Returns:
        {'regime': 'bull'|'bear'|'sideway',
         'confidence': 0.0-1.0,
         'indicators': {...}}
    """
    if dfw is None or len(dfw) < 26:
        return {'regime': 'sideway', 'confidence': 0.0, 'indicators': {}}

    close = dfw['Close'].values.flatten() if hasattr(dfw['Close'].values, 'flatten') else dfw['Close'].values
    close = np.asarray(close, dtype=float)

    current = float(close[-1])
    n = len(close)

    # Price changes
    ret_1w = (current / float(close[-2]) - 1) * 100 if n >= 2 else 0
    ret_4w = (current / float(close[-5]) - 1) * 100 if n >= 5 else 0
    ret_8w = (current / float(close[-9]) - 1) * 100 if n >= 9 else 0
    ret_12w = (current / float(close[-13]) - 1) * 100 if n >= 13 else 0

    # MA trend
    ma20 = float(np.mean(close[-20:])) if n >= 20 else current
    ma50 = float(np.mean(close[-50:])) if n >= 50 else current
    ma_ratio = current / ma50 if ma50 > 0 else 1.0

    # Volatility
    returns = np.diff(close) / close[:-1]
    vol_4w = float(np.std(returns[-4:])) * 100 if len(returns) >= 4 else 0
    vol_12w = float(np.std(returns[-12:])) * 100 if len(returns) >= 12 else 0

    # RSI
    delta = pd.Series(close).diff()
    gain = delta.clip(lower=0).rolling(14).mean()
    loss = -delta.clip(upper=0).rolling(14).mean()
    rs = gain / loss.replace(0, np.nan)
    rsi_val = float((100 - (100 / (1 + rs))).iloc[-1]) if len(rs) > 0 else 50

    # Scoring system
    bull_score = 0.0
    bear_score = 0.0

    # Price trend (weight 3)
    if ret_4w > 5: bull_score += 3
    elif ret_4w > 2: bull_score += 1.5
    elif ret_4w < -5: bear_score += 3
    elif ret_4w < -2: bear_score += 1.5

    if ret_8w > 8: bull_score += 2
    elif ret_8w > 3: bull_score += 1
    elif ret_8w < -8: bear_score += 2
    elif ret_8w < -3: bear_score += 1

    # MA crossover (weight 2)
    if current > ma50 * 1.05: bull_score += 2
    elif current > ma50: bull_score += 1
    elif current < ma50 * 0.95: bear_score += 2
    elif current < ma50: bear_score += 1

    if ma20 > ma50: bull_score += 1
    else: bear_score += 1

    # RSI (weight 1.5)
    if rsi_val > 60: bull_score += 1.5
    elif rsi_val > 50: bull_score += 0.5
    elif rsi_val < 40: bear_score += 1.5
    elif rsi_val < 50: bear_score += 0.5

    # Volatility (weight 1)
    if vol_4w > vol_12w * 1.3: bear_score += 0.5  # rising vol = bearish

    total = bull_score + bear_score
    if total == 0:
        regime = 'sideway'
        confidence = 0.0
    else:
        bull_pct = bull_score / (bull_score + bear_score)
        if bull_pct > 0.6:
            regime = 'bull'
            confidence = (bull_pct - 0.6) / 0.4  # 0..1
        elif bull_pct < 0.4:
            regime = 'bear'
            confidence = (0.4 - bull_pct) / 0.4
        else:
            regime = 'sideway'
            confidence = 1.0 - abs(bull_pct - 0.5) * 4

    indicators = {
        'ret_1w_pct': round(ret_1w, 2),
        'ret_4w_pct': round(ret_4w, 2),
        'ret_8w_pct': round(ret_8w, 2),
        'current_vs_ma50_pct': round((ma_ratio - 1) * 100, 2),
        'rsi_14': round(rsi_val, 1),
        'volatility_4w_pct': round(vol_4w, 2),
        'bull_score': round(bull_score, 1),
        'bear_score': round(bear_score, 1),
    }

    return {
        'regime': regime,
        'confidence': round(min(confidence, 1.0), 3),
        'indicators': indicators,
    }


def track_regime(coin: str, dfw: pd.DataFrame) -> Dict:
    """Detect and save regime, return result."""
    result = detect_regime(dfw)
    try:
        save_regime(
            coin=coin,
            regime=result['regime'],
            confidence=result['confidence'],
            indicators=result['indicators'],
        )
    except Exception:
        pass
    return result


def get_regime_summary(coin: str, days: int = 90) -> Dict:
    """Get regime distribution over period."""
    regimes = get_recent_regimes(coin, days)
    if not regimes:
        return {'bull': 0, 'bear': 0, 'sideway': 0, 'total': 0}

    counts = {'bull': 0, 'bear': 0, 'sideway': 0}
    for r in regimes:
        reg = r['regime']
        if reg in counts:
            counts[reg] += 1
    counts['total'] = sum(counts.values())
    # Percentages
    for k in ('bull', 'bear', 'sideway'):
        if counts['total'] > 0:
            counts[f'{k}_pct'] = round(counts[k] / counts['total'] * 100, 1)
    return counts


if __name__ == '__main__':
    from learning_db import init_db
    init_db()
    print("Regime Tracker module ready.")
