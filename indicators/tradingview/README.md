# TradingView Script Collection

Bộ sưu tập source code Pine Script từ TradingView (tải ngày 2026-08-27).

## Kết quả (1687 file, ~18 MB)

| Thư mục | Danh mục | Số file | Nguồn |
|---|---|---|---|
| `output/editors_picks/` | Editors' picks | 723 | `https://www.tradingview.com/scripts/editors-picks/` (phân trang HTML) |
| `output/top/` | TOP | 51 | `https://www.tradingview.com/scripts/top/` (phân trang HTML) |
| `output/trending/` | Trending | 913 | API `https://www.tradingview.com/api/v1/scripts/?sort=trending` |

## Cơ chế hoạt động

1. **Danh sách script**: từ trang danh mục (SSR HTML, phân trang `page-2/`, `page-3/`...) hoặc từ API `/api/v1/scripts/?sort=...`.
2. **Script ID**: mỗi script có `script_id_part` dạng `PUB;{hash}` (public) hoặc `USER;{hash}` (cần quyền).
   - Lấy từ JSON nhúng trong trang script: `"script":{"id":...,"script_id_part":"PUB;...","has_access":true}`
   - Hoặc trực tiếp từ API list.
3. **Source code**: gọi
   `https://pine-facade.tradingview.com/pine-facade/get/{URL-encoded script_id_part}/1?no_4xx=true`
   → JSON `{"source": "...Pine Script..."}`.
   - Script public (`PUB;...`) tải được **không cần đăng nhập**.
   - Script invite-only hoặc `USER;...` không có quyền → ghi vào `metadata.json` với trạng thái `no_access`/`source_error`.

## Cấu trúc

```
tv_collector/
├── scraper.py              # v1: Editors' picks + Top (HTML pagination)
├── scraper_v2_trending.py  # v2: Trending (API sort=trending)
└── output/
    ├── editors_picks/*.pine
    ├── top/*.pine
    ├── trending/*.pine
    ├── metadata.json       # trạng thái từng script (id, url, script_id_part, status, file)
    └── log.txt             # nhật ký chạy
```

## Chạy lại / tiếp tục

Các scraper tự **tiếp tục** từ `metadata.json` — script đã tải (status=ok) sẽ bị bỏ qua.
Chạy lại để bổ sung danh mục còn thiếu hoặc cập nhật:

```powershell
python e:\crypto\tv_collector\scraper.py               # editors_picks + top
python e:\crypto\tv_collector\scraper_v2_trending.py   # trending (API)
```

## Ghi chú

- Tôn trọng bản quyền: source là của tác giả gốc (license ghi trong từng file, thường CC BY-NC-SA 4.0). Chỉ dùng để học tập/nghiên cứu cá nhân.
- Không chạy song song 2 scraper (cùng ghi `metadata.json`).
- Danh mục "Trending" trên web (`/scripts/trending/`) redirect về Editors' picks, nên dùng API `sort=trending` để lấy danh sách trending thực sự.
- Một số script không tải được (ghi trong `metadata.json` với trạng thái `source_error`):
  - `User is not allowed to see source code of pine` — script **invite-only** (tác giả giới hạn quyền, VD: các bộ Gunbot Tuners, Gambit Trading Suite...). Không thể lấy nếu không có lời mời từ tác giả.
  - `Script is not found` — đã xử lý bằng cách dùng version `-1` + header Referer/Origin/Sec-Fetch (xem bên dưới).

## Mẹo kỹ thuật quan trọng (đã debug)

1. **Pine-facade API**: `https://pine-facade.tradingview.com/pine-facade/get/{script_id_part}/-1?no_4xx=true`
   - Dùng version **`-1`** (không phải `1`) — version `1` thất bại với script cũ (ID dạng `PUB;175`).
   - PHẢI kèm headers giống trình duyệt: `Referer: https://www.tradingview.com/`, `Origin`, `Sec-Fetch-Site/Mode/Dest`. Thiếu các header này → server trả `Script is not found` dù script vẫn public.
2. **Script ID cũ vs mới**: script cũ có `script_id_part` dạng `PUB;175` (số ngắn), script mới dạng `PUB;c7d751cf...` (hash 32 ký tự). Cả hai đều lấy được source với cách trên.
3. **Trang script chứa JSON**: `"script":{"id":...,"script_id_part":"PUB;...","has_access":true}` — có thể trích trực tiếp từ HTML để tránh fetch thừa.
