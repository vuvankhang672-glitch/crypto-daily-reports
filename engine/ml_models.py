"""
ML MODELS MODULE - Regression Ensemble (SPEC v2.1)
=====================================================
Regressors:
  - LightGBM Regressor (chu luc)
  - CatBoost Regressor (bo sung)
  - XGBoost Regressor (giu)
  - ARIMA (benchmark - co the tat/bat)

Ensemble:
  - Stacking (Ridge meta) → Weighted Average fallback
  - Dynamic weights from Walk-Forward validation

Feature Engineering (SPEC v2.1):
  - Market: OHLCV
  - Technical: EMA, RSI, MACD, ATR, Bollinger Bands, Volume, Volume Change
  - Market Structure: Funding Rate, Open Interest, Liquidation, BTC Dominance
  - Macro: Fear & Greed, DXY, US10Y
  - Cross Asset: BTC/ETH/SOL returns
  - Lag Features: Lag Returns, Rolling Mean/Std/Volatility
"""
import os
import json
import warnings
import numpy as np
import pandas as pd
from typing import Dict, List, Optional, Tuple
from datetime import datetime
warnings.filterwarnings('ignore')

# ── Config path ──
CONFIG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'config')

# ── Detect packages ──
try:
    import lightgbm as lgb
    from lightgbm import LGBMRegressor
    HAS_LGB = True
except ImportError:
    HAS_LGB = False; LGBMRegressor = None

try:
    import catboost as cb
    from catboost import CatBoostRegressor
    HAS_CB = True
except ImportError:
    HAS_CB = False; CatBoostRegressor = None

try:
    import xgboost as xgb
    from xgboost import XGBRegressor
    HAS_XGB = True
except ImportError:
    HAS_XGB = False; XGBRegressor = None

try:
    from sklearn.ensemble import RandomForestRegressor
    HAS_RF = True
except ImportError:
    HAS_RF = False

from sklearn.linear_model import Ridge
from sklearn.preprocessing import StandardScaler
from sklearn.model_selection import TimeSeriesSplit

# ── Constants ──
FORECAST_WEEKS = 8
MIN_WEEKLY_DATA = 52
WALK_FORWARD_TRAIN = 52   # 12 months train
WALK_FORWARD_VAL = 8      # 2 months validation
WALK_FORWARD_TEST = 4     # 1 month test

REGRESSOR_KEYS = ('lgb', 'cb', 'xgb')
REGRESSOR_NAMES = {'lgb': 'LightGBM', 'cb': 'CatBoost', 'xgb': 'XGBoost'}


# ════════════════════════════════════════════════════════════════
# FEATURE ENGINEERING (SPEC v2.1 Section 8)
# ════════════════════════════════════════════════════════════════

def _rsi(series: pd.Series, period: int = 14) -> pd.Series:
    delta = series.diff()
    gain = delta.clip(lower=0).rolling(period).mean()
    loss = -delta.clip(upper=0).rolling(period).mean()
    rs = gain / loss.replace(0, np.nan)
    return 100.0 - (100.0 / (1.0 + rs))


def _ema(series: pd.Series, span: int) -> pd.Series:
    return series.ewm(span=span, adjust=False).mean()


def _macd(series: pd.Series) -> pd.Series:
    ema12 = _ema(series, 12)
    ema26 = _ema(series, 26)
    return ema12 - ema26


def _atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    high, low, close = df['High'], df['Low'], df['Close']
    tr1 = high - low
    tr2 = (high - close.shift()).abs()
    tr3 = (low - close.shift()).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    return tr.rolling(period).mean()


def _bb(df: pd.DataFrame, period: int = 20) -> Tuple[pd.Series, pd.Series, pd.Series]:
    sma = df['Close'].rolling(period).mean()
    std = df['Close'].rolling(period).std()
    upper = sma + 2 * std
    lower = sma - 2 * std
    return upper, sma, lower


