"""
AUTOMATION CONTROLLER (Phase 3 - Simple Automation)
=====================================================
Tự động kiểm tra dữ liệu mới, chạy pipeline, đánh giá và lưu log.
Không thay đổi model/logic dự báo. Không tự retrain.

Luồng hoạt động:
  1. Kiểm tra dữ liệu mới (new weekly candle)
  2. Nếu có → Fetch data → Feature Engineering → Classification → Regression → Ensemble → Report
  3. Lưu forecast vào CSV + Performance Database
  4. Auto evaluation: match actual → metrics → leaderboard → weights
  5. Log run result
"""
import os
import sys
import json
import time
import pickle
import logging
import warnings
import traceback
import numpy as np
import pandas as pd
from datetime import datetime, date, timedelta
from typing import Dict, List, Optional, Tuple

warnings.filterwarnings('ignore')
os.environ['TF_CPP_MIN_LOG_LEVEL'] = '3'

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# ── Config ──
CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'config', 'automation_config.json')
LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'outputs', 'logs', 'automation')
os.makedirs(LOG_DIR, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    handlers=[
        logging.FileHandler(os.path.join(LOG_DIR, 'automation.log'), encoding='utf-8'),
        logging.StreamHandler(),
    ]
)
logger = logging.getLogger('automation')

# ── Global lock file ──
LOCK_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'outputs', 'state', 'automation.lock')
os.makedirs(os.path.dirname(LOCK_FILE), exist_ok=True)

# ── Import các module hiện có ──
# Các import này được đặt trong hàm để tránh circular import khi khởi tạo

# ── Tables for automation log ──
AUTOMATION_LOG_SCHEMA = """
CREATE TABLE IF NOT EXISTS automation_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    coin TEXT,
    action TEXT NOT NULL,
    status TEXT NOT NULL,
    duration_seconds REAL,
    message TEXT,
    details TEXT,
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_auto_log_ts ON automation_log(timestamp);
CREATE INDEX IF NOT EXISTS idx_auto_log_status ON automation_log(status);
"""

HISTORY_TRACKING_SCHEMA = """
CREATE TABLE IF NOT EXISTS data_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    coin TEXT NOT NULL,
    date TEXT NOT NULL,
    last_close REAL,
    last_volume REAL,
    checked_at TEXT DEFAULT (datetime('now')),
    UNIQUE(coin, date)
);
"""


def load_config() -> dict:
    """Load automation config from JSON file."""
    try:
        with open(CONFIG_PATH) as f:
            cfg = json.load(f)
        if not cfg.get('enabled', True):
            logger.info("Automation is DISABLED in config")
        return cfg
    except Exception as e:
        logger.warning(f"Cannot load config: {e}")
        return {'enabled': False}


def _ensure_db_tables():
    """Create automation log tables if not exist."""
    try:
        from learning_db import get_db
        with get_db() as conn:
            conn.executescript(AUTOMATION_LOG_SCHEMA)
            conn.executescript(HISTORY_TRACKING_SCHEMA)
    except Exception as e:
        logger.warning(f"Cannot create automation tables: {e}")


def log_automation(coin: str, action: str, status: str,
                    duration: float = None, message: str = None,
                    details: dict = None):
    """Ghi log automation vao database."""
    try:
        from learning_db import get_db
        with get_db() as conn:
            conn.execute("""
                INSERT INTO automation_log
                    (timestamp, coin, action, status, duration_seconds, message, details)
                VALUES (datetime('now'), ?, ?, ?, ?, ?, ?)
            """, (coin, action, status, duration, message,
                  json.dumps(details) if details else None))
    except Exception as e:
        logger.warning(f"Log write failed: {e}")


