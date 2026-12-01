# Ghi chú triển khai – Thanh toán chuyển khoản VietQR + SePay

## 1. Biến môi trường (`.env`)

| Biến | Ví dụ | Ghi chú |
|---|---|---|
| `BANK_TRANSFER_ENABLED` | `True` | Công tắc tổng. Admin còn có công tắc riêng ở *Cài đặt → Vận chuyển & thanh toán*. |
| `BANK_BIN_CODE` | `MB` | Mã ngân hàng theo VietQR (MB, VCB, TCB, ACB, BIDV…). |
| `BANK_ACCOUNT_NO` | `0889400470` | Số tài khoản nhận tiền. |
| `BANK_ACCOUNT_NAME` | `SUNG A CHINH` | Tên chủ tài khoản: IN HOA, không dấu. |
| `PAYMENT_CODE_PREFIX` | `IPS` | Phải trùng “Cấu trúc mã thanh toán” bên SePay. |
| `BANK_TRANSFER_EXPIRE_MINUTES` | `15` | Hạn chuyển khoản; quá hạn thì đơn tự hủy và hoàn kho. |
| `SEPAY_WEBHOOK_API_KEY` | *(chuỗi bí mật)* | Chính là API key bạn đặt khi tạo webhook trên SePay. Chỉ để trong `.env`. |

Ba trường ngân hàng có thể sửa trong *Cài đặt cửa hàng*. Ô nào để trống sẽ dùng giá trị trong `.env`. Phương thức chỉ hiện ở checkout khi có đủ ngân hàng + số tài khoản + tên chủ tài khoản + API key webhook.

Sửa `.env` xong phải tắt server và chạy lại `python manage.py runserver 8888`.

## 2. Cấu hình bên SePay (my.sepay.vn)

1. **Cấu hình công ty → Cấu trúc mã thanh toán**: tiền tố `IPS`, hậu tố là **số nguyên, dài 3–10 ký tự**.
   Mã của web có dạng `IPS` + ID đơn, ít nhất 6 chữ số (vd `IPS000123`).
2. **Tích hợp WebHooks → Thêm webhook**:
   - Sự kiện: **Có tiền vào**.
   - Tài khoản ngân hàng: chọn MB Bank 0889400470.
   - Bỏ qua nếu nội dung không có mã thanh toán: **Không** (để web vẫn lưu lại giao dịch, admin tự gán tay).
   - Gọi đến URL: `https://<domain>/thanh-toan/webhook/sepay/`
   - Kiểu chứng thực: **API Key**. Dán đúng giá trị `SEPAY_WEBHOOK_API_KEY`. SePay sẽ gửi header `Authorization: Apikey <key>`.
   - Request Content type: `application/json`.
   - Nếu có tùy chọn “Tự động gửi lại khi server trả lỗi” thì nên bật. Web chống xử lý trùng theo `id` giao dịch.
3. Web trả về `{"success": true}` (HTTP 200) cho mọi giao dịch đã lưu, kể cả giao dịch không khớp đơn, để SePay không gửi lại mãi.
   Riêng sai API key thì web trả 401.

## 3. Chạy thử ở máy local bằng ngrok

SePay không gọi được `127.0.0.1`, nên cần một đường hầm:

```bash
ngrok http 8888
# -> https://abcd-1234.ngrok-free.app
```

Thêm domain ngrok vào `.env`. Dùng biến môi trường, không viết cứng vào code:

```env
ALLOWED_HOSTS=127.0.0.1,localhost,.ngrok-free.app
CSRF_TRUSTED_ORIGINS=http://127.0.0.1:8888,http://localhost:8888,https://*.ngrok-free.app
```

Sau đó khai báo webhook trên SePay là `https://abcd-1234.ngrok-free.app/thanh-toan/webhook/sepay/`.
Bản ngrok miễn phí đổi địa chỉ mỗi lần chạy lại, nên phải sửa lại URL bên SePay.

## 4. Test không cần chuyển tiền thật

```bash
# Đặt 1 đơn chọn "Chuyển khoản ngân hàng (VietQR)", lấy mã ở trang QR (vd IPS000130), rồi:
python manage.py fake_sepay_webhook IPS000130 150000                                  # đủ tiền -> đã thanh toán
python manage.py fake_sepay_webhook IPS000130 100000                                  # thiếu tiền -> amount_mismatch
python manage.py fake_sepay_webhook IPS000130 150000 --khong-code --noi-dung "ck ips000130 cam on"
python manage.py fake_sepay_webhook IPS000130 150000 --id 123456                      # chạy 2 lần cùng id -> chỉ xử lý 1 lần
python manage.py fake_sepay_webhook IPS000130 150000 --sai-key                        # -> 401
python manage.py expire_bank_transfer_orders                                          # hủy đơn quá hạn, hoàn kho
```

Trang QR của khách hỏi trạng thái mỗi 3 giây. Khi webhook báo đã thanh toán, trang tự hiện “Thanh toán thành công”.

## 5. Chạy định kỳ (khi deploy)

Đơn quá hạn đã tự hủy khi khách mở lại trang QR. Để dọn cả các đơn khách bỏ dở, nên chạy lệnh sau mỗi 5 phút:

```bash
python manage.py expire_bank_transfer_orders
```

Trên Azure App Service có thể dùng WebJob; nếu chạy Linux thì dùng cron.

## 6. Đối soát & hoàn tiền

- *Admin → Thanh toán → Giao dịch chuyển khoản*: xem mọi giao dịch SePay gửi về, lọc theo trạng thái.
  Giao dịch “Không tìm thấy đơn” hoặc “Sai số tiền” có nút **Gán vào đơn**.
- *Chi tiết đơn chuyển khoản*:
  - **Xác nhận đã nhận tiền**: xác nhận tay.
  - **Đánh dấu đã hoàn tiền**: bắt buộc ghi chú. Đây chỉ là ghi nhận; việc chuyển trả tiền bạn tự làm trong app ngân hàng.
- Doanh thu trên Dashboard không đổi quy tắc: chỉ tính đơn đã giao và đã thanh toán.
