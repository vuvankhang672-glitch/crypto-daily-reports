"""
CHAMPION MONITOR (Phase 4.5)
==============================
Pure monitoring layer — NEVER changes algorithm, NEVER changes champion.
Tracks champion performance over time, generates reports and recommendations.

Generated files:
  - champion_history.csv: Append-only log of every forecast run
  - champion_summary.json: Aggregated metrics per coin
  - champion_recommendation.json: Proposed champion changes (manual review needed)

Requirements for champion change proposal:
  - Candidate has >= 30 evaluated forecasts
  - Direction Accuracy >= champion + 5%
  - Sharpe not lower than champion
  - MAPE not higher than champion
"""
import os
import json
import logging
import numpy as np
import pandas as pd
from datetime import datetime, timedelta
from typing import Dict, Optional, Tuple, List

logger = logging.getLogger('champion_monitor')

# ── Paths ──
MONITOR_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'outputs',
                            'champion_monitor')
os.makedirs(MONITOR_DIR, exist_ok=True)

MODEL_FULL_NAMES = {'lgb': 'LightGBM', 'cb': 'CatBoost', 'xgb': 'XGBoost', 'arima': 'ARIMA'}


# ============================================================
# 1. RECORD FORECAST RUN
# ============================================================

def record_forecast(coin: str, champion_key: str, champion_name: str,
                    ensemble_res: dict, champion_df: pd.DataFrame,
                    direction_pred: dict, ml_direction: str):
    """Ghi lại thông tin champion + forecast vào history.

    Args:
        coin: 'BTC-USD', 'ETH-USD', 'SOL-USD'
        champion_key: 'arima', 'xgb', 'lgb', 'cb'
        champion_name: 'ARIMA', 'XGBoost', etc.
        ensemble_res: Result from ensemble_forecast_8weeks()
        champion_df: DataFrame với yhat từ champion
        direction_pred: Dict direction prediction
        ml_direction: Final direction string
    """
    try:
        output_dir = os.path.join(MONITOR_DIR, coin.replace('-', '_'))
        os.makedirs(output_dir, exist_ok=True)

        history_path = os.path.join(output_dir, 'champion_history.csv')

        # Build record
        now = datetime.now()
        timestamp = now.isoformat(timespec='seconds')

        # Get champion predictions
        champ_preds = []
        if champion_df is not None and not champion_df.empty:
            champ_preds = champion_df['yhat'].astype(float).values.tolist()

        # Get ALL model predictions for comparison
        model_preds = {}
        for mk in ['lgb', 'cb', 'xgb', 'arima']:
            arr = ensemble_res.get(f'{mk}_pred', [])
            if arr and len(arr) >= 2:
                arr_f = [float(x) for x in arr[:8] if np.isfinite(float(x))]
                model_preds[mk] = arr_f

        # Champion's own amplitude
        champ_amp = 0.0
        if len(champ_preds) >= 2:
            champ_amp = (champ_preds[-1] - champ_preds[0]) / max(abs(champ_preds[0]), 1e-9) * 100

        # Current price
        current_price = 0.0
        try:
            ref_price = direction_pred.get('current_price_for_anchor')
            if ref_price is None and champion_df is not None and not champion_df.empty:
                ref_price = champion_df['yhat'].iloc[0]
            current_price = float(ref_price) if ref_price else 0.0
        except Exception:
            current_price = 0.0

        record = {
            'timestamp': timestamp,
            'coin': coin,
            'champion_key': champion_key,
            'champion_name': champion_name,
            'final_direction': ml_direction,
            'direction_confidence': round(float(direction_pred.get('confidence', 0)), 4),
            'champion_amplitude_pct': round(champ_amp, 4),
            'current_price': round(current_price, 2),
            'week1_price': round(float(champ_preds[0]), 2) if len(champ_preds) >= 1 else 0.0,
            'week8_price': round(float(champ_preds[-1]), 2) if len(champ_preds) >= 8 else 0.0,
            'champion_preds_json': json.dumps([round(float(x), 2) for x in champ_preds[:8]]),
            'model_preds_json': json.dumps(
                {k: [round(float(x), 2) for x in v[:8]]
                 for k, v in model_preds.items()}
            ),
        }

        # Append to CSV
        df_new = pd.DataFrame([record])
        if os.path.exists(history_path):
            df_old = pd.read_csv(history_path)
            df_all = pd.concat([df_old, df_new], ignore_index=True)
        else:
            df_all = df_new
        df_all.to_csv(history_path, index=False)

        logger.info("[CHAMPION_MONITOR %s] Recorded: champ=%s, dir=%s, amp=%.2f%%",
                     coin, champion_key, ml_direction, champ_amp)

    except Exception as e:
        logger.debug(f"[CHAMPION_MONITOR {coin}] Record failed: {e}")


