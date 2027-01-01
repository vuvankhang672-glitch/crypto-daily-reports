# Crypto Daily Reports

Repo cong khai chứa báo cáo crypto hằng ngày và evidence JSON có thể kiểm tra lại.

## Raw Links

- GitHub Pages (bảng HTML tĩnh, toàn bộ dữ liệu): https://vuvankhang672-glitch.github.io/crypto-daily-reports/
- HTML trên GitHub: https://github.com/vuvankhang672-glitch/crypto-daily-reports/blob/main/index.html
- CSV qua GitHub: https://github.com/vuvankhang672-glitch/crypto-daily-reports/blob/main/chuoi_ngay.csv
- CSV raw: https://raw.githubusercontent.com/vuvankhang672-glitch/crypto-daily-reports/main/chuoi_ngay.csv
- Lịch sử dòng tiền ETF BTC/ETH từ phiên đầu tiên có dữ liệu: https://github.com/vuvankhang672-glitch/crypto-daily-reports/blob/main/etf_flows_history.csv
- ETF flows raw: https://raw.githubusercontent.com/vuvankhang672-glitch/crypto-daily-reports/main/etf_flows_history.csv
- [Lịch sử giá Binance đã đóng](https://raw.githubusercontent.com/vuvankhang672-glitch/crypto-daily-reports/main/gia_lich_su.csv)
- JSON index qua GitHub: https://github.com/vuvankhang672-glitch/crypto-daily-reports/blob/main/index.json
- JSON index raw: https://raw.githubusercontent.com/vuvankhang672-glitch/crypto-daily-reports/main/index.json
- [Bản mới nhất](https://raw.githubusercontent.com/vuvankhang672-glitch/crypto-daily-reports/main/latest.json)
- Báo cáo ngày D: `https://raw.githubusercontent.com/vuvankhang672-glitch/crypto-daily-reports/main/YYYY-MM-DD.report.md`
- Evidence ngày D: `https://raw.githubusercontent.com/vuvankhang672-glitch/crypto-daily-reports/main/YYYY-MM-DD.evidence.json`

Thay `YYYY-MM-DD` bằng ngày cần đọc.

Các ngày thiếu report/evidence là `2026-11-03`, `2026-11-04`, `2026-11-30`, `2026-12-13`; không tạo report/evidence bù. Một dòng CSV nến D có thể vẫn được lấy từ report D+1 hoặc backfill OHLC đã audit, theo quy tắc của `nguon_ohlc`.

## Thứ Tự Đọc Cho AI

1. Đọc `chuoi_ngay.csv` để có chuỗi số liệu của toàn bộ các ngày.
2. Đọc `index.json` để biết ngày nào có báo cáo/evidence.
3. Chỉ mở `YYYY-MM-DD.report.md` và `YYYY-MM-DD.evidence.json` cho ngày cần phân tích chi tiết hoặc kiểm chứng.

Không đọc từng report trước khi đọc CSV.

## Cột CSV

| Cột | Đơn vị và quy tắc |
|---|---|
| `ngay_nen` | Ngày UTC mở nến, định dạng `YYYY-MM-DD`; không phải ngày đóng nến. |
| `btc_close`, `btc_high`, `btc_low`, `eth_close`, `eth_low` | USD, chỉ từ nến Binance spot đã đóng. |
| `btc_rsi14` | RSI 14 trên nến đã đóng, trong khoảng 0-100. |
| `btc_volume_usd`, `eth_volume_usd` | Quote volume USD của nến ngày đã đóng tương ứng. |
| `*_volume_avg20_prior_closed_usd` | Trung bình quote volume của 20 nến ngày đã đóng ngay trước nến tương ứng; trống nếu chưa đủ 20 nến trước. |
| `*_volume_ratio20_pct` | Volume nến đã đóng / trung bình 20 nến đóng trước × 100. |
| `*_volume_depleted_50pct` | `True` khi tỷ lệ volume ≤50%, `False` khi >50%, trống nếu thiếu baseline. Đây là phép đo volume tương đối, không phải tín hiệu mua/bán. |
| `eth_etf_date`, `eth_etf_daily`, `eth_etf_5d`, `eth_etf_10d`, `eth_etf_20d` | Farside U.S. spot ETH ETF, USD millions; rolling chỉ cộng các phiên `FULL`, chỉ ghi tại ngày nến có phiên ETH ETF cùng ngày. |
| `eth_etf_status`, `eth_etf_source`, `eth_etf_crosscheck` | `FULL`, `PARTIAL`, hoặc `NO_SESSION`; nguồn Farside và trạng thái cross-check. Phiên `PARTIAL` giữ status nhưng số daily/window để trống. |
| `btc_cvd_fut_24h_usd`, `eth_cvd_fut_24h_usd` | Binance USD-M 1h klines; quote taker buy − quote taker sell trên 24 nến giờ đã đóng gần nhất. |
| `btc_cvd_spot_24h_usd` | Binance spot 1h klines; quote taker buy − quote taker sell trên 24 nến giờ đã đóng gần nhất. |
| `btc_liq_long_usd`, `btc_liq_short_usd`, `nguon_liq` | Long/short BTC-only từ cùng một Liqwall snapshot, chỉ khi timestamp ≤48h; không cộng provider. Nếu thiếu/stale: số trống và `nguon_liq=trong`. |
| `funding_8h_pct` | Binance USD-M funding settlement cuối cùng trong ngày nến UTC tương ứng, đơn vị %. Không thay thế `funding_7d_pct_8h`. |
| `oi_change_24h_pct` | Binance USD-M `openInterestHist`, thay đổi OI quantity (BTC) giữa hai observation daily gần nhất. |
| `etf_ngay_phien`, `etf_ngay`, `etf_5d`, `etf_10d`, `etf_20d` | Ngày phiên và net flow Farside BTC ETF, triệu USD. Nếu ngày D không có phiên ETF cùng ngày thì cả 5 cột trống; không lặp phiên trước và không ghi 0. |
| `etf_trang_thai` | Suy ra hậu kiểm từ evidence nguồn của chính dòng và evidence xuất hiện sau đó: `du_quy`, `thieu_quy`, `thieu_quy_cap_nhat_sau`, `so_duoc_sua_sau`, `khong_co_phien_cung_ngay`, hoặc `khong_ro`. `so_duoc_sua_sau` chỉ khi Total hoặc một quỹ đổi quá 1M USD; đổi nhãn/cấu trúc và 0 so với ô trống không tính. |
| `stablecoin_7d_pct` | Phần trăm thay đổi 7 ngày, được phép âm. |
| `mvrv`, `mvrv_ngay` | Ratio MVRV và ngày quan sát thực; `mvrv_ngay` có thể cũ hơn `ngay_nen`. |
| `sth_sopr`, `sth_sopr_ngay` | Ratio STH-SOPR và ngày quan sát thực. |
| `realized_price` | USD = `realized_cap / circulating_supply`; trống nếu evidence thiếu một thành phần. |
| `sth_realized_price` | USD theo quan sát thực của provider STH. |
| `funding_7d_pct_8h` | Trung bình funding 7 ngày, %/8h; không annualize và được phép âm. |
| `oi_btc` | BTC từ Binance USD-M, không phải USD notional. |
| `us10y_pct`, `us10y_ngay` | Phần trăm và ngày quan sát thực từ `as_of_utc`/`us10y_asof`; không có ngày thì để trống, không điền `ngay_nen`. |
| `dxy`, `dxy_ngay` | Điểm và ngày quan sát thực từ `as_of_utc`/`dxy_asof`; không có ngày thì để trống, không điền `ngay_nen`. |
| `nguon_ohlc` | `evidence` (32 dòng từ báo cáo gốc), `binance_api` (19 dòng backfill OHLC lịch sử theo quyết định đã duyệt), hoặc `trong` nếu backfill thất bại; hiện không có dòng `trong`. |

## Quy Tắc Dữ Liệu

- Dòng `ngay_nen = D` lấy chỉ số từ báo cáo đầu tiên chứa nến D đã đóng, thường là báo cáo D+1. Không lấy công bố muộn hơn để điền ngược.
- Không nhìn trước dữ liệu tương lai.
- Thiếu dữ liệu để trống hoàn toàn: không ghi `N/A`, `null`, `0`, hoặc `-`.
- Không chép số ngày trước cho ngày thiếu.
- Số âm hợp lệ ở `etf_*`, `stablecoin_7d_pct`, và `funding_7d_pct_8h`.
- Các ngày ETF lệch giữ nguyên số trong evidence nguồn: `2026-11-12`, `2026-11-16`, `2026-11-20` có `so_duoc_sua_sau` vì snapshot về sau đổi số IBIT quá 1M USD; `2026-12-14`, `2026-12-15`, `2026-12-16` có `thieu_quy_cap_nhat_sau` vì evidence nguồn ghi thiếu ARKB và evidence sau đã có ô tương ứng. Đây là trạng thái audit, không sửa ngầm số lịch sử.
- `etf_trang_thai` là hậu kiểm, dùng công bố xuất hiện sau evidence nguồn. Nó không được dùng làm tín hiệu backtest, không được đưa vào feature, và không được dùng để thay thế số ETF lịch sử trong các cột `etf_*`.
- Trong `index.json` và `latest.json`, `report_git_blob_sha1` và `evidence_git_blob_sha1` là Git blob SHA-1 do GitHub API trả về, không phải SHA-256. Các SHA-256 thật của file được ghi riêng trong `github_publish` của evidence khi publish thành công.

## Giới Hạn Khi Phân Tích

- ETF trống ở cuối tuần/ngày lễ. Muốn biết ETF gần nhất, đọc dòng có phiên gần nhất trước đó.
- MVRV/SOPR có ngày quan sát riêng qua `mvrv_ngay` và `sth_sopr_ngay`; các ngày này có thể cũ hơn `ngay_nen` vài ngày.
- `realized_price`, `mvrv`, và `mvrv_ngay` trống ở các dòng trước `2026-12-14` vì evidence không có `realized_cap`/`circulating_supply`; không suy diễn hoặc lấp bằng nguồn ngoài.
- Cuối tuần/ngày lễ, Yahoo có thể giữ phiên thị trường gần nhất; dùng `us10y_ngay` và `dxy_ngay` để biết ngày quan sát thực, không coi chúng là dữ liệu mới của `ngay_nen`.
- `us10y_pct`, `us10y_ngay`, `dxy`, và `dxy_ngay` trống ở các dòng trước `2026-11-13` vì evidence không có dữ liệu.
- Không dùng `mvrv` hoặc `realized_price` trước `2026-12-14` để kết luận xu hướng dài hạn: các trường này không có evidence trước mốc đó.

## Quy Tắc Cho AI Web

- Nếu không mở được file, phải nói rõ: "không truy cập được". Không dùng trí nhớ để thay dữ liệu.
- Khi trả lời, trích số từ CSV trước; chỉ mở report/evidence khi cần chi tiết hoặc kiểm chứng.
- Không tự bịa số, không nội suy, và không đổi dấu số ETF.

## Ví Dụ Raw URL: 2026-12-24

- https://raw.githubusercontent.com/vuvankhang672-glitch/crypto-daily-reports/main/chuoi_ngay.csv
- https://raw.githubusercontent.com/vuvankhang672-glitch/crypto-daily-reports/main/index.json
- https://raw.githubusercontent.com/vuvankhang672-glitch/crypto-daily-reports/main/2026-12-24.report.md
- https://raw.githubusercontent.com/vuvankhang672-glitch/crypto-daily-reports/main/2026-12-24.evidence.json