def check_new_data(coin: str, lookback_weeks: int = 156) -> Tuple[bool, Optional[pd.DataFrame], str]:
    """Kiểm tra xem có dữ liệu weekly mới không.

    So sánh nến cuối cùng trong DB với dữ liệu thực tế từ yfinance.
    Nếu nến mới đã đóng → trả về True + DataFrame.

    Returns:
        (has_new_data, dfw, message)
    """
    try:
        import yfinance as yf
        from learning_db import get_db

        # Fetch latest weekly data
        df = yf.download(coin, period='6mo', interval='1wk', progress=False)
        if df.empty:
            return False, None, "No data from yfinance"

        # Flatten MultiIndex
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = [col[0] for col in df.columns]

        # Lấy nến mới nhất
        last_date = df.index[-1]
        last_close = float(df['Close'].iloc[-1])

        # Kiểm tra trong DB xem đã từng thấy nến này chưa
        with get_db() as conn:
            existing = conn.execute(
                "SELECT date FROM data_history WHERE coin=? AND date=?",
                (coin, last_date.strftime('%Y-%m-%d'))
            ).fetchone()

        if existing:
            return False, None, f"No new data (last candle {last_date.date()})"

        # Đây là nến mới! Lưu lại
        with get_db() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO data_history (coin, date, last_close, last_volume) VALUES (?, ?, ?, ?)",
                (coin, last_date.strftime('%Y-%m-%d'), last_close, float(df['Volume'].iloc[-1]))
            )

        # Fetch đủ dữ liệu để chạy forecast
        df_full = yf.download(coin, period=f'{lookback_weeks}wk', interval='1wk', progress=False)
        if isinstance(df_full.columns, pd.MultiIndex):
            df_full.columns = [col[0] for col in df_full.columns]

        return True, df_full, f"New data detected: {last_date.date()} close={last_close:.2f}"

    except Exception as e:
        return False, None, f"Check failed: {e}"


def run_forecast_pipeline(coin: str, dfw: pd.DataFrame) -> Dict:
    """Chạy pipeline dự báo cho 1 coin.

    Steps:
      1. Fetch weekly data (nếu chưa có)
      2. Run ensemble forecast
      3. Append to forecast CSV
      4. Save predictions to Performance Database

    Returns:
        {'status': 'success'|'error', 'ensemble_df': ..., 'message': ...}
    """
    result = {'coin': coin, 'status': 'error', 'ensemble_df': None}

    try:
        # Import functions từ main module
        from crypto_forecast_full import (
            ensemble_forecast_8weeks, append_weekly_forecast,
            FORECAST_WEEKS
        )

        # 1. Run ensemble forecast
        logger.info(f"  [{coin}] Running ensemble forecast...")
        forecast_result = ensemble_forecast_8weeks(coin, dfw=dfw, forecast_weeks=FORECAST_WEEKS)

        if forecast_result is None or forecast_result.get('ensemble_df') is None:
            msg = f"Ensemble returned None for {coin}"
            logger.warning(f"  [{coin}] {msg}")
            result['message'] = msg
            return result

        ensemble_df = forecast_result['ensemble_df']
        model_predictions = {}
        if 'model_outputs' in forecast_result:
            for mk, mo in forecast_result['model_outputs'].items():
                if mo is not None and hasattr(mo, 'get') and mo.get('forecast') is not None:
                    fdf = mo['forecast']
                    if 'yhat' in fdf.columns:
                        model_predictions[mk] = fdf['yhat'].tolist()

        # 2. Append to forecast CSV
        logger.info(f"  [{coin}] Saving forecast to CSV...")
        append_weekly_forecast(
            symbol=coin,
            ensemble_df=ensemble_df,
            model_predictions=model_predictions,
        )

        # 3. Save predictions to Performance Database
        logger.info(f"  [{coin}] Saving to Performance Database...")
        _save_predictions_to_db(coin, ensemble_df, model_predictions,
                                 forecast_result)

        result['status'] = 'success'
        result['ensemble_df'] = ensemble_df
        result['message'] = f"Forecast saved ({len(ensemble_df)} weeks)"

        # Log direction
        if ensemble_df is not None and len(ensemble_df) >= 2:
            p0 = ensemble_df['yhat'].iloc[0]
            p7 = ensemble_df['yhat'].iloc[-1]
            direction = 'TANG' if p7 > p0 else 'GIAM'
            result['direction'] = direction
            result['change_pct'] = round((p7 / p0 - 1) * 100, 2)

    except Exception as e:
        logger.error(f"  [{coin}] Pipeline failed: {e}")
        traceback.print_exc()
        result['message'] = str(e)

    return result


