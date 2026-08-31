# engine/ — CODE ENGINE 🔴

> **KHÔNG XÓA** — 16 modules được `crypto_forecast_full.py` import động khi chạy.

| Module | Chức năng |
|---|---|
| `ml_models.py` | Train/forecast LightGBM + CatBoost + XGBoost (log-return) |
| `direction_classifier.py` | ML classifier hướng (6 model/coin) |
| `champion_selector.py` | Chọn champion model theo backtest |
| `champion_monitor.py` | Theo dõi hiệu suất champion |
| `learning_db.py` | SQLite: lưu predictions/evaluations |
| `dynamic_weights.py` | Trọng số động |
| `automation.py` | Tự động hóa pipeline |
| `auto_evaluation.py` | Tự đánh giá kết quả |
| `leaderboard.py` | Xếp hạng model |
| `regime_tracker.py` | Theo dõi regime thị trường |
| `risk_manager.py` | Quản lý rủi ro |
| `scheduler.py` | Lập lịch chạy |
| `health_monitor.py` | Giám sát sức khỏe hệ thống |
| `forecast_monitor.py` | Giám sát forecast |
| `retrain_direction_classifier.py` | Retrain direction classifier |
| `validation_dashboard.py` | Dashboard validation |

**`engine/data/learning_performance.db`** = database học (64K+ predictions) — **KHÔNG XÓA**.
