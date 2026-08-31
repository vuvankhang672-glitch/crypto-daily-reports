"""
PERFORMANCE DATABASE (SQLite)
================================
SPEC v2.1 - Learning & Evaluation Layer
Luu MOI lan du bao, khong ghi de lich su.

Schema:
  - predictions: Moi lan forecast
  - model_versions: Model Registry
  - evaluation_metrics: Ket qua danh gia
  - market_regimes: Lich su regime
  - dynamic_weights: Trong so ensemble theo thoi gian
"""
import os
import json
import sqlite3
import numpy as np
import pandas as pd
from datetime import datetime, date
from typing import Dict, List, Optional, Tuple, Any
from contextlib import contextmanager

DB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data')
DB_PATH = os.path.join(DB_DIR, 'learning_performance.db')
os.makedirs(DB_DIR, exist_ok=True)

# ── Schema SQL ──
SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS predictions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    coin TEXT NOT NULL,
    timeframe TEXT NOT NULL DEFAULT 'weekly',
    forecast_horizon INTEGER NOT NULL,
    model_name TEXT NOT NULL,
    model_version TEXT NOT NULL DEFAULT 'v1',
    prediction_price REAL,
    prediction_direction TEXT,
    prediction_probas TEXT,          -- JSON: {"TANG":0.7,"NGANG":0.2,"GIAM":0.1}
    confidence_score REAL,
    actual_price REAL,
    actual_direction TEXT,
    mae REAL,                        -- Mean Absolute Error
    rmse REAL,                       -- Root Mean Squared Error
    mape REAL,                       -- Mean Absolute Percentage Error
    direction_correct INTEGER,       -- 0/1
    walk_forward_fold_id INTEGER,
    market_regime TEXT,
    feature_set_version TEXT DEFAULT 'v2.1',
    training_window TEXT,
    validation_window TEXT,
    test_window TEXT,
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_pred_coin ON predictions(coin);
CREATE INDEX IF NOT EXISTS idx_pred_model ON predictions(model_name, model_version);
CREATE INDEX IF NOT EXISTS idx_pred_timestamp ON predictions(timestamp);
CREATE INDEX IF NOT EXISTS idx_pred_regime ON predictions(market_regime);

CREATE TABLE IF NOT EXISTS model_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    model_name TEXT NOT NULL,
    version TEXT NOT NULL,
    training_date TEXT,
    training_dataset TEXT,
    feature_version TEXT DEFAULT 'v2.1',
    hyperparameters TEXT,              -- JSON
    walk_forward_result TEXT,          -- JSON summary
    mae REAL,
    rmse REAL,
    direction_accuracy REAL,
    precision REAL,
    recall REAL,
    brier_score REAL,
    sharpe_ratio REAL,
    sortino_ratio REAL,
    profit_factor REAL,
    win_rate REAL,
    max_drawdown REAL,
    is_active INTEGER DEFAULT 1,
    notes TEXT,
    created_at TEXT DEFAULT (datetime('now')),
    UNIQUE(model_name, version)
);

CREATE TABLE IF NOT EXISTS evaluation_metrics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    coin TEXT NOT NULL,
    timeframe TEXT DEFAULT 'weekly',
    model_name TEXT NOT NULL,
    model_version TEXT,
    market_regime TEXT,
    period_start TEXT,
    period_end TEXT,
    num_predictions INTEGER,
    direction_accuracy REAL,
    precision REAL,
    recall REAL,
    f1_score REAL,
    brier_score REAL,
    mae REAL,
    rmse REAL,
    mape REAL,
    sharpe_ratio REAL,
    sortino_ratio REAL,
    profit_factor REAL,
    win_rate REAL,
    max_drawdown REAL,
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS market_regimes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    coin TEXT NOT NULL,
    date TEXT NOT NULL,
    regime TEXT NOT NULL,              -- 'bull', 'bear', 'sideway'
    confidence REAL,
    indicators_snapshot TEXT,          -- JSON
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS dynamic_weights (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    coin TEXT NOT NULL,
    timeframe TEXT DEFAULT 'weekly',
    market_regime TEXT,
    weights TEXT NOT NULL,             -- JSON: {"lgb":0.42,"cb":0.31,"xgb":0.20,"arima":0.07}
    model_versions TEXT,               -- JSON: {"lgb":"v1","cb":"v1",...}
    source TEXT DEFAULT 'auto',        -- 'auto' | 'manual'
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS leaderboard_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    coin TEXT NOT NULL,
    timeframe TEXT DEFAULT 'weekly',
    market_regime TEXT,
    leaderboard TEXT NOT NULL,          -- JSON array
    created_at TEXT DEFAULT (datetime('now'))
);