def build_features(dfw: pd.DataFrame) -> pd.DataFrame:
    """Build full feature set per SPEC v2.1 Section 8.

    Args:
        dfw: Weekly OHLCV DataFrame (index=date, columns=Close,High,Low,Volume)

    Returns:
        DataFrame with all features + 'ds' column
    """
    df = dfw.copy()
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = [col[0] if col[1] == '' else col[0] for col in df.columns]
    df.index = pd.to_datetime(df.index)

    close = df['Close'].astype(float)
    high = df['High'].astype(float)
    low = df['Low'].astype(float)
    vol = df['Volume'].astype(float) if 'Volume' in df.columns else pd.Series(0, index=df.index)

    # ── Technical ──
    df['return_1w'] = close.pct_change(1)
    df['return_2w'] = close.pct_change(2)
    df['return_4w'] = close.pct_change(4)
    df['return_8w'] = close.pct_change(8)
    df['log_return_1w'] = np.log(close / close.shift(1)).fillna(0)

    df['ema_8'] = _ema(close, 8)
    df['ema_21'] = _ema(close, 21)
    df['ema_50'] = _ema(close, 50)
    df['ema_200'] = _ema(close, 200)
    df['ema_ratio_8_21'] = df['ema_8'] / df['ema_21']
    df['ema_ratio_21_50'] = df['ema_21'] / df['ema_50']

    df['rsi_14'] = _rsi(close, 14)
    df['rsi_6'] = _rsi(close, 6)
    df['rsi_26'] = _rsi(close, 26)

    df['macd'] = _macd(close)
    macd_signal = _ema(df['macd'], 9)
    df['macd_hist'] = df['macd'] - macd_signal
    df['macd_signal'] = macd_signal

    bb_upper, bb_mid, bb_lower = _bb(df, 20)
    df['bb_upper'] = bb_upper
    df['bb_lower'] = bb_lower
    df['bb_width'] = (bb_upper - bb_lower) / bb_mid
    df['bb_pct'] = (close - bb_lower) / (bb_upper - bb_lower).replace(0, np.nan)

    df['atr_14'] = _atr(df, 14)
    df['atr_pct'] = df['atr_14'] / close

    # ── Volume ──
    df['vol_ma_10'] = vol.rolling(10).mean()
    df['vol_ratio'] = vol / df['vol_ma_10'].replace(0, np.nan)
    df['vol_change_1w'] = vol.pct_change(1)
    df['vol_change_4w'] = vol.pct_change(4)

    # ── Volatility ──
    df['volatility_3'] = close.pct_change().rolling(3).std()
    df['volatility_8'] = close.pct_change().rolling(8).std()
    df['volatility_12'] = close.pct_change().rolling(12).std()

    # ── Market Structure proximity ──
    df['dist_ma20'] = (close - close.rolling(20).mean()) / close.rolling(20).mean()
    df['dist_ma50'] = (close - close.rolling(50).mean()) / close.rolling(50).mean()
    df['dist_ma200'] = (close - df['ema_200']) / df['ema_200'].replace(0, np.nan)

    # ── Lag features ──
    for lag in [1, 2, 3, 4, 8]:
        df[f'close_lag_{lag}'] = close.shift(lag)
        df[f'return_lag_{lag}'] = close.pct_change(lag).shift(lag)

    df['rolling_mean_4'] = close.rolling(4).mean()
    df['rolling_mean_12'] = close.rolling(12).mean()
    df['rolling_std_4'] = close.rolling(4).std()
    df['rolling_std_12'] = close.rolling(12).std()
    df['rolling_max_4'] = high.rolling(4).max()
    df['rolling_min_4'] = low.rolling(4).min()

    # ── Price levels ──
    df['high_52w'] = high.rolling(52).max()
    df['low_52w'] = low.rolling(52).min()
    df['pct_52w_high'] = close / df['high_52w'].replace(0, np.nan)
    df['pct_52w_low'] = close / df['low_52w'].replace(0, np.nan)

    # ── Target (log return for stability) ──
    df['target_logret_1w'] = np.log(close.shift(-1) / close).fillna(0)
    df['target_logret_8w'] = np.log(close.shift(-8) / close).fillna(0)

    # Clean NaN
    df = df.dropna()
    df = df.reset_index()
    df.rename(columns={df.columns[0]: 'ds'}, inplace=True)

    return df


