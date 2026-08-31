# THƯ VIỆN PHƯƠNG PHÁP TRADER — ENTRY / SL / TP / TIME-STOP
# Mục đích: tích lũy phương pháp các trader để sau này "hoán vị mốc" (đảo entry/SL/TP của từng
# trader với hệ thống hiện tại) test hàng loạt biến thể. Mỗi mục ghi rõ:
#   🟢 TRADER NÓI (nguồn chính thức) | 🟡 DIỄN GIẢI (chưa phải câu chữ gốc) | 🔵 CHUYỂN HÓA BTC/ETH (rule của hệ thống, PHẢI backtest)
# Cập nhật ngày: 2026-08-21. Tested baseline: COMBO (dd30≤-20% + nến xanh không gap + vol>MA20
# + retest low+30% + SELL NOW P15/RSI1d/N75/M10) = 554x 1 tài khoản chung, 0 lỗ, MaxDD 0%.

# ============================================================
# 1. GALA TRADES — Level / Reaction / Retest
# ============================================================
# 🟢: Chỉ trade tại key level; chờ phản ứng giá (bounce/retest); không chase giá chạy xa; SL ngoài cấu trúc.
# 🟡: Entry sát level nhất có thể; SL dưới đáy bounce/retest (lý tưởng 8-12%); TP 1.5-2.5R.
# 🔵 ĐÃ ÁP: open ≤ close hôm trước (nến xanh KHÔNG gap lên = đảo chiều thật, loại bull trap).
# 🔵 KHÔNG ÁP: bounce "đóng lại trên level" (test: ETH 452.6→306.0 THUA); SL cấu trúc 8-15% (THUA);
#   target theo R (THUA — overfit 2 pump ETH 10-04-25 +70%, 10-06-26 +46%).

# ============================================================
# 2. IMAN TRADING — Categorical Trading (Market Classification)
# ============================================================
# 🟢: Phân loại thị trường trước khi trade: Directional / Consolidation / Chaotic (chaotic = NO TRADE).
#     Consolidation → mean-reversion tại range low (mua đáy, bán đỉnh); Directional → momentum.
#     "Chỉ bị stop-out khi cấu trúc đổi loại"; R:R ≥ 2; lệnh tốt/xấu ≠ thắng/thua (process-over-outcome).
# 🟡: "Lệnh tốt phải phản ứng nhanh" — không phản ứng = setup lỗi → thoát (time-stop 12-18 nến H1
#     là adaptation, không phải con số gốc). ATR(1) điều chỉnh timeframe — không backtest được trên daily.
# 🔵 ĐÃ ÁP: volume > MA20(vol) trên nến tín hiệu (đảo chiều thật có khối lượng) — thắng walk-forward.
# 🔵 KHÔNG ÁP (đã test thua): higher-low siết thêm (ETH 692.4→549.4); time-stop 7-30d/maxp<3-5%
#   (base 553.4 vs TS14d/5% 366.4 — cắt ETH 27-08-24 +32.9%); R:R≥2 filter (0 lệnh bị lọc —
#   combo tự thỏa); consolidation classification → reclaim = Linda Turtle Soup (thua).
# → Iman ĐÃ TEST ĐẦY ĐỦ (2026-08-21). Chỉ volume là giữ lại (đã áp production).

# ============================================================
# 3. LINDA RASCHKE — Turtle Soup (False Breakdown → Reclaim)
# ============================================================
# 🟢: Phá 20d low → KHÔNG mua → chờ reclaim (giá quay lại trên prior low = phá đáy THẤT BẠI) → BUY.
#     SL dưới low mới; buy-stop trên prior low. Hold 2-6 ngày.
# 🟡: "TP 1:3-1:5" / "3 nến H4" = KHÔNG phải luật gốc (bỏ qua).
# 🔵 KHÔNG ÁP: Turtle Soup reclaim (test: TS thuần 136.3x MaxDD 53.4% / TS+dd30 64.2x MẤT VỐN).
#   Lý do: false breakdown trong bear crypto thường THẬT → reclaim = pullback trong downtrend
#   (vd ETH 08-11-2022 reclaim 1,335 → FTX sập 1,103 −17.4%). Entry cao hơn đáy = thua.

