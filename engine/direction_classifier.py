"""
DIRECTION CLASSIFIER MODULE (v4 - Stacking + Calibration)
===========================================================
SPEC v2.1: 3-class (TANG/NGANG/GIAM) with Stacking Ensemble.

Models:
  - LightGBM (chu luc)
  - XGBoost (giu)
  - CatBoost (bo sung)
  - RandomForest (da dang)
  - LogisticRegression (Meta - Stacking)

Pipeline:
  Raw OHLCV → 9 Features → 4 Base Models → Stacking → Calibration → Direction

Thresholds (configurable via THRESHOLDS dict):
  Weekly: >+3% TANG, -3%..+3% NGANG, <-3% GIAM
"""
import os
import pickle
import json
import numpy as np
import pandas as pd
import warnings
from typing import Dict, Optional, Tuple

warnings.filterwarnings('ignore')

# FIX (2026-08-07): Model direction_models/ nằm ở ROOT project (e:\crypto\direction_models),
# không nằm cạnh module (engine/direction_models). Fallback sang root nếu cần.
_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_MODEL_DIR_LOCAL = os.path.join(_BASE_DIR, 'direction_models')
if os.path.isdir(_MODEL_DIR_LOCAL):
    MODEL_DIR = _MODEL_DIR_LOCAL
else:
    _ROOT_CANDIDATES = [
        os.path.join(_BASE_DIR, '..', 'direction_models'),
        os.path.join(_BASE_DIR, '..', '..', 'direction_models'),
    ]
    MODEL_DIR = next((os.path.abspath(c) for c in _ROOT_CANDIDATES if os.path.isdir(os.path.abspath(c))),
                     _MODEL_DIR_LOCAL)
CONFIG_DIR = os.path.join(_BASE_DIR, 'config')

# ── Default thresholds (can override via config/direction_config.json) ──
DEFAULT_THRESHOLDS = {
    'weekly': {'tang': 0.03, 'ngang_low': -0.03, 'ngang_high': 0.03, 'giam': -0.03},
    'daily': {'tang': 0.03, 'ngang_low': -0.03, 'ngang_high': 0.03, 'giam': -0.03},
    '4h': {'tang': 0.02, 'ngang_low': -0.02, 'ngang_high': 0.02, 'giam': -0.02},
}
# Đọc config nếu có
THRESHOLDS = DEFAULT_THRESHOLDS.copy()
_config_path = os.path.join(CONFIG_DIR, 'direction_config.json')
if os.path.isfile(_config_path):
    try:
        with open(_config_path) as f:
            _user_cfg = json.load(f)
        if 'thresholds' in _user_cfg:
            THRESHOLDS.update(_user_cfg['thresholds'])
    except Exception:
        pass

# ── Detect available classifiers ──
try:
    from xgboost import XGBClassifier
    HAS_XGB = True
except ImportError:
    HAS_XGB = False
    XGBClassifier = None

try:
    from lightgbm import LGBMClassifier
    HAS_LGB = True
except ImportError:
    HAS_LGB = False
    LGBMClassifier = None

try:
    from catboost import CatBoostClassifier
    HAS_CB = True
except ImportError:
    HAS_CB = False
    CatBoostClassifier = None

try:
    from sklearn.ensemble import RandomForestClassifier
    HAS_RF = True
except ImportError:
    HAS_RF = False

from sklearn.preprocessing import StandardScaler
from sklearn.linear_model import LogisticRegression
from sklearn.calibration import CalibratedClassifierCV

MODEL_FILE_KEYS = {
    'lgb': '_lgb_clf.pkl',
    'xgb': '_xgb_clf.pkl',
    'cb': '_cb_clf.pkl',
    'rf': '_rf_clf.pkl',
    'meta': '_meta_clf.pkl',
    'calib': '_calib_clf.pkl',
}
MODEL_NAMES = {
    'lgb': 'LightGBM', 'xgb': 'XGBoost',
    'cb': 'CatBoost', 'rf': 'RandomForest',
    'meta': 'Stacking(LR)', 'calib': 'Calibrated',
}