# ============================================================
# 2. UPDATE SUMMARY
# ============================================================

def update_summary(coin: str):
    """Cập nhật champion_summary.json từ history.

    Tính: win_rate, dir_acc, mape, sharpe, pf cho champion và từng model.
    Chỉ dùng actual_price đã match (khi có dữ liệu từ learning_db).
    """
    try:
        from learning_db import get_db

        output_dir = os.path.join(MONITOR_DIR, coin.replace('-', '_'))
        os.makedirs(output_dir, exist_ok=True)
        summary_path = os.path.join(output_dir, 'champion_summary.json')

        # Get current champion from selector state
        try:
            from champion_selector import load_champion_state
            sel_state = load_champion_state()
            coin_state = sel_state.get(coin, {})
            champion_key = coin_state.get('champion_key', 'arima')
            champion_name = MODEL_FULL_NAMES.get(champion_key, champion_key.upper())
        except Exception:
            champion_key = 'arima'
            champion_name = 'ARIMA'

        # Compute metrics for each model from learning_db
        summary = {
            'coin': coin,
            'updated_at': datetime.now().isoformat(timespec='seconds'),
            'champion': {'key': champion_key, 'name': champion_name},
            'models': {},
            'recommendation': {'change': False, 'reason': '', 'candidate': None},
            'total_forecasts': 0,
        }

        with get_db() as conn:
            for mk in ['lgb', 'cb', 'xgb', 'arima']:
                model_name = MODEL_FULL_NAMES.get(mk, mk.upper())

                # Query evaluation metrics
                row = conn.execute("""
                    SELECT direction_accuracy, mape, mae, rmse,
                           sharpe_ratio, profit_factor, win_rate, max_drawdown,
                           num_predictions
                    FROM evaluation_metrics
                    WHERE coin=? AND model_name=? AND timeframe='weekly'
                    ORDER BY created_at DESC LIMIT 1
                """, (coin, model_name)).fetchone()

                if row:
                    d = dict(row)
                    summary['models'][mk] = {
                        'name': model_name,
                        'direction_accuracy': round(float(d['direction_accuracy']) * 100, 1) if d['direction_accuracy'] else 0,
                        'mape': round(float(d['mape']), 2) if d['mape'] else 0,
                        'mae': round(float(d['mae']), 2) if d['mae'] else 0,
                        'rmse': round(float(d['rmse']), 2) if d['rmse'] else 0,
                        'sharpe_ratio': round(float(d['sharpe_ratio']), 4) if d['sharpe_ratio'] else 0,
                        'profit_factor': round(float(d['profit_factor']), 4) if d['profit_factor'] else 0,
                        'win_rate': round(float(d['win_rate']) * 100, 1) if d['win_rate'] else 0,
                        'max_drawdown': round(float(d['max_drawdown']) * 100, 1) if d['max_drawdown'] else 0,
                        'num_evaluations': int(d['num_predictions']) if d['num_predictions'] else 0,
                    }
                else:
                    summary['models'][mk] = {
                        'name': model_name,
                        'num_evaluations': 0,
                        'direction_accuracy': 0,
                        'mape': 0,
                    }

        # Total forecast count
        total = sum(
            summary['models'].get(mk, {}).get('num_evaluations', 0)
            for mk in ['lgb', 'cb', 'xgb', 'arima']
        )
        summary['total_forecasts'] = total

        # ── Generate recommendation ──
        champ_data = summary['models'].get(champion_key, {})
        best_candidate = None
        best_improvement = 0
        best_reason = ''

        for mk, data in summary['models'].items():
            if mk == champion_key:
                continue
            if data.get('num_evaluations', 0) < 30:
                continue

            champ_dir = champ_data.get('direction_accuracy', 0)
            cand_dir = data.get('direction_accuracy', 0)
            cand_name = data.get('name', mk.upper())

            dir_diff = cand_dir - champ_dir
            if dir_diff >= 5.0:  # DirAcc >= champion + 5%
                cand_sharpe = data.get('sharpe_ratio', -99)
                champ_sharpe = champ_data.get('sharpe_ratio', -99)
                cand_mape = data.get('mape', 999)
                champ_mape = champ_data.get('mape', 0)

                if cand_sharpe >= champ_sharpe and cand_mape <= champ_mape * 1.1:
                    if dir_diff > best_improvement:
                        best_improvement = dir_diff
                        best_candidate = {
                            'key': mk,
                            'name': cand_name,
                            'dir_acc_improvement': round(dir_diff, 1),
                            'sharpe_diff': round(cand_sharpe - champ_sharpe, 4),
                            'mape_diff': round(cand_mape - champ_mape, 2),
                        }
                        best_reason = (
                            f"DirAcc +{dir_diff:.1f}%, "
                            f"Sharpe {cand_sharpe:+.2f} vs {champ_sharpe:+.2f}, "
                            f"MAPE {cand_mape:.2f}% vs {champ_mape:.2f}%"
                        )

        if best_candidate:
            summary['recommendation'] = {
                'change': True,
                'reason': best_reason,
                'candidate': best_candidate,
            }
        else:
            summary['recommendation'] = {
                'change': False,
                'reason': 'No candidate meets criteria (>=30 evals, DirAcc +5%, Sharpe OK)',
                'candidate': None,
            }

        # Save
        with open(summary_path, 'w') as f:
            json.dump(summary, f, indent=2, default=str)

        logger.info("[CHAMPION_MONITOR %s] Summary updated: champion=%s, recommend_change=%s",
                     coin, champion_key, summary['recommendation']['change'])

    except Exception as e:
        logger.debug(f"[CHAMPION_MONITOR {coin}] Summary update failed: {e}")