def _save_predictions_to_db(coin: str, ensemble_df, model_predictions: dict,
                             forecast_result: dict):
    """Save individual model predictions to Performance Database."""
    try:
        from learning_db import insert_prediction, save_regime
        from regime_tracker import detect_regime

        # Detect current regime
        dfw = forecast_result.get('_dfw_backup')
        if dfw is not None:
            regime_info = detect_regime(dfw)
            regime = regime_info['regime']
        else:
            regime = 'sideway'

        # Save ensemble prediction
        MODEL_MAP = {
            'lgb': 'LightGBM', 'cb': 'CatBoost',
            'xgb': 'XGBoost', 'arima': 'ARIMA'
        }

        for week_idx in range(min(len(ensemble_df), 8)):
            row = ensemble_df.iloc[week_idx]
            pred_price = float(row['yhat']) if pd.notna(row.get('yhat')) else None
            if pred_price is None:
                continue

            # Lưu từng model
            for mk, mname in MODEL_MAP.items():
                if mk in model_predictions and week_idx < len(model_predictions[mk]):
                    mp = model_predictions[mk][week_idx]
                    if mp is not None and np.isfinite(mp):
                        insert_prediction(
                            coin=coin, model_name=mname, model_version='v1',
                            forecast_horizon=week_idx + 1,
                            prediction_price=float(mp),
                            prediction_direction=None,
                            market_regime=regime,
                        )

    except Exception as e:
        logger.warning(f"  [{coin}] DB save error: {e}")


def run_auto_evaluation(coin: str, lookback_days: int = 90) -> Dict:
    """Chạy auto evaluation cho 1 coin.

    1. Match unmatched predictions with actual prices from history_all.csv
    2. Update metrics
    3. Update Leaderboard
    4. Update Dynamic Weights

    Returns:
        {'status': 'ok', 'matched': n, 'leaderboard': ..., 'weights': ...}
    """
    result = {'coin': coin, 'status': 'error', 'matched': 0}

    try:
        # Load forecast CSV để match
        fc_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            'data', 'forecast_all.feather'
        )
        hist_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            'data', 'history_all.csv'
        )

        if not os.path.exists(fc_path) or not os.path.exists(hist_path):
            result['message'] = 'Missing data files'
            return result

        fc = pd.read_feather(fc_path)
        hist = pd.read_csv(hist_path)

        # Filter for this coin
        coin_fc = fc[fc['symbol'] == coin].copy()
        coin_hist = hist[hist['symbol'] == coin].copy()

        if coin_fc.empty or coin_hist.empty:
            result['message'] = f'No data for {coin}'
            return result

        # Match + insert
        from auto_evaluation import match_forecast_with_actual
        inserted, unmatched = match_forecast_with_actual(
            coin_fc, coin_hist,
            coin=coin
        )
        result['matched'] = len(inserted)

        # Update leaderboard
        from leaderboard import generate_leaderboard
        lb = generate_leaderboard(coin=coin, lookback_days=lookback_days, save=True)
        result['leaderboard'] = {k: len(v) for k, v in lb.items() if isinstance(v, list)}

        # Update weights
        from dynamic_weights import get_ensemble_weights
        weights, info = get_ensemble_weights(
            coin=coin, use_history=True, lookback_days=lookback_days
        )
        result['weights'] = weights
        result['weight_method'] = info.get('method', 'N/A')

        result['status'] = 'ok'
        result['message'] = f"Matched {len(inserted)} predictions"

    except Exception as e:
        logger.warning(f"  [{coin}] Auto eval error: {e}")
        result['message'] = str(e)

    return result


