# 🛡️ PROTECTED FILES — DANH SÁCH FILE TUYỆT ĐỐI KHÔNG XÓA (2026-08-24)

> File này dành cho **NGƯỜI và AI** làm việc trong workspace `e:\crypto`.
> Trước khi dọn dẹp / xóa / di chuyển bất kỳ file nào → **ĐỌC FILE NÀY + DATA_CATALOG.md**.
>
> **QUY ƯỚC (24/08): ROOT CHỈ CHỨA `crypto_forecast_full.py`** — mọi file
> khác để trong thư mục hợp lý. File tạm `_*.py` xóa sau khi dùng.

---

## 🔴 CẤM XÓA — DỮ LIỆU SỐNG (mất là mất vĩnh viễn)

```
crypto_forecast_full.py              HỆ THỐNG CHÍNH (chạy mỗi 30 phút) — FILE DUY NHẤT ở ROOT
data/history_all.csv                 Giá thực tế 3 coin (2017→nay)
data/forecast_all.csv                Lịch sử dự báo 8 tuần
data/forecast_all.feather            Cache đọc nhanh
data/forecast_detail_all.csv         Chi tiết model/tuần (CHỈ có từ 03/08)
data/BTCUSDT_daily.csv               Binance thô BTC (nguồn khôi phục)
data/ETHUSDT_daily.csv               Binance thô ETH (nguồn khôi phục)
config/automation_config.json        Cấu hình automation
config/direction_config.json         Cấu hình direction ML
config/model_weights.json            Trọng số per-horizon đã học
engine/*.py                          Toàn bộ 16 modules engine
engine/data/learning_performance.db  Database học (64K+ predictions)
direction_models/*                   Model ML đã train (3 coin)
00_DuLieuDauTu/*.json                Snapshot macro 2017-2026
```

## 🟡 CẨN THẬN — SINH RA TỰ ĐỘNG (có thể tái tạo nhưng mất lịch sử)

```
outputs/state/*                      Trạng thái phòng thủ (crash gate, cooldown, autotune)
outputs/backtest/*                   Kết quả backtest (chạy lại script mới có)
outputs/logs/*                       Log chạy (tự sinh)
.cache_ensemble/*                    Cache forecast (tự tái tạo, TTL 12-24h)
.run_metadata/*                      Metadata từng run
```

## ⚪ XÓA AN TOÀN

```
_*.py, _*.txt ở ROOT                 Script tạm/điều tra
data/backup_*                        Backup cũ (sau khi xác nhận ổn định)
outputs/csv/, html/, json/, xml/, ocr/   Thư mục rỗng
```

---

## ✅ CHECKLIST TRƯỚC KHI DỌN DẸP

- [ ] Tôi đã đọc `docs/DATA_CATALOG.md`?
- [ ] Tôi đã backup `data/` chưa? (`scripts/backup_data.bat`)
- [ ] File định xóa có trong bảng 🔴 không? → NẾU CÓ: **DỪNG LẠI**, hỏi user
- [ ] File định xóa là `_*.py` ở root? → an toàn