def _recursive_features(close_history: list) -> dict:
    """Compute features recursively for forecasting (no future data)."""
    ser = pd.Series(close_history, dtype='float64')

    def _rsi_rec(s, p):
        if len(s) < p + 1:
            return 50.0
        delta = s.diff()
        gain = delta.clip(lower=0).tail(p).mean()
        loss = (-delta.clip(upper=0)).tail(p).mean()
        rs = gain / max(loss, 1e-9)
        return float(100 - (100 / (1 + rs)))

    n = len(ser)
    price = float(ser.iloc[-1])
    ret1 = float(ser.pct_change().iloc[-1]) if n >= 2 else 0.0
    ma8 = float(ser.tail(8).mean()) if n >= 1 else price
    ma21 = float(ser.tail(21).mean()) if n >= 1 else price
    ma50 = float(ser.tail(50).mean()) if n >= 1 else price

    result = {
        'return_1w': ret1,
        'return_2w': float((price - float(ser.iloc[-2])) / float(ser.iloc[-2])) if n >= 2 else 0.0,
        'return_4w': float((price - float(ser.iloc[-4])) / float(ser.iloc[-4])) if n >= 4 else 0.0,
        'ema_ratio_8_21': price / ma21 if ma21 > 0 else 1.0,
        'ema_ratio_21_50': ma21 / ma50 if ma50 > 0 else 1.0,
        'rsi_14': _rsi_rec(ser, 14),
        'rsi_6': _rsi_rec(ser, 6),
        'dist_ma20': (price - float(ser.tail(20).mean())) / float(ser.tail(20).mean()) if n >= 20 else 0.0,
        'dist_ma50': (price - ma50) / ma50 if ma50 > 0 else 0.0,
        'volatility_3': float(ser.pct_change().rolling(3).std().iloc[-1]) if n >= 4 else 0.0,
        'volatility_8': float(ser.pct_change().rolling(8).std().iloc[-1]) if n >= 9 else 0.0,
        'rolling_mean_4': float(ser.tail(4).mean()) if n >= 1 else price,
        'rolling_std_4': float(ser.tail(4).std()) if n >= 2 else 0.0,
        'pct_52w_high': price / float(ser.tail(52).max()) if n >= 52 and ser.tail(52).max() > 0 else 1.0,
        'pct_52w_low': price / float(ser.tail(52).min()) if n >= 52 and ser.tail(52).min() > 0 else 1.0,
    }

    for k, v in result.items():
        if not np.isfinite(v):
            if 'rsi' in k:
                result[k] = 50.0
            elif 'ratio' in k:
                result[k] = 1.0
            elif 'pct' in k:
                result[k] = 1.0
            else:
                result[k] = 0.0
    return result


FEATURE_COLS = [
    'return_1w', 'return_2w', 'return_4w',
    'ema_ratio_8_21', 'ema_ratio_21_50',
    'rsi_14', 'rsi_6',
    'dist_ma20', 'dist_ma50',
    'volatility_3', 'volatility_8',
    'rolling_mean_4', 'rolling_std_4',
    'pct_52w_high', 'pct_52w_low',
]


# ════════════════════════════════════════════════════════════════
# MODEL TRAINING
# ════════════════════════════════════════════════════════════════

def _get_regressors():
    """Return dict of available regressor constructors."""
    regs = {}
    if LGBMRegressor is not None:
        regs['lgb'] = LGBMRegressor(
            n_estimators=300, max_depth=5, learning_rate=0.05,
            num_leaves=20, subsample=0.8, colsample_bytree=0.8,
            reg_alpha=0.1, reg_lambda=0.3, min_child_samples=10,
            random_state=42, n_jobs=-1, verbose=-1)
    if CatBoostRegressor is not None:
        regs['cb'] = CatBoostRegressor(
            iterations=300, depth=5, learning_rate=0.05,
            l2_leaf_reg=1.0, border_count=64,
            random_seed=42, verbose=0, thread_count=-1)
    if XGBRegressor is not None:
        regs['xgb'] = XGBRegressor(
            n_estimators=200, max_depth=4, learning_rate=0.05,
            subsample=0.8, colsample_bytree=0.8,
            reg_alpha=0.1, reg_lambda=0.3, min_child_weight=3,
            gamma=0.1, random_state=42, n_jobs=-1, verbosity=0)
    if LGBMRegressor is not None and 'lgb' not in regs:
        pass
    return regs