def _safe_sym(symbol: str) -> str:
    return symbol.replace('-', '_').upper()


def _get_thresholds(timeframe: str = 'weekly') -> dict:
    """Lay thresholds configurable cho 1 timeframe."""
    return THRESHOLDS.get(timeframe, THRESHOLDS['weekly'])


def label_return(ret: float, timeframe: str = 'weekly') -> int:
    """Gan nhan 3-class tu return.

    Returns: 0=GIAM, 1=NGANG, 2=TANG
    """
    t = _get_thresholds(timeframe)
    if ret >= t['tang']:
        return 2
    elif ret <= t['giam']:
        return 0
    else:
        return 1  # NGANG


def _model_paths(symbol: str) -> Tuple[dict, str]:
    """Tra ve dict {key: path} cua cac model files + scaler path."""
    ss = _safe_sym(symbol)
    base = os.path.join(MODEL_DIR, ss)
    paths = {}
    for key, suffix in MODEL_FILE_KEYS.items():
        p = base + suffix
        if os.path.isfile(p):
            paths[key] = p
    scaler_path = base + '_scaler.pkl'
    return paths, scaler_path


def load_direction_classifier(symbol: str) -> Tuple[dict, any]:
    """Load ALL available models + scaler.

    Returns: (models_dict, scaler)
    """
    model_paths, scaler_path = _model_paths(symbol)
    scaler = None
    if os.path.isfile(scaler_path):
        try:
            with open(scaler_path, 'rb') as f:
                scaler = pickle.load(f)
        except Exception:
            scaler = None
    models = {}
    for key, path in model_paths.items():
        try:
            with open(path, 'rb') as f:
                m = pickle.load(f)
            if hasattr(m, 'predict_proba') and hasattr(m, 'predict'):
                models[key] = m
        except Exception:
            pass
    return models, scaler


def _compute_features(df: pd.DataFrame) -> np.ndarray:
    """Tinh 9 features tu OHLCV. Giong SPEC feature list.

    Features:
      0: Log return 1d
      1: Log return 5d
      2: Log return 20d
      3: RSI 14
      4: MACD
      5: BB %B
      6: Volume ratio (current / avg 20d)
      7: ATR 14 / Close
      8: Close / SMA50
    """
    if isinstance(df.columns, pd.MultiIndex):
        df = df.copy()
        df.columns = df.columns.get_level_values(0)

    def _safe_col(col_name):
        col = df[col_name]
        if isinstance(col, pd.DataFrame):
            col = col.iloc[:, 0]
        return col

    close = pd.to_numeric(_safe_col('Close'), errors='coerce').dropna().values.astype(float)
    high = pd.to_numeric(_safe_col('High'), errors='coerce').dropna().values.astype(float)
    low = pd.to_numeric(_safe_col('Low'), errors='coerce').dropna().values.astype(float)
    vol = pd.to_numeric(_safe_col('Volume'), errors='coerce').dropna().values.astype(float)

    n = len(close)
    if n < 50:
        return np.zeros(9, dtype=float)

    feats = np.zeros(9, dtype=float)

    # 1. Log return 1d
    feats[0] = float(np.log(close[-1] / close[-2])) if close[-2] > 0 else 0.0
    # 2. Log return 5d
    feats[1] = float(np.log(close[-1] / close[-6])) if n >= 6 and close[-6] > 0 else 0.0
    # 3. Log return 20d
    feats[2] = float(np.log(close[-1] / close[-21])) if n >= 21 and close[-21] > 0 else 0.0
    # 4. RSI 14
    if n >= 15:
        deltas = np.diff(close[-(15):])
        gains = deltas[deltas > 0].sum()
        losses = abs(deltas[deltas < 0].sum())
        if losses < 1e-10:
            losses = 1e-10
        rs = gains / 14 / (losses / 14)
        feats[3] = float(100.0 - (100.0 / (1.0 + rs)))
    else:
        feats[3] = 50.0
    # 5. MACD
    if n >= 26:
        span12 = min(12, n)
        w12 = np.exp(np.linspace(-1, 0, span12))
        w12 /= w12.sum()
        ema12 = float(np.dot(close[-span12:], w12))
        span26 = min(26, n)
        w26 = np.exp(np.linspace(-1, 0, span26))
        w26 /= w26.sum()
        ema26 = float(np.dot(close[-span26:], w26))
        feats[4] = ema12 - ema26
    else:
        feats[4] = 0.0
    # 6. BB %B
    if n >= 20:
        sma20 = float(close[-20:].mean())
        std20 = float(close[-20:].std())
        feats[5] = float((close[-1] - (sma20 - 2*std20)) / (4*std20)) if std20 > 0 else 0.5
    else:
        feats[5] = 0.5
    # 7. Volume ratio
    if n >= 20:
        avg_vol = float(vol[-20:].mean())
        feats[6] = float(vol[-1] / avg_vol) if avg_vol > 0 else 1.0
    else:
        feats[6] = 1.0
    # 8. ATR 14 / close
    if n >= 15:
        trs = []
        for i in range(1, 15):
            hl = float(high[-i] - low[-i])
            hcp = float(abs(high[-i] - close[-i-1]))
            lcp = float(abs(low[-i] - close[-i-1]))
            trs.append(max(hl, hcp, lcp))
        atr = float(np.mean(trs))
        feats[7] = atr / close[-1] if close[-1] > 0 else 0.0
    else:
        feats[7] = 0.0
    # 9. Close / SMA50
    if n >= 50:
        sma50 = float(close[-50:].mean())
        feats[8] = float(close[-1] / sma50) if sma50 > 0 else 1.0
    else:
        feats[8] = 1.0
    return feats