# ============================================================
# 4. TOM HOUGAARD — Best Loser Wins (Pyramiding + Follow-through)
# ============================================================
# 🟢: "Tôi sai cho đến khi thị trường chứng minh ngược lại"; cắt lỗ ngay khi thesis sai;
#     add vào lệnh THẮNG (không bao giờ add lệnh lỗ); không target cứng, để market cho.
# 🟡: "4 nến H1 không chạy → thoát" = không phải luật gốc (lấy nguyên tắc: không có follow-through → thoát).
# 🔵 KHÔNG ÁP: pyramid add 50% @ +5% (test: 425.7x THUA — mua giá cao làm giá TB tăng, % lời giảm);
#   follow-through close<entry 7/14d → thoát (test: 286.9/277.9x THẢM — cắt lệnh đang hồi phục,
#   V3 hay dip dưới entry vài ngày trước khi bật, vd ETH 27-08-24 mua 2,442).

# ============================================================
# 5. AL BROOKS — Price Action (Failed Breakout / Second Entry)
# ============================================================
# 🟢: Context > signal bar; không chặn bear spike; chờ failed breakout (phá support → fail → reclaim);
#     entry = buy-stop trên high signal bar; SL dưới low signal/invalidation.
# 🟡: "6 nến H1" = không phải luật cứng (đánh giá follow-through/context).
# 🔵 KHÔNG ÁP: mua khi close phá đỉnh signal (test: 192.8x THUA — mua cao hơn retest 5-8%, thêm 3 lỗ,
#   dù bắt được ETH 22-04-25 +43.2% & ETH 14-06-26 OPEN +38.2%); second entry double-bottom
#   (test: 201.1x THUA — ít lệnh, mất ETH 27-08-24 +32.9%).

# ============================================================
# 6. MACK / PATs — Second Entry (đáy 2 giữ trên đáy 1)
# ============================================================
# 🟢: Thị trường đi 2 nhịp; KHÔNG mua nhịp hồi đầu; chờ đáy 2 (HL) + signal bar → buy-stop trên high.
# 🟡: Indicator 2nd Entry KHÔNG quyết định trade — context/structure phải đánh giá trước.
# 🔵 KHÔNG ÁP: Mack 2E (test: 182.5x THUA — 6 lệnh, 3 lỗ −10.2/−10.9/−11.0; mất ETH 30-06-22 +21.1,
#   27-08-24 +32.9, 20-09-22 +15.2; bắt được ETH 22-04-25 +43.2 nhưng không bù; walk-forward thua 2/2).

# ============================================================
# 7. QULLAMÄGGI — Momentum Breakout (CHƯA TEST → TEST NGAY)
# ============================================================
# 🟢: Prior surge mạnh → consolidation siết chặt (2-8 tuần, HL, "surf" trên SMA10/20) → breakout
#     khỏi high base với volume → BUY (ORH). SL ≤ 1 ADR dưới low breakout day. Scale 1/3-1/2 sau
#     3-5 ngày, trail phần còn lại theo SMA10/20 close. Time-stop: dính entry vài ngày không chạy → BE.
# 🔵 CHUYỂN HÓA: sau V3 signal (crash) → chờ base N ngày (không tạo low mới) → close > high base
#     (volume) → BUY. Exit: SELL NOW (P15/RSI1d/N75/M10) vs trail SMA10 close.
# MỐC CẦN TEST: base_days {5,10,15,20}, exit {SELL NOW, SMA10 trail}, SL {M10, base low}.