-- ════════════════════════════════════════════════
-- EVOLUTION DATABASE (append-only, never overwrite)
-- ════════════════════════════════════════════════

CREATE TABLE IF NOT EXISTS ensemble_config_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    coin TEXT NOT NULL,
    timeframe TEXT DEFAULT 'weekly',
    weights TEXT NOT NULL,              -- JSON: {"lgb":0.28,"cb":0.22,...}
    source TEXT DEFAULT 'auto',        -- 'auto' | 'backtest' | 'manual'
    model_versions TEXT,               -- JSON: {"lgb":"v1","cb":"v1",...}
    method TEXT,                       -- 'inverse_mape' | 'performance_history' | 'base_fallback'
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS feature_engineering_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    version TEXT NOT NULL,
    feature_count INTEGER,
    feature_names TEXT,                -- JSON array
    description TEXT,
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS walk_forward_folds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    coin TEXT NOT NULL,
    fold_id INTEGER NOT NULL,
    train_start TEXT,
    train_end TEXT,
    test_start TEXT,
    test_end TEXT,
    train_size INTEGER,
    test_size INTEGER,
    results TEXT,                      -- JSON: {"lgb":{"mape":3.2,...},"cb":{...}}
    ensemble_mape REAL,
    ensemble_dir_acc REAL,
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS backtest_results_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    coin TEXT NOT NULL,
    model_name TEXT NOT NULL,
    model_version TEXT,
    mae REAL,
    rmse REAL,
    mape REAL,
    direction_accuracy REAL,
    precision REAL,
    recall REAL,
    f1_score REAL,
    brier_score REAL,
    sharpe_ratio REAL,
    sortino_ratio REAL,
    profit_factor REAL,
    win_rate REAL,
    max_drawdown REAL,
    market_regime TEXT,
    training_window TEXT,
    feature_version TEXT,
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS forecast_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    coin TEXT NOT NULL,
    forecast_json TEXT NOT NULL,       -- JSON: full forecast data
    direction TEXT,
    confidence REAL,
    weights_used TEXT,                 -- JSON
    regime TEXT,
    duration_seconds REAL,
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS system_health_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    overall_status TEXT,
    scheduler_status TEXT,
    database_status TEXT,
    data_health TEXT,                  -- JSON per coin
    model_health TEXT,                 -- JSON per model
    issue_count INTEGER,
    warning_count INTEGER,
    total_predictions INTEGER,
    file_size_mb REAL,
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS regime_performance (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    coin TEXT NOT NULL,
    model_name TEXT NOT NULL,
    market_regime TEXT NOT NULL,
    period_start TEXT,
    period_end TEXT,
    num_predictions INTEGER,
    direction_accuracy REAL,
    mape REAL,
    sharpe_ratio REAL,
    profit_factor REAL,
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS data_quality_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    coin TEXT NOT NULL,
    check_type TEXT NOT NULL,          -- 'ohlcv_missing' | 'price_anomaly' | 'zero_volume' | 'stale_data'
    severity TEXT DEFAULT 'warning',   -- 'info' | 'warning' | 'error'
    detail TEXT,
    created_at TEXT DEFAULT (datetime('now'))
);
"""


@contextmanager
def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    """Initialize database schema. Safe to call multiple times."""
    with get_db() as conn:
        conn.executescript(SCHEMA_SQL)
    print(f"[OK] DB initialized: {DB_PATH}")


# ════════════════════════════════════════════════════════════
# PREDICTION RECORDS
# ════════════════════════════════════════════════════════════

def insert_prediction(coin: str, model_name: str, model_version: str,
                       forecast_horizon: int, prediction_price: float = None,
                       prediction_direction: str = None,
                       prediction_probas: dict = None,
                       confidence_score: float = None,
                       walk_forward_fold_id: int = None,
                       market_regime: str = None,
                       training_window: str = None,
                       validation_window: str = None,
                       test_window: str = None,
                       timestamp: str = None) -> int:
    """Insert a prediction record. Returns row id."""
    if timestamp is None:
        timestamp = datetime.now().isoformat()
    with get_db() as conn:
        cur = conn.execute("""
            INSERT INTO predictions
                (timestamp, coin, timeframe, forecast_horizon, model_name,
                 model_version, prediction_price, prediction_direction,
                 prediction_probas, confidence_score, walk_forward_fold_id,
                 market_regime, training_window, validation_window, test_window)
            VALUES (?, ?, 'weekly', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (timestamp, coin, forecast_horizon, model_name, model_version,
              prediction_price, prediction_direction,
              json.dumps(prediction_probas) if prediction_probas else None,
              confidence_score, walk_forward_fold_id,
              market_regime, training_window, validation_window, test_window))
        return cur.lastrowid