def _stacking_predict(models: dict, features_scaled: np.ndarray) -> Tuple[str, float, str, dict]:
    """Stacking ensemble: base models → LogisticRegression meta.

    Pipeline:
      1. Base models predict probabilities
      2. Meta model (LogisticRegression) combines them
      3. Calibration adjusts probabilities

    Returns: (direction, confidence, model_used, details)
    """
    dir_map = {0: 'GIAM', 1: 'NGANG', 2: 'TANG'}

    # Collect base model probabilities
    base_probas = []
    base_keys = [k for k in models if k in ('lgb', 'xgb', 'cb', 'rf')]

    for key in base_keys:
        try:
            proba = models[key].predict_proba(features_scaled)[0]
            if len(proba) == 3:
                base_probas.append(proba)
            elif len(proba) == 2:
                p = np.zeros(3)
                classes = models[key].classes_
                if 0 in classes and 2 in classes:
                    p[0] = proba[list(classes).index(0)]
                    p[2] = proba[list(classes).index(2)]
                base_probas.append(p)
        except Exception:
            pass

    if not base_probas:
        return 'NGANG', 0.0, 'NONE', {}

    # Stack: combine base model outputs as feature vector for meta model
    stacked_features = np.concatenate(base_probas).reshape(1, -1)

    # Meta model prediction
    if 'meta' in models:
        meta_pred = models['meta'].predict(stacked_features)[0]
        meta_proba = models['meta'].predict_proba(stacked_features)[0]

        # Calibration
        if 'calib' in models:
            try:
                calib_proba = models['calib'].predict_proba(stacked_features)[0]
                final_probas = calib_proba
            except Exception:
                final_probas = meta_proba
        else:
            final_probas = meta_proba

        pred_class = int(meta_pred)
        direction = dir_map.get(pred_class, 'NGANG')
        confidence = float(max(final_probas))
    else:
        # Fallback: average probabilities if no meta model
        avg_proba = np.mean(base_probas, axis=0)
        pred_class = int(np.argmax(avg_proba))
        direction = dir_map.get(pred_class, 'NGANG')
        confidence = float(avg_proba[pred_class])

    # Build model_used string
    used = [MODEL_NAMES.get(k, k.upper()) for k in base_keys]
    used.append('Stacking(LR)')
    model_used = 'ENSEMBLE(' + '+'.join(used) + ')'

    # Per-model details
    details = {}
    for i, key in enumerate(base_keys):
        if i < len(base_probas):
            mname = MODEL_NAMES.get(key, key.upper())
            proba = base_probas[i]
            pclass = int(np.argmax(proba))
            details[mname] = {
                'direction': dir_map.get(pclass, '?'),
                'confidence': float(max(proba)),
                'probas': [round(float(p), 4) for p in proba],
            }

    # Add meta model
    if 'meta' in models:
        meta_proba = models['meta'].predict_proba(stacked_features)[0]
        mc = int(np.argmax(meta_proba))
        details['Stacking(LR)'] = {
            'direction': dir_map.get(mc, '?'),
            'confidence': float(max(meta_proba)),
            'probas': [round(float(p), 4) for p in meta_proba],
        }

    return direction, confidence, model_used, details


