# DISCOUNT GATE V1 — FINAL — SPEC ĐÓNG BĂNG (FROZEN 2026-08-05)

Trạng thái: **ĐÓNG BĂNG**. Không nghiên cứu thêm, không thêm feature,
không tối ưu tham số, không thay đổi rule.
Mọi thay đổi sau này phải là phiên bản V2 với bằng chứng riêng, không sửa V1.

---

## 1. LOGIC CHIẾN LƯỢC

"Mua chiết khấu": cổ phiếu VN30 giảm sâu trong 20 phiên (DD_20d <= -20%)
→ mua và giữ cố định. Dựa trên mean-reversion: giảm nhanh & sâu → hồi phục
trong đa số trường hợp, đặc biệt khi cả thị trường cùng giảm (bear/crash).
Gate = "bảo hiểm + yield phụ", KHÔNG phải máy sinh lời vượt trội trong bull.

## 2. QUY TẮC BUY (đóng băng)

- **Universe**: 33 mã VN30 hiện tại (ACB, BCM, BID, BVH, CTG, FPT, GAS, GVR,
  HDB, HPG, MBB, MSN, MWG, PLX, POW, SAB, SHB, SSB, SSI, STB, TCB, TPB, VCB,
  VHM, VIB, VIC, VJC, VNM, VPB, VRE, KDH, VND, PDR)
- **Tín hiệu**: DD_20d <= -20%, dùng Close đã xác nhận sau giờ đóng cửa
- **Công thức**:
  ```
  DD_20d(t) = ( Close(t) / max(Close(t-19 .. t)) - 1 ) * 100
             với rolling window = 20 phiên, min_periods = 5
  Nếu < 5 Close hợp lệ gần nhất -> DD_20d = NaN -> KHÔNG có tín hiệu
  ```
  Peak 20 phiên **bao gồm ngày hiện tại** (window kết thúc tại t).
- **First-touch**: chỉ ngày đầu tiên chạm ngưỡng (phiên trước > -20%).
  1 đợt giảm = ĐÚNG 1 tín hiệu (không lặp, không DCA). Nếu giá hồi lên trên
  -20% rồi chạm lại => đợt mới => tín hiệu mới.
- **Entry**: mua ngay tại giá đóng cửa ngày tín hiệu.
- **Bỏ qua**: đủ 10 vị thế (CAPACITY) | trùng mã đang giữ (DUPLICATE) |
  không đủ tiền 1 lot 100 (CASH) — không xếp hàng, không queue.
- **Tie-breaker**: xử lý theo thứ tự bảng chữ cái symbol.

## 3. QUY TẮC HOLD (đóng băng)

- **Exit DUY NHẤT**: đóng sau ĐÚNG 90 phiên giao dịch của mã.
- Không stop-loss, không take-profit, không trailing, không DCA.
- Chấp nhận MAE trung bình ~ -10% trước khi hồi (worst có thể -35%).

## 4. POSITION SIZING (đóng băng)

- Vốn tối thiểu ~30M VND (đủ mua 1 lot giá ~30K).
- Mỗi lệnh = **10% NAV hiện tại** (FIXED — đã test sizing theo DD60: overfit, bỏ).
- Tối đa 10 vị thế đồng thời → tối đa 100% NAV deployed.
- Phí: mua 0.15% | bán 0.15% + thuế 0.1% | lot 100 cổ phiếu (làm tròn xuống).
- Không margin, toàn bộ tiền mặt.

## 5. KIỂM CHỨNG ĐÃ THỰC HIỆN (đều PASS)

- Master dataset: 72,718 dòng | 49 cột | 33 mã | 2017-2026 (BID 9/4/2025 khớp).
- OOS 2024-26 (hold30): win 67.9%, mean30 +6.72%, maxDD sau mua -6.4%.
- Sensitivity 3×3 (-18/-20/-22 × hold 20/30/40): 9/9 tổ hợp vượt baseline.
- Hold grid (20-240): hold 90 tối ưu nhất (IS CAGR +13.6%, OOS +10-19%).
- Walk-forward chọn hold: tự chọn 90 trong 5/6 năm.
- Walk-forward 9 năm (hold90): 7/9 năm dương; năm âm = 2018, 2022 (bear).
- Monte Carlo 1000 lần: P(CAGR<0)=0%, P(MaxDD<-25%)=0%, MaxDD median -7.7%.
- Survivorship (19 mã bị loại khỏi VN30): edge chỉ giảm 11% → không phải ảo.
- Portfolio sim (phí thật, 10 vị thế): thắng mua ngẫu nhiên 85% số lần.
- So B&H VN30 (2017-26): Gate CAGR +13.3% vs B&H +4.9%; MaxDD -36% vs -51.5%.
- Final (hold90): CAGR +13.30%, total +214%, win 60%.