def update_actual(prediction_id: int, actual_price: float,
                   actual_direction: str = None, mae: float = None,
                   rmse: float = None, mape: float = None,
                   direction_correct: int = None):
    """Update prediction with actual outcome."""
    with get_db() as conn:
        conn.execute("""
            UPDATE predictions SET
                actual_price = ?, actual_direction = ?,
                mae = ?, rmse = ?, mape = ?,
                direction_correct = ?
            WHERE id = ?
        """, (actual_price, actual_direction, mae, rmse, mape,
              direction_correct, prediction_id))


def get_predictions(coin: str = None, model_name: str = None,
                     market_regime: str = None,
                     limit: int = 1000) -> List[Dict]:
    """Query predictions with filters."""
    with get_db() as conn:
        query = "SELECT * FROM predictions WHERE 1=1"
        params = []
        if coin:
            query += " AND coin = ?"; params.append(coin)
        if model_name:
            query += " AND model_name = ?"; params.append(model_name)
        if market_regime:
            query += " AND market_regime = ?"; params.append(market_regime)
        query += " ORDER BY timestamp DESC LIMIT ?"
        params.append(limit)
        rows = conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]


def get_unmatched_predictions(limit: int = 500) -> List[Dict]:
    """Get predictions without actual data (for backfilling)."""
    with get_db() as conn:
        rows = conn.execute("""
            SELECT * FROM predictions
            WHERE actual_price IS NULL
            ORDER BY timestamp DESC LIMIT ?
        """, (limit,)).fetchall()
        return [dict(r) for r in rows]


# ════════════════════════════════════════════════════════════
# MODEL REGISTRY
# ════════════════════════════════════════════════════════════

