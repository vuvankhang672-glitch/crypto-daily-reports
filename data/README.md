# data/ — DỮ LIỆU SỐNG (PRODUCTION) 🔴

> **KHÔNG XÓA file trong thư mục này trừ khi đã backup và được xác nhận.**
> Xem `docs/DATA_CATALOG.md` để biết chi tiết.

## File quan trọng (tuyệt đối không xóa)

| File | Nội dung | Ghi bởi |
|---|---|---|
| `history_all.csv` | Giá OHLCV hàng ngày BTC/ETH/SOL | `append_history_daily` |
| `forecast_all.csv` | Toàn bộ dự báo 8 tuần đã ghi | `append_weekly_forecast` |
| `forecast_detail_all.csv` | Chi tiết từng model + khoảng giá + macro | `append_forecast_detail` |
| `BTCUSDT_daily.csv` / `ETHUSDT_daily.csv` | Binance thô (nguồn khôi phục) | fetch |

## Backup

- Backup thủ công: chạy `scripts/backup_data.bat`
- Backup sự cố gần nhất: `backup_20260824_reset/` (lưu bản reset 24/08)
