"""
HEALTH MONITOR MODULE (Phase 3.5)
===================================
Theo dõi sức khỏe hệ thống. Không thay đổi model, logic, automation.
Chỉ ghi log và cảnh báo. Không tự sửa. Không retrain.

Chức năng:
  1. Scheduler health (chạy đúng lịch? pipeline lỗi? thời gian chạy? DB tăng?)
  2. Data health (thiếu OHLCV? giá bất thường? volume=0? missing values?)
  3. Model health (Direction Accuracy rolling 20, MAE rolling, confidence)
  4. Health Report tổng hợp
"""
import os
import sys
import json
import warnings
import numpy as np
import pandas as pd
from datetime import datetime, date, timedelta
from typing import Dict, List, Optional, Tuple
from collections import defaultdict
warnings.filterwarnings('ignore')
os.environ['TF_CPP_MIN_LOG_LEVEL'] = '3'

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import learning_db as db

# ── Symbols chính ──
SYMBOLS = ['BTC-USD', 'ETH-USD', 'SOL-USD']

# ════════════════════════════════════════════════════════════
# 1. SCHEDULER & PIPELINE HEALTH
# ════════════════════════════════════════════════════════════

def check_scheduler_health() -> Dict:
    """Kiểm tra scheduler có chạy đúng lịch không.

    Returns:
        {'status': 'healthy'|'warning'|'error',
         'last_run': ..., 'last_status': ...,
         'runs_24h': ..., 'avg_duration': ...,
         'errors_24h': ..., 'db_growth_24h': ...}
    """
    result = {
        'status': 'unknown',
        'last_run': None,
        'last_status': None,
        'runs_24h': 0,
        'avg_duration': None,
        'errors_24h': 0,
        'db_growth_24h': 0,
        'details': [],
    }

    try:
        with db.get_db() as conn:
            # Latest automation run
            last = conn.execute(
                "SELECT timestamp, status, duration_seconds, message, coin, action "
                "FROM automation_log ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if last:
                result['last_run'] = dict(last)
                result['last_status'] = last['status']

            # Runs in last 24h
            runs_24h = conn.execute(
                "SELECT COUNT(*) as c, AVG(duration_seconds) as avg_dur, "
                "SUM(CASE WHEN status='error' THEN 1 ELSE 0 END) as errs "
                "FROM automation_log WHERE timestamp >= datetime('now', '-1 day')"
            ).fetchone()
            if runs_24h:
                result['runs_24h'] = runs_24h['c']
                result['avg_duration'] = round(runs_24h['avg_dur'], 1) if runs_24h['avg_dur'] else None
                result['errors_24h'] = runs_24h['errs']

            # DB growth: predictions count
            now_count = conn.execute("SELECT COUNT(*) as c FROM predictions").fetchone()['c']
            # Yesterday count
            yesterday = (datetime.now() - timedelta(days=1)).isoformat()
            yesterday_count = conn.execute(
                "SELECT COUNT(*) as c FROM predictions WHERE timestamp >= ?", (yesterday,)
            ).fetchone()['c']
            result['total_predictions'] = now_count
            result['db_growth_24h'] = yesterday_count

        # Determine status
        if result['errors_24h'] > 5:
            result['status'] = 'error'
        elif result['errors_24h'] > 0:
            result['status'] = 'warning'
        elif result['last_status'] == 'error':
            result['status'] = 'warning'
        else:
            result['status'] = 'healthy'

    except Exception as e:
        result['status'] = 'error'
        result['details'].append(f"DB check failed: {e}")

    return result


# ════════════════════════════════════════════════════════════
# 2. DATA HEALTH
# ════════════════════════════════════════════════════════════

def check_data_health(coin: str = None) -> Dict:
    """Kiểm tra chất lượng dữ liệu OHLCV cho 1 hoặc tất cả coins.

    Checks:
      - Thiếu OHLCV (gap trong weekly data)
      - Giá bất thường (price > 3 std from rolling mean)
      - Volume = 0
      - Missing values (NaN)

    Returns:
        {'BTC-USD': {status, issues, last_price, last_date, num_rows, ...}, ...}
    """
    coins = [coin] if coin else SYMBOLS
    results = {}

    try:
        import yfinance as yf

        for c in coins:
            coin_result = {
                'status': 'healthy',
                'issues': [],
                'warnings': [],
                'last_price': None,
                'last_date': None,
                'num_rows': 0,
                'missing_values': 0,
            }

            try:
                df = yf.download(c, period='6mo', interval='1wk', progress=False)
                if df.empty:
                    coin_result['status'] = 'error'
                    coin_result['issues'].append("No data from yfinance")
                    results[c] = coin_result
                    continue

                if isinstance(df.columns, pd.MultiIndex):
                    df.columns = [col[0] for col in df.columns]

                coin_result['num_rows'] = len(df)
                coin_result['last_price'] = float(df['Close'].iloc[-1])
                coin_result['last_date'] = str(df.index[-1].date())
                coin_result['last_volume'] = float(df['Volume'].iloc[-1])

                # Check: missing values
                na_count = df[['Close', 'High', 'Low', 'Volume']].isna().sum().sum()
                coin_result['missing_values'] = int(na_count)
                if na_count > 0:
                    coin_result['issues'].append(f"Missing values: {na_count} cells")

                # Check: Volume = 0
                zero_vol = (df['Volume'] == 0).sum()
                if zero_vol > 0:
                    coin_result['warnings'].append(f"Zero volume weeks: {zero_vol}/{len(df)}")

                # Check: price anomalies (> 3 std from rolling 4-week mean)
                close = df['Close'].values.flatten()
                for i in range(4, len(close)):
                    window = close[i-4:i]
                    mean = np.mean(window)
                    std = np.std(window)
                    if std > 0 and abs(close[i] - mean) > 3 * std:
                        coin_result['warnings'].append(
                            f"Price anomaly on {df.index[i].date()}: {close[i]:.2f} "
                            f"(mean={mean:.2f}, std={std:.2f})"
                        )

                # Check: data freshness (last candle should be within 10 days)
                days_since = (datetime.now() - pd.Timestamp(df.index[-1])).days
                if days_since > 10:
                    coin_result['issues'].append(
                        f"Stale data: last candle {days_since} days ago ({df.index[-1].date()})"
                    )

                # Check: minimum rows for training
                if len(df) < 52:
                    coin_result['issues'].append(
                        f"Insufficient data: {len(df)} weeks (need >= 52)"
                    )

                # Determine status
                if coin_result['issues']:
                    coin_result['status'] = 'error'
                elif coin_result['warnings']:
                    coin_result['status'] = 'warning'

            except Exception as e:
                coin_result['status'] = 'error'
                coin_result['issues'].append(f"Fetch failed: {e}")

            results[c] = coin_result

    except Exception as e:
        for c in coins:
            if c not in results:
                results[c] = {'status': 'error', 'issues': [f"Global error: {e}"]}

    return results


# ════════════════════════════════════════════════════════════
# 3. MODEL HEALTH
# ════════════════════════════════════════════════════════════

MODEL_NAMES = {'lgb': 'LightGBM', 'cb': 'CatBoost', 'xgb': 'XGBoost', 'arima': 'ARIMA'}
ENSEMBLE_MODELS = ['lgb', 'cb', 'xgb', 'arima']


def check_model_health(coin: str = None) -> Dict:
    """Theo dõi sức khỏe model: Direction Accuracy rolling, MAE, Confidence.

    Checks:
      - Direction Accuracy (last 20 predictions)
      - MAE rolling
      - Confidence trung bình
      - Số lượng predictions gần đây

    Returns:
        {'BTC-USD': {'LightGBM': {metrics}, ...}, ...}
    """
    coins = [coin] if coin else SYMBOLS
    results = {}

    for c in coins:
        coin_result = {}
        for mk in ENSEMBLE_MODELS:
            mname = MODEL_NAMES.get(mk, mk.upper())
            model_health = {'status': 'healthy', 'issues': [], 'warnings': []}

            try:
                # Get last 20 predictions with actuals
                with db.get_db() as conn:
                    rows = conn.execute("""
                        SELECT prediction_direction, actual_direction, direction_correct,
                               confidence_score, mape, timestamp
                        FROM predictions
                        WHERE coin=? AND model_name=?
                          AND actual_price IS NOT NULL
                        ORDER BY timestamp DESC LIMIT 20
                    """, (c, mname)).fetchall()

                if not rows:
                    model_health['issues'].append("No evaluated predictions")
                    model_health['status'] = 'warning'
                else:
                    data = [dict(r) for r in rows]
                    df = pd.DataFrame(data)
                    n = len(df)

                    # Direction Accuracy (last 20)
                    if direction_correct := df['direction_correct'].dropna().tolist():
                        dir_acc = sum(direction_correct) / len(direction_correct)
                        model_health['direction_accuracy_20'] = round(dir_acc, 3)
                        model_health['direction_correct'] = int(sum(direction_correct))
                        model_health['direction_total'] = len(direction_correct)

                        # Warning if accuracy < 0.5
                        if dir_acc < 0.5:
                            model_health['warnings'].append(
                                f"Direction Acc < 50% ({dir_acc:.0%})"
                            )
                            model_health['status'] = 'warning'

                    # MAE rolling
                    if 'mape' in df.columns:
                        mape_vals = df['mape'].dropna()
                        if len(mape_vals) > 0:
                            model_health['mape_avg'] = round(float(mape_vals.mean()), 2)
                            model_health['mape_last'] = round(float(mape_vals.iloc[0]), 2)

                    # Confidence average
                    if 'confidence_score' in df.columns:
                        conf = df['confidence_score'].dropna()
                        if len(conf) > 0:
                            model_health['confidence_avg'] = round(float(conf.mean()), 3)

                    # Sample count
                    model_health['num_samples'] = n

            except Exception as e:
                model_health['status'] = 'error'
                model_health['issues'].append(str(e))

            coin_result[mname] = model_health

        results[c] = coin_result

    return results


# ════════════════════════════════════════════════════════════
# 4. DATABASE HEALTH
# ════════════════════════════════════════════════════════════

def check_database_health() -> Dict:
    """Kiểm tra sức khỏe database.

    Checks:
      - Các bảng có tồn tại không
      - Số lượng records mỗi bảng
      - Kích thước file DB
      - Gần đây có ghi dữ liệu không
    """
    result = {'status': 'healthy', 'issues': [], 'tables': {}, 'file_size_mb': 0}

    try:
        # File size
        db_path = db.DB_PATH
        if os.path.exists(db_path):
            size_mb = os.path.getsize(db_path) / (1024 * 1024)
            result['file_size_mb'] = round(size_mb, 2)

        # Table stats
        with db.get_db() as conn:
            required_tables = [
                'predictions', 'model_versions', 'evaluation_metrics',
                'market_regimes', 'dynamic_weights', 'leaderboard_snapshots',
                'automation_log',
            ]
            existing = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
            existing_names = {r['name'] for r in existing}

            for table in required_tables:
                if table in existing_names:
                    count = conn.execute(f"SELECT COUNT(*) as c FROM {table}").fetchone()['c']
                    result['tables'][table] = count
                else:
                    result['tables'][table] = 0
                    result['issues'].append(f"Missing table: {table}")

        # Check: no recent data
        if result['tables'].get('automation_log', 0) == 0:
            result['issues'].append("No automation logs found (system may not have run yet)")

        if result['tables'].get('predictions', 0) == 0:
            result['issues'].append("No predictions in database")

        # Determine status
        if result['issues']:
            result['status'] = 'warning'

    except Exception as e:
        result['status'] = 'error'
        result['issues'].append(f"DB check failed: {e}")

    return result


# ════════════════════════════════════════════════════════════
# 5. HEALTH REPORT
# ════════════════════════════════════════════════════════════

def generate_health_report() -> Dict:
    """Sinh Health Report tổng hợp.

    Returns:
        {
            'overall_status': 'healthy'|'warning'|'error',
            'scheduler': {...},
            'data': {...},
            'models': {...},
            'database': {...},
            'issues_summary': [...],
            'warnings_summary': [...],
            'generated_at': '...',
        }
    """
    report = {'generated_at': datetime.now().isoformat()}

    # Gather all health checks
    report['scheduler'] = check_scheduler_health()
    report['data'] = check_data_health()
    report['models'] = check_model_health()
    report['database'] = check_database_health()

    # Collect all issues and warnings
    all_issues = []
    all_warnings = []

    # From scheduler
    if report['scheduler'].get('details'):
        all_issues.extend(report['scheduler']['details'])
    if report['scheduler'].get('errors_24h', 0) > 0:
        all_warnings.append(f"Pipeline errors (24h): {report['scheduler']['errors_24h']}")

    # From data
    for coin, data_res in report['data'].items():
        if data_res.get('issues'):
            for issue in data_res['issues']:
                all_issues.append(f"[Data:{coin}] {issue}")
        if data_res.get('warnings'):
            for w in data_res['warnings']:
                all_warnings.append(f"[Data:{coin}] {w}")

    # From models
    for coin, model_res in report['models'].items():
        for mname, mh in model_res.items():
            if mh.get('issues'):
                for issue in mh['issues']:
                    all_issues.append(f"[Model:{coin}/{mname}] {issue}")
            if mh.get('warnings'):
                for w in mh['warnings']:
                    all_warnings.append(f"[Model:{coin}/{mname}] {w}")

    # From database
    if report['database'].get('issues'):
        for issue in report['database']['issues']:
            all_issues.append(f"[DB] {issue}")

    report['issues_summary'] = all_issues[:20]  # Cap at 20
    report['warnings_summary'] = all_warnings[:20]

    # Determine overall status
    if all_issues:
        report['overall_status'] = 'error'
    elif all_warnings:
        report['overall_status'] = 'warning'
    else:
        report['overall_status'] = 'healthy'

    return report


def generate_health_report_text() -> str:
    """Sinh Health Report dạng text (giống mẫu yêu cầu)."""
    report = generate_health_report()
    status_icon = {'healthy': '[OK]', 'warning': '[!]', 'error': '[ERR]'}

    lines = []
    lines.append("=" * 50)
    lines.append(f"SYSTEM HEALTH REPORT")
    lines.append(f"Generated: {report['generated_at'][:19]}")
    lines.append("=" * 50)
    lines.append("")
    lines.append(f"System Status : {status_icon.get(report['overall_status'], '?')} {report['overall_status'].upper()}")
    lines.append("")

    # Scheduler
    s = report['scheduler']
    s_icon = status_icon.get(s.get('status', 'unknown'), '?')
    lines.append(f"Scheduler     : {s_icon} {s.get('status', 'unknown').upper()}")
    if s.get('last_run'):
        lines.append(f"  Last Run    : {str(s['last_run'].get('timestamp', '?'))[:19]} -> {s['last_run'].get('status', '?')}")
    lines.append(f"  Runs (24h)  : {s.get('runs_24h', 0)} (errors: {s.get('errors_24h', 0)})")
    if s.get('avg_duration'):
        lines.append(f"  Avg Duration: {s['avg_duration']}s")
    lines.append(f"  DB Growth   : {s.get('db_growth_24h', 0)} predictions/24h")
    lines.append("")

    # Data health per coin
    lines.append("─" * 50)
    for coin in SYMBOLS:
        d = report['data'].get(coin, {})
        d_icon = status_icon.get(d.get('status', 'unknown'), '?')
        status_text = d.get('status', 'unknown').upper()
        if d.get('warnings') and not d.get('issues'):
            status_text = 'WARNING'
        lines.append(f"{coin:12s} : {d_icon} {status_text}")
        if d.get('last_price'):
            lines.append(f"  Price       : ${d['last_price']:,.2f}")
            lines.append(f"  Last Candle : {d.get('last_date', '?')}")
            lines.append(f"  Rows        : {d.get('num_rows', 0)} weeks")
            if d.get('missing_values', 0) > 0:
                lines.append(f"  [!] Missing   : {d['missing_values']} values")
        for w in d.get('warnings', [])[:2]:
            lines.append(f"  [!] {w[:80]}")
        for issue in d.get('issues', [])[:2]:
            lines.append(f"  [ERR] {issue[:80]}")
    lines.append("")

    # Model health
    lines.append("─" * 50)
    lines.append("MODEL HEALTH (last 20 predictions)")
    for coin in SYMBOLS:
        models = report['models'].get(coin, {})
        if not models:
            continue
        lines.append(f"  {coin}:")
        for mname, mh in models.items():
            m_icon = status_icon.get(mh.get('status', 'unknown'), '?')
            da = mh.get('direction_accuracy_20', 'N/A')
            da_str = f"{da:.0%}" if isinstance(da, float) else str(da)
            mape = mh.get('mape_avg', 'N/A')
            mape_str = f"MAPE={mape:.1f}%" if isinstance(mape, (int, float)) else ''
            conf = mh.get('confidence_avg', 'N/A')
            conf_str = f"conf={conf:.2f}" if isinstance(conf, (int, float)) else ''
            samples = mh.get('num_samples', 0)
            lines.append(f"    {m_icon} {mname:12s}: DirAcc={da_str} {mape_str} {conf_str} (n={samples})")

    # Database
    lines.append("")
    lines.append("─" * 50)
    d = report['database']
    d_icon = status_icon.get(d.get('status', 'unknown'), '?')
    lines.append(f"Database      : {d_icon} {d.get('status', 'unknown').upper()}")
    lines.append(f"  Size        : {d.get('file_size_mb', 0)} MB")
    for table, count in d.get('tables', {}).items():
        if count > 0:
            lines.append(f"  {table:20s}: {count:,} records")

    # Issues summary
    if report['issues_summary']:
        lines.append("")
        lines.append("─" * 50)
        lines.append("ISSUES:")
        for issue in report['issues_summary']:
            lines.append(f"  [ERR] {issue}")

    if report['warnings_summary']:
        lines.append("")
        lines.append("WARNINGS:")
        for w in report['warnings_summary']:
            lines.append(f"  [!] {w}")

    lines.append("")
    lines.append("=" * 50)
    return '\n'.join(lines)


def get_coins_health_summary() -> Dict:
    """Lấy health status dạng đơn giản cho dashboard."""
    report = generate_health_report()
    summary = {'overall': report['overall_status']}

    for coin in SYMBOLS:
        d = report['data'].get(coin, {})
        issues = bool(d.get('issues'))
        warnings_flag = bool(d.get('warnings'))
        if issues:
            summary[coin] = 'error'
        elif warnings_flag:
            summary[coin] = 'warning'
        else:
            summary[coin] = d.get('status', 'unknown')

    summary['scheduler'] = report['scheduler'].get('status', 'unknown')
    summary['database'] = report['database'].get('status', 'unknown')
    summary['report'] = report

    return summary


if __name__ == '__main__':
    import json as _json
    print(generate_health_report_text())

    # JSON version
    # print(_json.dumps(generate_health_report(), indent=2, default=str))