def register_model(model_name: str, version: str,
                    training_date: str = None,
                    training_dataset: str = None,
                    hyperparameters: dict = None,
                    walk_forward_result: dict = None,
                    metrics: dict = None) -> int:
    """Register or update a model version."""
    with get_db() as conn:
        # Check if exists
        existing = conn.execute(
            "SELECT id FROM model_versions WHERE model_name=? AND version=?",
            (model_name, version)
        ).fetchone()
        if existing:
            return existing['id']

        cur = conn.execute("""
            INSERT INTO model_versions
                (model_name, version, training_date, training_dataset,
                 hyperparameters, walk_forward_result,
                 mae, rmse, direction_accuracy,
                 precision, recall, brier_score,
                 sharpe_ratio, sortino_ratio, profit_factor,
                 win_rate, max_drawdown)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            model_name, version, training_date, training_dataset,
            json.dumps(hyperparameters) if hyperparameters else None,
            json.dumps(walk_forward_result) if walk_forward_result else None,
            metrics.get('mae') if metrics else None,
            metrics.get('rmse') if metrics else None,
            metrics.get('direction_accuracy') if metrics else None,
            metrics.get('precision') if metrics else None,
            metrics.get('recall') if metrics else None,
            metrics.get('brier_score') if metrics else None,
            metrics.get('sharpe_ratio') if metrics else None,
            metrics.get('sortino_ratio') if metrics else None,
            metrics.get('profit_factor') if metrics else None,
            metrics.get('win_rate') if metrics else None,
            metrics.get('max_drawdown') if metrics else None,
        ))
        return cur.lastrowid


def list_model_versions(model_name: str = None) -> List[Dict]:
    """List all registered model versions."""
    with get_db() as conn:
        if model_name:
            rows = conn.execute(
                "SELECT * FROM model_versions WHERE model_name=? ORDER BY version DESC",
                (model_name,)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM model_versions ORDER BY model_name, version DESC"
            ).fetchall()
        return [dict(r) for r in rows]


def set_active_version(model_name: str, version: str) -> None:
    """Set a specific version as active, deactivate others."""
    with get_db() as conn:
        conn.execute("UPDATE model_versions SET is_active=0 WHERE model_name=?", (model_name,))
        conn.execute(
            "UPDATE model_versions SET is_active=1 WHERE model_name=? AND version=?",
            (model_name, version)
        )


def get_active_versions() -> Dict[str, str]:
    """Get active version for each model."""
    with get_db() as conn:
        rows = conn.execute(
            "SELECT model_name, version FROM model_versions WHERE is_active=1"
        ).fetchall()
        return {r['model_name']: r['version'] for r in rows}


# ════════════════════════════════════════════════════════════
# DYNAMIC WEIGHTS
# ════════════════════════════════════════════════════════════

def save_weights(coin: str, weights: dict,
                  market_regime: str = None,
                  model_versions: dict = None,
                  source: str = 'auto') -> int:
    """Save ensemble weights snapshot."""
    with get_db() as conn:
        cur = conn.execute("""
            INSERT INTO dynamic_weights
                (coin, timeframe, market_regime, weights, model_versions, source)
            VALUES (?, 'weekly', ?, ?, ?, ?)
        """, (coin, market_regime, json.dumps(weights),
              json.dumps(model_versions) if model_versions else None, source))
        return cur.lastrowid


def get_latest_weights(coin: str, market_regime: str = None) -> Optional[Dict]:
    """Get latest weights for a coin + regime."""
    with get_db() as conn:
        query = "SELECT * FROM dynamic_weights WHERE coin=?"
        params = [coin]
        if market_regime:
            query += " AND market_regime=?"
            params.append(market_regime)
        query += " ORDER BY created_at DESC LIMIT 1"
        row = conn.execute(query, params).fetchone()
        if row:
            return json.loads(row['weights'])
        return None


# ════════════════════════════════════════════════════════════
# EVALUATION METRICS
# ════════════════════════════════════════════════════════════

def compute_metrics(coin: str = None, model_name: str = None,
                     market_regime: str = None,
                     period_days: int = 90) -> Dict[str, float]:
    """Compute evaluation metrics from prediction history."""
    with get_db() as conn:
        query = """
            SELECT * FROM predictions
            WHERE actual_price IS NOT NULL
              AND timestamp >= datetime('now', ?)
        """
        params = [f'-{period_days} days']
        if coin:
            query += " AND coin=?"; params.append(coin)
        if model_name:
            query += " AND model_name=?"; params.append(model_name)
        if market_regime:
            query += " AND market_regime=?"; params.append(market_regime)

        rows = conn.execute(query, params).fetchall()
        if not rows:
            return {}

        data = [dict(r) for r in rows]
        df = pd.DataFrame(data)

        metrics = {}

        # Direction accuracy
        if 'direction_correct' in df.columns:
            correct = df['direction_correct'].dropna()
            if len(correct) > 0:
                metrics['direction_accuracy'] = float(correct.mean())

        # MAE, RMSE, MAPE
        if 'mae' in df.columns:
            mae_vals = df['mae'].dropna()
            if len(mae_vals) > 0:
                metrics['mae'] = float(mae_vals.mean())
        if 'rmse' in df.columns:
            rmse_vals = df['rmse'].dropna()
            if len(rmse_vals) > 0:
                metrics['rmse'] = float(rmse_vals.mean())
        if 'mape' in df.columns:
            mape_vals = df['mape'].dropna()
            if len(mape_vals) > 0:
                metrics['mape'] = float(mape_vals.mean())

        # Win rate from direction
        if 'direction_correct' in df.columns:
            correct_count = df['direction_correct'].sum()
            total = df['direction_correct'].count()
            if total > 0:
                metrics['win_rate'] = float(correct_count / total)

        return metrics


def save_evaluation_metrics(coin: str, model_name: str,
                              market_regime: str = None,
                              metrics: dict = None) -> int:
    """Save computed evaluation metrics."""
    with get_db() as conn:
        cur = conn.execute("""
            INSERT INTO evaluation_metrics
                (coin, timeframe, model_name, market_regime,
                 num_predictions, direction_accuracy,
                 precision, recall, f1_score, brier_score,
                 mae, rmse, mape,
                 sharpe_ratio, sortino_ratio, profit_factor,
                 win_rate, max_drawdown,
                 period_start, period_end)
            VALUES (?, 'weekly', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            coin, model_name, market_regime,
            metrics.get('num_predictions'),
            metrics.get('direction_accuracy'),
            metrics.get('precision'), metrics.get('recall'),
            metrics.get('f1_score'), metrics.get('brier_score'),
            metrics.get('mae'), metrics.get('rmse'), metrics.get('mape'),
            metrics.get('sharpe_ratio'), metrics.get('sortino_ratio'),
            metrics.get('profit_factor'), metrics.get('win_rate'),
            metrics.get('max_drawdown'),
            metrics.get('period_start'), metrics.get('period_end'),
        ))
        return cur.lastrowid