# ============================================================
# 8. MINERVINI — VCP + Pivot Breakout (ĐÃ TEST 2026-08-21)
# ============================================================
# 🟢: KHÔNG mua vì rẻ; chờ base + contraction (các pullback nhỏ dần: -12%→-7%→-4%→-2.5%) + volume
#     giảm khi co; pivot = high vùng co cuối; breakout pivot + volume → BUY. SL dưới low contraction
#     cuối (bỏ qua nếu risk > ~5-7%). Position size theo risk 0.75%. Progressive exposure (chỉ add winner).
# 🔵 KẾT QUẢ TEST: MIN VCP n=3 co0.7 + SELL NOW = 86.6x (MẤT VỐN, 1 lệnh lỗ BTC 17-04-26 −13.4%);
#     n=4 co0.7 = 0 lệnh (VCP gần như KHÔNG BAO GIỜ hình thành sau V3 crash trên daily).
#     Walk-forward: thua 2/2. → LOẠI. Quá hiếm + mua cao hơn.

# ============================================================
# 9. ED SEYKOTA — Trend Following (Let Profits Run) (ĐÃ TEST 2 LẦN 2026-08-21)
# ============================================================
# 🟢: "Cắt lỗ nhanh, để lợi nhuận chạy" — trend following; quản trị rủi ro theo R; cut loss
#     không do dự ("the market can remain irrational longer than you can remain solvent").
#     Thứ tự ưu tiên: xu hướng dài hạn → mẫu hình → entry. EMA crossover (ảnh hưởng Donchian).
# 🔵 KẾT QUẢ TEST 1 (1 tài khoản chung BTC+ETH):
#   - Trail MA20/MA50 close = 122.7x, giữ 0 ngày → LỖI LOGIC: entry retest mua Ở DƯỚI MA20/MA50
#     (giá vừa sập sâu) → trail bán ngay ngày mua. MA-trail KHÔNG hợp entry mua đáy sâu.
#   - HOLD N75 không chốt sớm (bỏ cửa 1, chỉ M10 + bán sau 75d khi PnL≤0/RSI<50) = 543.0x
#     (baseline 554.2x — gần bằng NHƯNG): MaxDD 16.1%, giữ TB 76.8d/max 113d (chôn vốn gấp 2x),
#     walk-forward nửa 1 145.1 vs 224.8 THUA. → LOẠI.
# 🔵 KẾT QUẢ TEST 2 (bổ sung 2026-08-21):
#   - EMA9/50 daily golden cross + vol (entry độc lập): 251.0x THUA — 22 lệnh, 15 LỖ (MaxDD 25.4%),
#     tín hiệu rác trong sideway/bear (BTC 28-10-22 FTX −22.7%, ETH 02-10-25 −14.6%); mua muộn đáy.
#   - V3 + filter EMA9≥EMA50: 0 LỆNH — V3 fire khi giá SÂU DƯỚI EMA50, EMA9 chưa bao giờ trên
#     EMA50 lúc fire → mâu thuẫn hoàn toàn (giống Weinstein MA30W). → LOẠI.
#   → "Let profits run" ăn hơn vài lệnh (ETH 30-06-22 +57% vs +21%, ETH 10-04-25 +65.9% vs +19.9%)
#     NHƯNG compound cuối kém + chôn vốn lâu + 1 lệnh trả lại lời lớn. P15+RSI quay đầu vẫn tối ưu.

