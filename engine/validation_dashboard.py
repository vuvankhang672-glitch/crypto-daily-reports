"""
VALIDATION DASHBOARD (SPEC v2.1 - Learning Layer)
==================================================
Sinh dashboard HTML tong hop (Classification + Regression + Trading metrics).
Co the mo bang browser.
"""
import os
import json
import warnings
import numpy as np
import pandas as pd
from datetime import datetime, date
from typing import Dict, List, Optional
warnings.filterwarnings('ignore')

import learning_db as db
from leaderboard import generate_leaderboard, print_leaderboard, compute_leaderboard_ranking
from dynamic_weights import get_ensemble_weights, get_weight_summary
from regime_tracker import get_regime_summary, detect_regime
from health_monitor import (
    generate_health_report, check_scheduler_health, check_data_health,
    check_model_health, check_database_health, get_coins_health_summary
)

OUTPUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'outputs')
DASHBOARD_DIR = os.path.join(OUTPUT_DIR, 'dashboard')
os.makedirs(DASHBOARD_DIR, exist_ok=True)

COINS = ['BTC-USD', 'ETH-USD', 'SOL-USD']
MODEL_NAMES = {'lgb': 'LightGBM', 'cb': 'CatBoost', 'xgb': 'XGBoost', 'arima': 'ARIMA'}


