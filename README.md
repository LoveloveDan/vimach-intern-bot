# 🤖 Bot Telegram săn tin Vi mạch bán dẫn

Bot tự động săn tin **Thực tập Vi mạch** (Digital Back-end & Analog/Mixed-Signal), **Khóa ngắn hạn / Workshop / Lab** và **Học bổng / Cao học bán dẫn**, lọc bằng Python + Gemini AI, tóm tắt tiếng Việt rồi gửi qua Telegram. Chạy **miễn phí** mỗi ngày lúc 7:00 sáng (giờ VN) bằng GitHub Actions.

## ✨ Luồng xử lý

```
RSS Google News / Web tĩnh ─► Lọc thô (ngày đăng, trùng lặp, blacklist, chủ đề)
   ─► Gemini (gom 5–8 bài/lần, chấm điểm 1–5, tóm tắt TV) ─► giữ tin ≥ 4 điểm
   ─► Telegram (tối đa 7 tin/bản tin) + lưu kho opportunities.md
```

| Nhóm | Lịch mặc định |
|---|---|
| 🔧 Thực tập Vi mạch | Hằng ngày |
| 🎓 Khóa học / Workshop / Lab | Hằng ngày |
| 🎖️ Học bổng & Cao học | Thứ 4 và Chủ nhật |

## 📁 Cấu trúc

```
├── main.py                  # Điều phối + CLI
├── config.yaml              # Nguồn tin, bộ lọc, lịch, model AI  ← sửa ở đây
├── src/
│   ├── fetcher.py           # Kéo RSS + web tĩnh (BeautifulSoup), chặn LinkedIn/Facebook
│   ├── filters.py           # Lọc ngày, trùng lặp, blacklist, chủ đề
│   ├── summarizer.py        # Gemini: batching, retry 429, JSON có cấu trúc
│   ├── notifier.py          # Định dạng HTML, tách tin > 4096 ký tự, gửi Telegram
│   ├── storage.py           # seen_links.json, state.json, opportunities.md
│   └── models.py
├── tests/                   # Unit test (pytest)
├── seen_links.json  state.json  opportunities.md
└── .github/workflows/daily_bot.yml
```

## 🚀 Cài đặt local

```bash
pip install -r requirements.txt
cp .env.example .env        # Windows: copy .env.example .env  → rồi điền key
```

- **GEMINI_API_KEY**: lấy miễn phí tại https://aistudio.google.com/apikey
- **TELEGRAM_BOT_TOKEN**: tạo bot với [@BotFather](https://t.me/BotFather) → `/newbot`
- **TELEGRAM_CHAT_ID**: nhắn 1 tin cho bot, mở `https://api.telegram.org/bot<TOKEN>/getUpdates` và lấy `chat.id`

## 🧪 Chạy thử

```bash
python main.py --dry-run --no-ai --force-all   # Test RSS + bộ lọc (không cần API key)
python main.py --dry-run                       # Chạy đủ luồng có AI, chỉ in ra terminal
python main.py --force-all                     # Chạy thật cả 3 nhóm (gửi Telegram, ghi file)
python main.py -v ...                          # Log chi tiết, xem bài nào bị chặn vì từ gì
python -m pytest -q                            # Unit test
```

`--dry-run` không gửi Telegram và không ghi đè `seen_links.json`, `state.json`, `opportunities.md`.

## ☁️ Triển khai GitHub Actions

1. Tạo repo GitHub (nên để **Private**) và push toàn bộ thư mục này lên.
2. Vào **Settings → Secrets and variables → Actions → New repository secret**, thêm:
   `GEMINI_API_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`.
3. Vào **Settings → Actions → General → Workflow permissions** chọn **Read and write permissions** (workflow đã khai báo `permissions: contents: write`).
4. Tab **Actions → Daily Vi mach Bot → Run workflow** để chạy tay (có ô tick *force_all*).

Bot tự chạy lúc `0 0 * * *` UTC = 7:00 sáng VN và tự commit các file dữ liệu nếu có thay đổi.

> GitHub tự tắt lịch chạy nếu repo không có hoạt động trong 60 ngày. Bot tự commit dữ liệu nên thường vẫn giữ được trạng thái hoạt động; nếu bị tắt thì chỉ cần bật lại trong tab Actions.

## ⚙️ Tùy biến `config.yaml`

**Thêm nguồn RSS Google News** (bot tự dựng link và tự thêm `when:<max_age_days>d`):
```yaml
- name: "Tên nguồn"
  google_news:
    query: '"physical design" intern Vietnam'
    lang: en          # en hoặc vi
```
**Hoặc link RSS bất kỳ:** `- name: "..."` + `url: "https://.../feed"`

> 💡 Google News RSS trả kết quả tốt nhất với truy vấn **ngắn** (2–4 cụm từ). Truy vấn quá dài/lồng nhiều `OR` thường trả về 0 bài.

**Thêm trang web tĩnh** (trang thông báo của trung tâm/lab):
```yaml
static_web:
  - name: "Thông báo Lab XYZ"
    enabled: true
    url: "https://example.edu.vn/thong-bao"
    item_selector: ".news-item"     # mỗi mục tin
    title_selector: "h3 a"
    link_selector: "a"
    date_selector: ".date"          # tùy chọn; hiểu dạng 2026-12-01 hoặc 01/12/2026
```
Trang lỗi/timeout sẽ được bỏ qua an toàn. LinkedIn/Facebook/Instagram bị chặn cứng trong code.

**Các tùy chọn khác:** `max_age_days`, `days` của từng nhóm, `blacklist`, `topic_keywords`, `gemini.model`, `gemini.batch_size`, `gemini.min_score`, `telegram.max_items_per_digest`.

### Lưu ý về blacklist
Khớp **nguyên từ**, không phân biệt hoa thường: `Lead` chặn "Physical Design Lead" nhưng không chặn "leading company". Từ `Spring` có thể chặn nhầm tin "Spring Internship" – xóa khỏi `blacklist.web_app_backend` nếu bạn muốn nhận các tin đó.

## 💓 Heartbeat
Ngày thường không có tin đạt chuẩn thì bot im lặng. Vào **Chủ nhật**, nếu 7 ngày qua chưa gửi tin nào, bot gửi 1 tin ngắn báo vẫn hoạt động (theo dõi qua `state.json`).

## 🧠 Model Gemini
Mặc định `gemini-4-hydrogen` (dòng `gemini-2.5-*` đã ngừng hỗ trợ). Có thể đổi trong `config.yaml` hoặc biến môi trường `GEMINI_MODEL`, ví dụ `gemini-3.5-flash-lite` để tiết kiệm quota free tier. Bot gom 5–8 bài/lần gọi, nghỉ giữa các batch và tự retry khi gặp 429; batch lỗi sẽ được thử lại ở lần chạy sau (không đánh dấu đã xem).