## 6. ĐÃ THỬ NHƯNG LOẠI BỎ (kèm lý do)

- **BEAR filter** (Mkt<MA200 & MA50<MA200): trade-level tốt (win 89% OOS) nhưng
  portfolio thực chỉ 11-28 lệnh/2.6 năm → vốn chết 73-86% thời gian, CAGR thấp.
- **Mkt DD60 filter** (≤-15/-18/-20): OOS 2024-26 đẹp nhưng walk-forward 7 năm
  bác bỏ — làm mất tín hiệu năm không-crash (2021 +72% bị mất), CAGR TB thấp hơn.
- **Position sizing theo DD60**: ngưỡng tối ưu không nhất quán IS vs OOS → overfit;
  block bootstrap khác biệt biến mất → giữ fixed 10%.
- **Hold 120/180/240**: maxDD sâu hơn (-45~-53%), win thấp hơn 90.
- **Stoploss -15%** (ngưỡng tự nhiên từ MAE): chưa test portfolio, coi là hướng V2.
- **ML/XGBoost/clustering**: chưa từng dùng — ít mẫu, đã cấm từ đầu.

**Bài học lớn**: OOS ngắn (2024-26) không phải bằng chứng; walk-forward dài mới là thật.

## 7. KỲ VỌNG THỰC TẾ

- CAGR ~13%/năm (2017-26); win ~60% lệnh; ~2-3 tín hiệu/tháng.
- Mạnh nhất: bear/crash (win 72-75%) — vai trò bảo hiểm danh mục.
- Yếu nhất: bull (win ~49%) — mua mã cá biệt sụp trong uptrend, hay thua.
- ~50% thời gian full cash, deploy vốn TB ~18-30% → kỳ vọng vốn sinh lời
  phải đặt đúng: Gate là lớp phòng thủ, không phải nguồn tăng trưởng chính.

## 8. RỦI RO PHẢI CHẤP NHẬN

- Năm bear kéo dài (2018, 2022): CAGR -1% đến -10%, MaxDD -26~-36%.
- Worst trade: -33~-51% (mã sụp trong đợt giảm) — KHÔNG có stop-loss.
- MAE trung bình -10% (giá rơi tiếp trước khi hồi), hồi phục có thể 1.6 năm.
- Cú đôi kiểu crypto hiếm trên VN30 (1 lần/9 năm: 2022) nhưng tồn tại.
- Survivor bias còn ~11%, chưa tính slippage ngày crash.
- 2026 hiện tại: win 38-59% (yếu) — năm xấu của Gate, đừng hoảng, đừng đổi rule.

## 9. CHECKLIST VẬN HÀNH THỰC TẾ

- [ ] Dữ liệu Close phải XÁC NHẬN sau giờ đóng cửa (không dùng giá realtime).
- [ ] Kiểm tra DD_20d đúng công thức rolling(20, min_periods=5).
- [ ] Chỉ mua ngày first-touch (phiên trước > -20%).
- [ ] Đếm vị thế trước khi mua: đủ 10 → bỏ qua, ghi CAPACITY.
- [ ] Kiểm tra trùng mã đang giữ → bỏ qua, ghi DUPLICATE.
- [ ] Tính size = 10% NAV / giá / 100 (lot) — làm tròn xuống, kiểm tra tiền mặt.
- [ ] Ghi log mỗi BUY/SKIP/EXIT đúng format (Date,Symbol,Action,Price,DD_20d,Shares,Reason).
- [ ] Exit tự động sau đúng 90 phiên giao dịch — không can thiệp.
- [ ] KHÔNG thêm filter, KHÔNG đổi sizing, KHÔNG đổi hold khi gặp năm xấu.
- [ ] Chạy paper mode định kỳ, đối chiếu log với giá thật.
- [ ] Nếu muốn thay đổi → mở nghiên cứu V2 riêng, KHÔNG sửa V1.

---

## Ghi chú triển khai

- Module chạy được: `e:\crypto\discount_gate\` (config.py, signals.py, portfolio.py,
  logger.py, paper.py, test_gate.py, README.md).
- Trong `crypto_forecast_full.py`: chỉ có comment trỏ tới file này (không nhân đôi spec).
- Paper mode: `python discount_gate/paper.py` — không đặt lệnh thật, chỉ ghi log.