def generate_html_dashboard() -> str:
    """Generate comprehensive validation dashboard HTML."""
    timestamp = datetime.now().strftime('%Y-%m-%d %H:%M')
    db_stats = db.get_db_stats()

    html = f"""<!DOCTYPE html>
<html lang="vi">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Crypto Forecast - Validation Dashboard</title>
<style>
  * {{ margin: 0; padding: 0; box-sizing: border-box; }}
  body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
          background: #0f172a; color: #e2e8f0; padding: 20px; }}
  h1 {{ color: #38bdf8; font-size: 24px; margin-bottom: 5px; }}
  h2 {{ color: #94a3b8; font-size: 18px; margin: 20px 0 10px; border-bottom: 1px solid #334155; padding-bottom: 5px; }}
  h3 {{ color: #cbd5e1; font-size: 15px; margin: 15px 0 8px; }}
  .timestamp {{ color: #64748b; font-size: 12px; margin-bottom: 20px; }}
  .stats-grid {{ display: flex; gap: 12px; flex-wrap: wrap; margin-bottom: 20px; }}
  .stat-card {{ background: #1e293b; border-radius: 8px; padding: 15px 20px; min-width: 140px; }}
  .stat-card .label {{ color: #94a3b8; font-size: 11px; text-transform: uppercase; }}
  .stat-card .value {{ color: #38bdf8; font-size: 24px; font-weight: bold; }}
  table {{ width: 100%; border-collapse: collapse; margin: 10px 0 20px; font-size: 13px; }}
  th {{ background: #334155; color: #94a3b8; padding: 8px 10px; text-align: left; font-weight: 500; }}
  td {{ padding: 6px 10px; border-bottom: 1px solid #1e293b; }}
  tr:hover td {{ background: #1e293b; }}
  .regime-bull {{ color: #4ade80; }}
  .regime-bear {{ color: #f87171; }}
  .regime-sideway {{ color: #facc15; }}
  .score-bar {{ height: 6px; border-radius: 3px; background: #334155; position: relative; }}
  .score-fill {{ height: 100%; border-radius: 3px; background: #38bdf8; }}
  .stars {{ color: #facc15; font-size: 14px; }}
  .section {{ background: #1e293b; border-radius: 8px; padding: 15px; margin-bottom: 15px; }}
  .metrics-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); gap: 8px; }}
  .metric-item {{ display: flex; justify-content: space-between; padding: 4px 8px;
                  background: #0f172a; border-radius: 4px; font-size: 12px; }}
  .metric-item .val {{ font-weight: bold; }}
  pre {{ background: #0f172a; padding: 10px; border-radius: 4px; font-size: 11px; overflow-x: auto; }}
  .best {{ color: #4ade80; font-weight: bold; }}
  .worst {{ color: #f87171; }}
  a {{ color: #38bdf8; text-decoration: none; }}
  a:hover {{ text-decoration: underline; }}
</style>
</head>
<body>
<h1>📊 Crypto Forecast - Validation Dashboard</h1>
<div class="timestamp">Generated: {timestamp} | DB: {db_stats.get('predictions', 0)} predictions, {db_stats.get('model_versions', 0)} model versions</div>

<div class="stats-grid">
  <div class="stat-card"><div class="label">Predictions</div><div class="value">{db_stats.get('predictions', 0)}</div></div>
  <div class="stat-card"><div class="label">Model Versions</div><div class="value">{db_stats.get('model_versions', 0)}</div></div>
  <div class="stat-card"><div class="label">Evaluations</div><div class="value">{db_stats.get('evaluation_metrics', 0)}</div></div>
  <div class="stat-card"><div class="label">Regime Records</div><div class="value">{db_stats.get('market_regimes', 0)}</div></div>
</div>
"""

    # Per-coin section
    for coin in COINS:
        symbol_short = coin.split('-')[0]
        html += f'<h2>🪙 {symbol_short} ({coin})</h2><div class="section">'

        # Regime summary
        try:
            regime_summary = get_regime_summary(coin, days=90)
            html += f'<h3>Market Regime (90d)</h3><div class="stats-grid">'
            for r in ['bull', 'bear', 'sideway']:
                pct = regime_summary.get(f'{r}_pct', 0)
                html += f'<div class="stat-card"><div class="label regime-{r}">{r.upper()}</div><div class="value">{pct:.0f}%</div></div>'
            html += '</div>'
        except Exception:
            pass

        # Leaderboard
        try:
            lb = generate_leaderboard(coin, lookback_days=90, save=True)
            html += '<h3>🏆 Leaderboard (90 ngày)</h3>'
            for regime_key, regime_label in [('overall', 'OVERALL'), ('bull', 'BULL'), ('bear', 'BEAR'), ('sideway', 'SIDEWAY')]:
                entries = lb.get(regime_key, [])
                if not entries: continue
                html += f'<h4 style="color:#94a3b8;margin:8px 0;">{regime_label}</h4>'
                html += '<table><tr><th>Rank</th><th>Model</th><th>Score</th><th>Dir%</th><th>MAPE</th><th>Win%</th><th></th></tr>'
                for e in entries:
                    mape_str = f'{e["mape"]:.1f}%' if e['mape'] else 'N/A'
                    bar_pct = min(e['score'], 100)
                    html += f'<tr><td>{e["rank"]}</td><td><b>{e["model"]}</b></td>'
                    html += f'<td>{e["score"]:.0f}<div class="score-bar"><div class="score-fill" style="width:{bar_pct}%"></div></div></td>'
                    html += f'<td>{e["direction_accuracy"]:.1f}%</td><td>{mape_str}</td><td>{e["win_rate"]:.1f}%</td>'
                    html += f'<td class="stars">{e["stars"]}</td></tr>'
                html += '</table>'
        except Exception as e:
            html += f'<p style="color:#f87171;">Leaderboard error: {e}</p>'

        # Dynamic weights
        try:
            weights = db.get_latest_weights(coin)
            if weights:
                html += '<h3>⚖️ Dynamic Weights</h3><div class="stats-grid">'
                for mk, wt in weights.items():
                    name = MODEL_NAMES.get(mk, mk.upper())
                    pct = wt * 100
                    html += f'<div class="stat-card"><div class="label">{name}</div><div class="value">{pct:.0f}%</div></div>'
                html += '</div>'
        except Exception:
            pass

        # Metrics
        try:
            html += '<h3>📈 Performance Metrics</h3><div class="metrics-grid">'
            for mk in ['lgb', 'cb', 'xgb', 'arima']:
                model_name = MODEL_NAMES.get(mk, mk.upper())
                metrics = db.compute_metrics(coin=coin, model_name=model_name)
                if metrics:
                    da = metrics.get('direction_accuracy', 0) * 100
                    mape = metrics.get('mape', 0)
                    html += f'<div class="section" style="padding:8px;">'
                    html += f'<b>{model_name}</b>'
                    html += f'<div class="metric-item"><span>Direction Acc</span><span class="val">{da:.1f}%</span></div>'
                    html += f'<div class="metric-item"><span>MAPE</span><span class="val">{mape:.2f}%</span></div>'
                    if metrics.get('mae'):
                        html += f'<div class="metric-item"><span>MAE</span><span class="val">${metrics["mae"]:.2f}</span></div>'
                    if metrics.get('win_rate'):
                        html += f'<div class="metric-item"><span>Win Rate</span><span class="val">{metrics["win_rate"]*100:.1f}%</span></div>'
                    html += '</div>'
            html += '</div>'
        except Exception:
            pass

        html += '</div>'  # end section

    # Recent predictions
    html += '<h2>📋 Recent Predictions</h2><div class="section">'
    try:
        recent = db.get_predictions(limit=20)
        if recent:
            html += '<table><tr><th>Time</th><th>Coin</th><th>Model</th><th>Pred</th><th>Actual</th><th>Dir%</th><th>Regime</th></tr>'
            for r in recent:
                ts = str(r.get('timestamp', ''))[:16] if r.get('timestamp') else ''
                coin = r.get('coin', '')
                model = r.get('model_name', '')
                pred = f'${r["prediction_price"]:,.0f}' if r.get('prediction_price') else 'N/A'
                actual = f'${r["actual_price"]:,.0f}' if r.get('actual_price') else 'pending'
                dir_correct = r.get('direction_correct')
                dir_str = '✅' if dir_correct == 1 else ('❌' if dir_correct == 0 else '⌛')
                regime = r.get('market_regime', '')
                html += f'<tr><td>{ts}</td><td>{coin}</td><td>{model}</td><td>{pred}</td><td>{actual}</td><td>{dir_str}</td><td>{regime}</td></tr>'
            html += '</table>'
        else:
            html += '<p>No predictions yet. Run forecast pipeline to populate.</p>'
    except Exception as e:
        html += f'<p style="color:#f87171;">Error: {e}</p>'
    html += '</div>'

    # ── Health Section ──
    html += '<h2>❤️‍🩹 System Health</h2><div class="section">'
    try:
        health = get_coins_health_summary()
        overall = health.get('overall', 'unknown')
        status_icon = {'healthy': '🟢', 'warning': '🟡', 'error': '🔴', 'unknown': '⚪'}
        html += f'<div class="stats-grid">'
        html += f'  <div class="stat-card"><div class="label">System</div><div class="value">{status_icon.get(overall, "?")} {overall.upper()}</div></div>'
        html += f'  <div class="stat-card"><div class="label">Scheduler</div><div class="value">{status_icon.get(health.get("scheduler","?"),"?").upper()}</div></div>'
        html += f'  <div class="stat-card"><div class="label">Database</div><div class="value">{status_icon.get(health.get("database","?"),"?").upper()}</div></div>'
        for coin in COINS:
            st = health.get(coin, '?')
            html += f'  <div class="stat-card"><div class="label">{coin[:8]}</div><div class="value">{status_icon.get(st, "?")} {st.upper()}</div></div>'
        html += '</div>'

        # Health report details
        report = health.get('report', {})
        if report.get('issues_summary'):
            html += '<h3>❌ Issues</h3><ul>'
            for issue in report['issues_summary'][:10]:
                html += f'<li style="color:#f87171;font-size:13px;">{issue}</li>'
            html += '</ul>'
        if report.get('warnings_summary'):
            html += '<h3>⚠️ Warnings</h3><ul>'
            for w in report['warnings_summary'][:10]:
                html += f'<li style="color:#facc15;font-size:13px;">{w}</li>'
            html += '</ul>'

        # Model health summary
        html += '<h3>📊 Model Direction Accuracy (last 20)</h3>'
        models_health = report.get('models', {})
        for coin in COINS:
            coin_mh = models_health.get(coin, {})
            if not coin_mh:
                continue
            html += f'<h4 style="color:#94a3b8;margin:8px 0;">{coin}</h4><table><tr><th>Model</th><th>DirAcc</th><th>MAPE</th><th>Conf</th><th>Samples</th><th>Status</th></tr>'
            for mname, mh in coin_mh.items():
                da = mh.get('direction_accuracy_20', None)
                da_str = f"{da:.0%}" if da is not None else 'N/A'
                mape = mh.get('mape_avg', None)
                mape_str = f"{mape:.1f}%" if mape is not None else 'N/A'
                conf = mh.get('confidence_avg', None)
                conf_str = f"{conf:.2f}" if conf is not None else 'N/A'
                samples = mh.get('num_samples', 0)
                st = mh.get('status', '?')
                st_icon = status_icon.get(st, '?')
                color = '#4ade80' if da is not None and da >= 0.5 else ('#facc15' if da is not None else '#94a3b8')
                html += f'<tr><td>{mname}</td><td style="color:{color}">{da_str}</td><td>{mape_str}</td><td>{conf_str}</td><td>{samples}</td><td>{st_icon}</td></tr>'
            html += '</table>'

        # Scheduler details
        sched = report.get('scheduler', {})
        if sched.get('last_run'):
            html += '<h3>⏰ Scheduler</h3>'
            html += f'<p style="font-size:13px;">Last run: {str(sched["last_run"].get("timestamp","?"))[:19]} — {sched["last_run"].get("status","?")}</p>'
            html += f'<p style="font-size:13px;">Runs 24h: {sched.get("runs_24h",0)} | Errors: {sched.get("errors_24h",0)} | DB growth: {sched.get("db_growth_24h",0)}/24h</p>'

    except Exception as e:
        html += f'<p style="color:#f87171;">Health check error: {e}</p>'
    html += '</div>'

    # System info
    html += f'<h2>⚙️ System</h2><div class="section">'
    html += f'<pre>{json.dumps(db_stats, indent=2, default=str)}</pre>'
    html += '</div>'

    html += '<div class="timestamp" style="margin-top:30px;">SPEC v2.1 — Learning & Evaluation Layer | <a href="#">Back to top</a></div>'
    html += '</body></html>'

    # Save
    path = os.path.join(DASHBOARD_DIR, 'validation_dashboard.html')
    with open(path, 'w', encoding='utf-8') as f:
        f.write(html)
    return path