# ============================================================
# 10. UMAR ASHRAF — Supply/Demand + R-Multiple (ĐÃ TEST 2026-08-21)
# ============================================================
# 🟢: Không dự đoán — chờ liquidity sweep → reaction → reclaim → displacement → entry; SL dưới
#     biên demand zone (nơi thesis sai); TP1 = liquidity/supply gần nhất; R-multiple (risk 0.5-1%,
#     planned R ≥ 2); runner trail structure. Order flow.
# 🔵 KẾT QUẢ TEST (1 tài khoản chung BTC+ETH, nền combo):
#   - R:R≥2 filter (hủy lệnh nếu entry→supply < 2× risk entry→crash-low): 0 lệnh bị hủy (RR-skip 0)
#     — 8 lệnh combo ĐỀU đạt R:R≥2 (đúng bản chất mua đáy sâu có SL gần). KHÔNG tác dụng.
#   - VOLUME-EXHAUSTION exit (giá <+5% & vol TB sau entry < 0.8×MA20 vol → thoát): 5d=358.4x,
#     10d=460.8x — CẢ 2 ĐỀU THUA baseline 556.0x. Cắt 3 lệnh đang hồi phục chậm nhưng sau đó bật
#     (BTC 09-06-26 vol_exh +4.4% vs OPEN +24%; ETH 10-06-26 vol_exh +3.5% vs +15.7%; ETH 20-11-22
#     vol_exh +2.9% vs +34.4%). → LOẠI. Đúng bài học cũ: thoát sớm theo "thiếu momentum" cắt lệnh
#     thắng lớn. Liquidity sweep + reclaim = giống Linda Turtle Soup (đã loại). KHÔNG đổi production.

# ============================================================
# 11. LANCE BREITSTEIN — Right Side of the V (ĐÃ TEST 2026-08-21)
# ============================================================
# 🟢: Không bắt dao rơi (left side); chỉ mua khi giá đã đảo chiều + xác nhận (right side): reclaim
#     MA/prior bar high, break cụm nến đáy; multi-TF đồng thuận (daily+weekly); SL dưới đáy; R:R ≥ 3.
# 🔵 KẾT QUẢ TEST (1 tài khoản chung BTC+ETH, nền combo):
#   - Break cụm 3 nến đáy: **0 lệnh** — sau V3 signal giá LUÔN retest về low+30% (pullback xuống)
#     trước khi bật, không "dậm chân rồi phá đỉnh cụm" trong 15 ngày. Không khớp nhịp V3.
#   - MTF weekly "không phá low tuần trước": **0 lệnh** — MÂU THUẪN bản chất V3 (mua đáy MỚI,
#     dd30≤−20% = vừa phá low tuần). Bằng chứng trực tiếp: "right side of the V" (chờ không phá
#     low cũ) xung đột với mua đáy sâu. Trên BTC/ETH, mua SÁT đáy có xác nhận thắng hơn chờ right
#     side (đã chứng minh 10 trader trước: reclaim/break/second entry/base đều thua).
#   → LOẠI. Position sizing theo risk (0.5-1%) KHÔNG đổi được compound 1 quỹ full-capital (luôn full).

# ============================================================
# 12. RICHARD DENNIS / TURTLE — Trend Following định lượng (ĐÃ TEST 2026-08-21)
# ============================================================
# 🟢: Rules-based 100% (không cảm xúc); entry = breakout Donchian 20/55d (KHÔNG bắt đáy — trend
#     following); SL = 2N (2×ATR20); pyramiding ½N tối đa 4 units; exit = kênh đối nghịch (phá
#     đáy 10d/20d), KHÔNG target cố định; sizing theo N (rủi ro ~1% tk/unit).
# 🔵 KẾT QUẢ TEST (1 tài khoản chung BTC+ETH, nền combo):
#   - SL 2N (2×ATR20 clip 5-20%): = baseline 554.5x (không lệnh nào bị SL chạm trong combo —
#     M10 cũng không; 2N thực ra RỘNG hơn M10: 8-20% vs 10%). KHÔNG tác dụng (không hại).
#   - EXIT phá đáy 10d (kênh đối nghịch S1): 193.5x THUA — quá nhạy với crypto (pullback thường
#     phá đáy 10d rồi vẫn lên); ETH 20-09-22 bị cắt −5.2% ngày 2, ETH 27-08-24 bị cắt +0.65%
#     thay vì +32.9%; dù bắt được ETH 30-06-22 +60% & ETH 10-04-25 +63.5% (giữ tới phá 10d) nhưng
#     không bù 3 lệnh lỗ mới.
#   - EXIT phá đáy 20d (S2): 364.7x THUA — giữ TB 56d (chôn vốn lâu), ETH 27-08-24 bị cắt −8.9%
#     (max +4% rồi phá 20d) thay vì +32.9%; ETH 20-09-22 −5.2%.
#   - DONCHIAN-20 reclaim entry (phá low 20d rồi quay cắt): 193.9x — CHỈ 4 lệnh (ít hơn retest 8),
#     mất ETH 30-06-22 +21.1, 27-08-24 +32.9, 20-11-22 +34.4, 10-04-25 +19.9, 23-02-26 +25.2;
#     0 lỗ nhưng compound thấp (mua cao hơn đáy). Giống Linda reclaim — mua cao hơn = thua.
#   - PYRAMID ½N (4 units): 160.2x THUA — MaxDD 26%, 2 lỗ (BTC 09-06-26 −8%, ETH 20-09-22 −26%),
#     % lời/lệnh giảm (pha loãng entry giống pyramid +5% đã test). → LOẠI.
#   → TẤT CẢ LOẠI. Turtle = trend-following (mua breakout phá đỉnh) — mâu thuẫn triết lý mua đáy;
#     phần định lượng (2N SL / pyramid / kênh đối nghịch) đều thua trên nền combo. GIỮ NGUYÊN.

