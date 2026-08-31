"""
SCHEDULER MODULE (Phase 3 - Simple Automation)
===============================================
Scheduler đơn giản chạy automation pipeline theo lịch.
Có thể chạy dưới dạng background process hoặc task scheduler.

Cách dùng:
  python scheduler.py                    # Chạy scheduler (vòng lặp)
  python scheduler.py --once             # Chạy 1 lần rồi thoát
  python scheduler.py --status           # Kiểm tra trạng thái

Scheduler lưu trạng thái vào file JSON để tránh chạy trùng.
"""
import os
import sys
import json
import time
import signal
import logging
import threading
from datetime import datetime, timedelta
from typing import Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# ── Config ──
CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'config', 'automation_config.json')
STATE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'outputs', 'state')
SCHEDULER_STATE_PATH = os.path.join(STATE_DIR, 'scheduler_state.json')
os.makedirs(STATE_DIR, exist_ok=True)

LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'outputs', 'logs', 'automation')
os.makedirs(LOG_DIR, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [Scheduler] %(message)s',
    handlers=[
        logging.FileHandler(os.path.join(LOG_DIR, 'scheduler.log'), encoding='utf-8'),
        logging.StreamHandler(),
    ]
)
logger = logging.getLogger('scheduler')

# ── Global flag để dừng scheduler ──
_running = True


def signal_handler(sig, frame):
    global _running
    logger.info("Received stop signal, shutting down...")
    _running = False


def load_config() -> dict:
    try:
        with open(CONFIG_PATH) as f:
            return json.load(f)
    except Exception:
        return {'enabled': False, 'scheduler': {'interval_minutes': 60}}


def save_scheduler_state(state: dict):
    """Lưu trạng thái scheduler."""
    try:
        with open(SCHEDULER_STATE_PATH, 'w') as f:
            json.dump(state, f, indent=2, default=str)
    except Exception as e:
        logger.warning(f"Cannot save state: {e}")


def load_scheduler_state() -> dict:
    """Đọc trạng thái scheduler."""
    try:
        if os.path.exists(SCHEDULER_STATE_PATH):
            with open(SCHEDULER_STATE_PATH) as f:
                return json.load(f)
    except Exception:
        pass
    return {'runs': 0, 'last_run': None, 'last_status': None}


def should_run_now(state: dict, interval_minutes: int) -> bool:
    """Kiểm tra xem đã đến lúc chạy chưa."""
    last_run_str = state.get('last_run')
    if last_run_str is None:
        return True  # Chưa chạy lần nào

    try:
        last_run = datetime.fromisoformat(last_run_str)
        elapsed = datetime.now() - last_run
        return elapsed.total_seconds() >= interval_minutes * 60
    except Exception:
        return True


def run_automation() -> dict:
    """Chạy automation pipeline 1 lần. Trả về kết quả."""
    from automation import run_all, load_config as load_auto_config, acquire_lock, release_lock

    config = load_auto_config()
    if not config.get('enabled', True):
        logger.info("Automation disabled in config")
        return {'status': 'disabled'}

    if not acquire_lock():
        logger.warning("Cannot acquire lock (previous run still active)")
        return {'status': 'locked'}

    try:
        logger.info("Starting automation run...")
        result = run_all(config)
        logger.info(f"Automation run complete: {result.get('status', 'unknown')}")
        return result
    finally:
        release_lock()


def run_scheduler():
    """Vòng lặp scheduler chính."""
    global _running
    logger.info("Scheduler started")
    logger.info("Press Ctrl+C to stop")

    state = load_scheduler_state()
    config = load_config()
    interval = config.get('scheduler', {}).get('interval_minutes', 60)
    run_on_startup = config.get('scheduler', {}).get('run_on_startup', True)

    # Nếu cấu hình bật run_on_startup thì chạy ngay
    first_run = run_on_startup

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    while _running:
        now = datetime.now()

        if first_run:
            logger.info("Startup: running automation...")
            result = run_automation()
            state['runs'] = state.get('runs', 0) + 1
            state['last_run'] = now.isoformat()
            state['last_status'] = result.get('status', 'error')
            save_scheduler_state(state)
            first_run = False

        elif should_run_now(state, interval):
            logger.info(f"Interval reached ({interval}m). Running automation...")
            result = run_automation()
            state['runs'] = state.get('runs', 0) + 1
            state['last_run'] = now.isoformat()
            state['last_status'] = result.get('status', 'error')
            save_scheduler_state(state)

            # Đọc lại config để cập nhật interval nếu có thay đổi
            config = load_config()
            interval = config.get('scheduler', {}).get('interval_minutes', 60)
        else:
            # Ngủ 30 giây rồi kiểm tra lại
            for _ in range(30):
                if not _running:
                    break
                time.sleep(1)

    logger.info(f"Scheduler stopped. Total runs: {state.get('runs', 0)}")


def run_once():
    """Chạy automation 1 lần rồi thoát."""
    logger.info("Running automation (once)...")
    result = run_automation()
    import json as _json
    print(_json.dumps(result, indent=2, default=str))
    return result


def show_status():
    """Hiển thị trạng thái scheduler."""
    state = load_scheduler_state()
    config = load_config()
    interval = config.get('scheduler', {}).get('interval_minutes', 60)
    enabled = config.get('enabled', False)

    print("=" * 50)
    print("SCHEDULER STATUS")
    print("=" * 50)
    print(f"Enabled: {enabled}")
    print(f"Interval: {interval} minutes")
    print(f"Total runs: {state.get('runs', 0)}")
    print(f"Last run: {state.get('last_run', 'Never')}")
    print(f"Last status: {state.get('last_status', 'N/A')}")
    print(f"State file: {SCHEDULER_STATE_PATH}")
    print(f"Config: {CONFIG_PATH}")
    print()

    # Check lock
    lock_path = os.path.join(STATE_DIR, 'automation.lock')
    if os.path.exists(lock_path):
        try:
            with open(lock_path) as f:
                lock_data = json.load(f)
            elapsed = (datetime.now() - datetime.fromisoformat(lock_data['started'])).total_seconds()
            print(f"⚠️ Lock active (PID={lock_data['pid']}, started={lock_data['started']}, elapsed={elapsed:.0f}s)")
        except Exception:
            print("⚠️ Lock file exists but unreadable")
    else:
        print("✅ No active lock")

    # Check last logs
    log_path = os.path.join(LOG_DIR, 'automation.log')
    if os.path.exists(log_path):
        size = os.path.getsize(log_path)
        print(f"Log size: {size:,} bytes")
    print("=" * 50)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description='Automation Scheduler')
    parser.add_argument('--once', action='store_true', help='Run once then exit')
    parser.add_argument('--status', action='store_true', help='Show scheduler status')
    args = parser.parse_args()

    if args.status:
        show_status()
    elif args.once:
        run_once()
    else:
        run_scheduler()