# ════════════════════════════════════════════════════════════
# MARKET REGIME TRACKING
# ════════════════════════════════════════════════════════════

def save_regime(coin: str, regime: str, confidence: float = None,
                 indicators: dict = None) -> int:
    """Save market regime observation."""
    today = date.today().isoformat()
    with get_db() as conn:
        cur = conn.execute("""
            INSERT INTO market_regimes
                (coin, date, regime, confidence, indicators_snapshot)
            VALUES (?, ?, ?, ?, ?)
        """, (coin, today, regime, confidence,
              json.dumps(indicators) if indicators else None))
        return cur.lastrowid


def get_recent_regimes(coin: str, days: int = 30) -> List[Dict]:
    """Get recent regime history."""
    with get_db() as conn:
        rows = conn.execute("""
            SELECT * FROM market_regimes
            WHERE coin=? AND date >= date('now', ?)
            ORDER BY date DESC
        """, (coin, f'-{days} days')).fetchall()
        return [dict(r) for r in rows]


# ════════════════════════════════════════════════════════════
# LEADERBOARD
# ════════════════════════════════════════════════════════════

def save_leaderboard(coin: str, leaderboard: list,
                      market_regime: str = None) -> int:
    """Save leaderboard snapshot."""
    with get_db() as conn:
        cur = conn.execute("""
            INSERT INTO leaderboard_snapshots
                (coin, timeframe, market_regime, leaderboard)
            VALUES (?, 'weekly', ?, ?)
        """, (coin, market_regime, json.dumps(leaderboard)))
        return cur.lastrowid


def get_latest_leaderboard(coin: str, market_regime: str = None) -> Optional[list]:
    """Get latest leaderboard."""
    with get_db() as conn:
        query = "SELECT * FROM leaderboard_snapshots WHERE coin=?"
        params = [coin]
        if market_regime:
            query += " AND market_regime=?"
            params.append(market_regime)
        query += " ORDER BY created_at DESC LIMIT 1"
        row = conn.execute(query, params).fetchone()
        if row:
            return json.loads(row['leaderboard'])
        return None