def run_all(config: dict = None) -> Dict:
    """Chạy toàn bộ automation pipeline cho tất cả coins.

    Returns:
        {'status': ..., 'runs': [...], 'total_duration': ...}
    """
    if config is None:
        config = load_config()

    if not config.get('enabled', True):
        logger.info("Automation is disabled. Skip run_all().")
        return {'status': 'disabled'}

    start_time = time.time()
    overall_status = 'success'
    pipeline = config.get('pipeline', {})
    coins_cfg = config.get('coins', {})
    eval_cfg = config.get('evaluation', {})

    results = []

    for coin, coin_cfg in coins_cfg.items():
        if not coin_cfg.get('enabled', True):
            logger.info(f"[{coin}] Disabled in config, skip")
            continue

        logger.info(f"{'='*50}")
        logger.info(f"Processing {coin}...")
        coin_start = time.time()
        coin_result = {'coin': coin, 'steps': {}}

        # Step 1: Check new data
        logger.info(f"  Step 1: Check new data...")
        if pipeline.get('fetch_data', True):
            has_new, dfw, msg = check_new_data(coin, coin_cfg.get('lookback_weeks', 156))
            logger.info(f"  -> {msg}")
            coin_result['data_check'] = msg
            coin_result['steps']['check_data'] = msg
        else:
            has_new = False
            coin_result['steps']['check_data'] = 'disabled'

        # Step 2: Run forecast (even if no new data, the main pipeline handles this)
        if pipeline.get('run_forecast', True):
            logger.info(f"  Step 2: Running forecast pipeline...")
            if dfw is None:
                # Fetch data on-demand
                import yfinance as yf
                dfw = yf.download(coin, period='3y', interval='1wk', progress=False)
                if isinstance(dfw.columns, pd.MultiIndex):
                    dfw.columns = [col[0] for col in dfw.columns]

            if dfw is not None and len(dfw) > 52:
                fc_result = run_forecast_pipeline(coin, dfw)
                coin_result['forecast'] = fc_result.get('message', 'N/A')
                coin_result['direction'] = fc_result.get('direction', 'N/A')
                coin_result['change_pct'] = fc_result.get('change_pct', 'N/A')
                coin_result['steps']['forecast'] = fc_result['status']
            else:
                coin_result['steps']['forecast'] = 'skipped_no_data'
        else:
            coin_result['steps']['forecast'] = 'disabled'

        # Step 3: Auto evaluate
        if pipeline.get('auto_evaluate', True) and eval_cfg.get('enabled', True):
            logger.info(f"  Step 3: Auto evaluation...")
            eval_result = run_auto_evaluation(coin, eval_cfg.get('lookback_days', 90))
            coin_result['evaluation'] = eval_result.get('message', 'N/A')
            coin_result['weights'] = eval_result.get('weights', {})
            coin_result['steps']['evaluate'] = eval_result['status']
        else:
            coin_result['steps']['evaluate'] = 'disabled'

        # Timing
        elapsed = time.time() - coin_start
        coin_result['duration_seconds'] = round(elapsed, 2)

        # Determine status
        statuses = [s for s in coin_result['steps'].values() if s not in ('disabled',)]
        if any('error' in str(s).lower() for s in statuses):
            coin_result['status'] = 'error'
            overall_status = 'error'
        elif any('success' in str(s).lower() for s in statuses):
            coin_result['status'] = 'success'
        else:
            coin_result['status'] = 'noop'

        results.append(coin_result)

        # Log to DB
        log_automation(
            coin=coin, action='pipeline',
            status=coin_result['status'],
            duration=elapsed,
            message=coin_result.get('direction', ''),
            details={'forecast': coin_result.get('forecast'), 'evaluation': coin_result.get('evaluation')}
        )

        logger.info(f"  [{coin}] Done in {elapsed:.1f}s -> {coin_result['status']}")

    total_duration = time.time() - start_time

    summary = {
        'status': overall_status,
        'total_duration': round(total_duration, 2),
        'runs': results,
        'timestamp': datetime.now().isoformat(),
    }

    logger.info(f"{'='*50}")
    logger.info(f"Automation run complete: {overall_status} ({total_duration:.1f}s)")

    return summary


