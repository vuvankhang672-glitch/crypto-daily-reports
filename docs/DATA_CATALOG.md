# 📦 DATA CATALOG — bản đồ file quan trọng của hệ thống (cập nhật 2026-08-24)

> **ĐỌC TRƯỚC KHI XÓA BẤT CỨ FILE NÀO TRONG WORKSPACE NÀY.**
> File này là "bản đồ" giúp **người và AI** phân biệt: file nào là DỮ LIỆU SỐNG (tuyệt đối không xóa), file nào sinh ra tự động (có thể tái tạo), file nào là tạm (xóa an toàn).

---

## 🚨 QUY TẮC VÀNG

| Ký hiệu | Ý nghĩa | Hành động |
|---|---|---|
| 🔴 **PRODUCTION** | Dữ liệu sống, hệ thống đang ghi/đọc mỗi ngày | **TUYỆT ĐỐI KHÔNG XÓA, KHÔNG ĐỔI TÊN, KHÔNG DI CHUYỂN** |
| 🟡 **GENERATED** | Sinh ra tự động từ code, có thể tái tạo | Có thể xóa nhưng sẽ mất lịch sử (cân nhắc backup) |
| 🟢 **TOOL** | Script/tài liệu phụ trợ | Xóa được nếu không còn dùng |
| ⚪ **TEMP** | File tạm `_*.py`/`_*.txt` ở root | Xóa an toàn |

---

## 📁 CẤU TRÚC THƯ MỤC

```
e:\crypto\
├── crypto_forecast_full.py   🔴 HỆ THỐNG CHÍNH (1.8MB, chạy mỗi 30 phút)
│                              ← FILE DUY NHẤT ở ROOT (quy ước 24/08)
├── data/                     🔴 DỮ LIỆU SỐNG (không xóa!)
├── config/                   🔴 CẤU HÌNH (không xóa!)
├── engine/                   🔴 CODE ENGINE (16 modules)
├── scripts/                  🟢 Script chạy hệ thống (bat/vbs) + backup_data.bat
├── docs/                     🟢 Tài liệu (DATA_CATALOG.md, PROTECTED.md, ...)
├── outputs/                  🟡 Kết quả sinh ra (backtest, log, state, csv/vn30)
├── direction_models/         🔴 Model ML đã train (6 model/coin)
├── .cache/ .cache_ensemble/  🟡 Cache (tự tái tạo)
├── .run_metadata/            🟡 Metadata từng run (2.225 files)
├── 00_DuLieuDauTu/           🔴 Dữ liệu snapshot 2017-2026 (10 năm!)
├── discount_gate/            🔴 Module discount gate
├── catboost_info/            🟡 Log catboost (tự tạo khi train)
└── .venv/                    🟢 Môi trường Python (cần thiết)
```

> **QUY ƯỚC (24/08): ROOT CHỈ CHỨA `crypto_forecast_full.py`.** Mọi file
> khác phải nằm trong thư mục hợp lý. File tạm `_*.py` đặt tạm ở root rồi
> XÓA sau khi dùng — không để lại.

---

## 🔴 BẢNG FILE PRODUCTION (KHÔNG ĐƯỢC XÓA)

### `data/` — dữ liệu sống

| File | Mô tả | Được ghi bởi | Không xóa vì |
|---|---|---|---|
| `history_all.csv` | Giá OHLCV hàng ngày 3 coin (BTC/ETH full 2017→nay, SOL 2026) | `append_history_daily`, `ensure_daily_history_lookback` | Là NGUỒN actual cho backtest, bias correction, direction classifier |
| `forecast_all.csv` | Toàn bộ dự báo 8 tuần đã ghi (mỗi run 8 dòng × 5 model) | `append_weekly_forecast` | Là NGUỒN backtest hướng + giá, bias correction |
| `forecast_all.feather` | Cache đọc nhanh của forecast_all.csv | `_save_forecast_feather_cache` | Có thể tái tạo từ CSV nhưng đừng xóa (đang dùng) |
| `forecast_detail_all.csv` | Chi tiết từng model/tuần (pred/lo/hi 1-8) + macro | `append_forecast_detail` | Backtest khoảng giá theo model, chỉ có từ 03/08 — **mất là mất vĩnh viễn** |
| `BTCUSDT_daily.csv` | Dữ liệu Binance thô BTC (2017→nay) | fetch script | NGUỒN KHÔI PHỤC history_all nếu bị xóa |
| `ETHUSDT_daily.csv` | Dữ liệu Binance thô ETH (2017→nay) | fetch script | NGUỒN KHÔI PHỤC history_all nếu bị xóa |
| `legacy/` | Các file backtest detail CSV | `_export_backtest_detail_csv` | Backtest weekly |