def export_db_to_csv(output_dir: str = None) -> Dict[str, str]:
    """Export all tables to CSV for inspection."""
    if output_dir is None:
        output_dir = os.path.join(os.path.dirname(DB_PATH), 'exports')
    os.makedirs(output_dir, exist_ok=True)

    tables = ['predictions', 'model_versions', 'evaluation_metrics',
              'market_regimes', 'dynamic_weights', 'leaderboard_snapshots',
              'ensemble_config_history', 'walk_forward_folds',
              'backtest_results_history', 'forecast_reports',
              'system_health_history', 'regime_performance',
              'data_quality_logs', 'automation_log']
    paths = {}
    with get_db() as conn:
        for table in tables:
            try:
                df = pd.read_sql(f"SELECT * FROM {table}", conn)
                path = os.path.join(output_dir, f'{table}.csv')
                df.to_csv(path, index=False)
                paths[table] = path
            except Exception:
                paths[table] = None
    return paths


def get_db_stats() -> Dict[str, Any]:
    """Get quick database statistics."""
    with get_db() as conn:
        stats = {}
        for table in ['predictions', 'model_versions', 'evaluation_metrics',
                      'market_regimes', 'dynamic_weights',
                      'ensemble_config_history', 'walk_forward_folds',
                      'backtest_results_history', 'forecast_reports',
                      'system_health_history', 'regime_performance',
                      'data_quality_logs', 'automation_log']:
            try:
                count = conn.execute(f"SELECT COUNT(*) as cnt FROM {table}").fetchone()['cnt']
            except Exception:
                count = 0
            stats[table] = count
        latest = conn.execute(
            "SELECT timestamp, coin, model_name FROM predictions ORDER BY timestamp DESC LIMIT 5"
        ).fetchall()
        stats['latest_predictions'] = [dict(r) for r in latest]
        return stats


# ════════════════════════════════════════════════
# EVOLUTION DB HELPER FUNCTIONS
# ════════════════════════════════════════════════

def save_ensemble_config(coin: str, weights: dict, source: str = 'auto',
                          model_versions: dict = None, method: str = None) -> int:
    with get_db() as conn:
        cur = conn.execute("""
            INSERT INTO ensemble_config_history (timestamp, coin, timeframe, weights, source, model_versions, method)
            VALUES (datetime('now'), ?, 'weekly', ?, ?, ?, ?)
        """, (coin, json.dumps(weights), source,
              json.dumps(model_versions) if model_versions else None, method))
        return cur.lastrowid