def generate_model_registry_report() -> str:
    """Generate Model Registry report."""
    versions = db.list_model_versions()
    lines = ["=" * 60, "MODEL REGISTRY", "=" * 60]

    if not versions:
        lines.append("No models registered yet.")
    else:
        by_model = {}
        for v in versions:
            by_model.setdefault(v['model_name'], []).append(v)

        for model_name, vers in by_model.items():
            lines.append(f"\n  {model_name}:")
            lines.append(f"  {'─'*45}")
            for v in sorted(vers, key=lambda x: x['version']):
                active = '🟢' if v.get('is_active') else ''
                date = str(v.get('training_date', ''))[:10] if v.get('training_date') else 'N/A'
                da = f"{v['direction_accuracy']*100:.1f}%" if v.get('direction_accuracy') else 'N/A'
                sharpe = f"{v['sharpe_ratio']:.2f}" if v.get('sharpe_ratio') else 'N/A'
                pf = f"{v['profit_factor']:.2f}" if v.get('profit_factor') else 'N/A'
                lines.append(f"    {active} v{v['version']} ({date}) | DirAcc={da} | Sharpe={sharpe} | PF={pf}")

    return '\n'.join(lines)


def export_all_data() -> Dict[str, str]:
    """Export all DB tables to CSV."""
    return db.export_db_to_csv()


def full_report() -> Dict:
    """Generate full learning layer report."""
    html_path = generate_html_dashboard()
    registry = generate_model_registry_report()

    report = {
        'dashboard_path': html_path,
        'registry_report': registry,
        'db_stats': db.get_db_stats(),
    }
    return report


if __name__ == '__main__':
    from learning_db import init_db
    init_db()
    path = generate_html_dashboard()
    print(f"✅ Dashboard generated: {path}")
    print()
    print(generate_model_registry_report())