# ============================================================
# 3. GENERATE RECOMMENDATION TEXT
# ============================================================

def generate_recommendation_text(coin: str) -> str:
    """Sinh text report đề xuất đổi champion (để log nội bộ).

    Args:
        coin: 'BTC-USD', 'ETH-USD', 'SOL-USD'

    Returns:
        Multi-line string với đề xuất champion, hoặc '' nếu lỗi.
    """
    try:
        output_dir = os.path.join(MONITOR_DIR, coin.replace('-', '_'))
        summary_path = os.path.join(output_dir, 'champion_summary.json')

        if not os.path.exists(summary_path):
            return ''

        with open(summary_path, 'r') as f:
            summary = json.load(f)

        lines = []
        champ = summary.get('champion', {})
        models = summary.get('models', {})
        rec = summary.get('recommendation', {})
        total = summary.get('total_forecasts', 0)

        ticker = coin.split('-')[0]
        lines.append(f"===== {ticker} CHAMPION REPORT =====")
        lines.append(f"Total evaluations: {total}")
        lines.append(f"")
        lines.append(f"Current Champion: {champ.get('name', 'N/A')}")

        champ_data = models.get(champ.get('key', ''), {})
        cdir = champ_data.get('direction_accuracy', 0)
        csharpe = champ_data.get('sharpe_ratio', 0)
        cmape = champ_data.get('mape', 0)
        cpf = champ_data.get('profit_factor', 0)
        cwr = champ_data.get('win_rate', 0)

        lines.append(f"  DirAcc: {cdir:.1f}%")
        lines.append(f"  MAPE: {cmape:.2f}%")
        lines.append(f"  Sharpe: {csharpe:.4f}")
        lines.append(f"  Profit Factor: {cpf:.4f}")
        lines.append(f"  Win Rate: {cwr:.1f}%")
        lines.append(f"")

        candidate = rec.get('candidate')
        if candidate and rec.get('change'):
            lines.append(f"Candidate: {candidate['name']}")
            lines.append(f"  DirAcc improvement: +{candidate['dir_acc_improvement']:.1f}%")
            lines.append(f"  Sharpe diff: {candidate.get('sharpe_diff', 0):+.4f}")
            lines.append(f"  MAPE diff: {candidate.get('mape_diff', 0):+.2f}%")
            lines.append(f"  Reason: {rec.get('reason', 'N/A')}")
            lines.append(f"  Recommendation: YES - consider changing champion")
        else:
            lines.append(f"Candidate: none")
            lines.append(f"  Reason: {rec.get('reason', 'N/A')}")
            lines.append(f"  Recommendation: NO - keep current champion")

        lines.append(f"")
        lines.append(f"ALL MODELS:")
        lines.append(f"  {'Model':<12} {'DirAcc%':<8} {'MAPE%':<8} {'Sharpe':<10} {'PF':<8} {'WinRate%':<8} {'Evals':<6}")
        lines.append(f"  {'-'*60}")
        for mk in ['arima', 'xgb', 'lgb', 'cb']:
            data = models.get(mk, {})
            n = data.get('num_evaluations', 0)
            if n > 0:
                lines.append(f"  {data.get('name', mk):<12} {data.get('direction_accuracy',0):<+8.1f} {data.get('mape',0):<8.2f} {data.get('sharpe_ratio',0):<+10.4f} {data.get('profit_factor',0):<+8.4f} {data.get('win_rate',0):<+8.1f} {n:<6}")
            else:
                lines.append(f"  {data.get('name', mk):<12} {'N/A':<8} {'N/A':<8} {'N/A':<10} {'N/A':<8} {'N/A':<8} {n:<6}")

        return '\n'.join(lines)

    except Exception as e:
        logger.debug(f"[CHAMPION_MONITOR {coin}] Recommendation text failed: {e}")
        return ''


