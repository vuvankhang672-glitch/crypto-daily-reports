"""
RISK MANAGER MODULE (SPEC v2.1 Section 12)
============================================
After prediction → Risk Management → Trading Signal.

Supports:
  - Position sizing (Kelly Criterion, Fixed Fraction)
  - Maximum exposure per symbol
  - Volatility filter (ATR-based)
  - ATR Stop Loss
"""
import numpy as np
import pandas as pd
from typing import Dict, Optional, Tuple


def compute_position_size(equity: float, confidence: float,
                           atr_pct: float, max_risk_pct: float = 0.02,
                           method: str = 'kelly') -> Tuple[float, dict]:
    """Tinh position size dua tren risk management.

    Args:
        equity: Total capital
        confidence: Model confidence (0.0-1.0)
        atr_pct: ATR as % of price
        max_risk_pct: Max risk per trade (% of equity)
        method: 'kelly' | 'fixed_fraction' | 'volatility_adjusted'

    Returns:
        (position_size_usd, details_dict)
    """
    details = {'method': method, 'equity': equity, 'confidence': confidence}

    if method == 'kelly':
        # Kelly: f* = p - q (where p=win prob, q=loss prob)
        # For 3-class, use confidence as probability
        p = max(min(confidence, 0.99), 0.01)
        q = 1.0 - p
        kelly_pct = p - q  # Can be negative if p < 0.5
        kelly_pct = max(kelly_pct, 0.0)  # No shorting

        # Fractional Kelly (25%) for safety
        position_pct = kelly_pct * 0.25
        position_size = equity * position_pct
        details['kelly_pct'] = kelly_pct
        details['position_pct'] = position_pct

    elif method == 'fixed_fraction':
        position_pct = max_risk_pct * confidence
        position_size = equity * position_pct
        details['position_pct'] = position_pct

    elif method == 'volatility_adjusted':
        # Reduce size when vol is high
        if atr_pct > 0:
            vol_factor = min(1.0, 0.05 / max(atr_pct, 0.001))
        else:
            vol_factor = 1.0
        position_pct = max_risk_pct * confidence * vol_factor
        position_size = equity * position_pct
        details['vol_factor'] = vol_factor
        details['position_pct'] = position_pct

    else:
        position_size = 0.0
        details['error'] = f'Unknown method: {method}'

    # Cap max position
    max_position = equity * 0.25  # Max 25% per position
    position_size = min(position_size, max_position)
    details['position_size_usd'] = round(position_size, 2)
    details['max_exposure'] = max_position

    return position_size, details


def compute_atr_stop(entry_price: float, atr_value: float,
                      atr_multiplier: float = 2.0,
                      direction: str = 'TANG') -> Tuple[float, float]:
    """Tinh ATR-based stop loss.

    Args:
        entry_price: Entry price
        atr_value: ATR value in same unit
        atr_multiplier: ATR multiplier (default 2.0)
        direction: 'TANG' (long) or 'GIAM' (short)

    Returns:
        (stop_loss_price, take_profit_price)
    """
    stop_distance = atr_value * atr_multiplier
    take_distance = atr_value * atr_multiplier * 2  # R:R = 2:1

    if direction == 'TANG':
        stop_loss = entry_price - stop_distance
        take_profit = entry_price + take_distance
    else:
        stop_loss = entry_price + stop_distance
        take_profit = entry_price - take_distance

    return round(stop_loss, 2), round(take_profit, 2)


def volatility_filter(direction: str, confidence: float,
                       atr_pct: float, max_atr_pct: float = 0.08) -> Tuple[bool, str]:
    """Volatility filter: block trade when vol is too high.

    Args:
        direction: Predicted direction
        confidence: Model confidence
        atr_pct: Current ATR as % of price
        max_atr_pct: Max allowed ATR% (default 8%)

    Returns:
        (pass_filter: bool, reason: str)
    """
    if atr_pct > max_atr_pct:
        return False, f'ATR={atr_pct:.1f}% exceeds max={max_atr_pct:.1f}%'
    if confidence < 0.3:
        return False, f'Confidence={confidence:.2f} below threshold (0.3)'
    return True, 'OK'


def compute_risk_metrics(equity_curve: pd.Series, risk_free_rate: float = 0.02) -> dict:
    """Tinh cac risk metrics tu equity curve (SPEC v2.1 Section 10 Trading).

    Returns:
        {'sharpe': ..., 'sortino': ..., 'max_drawdown': ..., 'profit_factor': ...}
    """
    returns = equity_curve.pct_change().dropna()
    if len(returns) < 2:
        return {'sharpe': 0, 'sortino': 0, 'max_drawdown': 0, 'profit_factor': 0, 'win_rate': 0}

    total_return = (equity_curve.iloc[-1] / equity_curve.iloc[0]) - 1
    mean_ret = returns.mean()
    std_ret = returns.std()

    # Sharpe
    sharpe = (mean_ret - risk_free_rate/252) / std_ret * np.sqrt(252) if std_ret > 0 else 0

    # Sortino (only downside deviation)
    downside = returns[returns < 0]
    downside_std = downside.std()
    sortino = (mean_ret - risk_free_rate/252) / downside_std * np.sqrt(252) if downside_std > 0 else 0

    # Max Drawdown
    cum_max = equity_curve.cummax()
    drawdown = (equity_curve - cum_max) / cum_max
    max_dd = drawdown.min()

    # Profit Factor
    wins = returns[returns > 0].sum()
    losses = abs(returns[returns < 0].sum())
    profit_factor = wins / losses if losses > 0 else 0

    # Win Rate
    win_rate = (returns > 0).sum() / len(returns) if len(returns) > 0 else 0

    # Expectancy
    expectancy = (win_rate * wins/len(returns) if wins > 0 else 0) - ((1-win_rate) * losses/len(returns) if losses > 0 else 0)

    return {
        'sharpe': round(sharpe, 3),
        'sortino': round(sortino, 3),
        'max_drawdown': round(float(max_dd), 4),
        'profit_factor': round(profit_factor, 3),
        'win_rate': round(win_rate, 3),
        'total_return': round(float(total_return), 4),
        'expectancy': round(float(expectancy), 6),
    }