### `config/` — cấu hình

| File | Mô tả | Không xóa vì |
|---|---|---|
| `automation_config.json` | Cấu hình automation (coin, pipeline) | Hệ thống đọc mỗi run |
| `direction_config.json` | Cấu hình direction classifier | Direction ML |
| `model_weights.json` | Trọng số per-horizon đã học (autotune) | Ensemble dùng để blend weights |

### `engine/data/` — database

| File | Mô tả | Không xóa vì |
|---|---|---|
| `learning_performance.db` | SQLite 64K+ predictions, evaluation, champion | Toàn bộ lịch sử học + champion selector |
| `outputs/csv/vn30_analysis_result.csv` | Kết quả phân tích VN30 (CLI RUN_VN30=1) | Ghi bởi code (chuyển khỏi root 24/08) |

### Khác

| File | Mô tả | Không xóa vì |
|---|---|---|
| `direction_models/*` | Model ML đã train cho 3 coin | Retrain tốn thời gian, classifier cần |
| `00_DuLieuDauTu/*.json` | Snapshot macro 2017-2026 (10 năm) | Dữ liệu lịch sử macro vô giá |

---

## 🟡 BẢNG FILE GENERATED (sinh ra tự động)

| Đường dẫn | Mô tả | Có thể tái tạo? |
|---|---|---|
| `outputs/logs/` | Log chạy hệ thống | ✅ Tự sinh mỗi run |
| `outputs/backtest/*.csv|txt|json` | Kết quả backtest | ⚠️ Cần chạy lại script backtest |
| `outputs/state/` | State (cooldown, crash gate, autotune) | ⚠️ Xóa sẽ mất trạng thái phòng thủ |
| `.cache/` `.cache_ensemble/` | Cache fetch + forecast | ✅ Tự tái tạo |
| `.run_metadata/` | Metadata từng run | ✅ Tự sinh |

---

## ⚪ FILE TẠM (xóa an toàn)

- `_*.py`, `_*.txt` **ở root** (vd `_survey.py`, `_check_*.py`) → file debug/điều tra, xóa được
- `data/backup_*` → backup cũ khi đã xác nhận hệ thống ổn định

---

## 🏷️ QUY ƯỚC ĐẶT TÊN (đề xuất thống nhất)

| Loại | Quy ước | Ví dụ |
|---|---|---|
| Dữ liệu sống | Đặt trong `data/`, tên cố định | `history_all.csv` |
| Config | Đặt trong `config/`, `.json` | `model_weights.json` |
| Script chạy hệ thống | `scripts/`, `.bat/.vbs` | `run_forecast.bat` |
| Script tái sử dụng | `scripts/tools/` (nếu tạo) | `backtest_8weeks.py` |
| Script tạm/điều tra | Root, tiền tố `_` → **XÓA ĐƯỢC** | `_check_x.py` |
| Tài liệu | `docs/`, `.md` | `DATA_CATALOG.md` |

---

## 🛡️ PHÒNG VỆ (chống xóa nhầm)

1. File này (`docs/DATA_CATALOG.md`) + `data/DO_NOT_DELETE.txt` — AI/người đọc trước khi dọn dẹp
2. Mọi script dọn dẹp PHẢI kiểm tra: không được chạm file trong bảng 🔴
3. Trước khi xóa bất kỳ file trong `data/` → hỏi user xác nhận
4. Backup định kỳ `data/` (xem `scripts/backup_data.bat`)