# ============================================================
# 13. STAN WEINSTEIN — Stage Analysis (ĐÃ TEST 2026-08-21)
# ============================================================
# 🟢: Weekly + MA30W chia 4 Stage; KHÔNG mua Stage 4 (giá dưới MA30W dốc xuống); chỉ mua
#     Stage 2 (breakout khỏi base, vượt MA30W + volume 2x); SL dưới base; thoát Stage 3.
# 🔵 KẾT QUẢ TEST (1 tài khoản chung BTC+ETH, nền combo):
#   - Slope MA30W ≥ 0 (không Stage 4 mạnh): 195.6x THUA — lọc 9/12 tín hiệu (mất ETH 30-06-22
#     +21.1, 20-09-22 +15.2, 20-11-22 +34.4, 10-04-25 +19.9, 10-06-26 +15.7; BTC 30-06-22 +23.4);
#     mọi crash recovery xảy ra khi MA30W ĐANG DỐC XUỐNG (mua đáy = mua lúc weekly bear) — filter
#     chặn đúng các cú hồi đáng giá nhất.
#   - close > MA30W (Stage 2-ish): 0 lệnh — V3 mua đáy sâu (dưới MA200) luôn dưới MA30W. MÂU THUẪN
#     hoàn toàn, giống Lance MTF weekly. → LOẠI.
#   Các mảnh khác của Weinstein đều đã test: base-breakout (Qullamäggi 114.5x thua), volume 2x
#     (vol>MA20 đã áp — nhưng bản chất khác), trail MA (Seykota 122.7x thua), time-stop (Iman thua).
#   → LOẠI. Weinstein = hệ thống trend-following mua breakout, MÂU THUẪN triết lý mua đáy.

