# Discount Gate V1 — Production Module

Module độc lập: phát hiện "cơ hội mua chiết khấu" trên 33 mã VN30 sau các đợt
giảm sâu, theo **rule đóng băng** (xem `config/discount_gate_v1_spec.md`).

> Không backtest lại, không đánh giá lại hiệu quả. Module này CHỈ thực thi
> đúng rule đã được kiểm chứng và đóng băng.

## Rule hoạt động thế nào

- Tính `DD_20d = (Close_t / max(Close[t-19..t]) - 1) * 100` (window 20, min_periods 5)
- Tín hiệu khi `DD_20d <= -20%` **và** phiên trước `> -20%` (first-touch) —
  mỗi đợt giảm chỉ 1 tín hiệu
- Mua ngay giá đóng cửa ngày tín hiệu, giữ đúng **30 phiên giao dịch**
- Không stop-loss, không DCA, không trailing, không indicator khác

## Input

- OHLCV hàng ngày 33 mã VN30 (yfinance, suffix `.VN` — ví dụ `BID.VN`),
  dữ liệu sau giờ đóng cửa
- Cấu hình trong `config.py` (vốn, phí, lot, hold, max position...)

## Output

`discount_gate_signal_log.csv` (mặc định `outputs/discount_gate/`):

| Date | Symbol | Action | Price | DD_20d | Shares | Reason |
|---|---|---|---|---|---|---|
| 2025-04-09 | BID | BUY | 32,450 | -20.7 | 300 | FIRST_TOUCH |
| 2025-04-10 | VND | SKIP | 18,200 | -21.3 | 0 | CAPACITY |
| 2025-05-23 | BID | EXIT | 36,100 | | 300 | HOLD_30 |

- `Action`: `BUY` | `SKIP` | `EXIT`
- `Reason` (SKIP): `CAPACITY` (đủ 10 vị thế), `CASH` (không đủ tiền 1 lot), `DUPLICATE` (mã đang giữ)
- `Reason` (EXIT): `HOLD_30`

## Cách chạy paper mode

```bash
cd discount_gate
python paper.py
```

Paper mode:
- đọc dữ liệu cuối ngày 33 mã qua yfinance
- tính DD_20d + first-touch
- giả lập portfolio (10 vị thế, chia đều vốn, lot 100, phí 0.15%/0.15%+0.1%)
- ghi log `discount_gate_signal_log.csv`

**Không đặt lệnh thật.** Bắt đầu giả lập từ `PAPER_START` trong `config.py`.

## Test

```bash
python test_gate.py
```

Kiểm tra (không đánh giá hiệu quả, chỉ xác nhận triển khai đúng):
1. Công thức: BID 09/04/2025 → DD_20d ≈ -20.7%
2. First-touch: 1 đợt giảm → 1 tín hiệu; 2 đợt → 2 tín hiệu
3. Exit: vị thế tự đóng sau đúng 30 phiên
4. Capacity: tối đa 10 vị thế
5. Duplicate: mã đang giữ → SKIP DUPLICATE
6. Cash: không đủ tiền lot 100 → SKIP CASH

## Cấu trúc

```
discount_gate/
  config.py     # tham số đóng băng (KHÔNG đổi rule)
  signals.py    # DD_20d + first-touch
  portfolio.py  # vốn, vị thế, phí, lot, exit
  logger.py     # ghi log CSV
  paper.py      # paper mode runner
  test_gate.py  # test tối thiểu
  README.md
```