def run_single(coin: str) -> Dict:
    """Chạy automation cho 1 coin cụ thể."""
    config = load_config()
    if coin not in config.get('coins', {}):
        config['coins'][coin] = {'enabled': True, 'timeframe': 'weekly', 'lookback_weeks': 156}
    config['coins'][coin]['enabled'] = True
    return run_all(config)


def get_status() -> Dict:
    """Lấy trạng thái automation hiện tại."""
    import learning_db as db
    stats = {}

    try:
        with db.get_db() as conn:
            # Latest runs
            rows = conn.execute(
                "SELECT * FROM automation_log ORDER BY id DESC LIMIT 5"
            ).fetchall()
            stats['latest_runs'] = [dict(r) for r in rows]

            # Stats
            for status in ('success', 'error', 'noop'):
                cnt = conn.execute(
                    "SELECT COUNT(*) as c FROM automation_log WHERE status=?", (status,)
                ).fetchone()['c']
                stats[f'{status}_count'] = cnt

            # DB stats
            db_stats = db.get_db_stats()
            stats['predictions'] = db_stats.get('predictions', 0)
            stats['models'] = db_stats.get('model_versions', 0)

    except Exception as e:
        stats['error'] = str(e)

    stats['lock_exists'] = os.path.exists(LOCK_FILE)
    stats['config'] = load_config()

    return stats


def acquire_lock() -> bool:
    """Chiếm lock để tránh chạy trùng."""
    if os.path.exists(LOCK_FILE):
        try:
            with open(LOCK_FILE) as f:
                data = json.load(f)
            pid = data.get('pid')
            if pid:
                # Kiểm tra process còn sống không
                if sys.platform == 'win32':
                    import ctypes
                    kernel32 = ctypes.windll.kernel32
                    handle = kernel32.OpenProcess(0x400000, False, pid)
                    if handle:
                        kernel32.CloseHandle(handle)
                        logger.warning("Previous automation still running (PID=%s)", pid)
                        return False
                else:
                    import os as _os
                    try:
                        _os.kill(pid, 0)
                        logger.warning("Previous automation still running (PID=%s)", pid)
                        return False
                    except OSError:
                        pass  # Process died
        except Exception:
            pass
        # Stale lock, remove it
        try:
            os.remove(LOCK_FILE)
        except Exception:
            pass

    try:
        with open(LOCK_FILE, 'w') as f:
            json.dump({'pid': os.getpid(), 'started': datetime.now().isoformat()}, f)
        return True
    except Exception:
        return False


def release_lock():
    """Giải phóng lock."""
    try:
        if os.path.exists(LOCK_FILE):
            os.remove(LOCK_FILE)
    except Exception:
        pass


if __name__ == '__main__':
    from learning_db import init_db
    init_db()
    _ensure_db_tables()

    import argparse
    parser = argparse.ArgumentParser(description='Automation Controller')
    parser.add_argument('action', nargs='?', default='run',
                        choices=['run', 'status', 'single'],
                        help='Action to perform')
    parser.add_argument('--coin', default=None, help='Coin for single run')
    args = parser.parse_args()

    if args.action == 'status':
        st = get_status()
        print(json.dumps(st, indent=2, default=str))

    elif args.action == 'single' and args.coin:
        if not acquire_lock():
            print("Another automation is running. Exit.")
            sys.exit(1)
        try:
            result = run_single(args.coin)
            print(json.dumps(result, indent=2, default=str))
        finally:
            release_lock()

    else:  # run
        if not acquire_lock():
            print("Another automation is running. Exit.")
            sys.exit(1)
        try:
            result = run_all()
            print(json.dumps(result, indent=2, default=str))
        finally:
            release_lock()