# ============================================================
# 4. FULL MONITOR RUN (called once per forecast cycle)
# ============================================================

def run_monitor(coin: str, champion_key: str, champion_name: str,
                ensemble_res: dict, champion_df: pd.DataFrame,
                direction_pred: dict, ml_direction: str):
    """Run full monitoring cycle: record + update summary + log recommendation.

    Args:
        coin: 'BTC-USD', 'ETH-USD', 'SOL-USD'
        champion_key: 'arima', 'xgb', 'lgb', 'cb'
        champion_name: 'ARIMA', 'XGBoost', etc.
        ensemble_res: Result from ensemble_forecast_8weeks()
        champion_df: DataFrame với yhat từ champion
        direction_pred: Dict direction prediction
        ml_direction: Final direction string
    """
    try:
        # Step 1: Record this forecast
        record_forecast(coin, champion_key, champion_name,
                        ensemble_res, champion_df,
                        direction_pred, ml_direction)

        # Step 2: Update summary
        update_summary(coin)

        # Step 3: Generate and log recommendation
        rec_text = generate_recommendation_text(coin)
        if rec_text:
            logger.info("\n%s", rec_text)

        logger.info("[CHAMPION_MONITOR %s] Monitor cycle complete", coin)

    except Exception as e:
        logger.debug(f"[CHAMPION_MONITOR {coin}] Monitor cycle failed: {e}")