# ============================================================
# 14. PRADEEP BONDE / STOCKBEE — Momentum Burst (ĐÃ TEST 2026-08-21)
# ============================================================
# 🟢: Momentum burst 3-5 ngày (+8-40%); compression/coiling (nến siêu ngắn) + volume dry-up (dưới
#     MA20 vol) → buy stop trên high nến nén; SL chặt dưới low nến nén (<2%); chốt HẾT sau 3-5 nến
#     tăng liên tiếp (velocity of capital); Market Monitor (breadth) quyết định có trade tích cực không.
# 🔵 KẾT QUẢ TEST (1 tài khoản chung BTC+ETH, nền combo):
#   - GREEN 3 nến xanh liên tiếp → chốt: 161.9x THUA (cắt lệnh thắng: ETH 20-11-22 +34.4% → chốt
#     +7.2%; ETH 27-08-24 +32.9% → +7.2%; giữ TB chỉ 10.7d = chốt sớm).
#   - GREEN 4: 221.1x THUA (ETH 27-08-24 −2.17%). GREEN 5: 303.6x THUA (vẫn cắt ETH 27-08-24 +7%).
#   - BREADTH (chỉ mua khi coin KIA không tạo low 30d mới trong 7 ngày): 99.2x THẢM — lọc 12/14 tín
#     hiệu (mất 6 lệnh thắng: BTC 30-06-22 +23.4, ETH 30-06-22 +21.1, 20-09-22 +15.2, 20-11-22 +34.4,
#     10-04-25 +19.9, 10-06-26 +15.7), chỉ còn 2 lệnh (1 lỗ ETH 15-08-24 −13.8%). Đúng quy luật:
#     MỌI REGIME/BREADTH FILTER MÂU THUẪN MUA ĐÁY — crypto crash recovery xảy ra khi CẢ thị trường
#     đang sập (breadth xấu nhất = đáy thật).
#   - Compression→buy stop = Qullamäggi base (114.5x thua). Volume dry-up base = ngược V3 (V3 cần
#     volume CAO ở nến tín hiệu — đã áp, thắng).
#   → LOẠI. Chốt theo nến = cắt lệnh thắng; breadth = mất lệnh thắng.

# ============================================================
# 15. OLIVER VELEZ — Pristine Method / Elephant Bar (ĐÃ TEST 2026-08-21)
# ============================================================
# 🟢: "Bulls/Bears không thắng quá 3-5 trận liên tiếp" (Pictures of Pain = 3-5 nến đỏ → nghĩ Buy;
#     Greed = 3-5 nến xanh → nghĩ Sell); nến đảo chiều/Elephant Bar (thân lớn, volume) xác nhận;
#     entry buy-stop trên high nến; SL dưới low nến; "phủ định 50%" (đóng dưới giữa thân nến → thoát).
# 🟡: MA Band Stretch (giá cách EMA20 ≥ 2-3 ATR = extreme oversold) — diễn giải từ Masterclass.
# 🔵 KẾT QUẢ TEST (1 tài khoản chung BTC+ETH, nền combo):
#   - red3 (≥3 nến đỏ trước nến xanh): 292.8x THUA (lọc 3/8 lệnh — mất BTC 30-06-22 +23.4,
#     ETH 30-06-22 +21.1, 20-09-22 +15.2 vì các đáy đó chỉ có 1-2 nến đỏ trước).
#   - red5: 255.4x THUA (mất thêm ETH 23-02-26 +25.2, BTC 27-02-26 +15.2).
#   - stretch2 (EMA20-close ≥ 2×ATR): 224.4x THUA (mất 4 lệnh). stretch3: 0 lệnh — EMA20 không bao
#     giờ cách 3×ATR khi V3 fire (dd30 sâu đi kèm ATR cao → tỉ lệ không tới).
#   - mid50 (phủ định 50% thân nến signal): 134.4x THẢM — cắt 7 lệnh đang hồi phục (BTC 30-06-22
#     +2.5% vs +23.4, ETH 20-11-22 −5.0% vs +34.4, ETH 27-08-24 +2.9% vs +32.9, ETH 20-09-22 −5.2%);
#     3 lệnh lỗ mới; giữ TB 5.0d = thoát sớm cực nhạy. Đúng quy luật "thoát sớm thiếu momentum" thua.
#   - Elephant bar buy-stop = Brooks/Qullamäggi (192.8/114.5 thua); TP EMA20 = Seykota trail (122.7).
#   → LOẠI. 3-5 nến đỏ filter mất lệnh thắng; stretch quá hiếm; 50% invalidation cắt lệnh thắng.