def save_walk_forward_fold(coin: str, fold_id: int, train_start: str, train_end: str,
                            test_start: str, test_end: str, train_size: int, test_size: int,
                            results: dict, ensemble_mape: float = None,
                            ensemble_dir_acc: float = None) -> int:
    with get_db() as conn:
        cur = conn.execute("""
            INSERT INTO walk_forward_folds (timestamp, coin, fold_id,
                train_start, train_end, test_start, test_end,
                train_size, test_size, results, ensemble_mape, ensemble_dir_acc)
            VALUES (datetime('now'), ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (coin, fold_id, train_start, train_end, test_start, test_end,
              train_size, test_size, json.dumps(results), ensemble_mape, ensemble_dir_acc))
        return cur.lastrowid


def save_backtest_result(coin: str, model_name: str, model_version: str = None,
                          metrics: dict = None, market_regime: str = None,
                          training_window: str = None, feature_version: str = None) -> int:
    with get_db() as conn:
        cur = conn.execute("""
            INSERT INTO backtest_results_history (timestamp, coin, model_name, model_version,
                mae, rmse, mape, direction_accuracy, precision, recall, f1_score,
                brier_score, sharpe_ratio, sortino_ratio, profit_factor,
                win_rate, max_drawdown, market_regime, training_window, feature_version)
            VALUES (datetime('now'), ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (coin, model_name, model_version,
              metrics.get('mae'), metrics.get('rmse'), metrics.get('mape'),
              metrics.get('direction_accuracy'), metrics.get('precision'),
              metrics.get('recall'), metrics.get('f1_score'),
              metrics.get('brier_score'), metrics.get('sharpe_ratio'),
              metrics.get('sortino_ratio'), metrics.get('profit_factor'),
              metrics.get('win_rate'), metrics.get('max_drawdown'),
              market_regime, training_window, feature_version))
        return cur.lastrowid


def save_forecast_report(coin: str, forecast_data: dict, direction: str = None,
                          confidence: float = None, weights_used: dict = None,
                          regime: str = None, duration: float = None) -> int:
    with get_db() as conn:
        cur = conn.execute("""
            INSERT INTO forecast_reports (timestamp, coin, forecast_json, direction,
                confidence, weights_used, regime, duration_seconds)
            VALUES (datetime('now'), ?, ?, ?, ?, ?, ?, ?)
        """, (coin, json.dumps(forecast_data, default=str), direction,
              confidence, json.dumps(weights_used) if weights_used else None,
              regime, duration))
        return cur.lastrowid


def save_system_health(status: str = 'unknown', scheduler_status: str = None,
                        database_status: str = None, data_health: dict = None,
                        model_health: dict = None, issue_count: int = 0,
                        warning_count: int = 0, total_predictions: int = 0,
                        file_size_mb: float = 0) -> int:
    with get_db() as conn:
        cur = conn.execute("""
            INSERT INTO system_health_history (timestamp, overall_status, scheduler_status,
                database_status, data_health, model_health, issue_count,
                warning_count, total_predictions, file_size_mb)
            VALUES (datetime('now'), ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (status, scheduler_status, database_status,
              json.dumps(data_health) if data_health else None,
              json.dumps(model_health) if model_health else None,
              issue_count, warning_count, total_predictions, file_size_mb))
        return cur.lastrowid


def save_regime_performance(coin: str, model_name: str, market_regime: str,
                              metrics: dict, period_days: int = 90) -> int:
    from datetime import timedelta
    period_end = datetime.now().isoformat()
    period_start = (datetime.now() - timedelta(days=period_days)).isoformat()
    with get_db() as conn:
        cur = conn.execute("""
            INSERT INTO regime_performance (coin, model_name, market_regime,
                period_start, period_end, num_predictions, direction_accuracy,
                mape, sharpe_ratio, profit_factor)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (coin, model_name, market_regime, period_start, period_end,
              metrics.get('num_predictions'), metrics.get('direction_accuracy'),
              metrics.get('mape'), metrics.get('sharpe_ratio'), metrics.get('profit_factor')))
        return cur.lastrowid


def log_data_quality(coin: str, check_type: str, detail: str, severity: str = 'warning') -> int:
    with get_db() as conn:
        cur = conn.execute("""
            INSERT INTO data_quality_logs (timestamp, coin, check_type, severity, detail)
            VALUES (datetime('now'), ?, ?, ?, ?)
        """, (coin, check_type, severity, detail))
        return cur.lastrowid


def get_evolution_summary(coin: str = None) -> Dict:
    """Get summary of evolution data for a coin or all coins."""
    with get_db() as conn:
        q_coin = "WHERE coin=?" if coin else ""
        params = [coin] if coin else []
        
        summary = {}
        
        # Config changes
        rows = conn.execute(f"SELECT COUNT(*) as c FROM ensemble_config_history {q_coin}", params).fetchone()
        summary['ensemble_config_count'] = rows['c'] if rows else 0
        
        # WF folds
        rows = conn.execute(f"SELECT COUNT(*) as c, MAX(fold_id) as m FROM walk_forward_folds {q_coin}", params).fetchone()
        summary['wf_folds'] = rows['c'] if rows else 0
        summary['wf_max_fold'] = rows['m'] if rows else 0
        
        # Backtest results
        rows = conn.execute(f"SELECT COUNT(*) as c FROM backtest_results_history {q_coin}", params).fetchone()
        summary['backtest_results'] = rows['c'] if rows else 0
        
        # Forecast reports
        rows = conn.execute(f"SELECT COUNT(*) as c FROM forecast_reports {q_coin}", params).fetchone()
        summary['forecast_reports'] = rows['c'] if rows else 0
        
        # Health history
        rows = conn.execute("SELECT COUNT(*) as c FROM system_health_history").fetchone()
        summary['health_snapshots'] = rows['c'] if rows else 0
        
        # Regime performance
        rows = conn.execute(f"SELECT COUNT(*) as c FROM regime_performance {q_coin}", params).fetchone()
        summary['regime_perf_records'] = rows['c'] if rows else 0
        
        return summary
