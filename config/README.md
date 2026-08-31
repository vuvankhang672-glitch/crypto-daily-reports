# config/ — CẤU HÌNH HỆ THỐNG 🔴

> **KHÔNG XÓA** — các file này được `crypto_forecast_full.py` đọc mỗi run.

| File | Nội dung | Dùng bởi |
|---|---|---|
| `automation_config.json` | Bật/tắt automation, coin, pipeline | `engine/automation.py` |
| `direction_config.json` | Cấu hình direction ML classifier | `engine/direction_classifier.py` |
| `model_weights.json` | Trọng số per-horizon đã học (autotune) | `ensemble_forecast_8weeks` |
| `requirements.txt` | Danh sách thư viện Python | cài đặt môi trường |

**Lưu ý**: `model_weights.json.bak_*` là backup tự tạo khi chỉnh sửa — có thể xóa khi đã ổn định.
