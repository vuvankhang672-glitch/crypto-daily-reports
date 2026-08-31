"""
AUTO EVALUATION PIPELINE (SPEC v2.1 - Learning Layer)
=======================================================
Khi co du lieu thuc te moi, he thong tu dong:
  1. Ghep du bao voi gia thuc te
  2. Tinh toan bo metrics
  3. Ghi vao Performance Database
  4. Cap nhat Leaderboard
  5. Cap nhat Dynamic Weight
  6. Khong retrain mo hinh

Tich hop: duoc goi tu crypto_forecast_full.py sau append_weekly_forecast
"""
import os
import json
import warnings
import numpy as np
import pandas as pd
from datetime import datetime, date, timedelta
from typing import Dict, List, Optional, Tuple
from collections import defaultdict
warnings.filterwarnings('ignore')

import learning_db as db
from regime_tracker import detect_regime

MODEL_NAMES = {'lgb': 'LightGBM', 'cb': 'CatBoost', 'xgb': 'XGBoost', 'arima': 'ARIMA'}
ENSEMBLE_MODELS = ['lgb', 'cb', 'xgb', 'arima']


def match_forecast_with_actual(
    forecast_df: pd.DataFrame,
    history_df: pd.DataFrame,
    model_keys: List[str] = None,
    coin: str = 'BTC-USD'
) -> Tuple[List[Dict], List[Dict]]:
    """Match forecast rows with actual prices from history.

    Args:
        forecast_df: DataFrame with date, price, {model}_price columns
        history_df: DataFrame with Date, Close columns
        model_keys: Model column suffixes (e.g. ['lgb', 'cb', 'xgb'])
        coin: Symbol name

    Returns:
        (predictions_to_insert, unmatched_list)
    """
    if model_keys is None:
        model_keys = ['lgb', 'cb', 'xgb', 'arima']

    hist = history_df.copy()
    hist.columns = [c.lower() for c in hist.columns]
    if 'close' in hist.columns:
        hist = hist.rename(columns={'close': 'Close'})
    hist['Date'] = pd.to_datetime(hist['date' if 'date' in hist.columns else 'Date'])
    hist = hist.sort_values('Date')

    fc = forecast_df.copy()
    if 'date' in fc.columns:
        fc['date'] = pd.to_datetime(fc['date'])

    # Detect regime
    regime_result = detect_regime(history_df) if history_df is not None else {'regime': 'sideway', 'confidence': 0.0}

    to_insert = []
    to_unmatched = []

    # DATA HYGIENE (2026-08-03): khoảng giá hợp lý theo coin — lọc dòng hỏng
    # (lẫn symbol / sai đơn vị ÷1000) trước khi insert vào learning DB, tránh
    # đầu độc champion selection.
    _ABS_RANGE = {
        'BTC-USD': (5000.0, 600000.0),
        'ETH-USD': (100.0, 60000.0),
        'SOL-USD': (2.0, 2000.0),
    }
    _pl_lo, _pl_hi = _ABS_RANGE.get(coin, (0.0, float('inf')))

    for _, row in fc.iterrows():
        fc_date = pd.to_datetime(row['date'])
        ensemble_price = float(row['price']) if pd.notna(row.get('price')) else None
        if ensemble_price is not None and (ensemble_price < _pl_lo or ensemble_price > _pl_hi):
            continue  # dòng hỏng — bỏ qua
        fc_timestamp = row.get('run_date', datetime.now().isoformat())
        if pd.isna(fc_timestamp):
            fc_timestamp = datetime.now().isoformat()

        # Find actual price: closest date within 10 days
        date_window = hist[(hist['Date'] >= fc_date - timedelta(days=2)) &
                           (hist['Date'] <= fc_date + timedelta(days=10))]
        actual_price = float(date_window.iloc[-1]['Close']) if not date_window.empty else None

        actual_dir = None
        if actual_price and ensemble_price:
            actual_dir = 'TANG' if actual_price > ensemble_price else 'GIAM'
            if abs((actual_price / ensemble_price - 1)) < 0.03:
                actual_dir = 'NGANG'

        for mk in model_keys:
            model_name = MODEL_NAMES.get(mk, mk.upper())
            col = f'{mk}_price'
            pred_price = float(row[col]) if col in row and pd.notna(row.get(col)) else None

            if pred_price is None:
                continue
            # DATA HYGIENE: bỏ qua model price không hợp lý cho coin
            if pred_price < _pl_lo or pred_price > _pl_hi:
                continue

            pred_dir = None
            if pred_price and ensemble_price:
                pred_dir = 'TANG' if pred_price > ensemble_price else 'GIAM'
                if abs((pred_price / ensemble_price - 1)) < 0.03:
                    pred_dir = 'NGANG'

            # Error metrics
            mae = None
            rmse = None
            mape = None
            dir_correct = None

            if actual_price is not None and pred_price is not None:
                error = actual_price - pred_price
                mae = abs(error)
                rmse = error ** 2
                if actual_price > 0:
                    mape = abs(error / actual_price) * 100
                if actual_dir and pred_dir:
                    dir_correct = 1 if pred_dir == actual_dir else 0

            # Insert into DB
            try:
                pred_id = db.insert_prediction(
                    coin=coin,
                    model_name=model_name,
                    model_version='v1',
                    forecast_horizon=0,
                    prediction_price=pred_price,
                    prediction_direction=pred_dir,
                    confidence_score=None,
                    market_regime=regime_result['regime'],
                    timestamp=str(fc_timestamp),
                )
                if actual_price is not None:
                    db.update_actual(
                        prediction_id=pred_id,
                        actual_price=actual_price,
                        actual_direction=actual_dir,
                        mae=mae, rmse=rmse, mape=mape,
                        direction_correct=dir_correct,
                    )
                    to_insert.append({'id': pred_id, 'model': model_name,
                                      'actual': actual_price, 'direction_correct': dir_correct})
                else:
                    to_unmatched.append({'id': pred_id, 'model': model_name,
                                          'pred_price': pred_price, 'fc_date': str(fc_date)})
            except Exception:
                pass

    return to_insert, to_unmatched