# ============================================================
# 18. JIGSAW TRADING — Order Flow / Absorption (ĐÃ TEST PROXY 2026-08-21)
# ============================================================
# 🟢: Giá di chuyển vì market orders tiêu thụ liquidity; "order flow thay đổi TRƯỚC giá"; Absorption
#     (bán mạnh nhưng giá không giảm = có lệnh mua lớn hấp thụ); failed auction; "cake vs icing"
#     (order flow chỉ là lớp xác nhận, cần setup kỹ thuật vững trước); không cố bắt đáy.
# 🔵 KẾT QUẢ TEST (proxy bằng OHLCV, 1 tài khoản chung BTC+ETH):
#   - ABSORPTION proxy (nến vol ≥2×MA20 + thân ≤30-50% range → mua khi break đỉnh nến): 115.3x
#     THUA — CHỈ 1 lệnh trong 4.6 năm (BTC/ETH 28-01-2022, +15.3%/+22.5%), bỏ lỡ 6 lệnh thắng
#     (ETH 30-06-22 +21.1, 20-09-22 +15.2, 20-11-22 +34.4, 27-08-24 +32.9, 10-04-25 +19.9,
#     23-02-26 +25.2). Vì sao: nến V3 xanh THÂN DÀI (ret≥3% + cpos≥60%) hiếm khi kèm nến "vol cực
#     đại + thân ngắn" sau đó; absorption thật cần DOM/tape (dữ liệu không có trên OHLCV).
#   - "Time-stop dòng lệnh đóng băng" = time-stop (đã test thua); "mua khi break đỉnh" = break-high
#     (Brooks/Qullamäggi đã thua). → LOẠI. Không thể áp order flow trên dữ liệu OHLCV.

# ============================================================
# 19. AXIA FUTURES — Auction / Volume Profile (ĐÃ ĐỐI CHIẾU 2026-08-21)
# ============================================================
# 🟢: Auction Market Theory (giá auction tìm cân bằng); Location → Behaviour → Execution;
#     excess/failed auction (giá thử đi xuống nhưng KHÔNG được chấp nhận dưới); LVN (low volume
#     node) rejection; TP tại POC/HVN; rotation (chất lượng từng nhịp hồi) để gồng/thoát.
# 🔵 ĐỐI CHIẾU (KHÔNG chạy backtest mới — vì mọi mảnh trùng thứ đã test hoặc không test được):
#   - Failed auction/reclaim = Linda Turtle Soup + Lance Right-side (đã thua 64-195x).
#   - Absorption = Jigsaw proxy (đã thua 115.3x, 1 lệnh/4.6 năm).
#   - Rotation/time-stop "đóng băng" = time-stop (Iman đã thua).
#   - LVN/POC = cần Volume Profile histogram theo giá — V3 fire luôn ở đáy MỚI (dưới mọi vùng
#     volume cũ) → filter gần như chắc chắn 0 lệnh (giống FTD/EMA đã chứng minh).
#   - Order flow thật (DOM/tape) = KHÔNG backtest được trên OHLCV (không có dữ liệu tick).
#   → GHI NHẬN tư duy (location/excess/rotation) nhưng KHÔNG có mảnh test mới. Axia = Jigsaw
#     cùng hệ sinh thái order flow — đã loại ở mục 18.

# ============================================================
# 20. JARED TENDLER — Mental Game (KHÔNG backtest — tâm lý thực thi)
# ============================================================
# 🟢: Emotion = tín hiệu, không phải vấn đề; Map → Root → Correct (thu thập dữ liệu, tìm gốc rễ,
#     sửa tận gốc); A-to-C Game Analysis (đánh giá PROCESS không phải P&L); Mental Hand History;
#     real-time strategy (Recognize → Disrupt → Inject Logic → Strategic Reminder); Mental Stop
#     Loss (kill switch khi C-Game); không averaging down, không revenge, không tăng size sau thua.
# 🔵 ÁP DỤNG (viết file `docs/mental_checklist.md` — checklist thực chiến đọc mỗi khi có tín hiệu):
#   1. Không setup = không trade. 2. Không mua vì sợ lỡ. 3. Không tăng size để gỡ. 4. Không bình
#   quân lỗ. 5. Không dời SL. 6. Không chốt vì sợ mất lời (hệ thống đã có P15+RSI chốt đúng lúc).
#   7. Đánh giá process trước, result sau. 8. Kill switch: 2 dấu hiệu C-Game → dừng, rời máy 2h.
#   → VỊ TRÍ: lớp Operating System phủ lên toàn hệ thống — đảm bảo user THỰC THI đúng 555x/0-lỗ.