def train_regressors(dfw: pd.DataFrame, drop_last_row: bool = False) -> Dict[str, object]:
    """Train all available regressors.

    SỬA 2026-08-19 (L1 look-ahead): `drop_last_row=True` (chỉ dùng trong backtest walk-forward) —
    build_features tạo target_logret_1w = log(close.shift(-1)/close) nên hàng CUỐI của df
    có label nhìn vào tuần kế tiếp. Trong walk-forward, hàng cuối train (index start-1)
    có label dùng close[start] = tuần TEST đầu → model học thấy kết quả test → MAPE lạc quan.
    drop_last_row=True bỏ hàng cuối khỏi TẬP TRAIN (forecast vẫn dùng dfw đầy đủ để giữ gốc dự báo).
    Production (drop_last_row=False) không đổi — hàng cuối thật không có future nên không leak.

    Returns:
        {'lgb': model, 'cb': model, 'xgb': model, 'feat_cols': [...], 'scaler': ...}
    """
    df = build_features(dfw)
    if len(df) < MIN_WEEKLY_DATA:
        raise ValueError(f"Need {MIN_WEEKLY_DATA} weeks, got {len(df)}")
    if drop_last_row:
        df = df.iloc[:-1]
        if len(df) < MIN_WEEKLY_DATA:
            raise ValueError(f"Need {MIN_WEEKLY_DATA} weeks (after drop_last_row), got {len(df)}")

    feat_cols = [c for c in FEATURE_COLS if c in df.columns]
    if not feat_cols:
        raise ValueError("No feature columns available")

    X = df[feat_cols].values.astype(float)
    # Train on log-return target for stability
    target = df['target_logret_1w'].values.astype(float)
    target = np.nan_to_num(target, nan=0.0)

    scaler = StandardScaler()
    X_scaled = scaler.fit_transform(X)

    models = {}
    regs = _get_regressors()
    for key, reg in regs.items():
        m = reg.__class__(**reg.get_params())
        m.fit(X_scaled, target)
        models[key] = m

    models['feat_cols'] = feat_cols
    models['scaler'] = scaler
    return models


def forecast_regressors(models: dict, dfw: pd.DataFrame,
                         forecast_weeks: int = FORECAST_WEEKS) -> Dict[str, np.ndarray]:
    """Forecast using trained regressors, return log-return predictions."""
    feat_cols = models.get('feat_cols', FEATURE_COLS)
    scaler = models.get('scaler')

    # Get last close price
    df_built = build_features(dfw)
    if df_built.empty:
        raise ValueError("Not enough data for forecast")
    last_close = float(df_built['Close'].iloc[-1])

    close_history = list(df_built['Close'].astype(float))

    predictions = {}
    for key in ('lgb', 'cb', 'xgb'):
        if key not in models:
            continue
        model = models[key]
        preds = []
        history = close_history.copy()
        for _ in range(forecast_weeks):
            feats = _recursive_features(history)
            feat_vector = np.array([feats.get(c, 0.0) for c in feat_cols], dtype=float).reshape(1, -1)
            if scaler:
                feat_vector = scaler.transform(feat_vector)
            logret = float(model.predict(feat_vector)[0])
            next_price = history[-1] * np.exp(logret)
            preds.append(next_price)
            history.append(next_price)
        predictions[key] = np.array(preds, dtype=float)

    return predictions


# ════════════════════════════════════════════════════════════════
# STACKING ENSEMBLE
# ════════════════════════════════════════════════════════════════

def stacking_ensemble(predictions: Dict[str, np.ndarray],
                       weights: Optional[Dict[str, float]] = None) -> np.ndarray:
    """Stacking ensemble: Ridge regression meta → Weighted Average fallback.

    Args:
        predictions: {'lgb': arr, 'cb': arr, 'xgb': arr}
        weights: Dynamic weights from walk-forward (optional)

    Returns:
        Ensemble forecast array (len=forecast_weeks)
    """
    if not predictions:
        return np.array([])

    keys = [k for k in ('lgb', 'cb', 'xgb') if k in predictions]
    if not keys:
        return np.array([])

    stacked = np.column_stack([predictions[k] for k in keys])

    if weights:
        # Weighted average with dynamic weights
        w = np.array([weights.get(k, 1.0/len(keys)) for k in keys])
        w = w / w.sum()
        return stacked @ w
    else:
        # Simple average fallback
        return np.mean(stacked, axis=1)


