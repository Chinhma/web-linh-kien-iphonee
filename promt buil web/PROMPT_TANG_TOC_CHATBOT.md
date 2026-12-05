# PROMPT: Tăng tốc iParts AI Assistant (Gemini gói FREE)

> Dành cho AI agent làm việc trên dự án iParts Store. Đọc hết trước khi sửa code.
> Trạng thái: **ĐÃ TRIỂN KHAI** (commit "perf(chatbot): ..."). File này ghi lại yêu cầu và thiết kế để bảo trì về sau.

## 1. Vấn đề

Chatbot trả lời chậm: câu đơn giản (giá, còn hàng) mất 10–60 giây, có câu rơi về chế độ "basic".
Đo trên web thật (05/12/2026): "chào shop" 2,9s; "pin ip 11 giá bao nhiêu" 7,6s; "man hinh ip13pm con hang ko" 10,3s;
câu so sánh 19,3s rồi chuyển chế độ basic; câu kiến thức tiếp theo chuyển basic ngay (hết hạn mức).

Nguyên nhân:
1. Mỗi câu hỏi gọi Gemini **2–4 lần** (lượt 1 bắt buộc gọi tool – mode ANY, lượt 2 viết câu trả lời,
   thêm 1–2 lượt nếu sai giá). Gói free giới hạn số request/phút → nhanh hết lượt (HTTP 429).
2. Gặp 429/timeout thì **thử lại cùng model**, timeout 20s × 2 lần → có thể treo 40s+ mỗi lượt.
3. Model mặc định suy nghĩ (thinking) nhiều, lịch sử 10 tin, gửi nhiều dữ liệu.

## 2. Yêu cầu bắt buộc

- **Chỉ dùng Gemini gói FREE**, không phát sinh chi phí.
- Vẫn dùng Gemini để trả lời tự nhiên, hiểu sai chính tả/viết tắt/câu ngoài lề.
- Giá, tồn kho, tương thích **luôn lấy từ database thật** (giữ nguyên lớp chống bịa giá `guard.unverified_prices`).
- Không phá API hiện tại của widget (`/api/chatbot/message/` trả cùng định dạng).
- Toàn bộ test cũ phải pass, thêm test cho hành vi mới.

## 3. Thiết kế đã làm

### 3.1. Tra DB trước, gọi Gemini 1 lần (`chatbot/services/assistant.py`)
- Hàm `prefetch_store_data()`: nếu câu hỏi cần dữ liệu cửa hàng (`guard.needs_store_data`) **và** đã biết dòng máy
  (từ câu hiện tại hoặc lịch sử) → backend gọi `search_products("<loại linh kiện> <dòng máy>")` ngay.
- Có kết quả → gửi kèm câu hỏi cho Gemini dưới dạng khối `[DỮ LIỆU CỬA HÀNG ...]` (JSON rút gọn: tên, chất lượng,
  giá, giá gốc, tình trạng hàng, bảo hành, đánh giá, biến thể – tối đa 6 sản phẩm), **không ép** gọi tool → 1 lần gọi.
- Không biết dòng máy / không có kết quả → giữ cách cũ (mode ANY bắt buộc gọi tool) để Gemini hỏi lại cho đúng.
- Kết quả tra sẵn được đưa vào `state['tool_results']` → lớp kiểm tra giá vẫn hoạt động như cũ.
- Lịch sử gửi cho Gemini giảm từ 10 xuống **6** tin.

### 3.2. Chuỗi model miễn phí (`chatbot/services/gemini_client.py`)
- `settings.GEMINI_MODELS` (mặc định `gemini-3.1-flash-lite, gemini-3.5-flash, gemini-2.5-flash-lite,
  gemini-2.5-flash`) + `GEMINI_MODEL` cũ ở cuối. Mỗi model free có **hạn mức riêng** → gộp lại được nhiều lượt hơn.
- Model bị **429** → khóa 60s, chuyển ngay model kế tiếp (không chờ, không thử lại cùng model).
- **403/404** (model không dùng được với key free) → khóa 1 giờ. **400** do cấu hình thinking → thử lại không thinking.
- Lỗi mạng/timeout → khóa 20s, thử model khác nếu còn thời gian.

### 3.3. Nhanh hơn mỗi lần gọi
- Thinking tối thiểu: Gemini 3 dùng `thinking_level=GEMINI_THINKING_LEVEL` (mặc định `minimal`, thư viện không hỗ trợ
  thì `low`), Gemini 2.5 dùng `thinking_budget=0`.
- `max_output_tokens = GEMINI_MAX_OUTPUT_TOKENS` (1024).
- Timeout mỗi lần gọi `GEMINI_CALL_TIMEOUT_SECONDS` (12s), tổng cả câu `GEMINI_TOTAL_BUDGET_SECONDS` (25s).
  Hết thời gian → chế độ cơ bản trả lời bằng dữ liệu DB, không treo cả phút.
- Sai giá mà không còn đủ thời gian viết lại → trả lời luôn bằng dữ liệu tool (`PriceMismatch`).

### 3.4. System prompt (`chatbot/prompts.py`)
- Có khối `[DỮ LIỆU CỬA HÀNG ...]` → dùng luôn, không gọi lại `search_products` cho cùng nội dung,
  không nhắc tới khối dữ liệu với khách. Không có khối → bắt buộc gọi công cụ như cũ.

## 4. Cấu hình (.env – tất cả tùy chọn, để trống dùng mặc định)

```
GEMINI_MODELS=gemini-3.1-flash-lite,gemini-3.5-flash,gemini-2.5-flash-lite,gemini-2.5-flash
GEMINI_THINKING_LEVEL=minimal
GEMINI_CALL_TIMEOUT_SECONDS=12
GEMINI_TOTAL_BUDGET_SECONDS=25
GEMINI_MAX_OUTPUT_TOKENS=1024
```

## 5. Test (`chatbot/tests/test_chatbot.py`)
- `test_price_question_returns_db_price`: có dòng máy → chỉ **1** lần gọi Gemini, mode AUTO, dữ liệu DB được gửi kèm,
  không lộ giá nhập, tin nhắn lưu trong DB không chứa khối dữ liệu.
- `test_price_question_without_model_forces_tool`: chưa rõ dòng máy → lượt đầu vẫn ANY.
- `test_rate_limited_model_switches_to_next_model`: model A bị 429 → tự chuyển model B; lần sau bỏ qua model A.
- Các test cũ (sai giá, timeout → basic, prompt injection...) giữ nguyên.

## 6. Hướng phát triển tiếp (chưa làm)
- Streaming (hiện chữ dần) qua SSE + Gunicorn `gthread`.
- Hiện thẻ sản phẩm từ DB ngay lập tức, lời tư vấn của Gemini hiện sau.
- Cache câu trả lời cho các câu gợi ý (chip) phổ biến 5–10 phút.