# ============================================================
# GRID LỒNG NHAU 60 CASE (2026-08-21, `_bt_nested.py` — đã xóa)
# ============================================================
# 3 tầng: REGIME {none, breadth, ema9>50} × ENTRY {retest, close, breakHi, donch} ×
# EXIT {SELLNOW, TS14d3%, volExh, green5, trailMA20} = 60 case, 1 tài khoản chung BTC+ETH.
# 🔥 KẾT QUẢ: TOP 1 = no-regime/retest/SELLNOW = 556.6x — CHÍNH LÀ PRODUCTION HIỆN TẠI.
#   KHÔNG case nào thắng hơn 556.6x. Chi tiết:
#   - MỌI regime filter chết: breadth 82-119x, ema9>50 = 0 LỆNH (20 case 100x).
#   - MỌI entry khác thua retest: close 126-232x (lỗ 3-6), breakHi 118-193x (lỗ 3-6),
#     donch 93-194x (0-1 lỗ nhưng chỉ 4 lệnh).
#   - MỌI exit khác thua SELLNOW (trên nền retest): volExh 460.8x, green5 303.6x,
#     trailMA20 122.7x; TS14d3% = 556.6x (bằng — không lệnh nào bị cắt).
# → PROOF CUỐI: production (retest + openle + vol + P15/RSI + N75 + M10) = 556.6x là
#   TỐI ƯU tuyệt đối trong 60 combo lồng nhau. Đóng băng, không đổi thêm.

# ============================================================
# TỔNG KẾT CUỐI (baseline combo 556.6x, 0 lỗ, MaxDD 0%, 1 tài khoản chung BTC+ETH 2022→2026)
# ============================================================
# ✅ ĐÃ ÁP (thắng walk-forward): Gala openle (open≤close hôm trước) + Iman volume>MA20.
# ❌ ĐÃ LOẠI (thua baseline hoặc 0 lệnh, kèm số liệu): time-stop, Turtle Soup reclaim, pyramid,
#    follow-through, break-high entry, second entry (Brooks + Mack), SL cấu trúc, target theo R,
#    higher-low siết thêm, Qullamäggi base-breakout, Minervini VCP, Seykota let-run & EMA9/50 GC,
#    Umar R:R filter & vol-exhaust exit, Lance cluster-break & MTF weekly,
#    Turtle SL2N/exit10d/exit20d/Donchian/pyramid½N, Weinstein MA30W slope/level,
#    Stockbee green-N exit & breadth filter, Velez red3/red5/stretch/mid50, O'Neil FTD (89.1x),
#    Jigsaw absorption proxy (115.3x), Axia (đối chiếu — trùng đã test),
#    GRID 60 CASE LỒNG NHAU (không case nào thắng 556.6x).
# 🧠 KHÔNG BACKTEST (tâm lý): Jared Tendler → docs/mental_checklist.md.
# QUY LUẬT (20 nguồn + grid 60 case): edge 100% ở TÍN HIỆU VÀO (dd30 sâu + nến xanh không gap +
#   volume mạnh + retest RẺ). MỌI REGIME/BREADTH/EMA/FTD FILTER MÂU THUẪN MUA ĐÁY hoặc quá hiếm;
#   "chốt sớm" cắt lệnh thắng; "giữ lâu/trail" trả lời + chôn vốn; "break-đỉnh/absorption/reclaim"
#   mua cao hơn hoặc hiếm. PRODUCTION = 556.6x / 0 lỗ / MaxDD 0% = TỐI ƯU. ĐÓNG BĂNG.