def predict_direction(df: pd.DataFrame, model_preds: dict = None,
                      current_price: float = None, symbol: str = 'BTC-USD',
                      timeframe: str = 'weekly') -> dict:
    """Du bao xu huong gia bang Stacking Ensemble (SPEC v2.1).

    Args:
        df: DataFrame OHLCV
        model_preds: Dict (unused, giu API compat)
        current_price: Gia hien tai
        symbol: Ma coin
        timeframe: 'weekly' | 'daily' | '4h' — de lay thresholds phu hop

    Returns:
        Dict: {
            'direction': 'TANG' | 'NGANG' | 'GIAM',
            'confidence': 0.0-1.0,
            'signal_strength': 'STRONG' | 'MEDIUM' | 'WEAK',
            'model_used': 'ENSEMBLE(LightGBM+XGBoost+...+Stacking(LR))',
            'details': {per-model predictions},
            'probabilities': {'TANG': p, 'NGANG': p, 'GIAM': p},
            'thresholds_used': {...},
        }
    """
    models, scaler = load_direction_classifier(symbol)
    if not models or scaler is None:
        return {
            'direction': 'NGANG', 'confidence': 0.0,
            'signal_strength': 'WEAK', 'model_used': 'NONE',
            'note': 'Model not found', 'details': {},
            'probabilities': {'TANG': 0.33, 'NGANG': 0.34, 'GIAM': 0.33},
            'thresholds_used': _get_thresholds(timeframe),
        }

    try:
        features = _compute_features(df)
        features_2d = np.array(features, dtype=float).reshape(1, -1)
        features_scaled = scaler.transform(features_2d)

        direction, confidence, model_used, details = _stacking_predict(
            models, features_scaled
        )

        # Get full probabilities
        dir_map = {0: 'GIAM', 1: 'NGANG', 2: 'TANG'}
        base_probas = []
        for key in ('lgb', 'xgb', 'cb', 'rf'):
            if key in models:
                try:
                    proba = models[key].predict_proba(features_scaled)[0]
                    if len(proba) == 3:
                        base_probas.append(proba)
                except Exception:
                    pass
        if base_probas:
            avg = np.mean(base_probas, axis=0)
            probabilities = {
                'TANG': round(float(avg[2]), 4),
                'NGANG': round(float(avg[1]), 4),
                'GIAM': round(float(avg[0]), 4),
            }
        else:
            probabilities = {'TANG': 0.33, 'NGANG': 0.34, 'GIAM': 0.33}

        if confidence >= 0.7:
            signal_strength = 'STRONG'
        elif confidence >= 0.5:
            signal_strength = 'MEDIUM'
        else:
            signal_strength = 'WEAK'

        return {
            'direction': direction,
            'confidence': round(confidence, 4),
            'signal_strength': signal_strength,
            'model_used': model_used,
            'details': details,
            'probabilities': probabilities,
            'thresholds_used': _get_thresholds(timeframe),
        }

    except Exception as e:
        return {
            'direction': 'NGANG', 'confidence': 0.0,
            'signal_strength': 'WEAK', 'model_used': 'ERROR',
            'error': str(e), 'details': {},
            'probabilities': {'TANG': 0.33, 'NGANG': 0.34, 'GIAM': 0.33},
            'thresholds_used': _get_thresholds(timeframe),
        }