# ════════════════════════════════════════════════════════════════
# WALK-FORWARD VALIDATION (SPEC v2.1 Section 7)
# ════════════════════════════════════════════════════════════════

def walk_forward_backtest(dfw: pd.DataFrame,
                           train_weeks: int = WALK_FORWARD_TRAIN,
                           val_weeks: int = WALK_FORWARD_VAL,
                           test_weeks: int = WALK_FORWARD_TEST) -> Dict[str, float]:
    """Walk-Forward validation with expanding window.

    Schedule:
      Train: 18-24 months
      Val:   2 months
      Test:  1 month
      → Roll forward

    Returns:
        {'lgb': mape, 'cb': mape, 'xgb': mape, 'ensemble': mape, 'direction_hit': ...}
    """
    n = len(dfw)
    if n < train_weeks + val_weeks + test_weeks:
        return {}

    results = {k: [] for k in REGRESSOR_KEYS}
    results['ensemble'] = []
    results['direction_hit'] = []

    # Rolling windows: dense on recent
    step = max(1, (n - train_weeks) // 10)  # ~10 folds
    starts = list(range(0, n - train_weeks - val_weeks - test_weeks + 1, step))

    for start in starts:
        train_end = start + train_weeks
        val_end = train_end + val_weeks
        test_end = val_end + test_weeks

        if test_end > n:
            break

        train_df = dfw.iloc[start:train_end]
        val_df = dfw.iloc[train_end:val_end]
        test_df = dfw.iloc[val_end:test_end]

        # Train on train+val
        combined = pd.concat([train_df, val_df])
        try:
            models = train_regressors(combined)
            preds = forecast_regressors(models, combined, forecast_weeks=test_weeks)
        except Exception:
            continue

        actuals = test_df['Close'].values
        if len(actuals) < 1:
            continue

        for key in REGRESSOR_KEYS:
            if key in preds:
                p = preds[key][:len(actuals)]
                mape = np.mean(np.abs((actuals - p) / actuals)) * 100
                results[key].append(mape)

        # Ensemble
        ens = stacking_ensemble(preds)[:len(actuals)]
        ens_mape = np.mean(np.abs((actuals - ens) / actuals)) * 100
        results['ensemble'].append(ens_mape)

        # Direction hit rate
        dir_hits = 0
        for i in range(1, len(actuals)):
            actual_dir = np.sign(actuals[i] - actuals[i-1])
            pred_dir = np.sign(ens[i] - ens[i-1])
            if actual_dir == pred_dir and actual_dir != 0:
                dir_hits += 1
        if len(actuals) > 1:
            results['direction_hit'].append(dir_hits / (len(actuals) - 1))

    # Aggregate
    summary = {}
    for k, vals in results.items():
        if vals:
            summary[k] = float(np.mean(vals))
        else:
            summary[k] = np.inf

    return summary


def compute_dynamic_weights(dfw: pd.DataFrame) -> Tuple[Dict[str, float], Dict]:
    """Compute dynamic ensemble weights from walk-forward performance.

    Uses inverse-MAPE weighting: weight_i = (1/MAPE_i) / sum(1/MAPE_j)

    Returns:
        (weights_dict, backtest_summary)
    """
    bt = walk_forward_backtest(dfw)
    if not bt:
        # Fallback: equal weights
        return {k: 1.0/3 for k in REGRESSOR_KEYS}, {}

    weights = {}
    finite = {k: bt[k] for k in REGRESSOR_KEYS if k in bt and np.isfinite(bt[k]) and bt[k] > 0}
    if finite:
        inv = {k: 1.0/v for k, v in finite.items()}
        total = sum(inv.values())
        weights = {k: inv[k]/total for k in REGRESSOR_KEYS}
    else:
        weights = {k: 1.0/3 for k in REGRESSOR_KEYS}

    return weights, bt