def compute_direction_accuracy(predictions: List[Dict]) -> Dict:
    """Compute classification metrics from prediction records."""
    if not predictions:
        return {'accuracy': 0, 'precision': 0, 'recall': 0, 'f1': 0}

    correct = sum(1 for p in predictions if p.get('direction_correct'))
    total = len(predictions)
    accuracy = correct / total if total > 0 else 0

    return {
        'accuracy': round(accuracy, 4),
        'correct': correct,
        'total': total,
    }


# NOTE (SMELL-04 cleanup): Ham `_backfill_actual_prices()` va ban `run_auto_evaluation()`
# rieng cua module nay da bi XOA vi trung lap logic voi ban chinh trong `automation.py`
# (dang duoc goi trong pipeline `run_all()`). Ban trong `automation.py` la ban duy nhat
# con duoc su dung. Cac caller cu goi `engine.auto_evaluation.run_auto_evaluation` da duoc
# cap nhat de goi `engine.automation.run_auto_evaluation` thay the (xem crypto_forecast_full.py).
# Ham `match_forecast_with_actual()` va `compute_direction_accuracy()` o tren van con dung boi
# `automation.run_auto_evaluation()` nen duoc giu lai.


def export_report(coin: str) -> Dict:
    """Generate comprehensive evaluation report."""
    # Regime summary
    from regime_tracker import get_regime_summary
    regime_summary = get_regime_summary(coin)

    # Recent predictions
    preds = db.get_predictions(coin=coin, limit=50)

    # Metrics per model
    metrics = {}
    for mk in ENSEMBLE_MODELS:
        model_name = MODEL_NAMES.get(mk, mk.upper())
        m = db.compute_metrics(coin=coin, model_name=model_name)
        if m:
            metrics[mk] = m

    # Weights
    weights = db.get_latest_weights(coin)

    return {
        'coin': coin,
        'regime_summary': regime_summary,
        'total_predictions': len(preds),
        'model_metrics': metrics,
        'current_weights': weights,
    }
