# PROMPT – Viết lại chức năng QUÊN MẬT KHẨU bằng MÃ OTP gửi qua EMAIL (iParts Store)

> Đọc kỹ toàn bộ file này trước khi sửa code. Làm đúng thứ tự các phần. Không hỏi lại những gì đã ghi rõ ở đây.
> Dự án: Django 6 + SQLite + Tailwind CSS 3 + JavaScript (ES module). Gốc dự án: thư mục chứa `manage.py`.

---

## 0. Bối cảnh – vì sao phải sửa

Chức năng quên mật khẩu hiện tại (`accounts/views.py`: `IPartsPasswordResetView`, `IPartsPasswordResetConfirmView`; `accounts/urls.py` các route `quen-mat-khau/`, `dat-lai-mat-khau/<uidb64>/<token>/`) đang dùng **kiểu mặc định của Django: gửi đường link** và có các lỗi sau:

1. Không có mã OTP, không có bước "nhập mã → đặt mật khẩu mới" như các trang TMĐT (Clickbuy, Shopee…).
2. Luôn báo "đã gửi" kể cả khi email không gửi đi được (vì `EMAIL_BACKEND` mặc định là `console` – chỉ in ra log).
3. Không giới hạn số lần gửi, không giới hạn số lần nhập sai, không báo cho chủ tài khoản khi mật khẩu bị đổi.

**Yêu cầu:** thay toàn bộ bằng luồng **3 bước dùng mã OTP 6 số gửi về email của tài khoản**, an toàn, đẹp, chạy tốt trên điện thoại, có kiểm thử đầy đủ.

**Quy ước quan trọng:**
- Email **gửi đi** là 1 hộp thư hệ thống cấu hình trong `.env` (SMTP Gmail / Google Workspace + Mật khẩu ứng dụng). Email **nhận** là email của chính tài khoản khách (`User.email`).
- Chỉ tài khoản **đã tồn tại, đang hoạt động** mới nhận mã. Email chưa đăng ký **không được gửi mã, không được tạo tài khoản**, nhưng giao diện **vẫn hiển thị thông báo chung** (chống dò tài khoản).
- Tài khoản tạo bằng "Tiếp tục với Google" (chưa có mật khẩu – `has_usable_password() == False`) **vẫn được dùng** luồng này để đặt mật khẩu lần đầu.
- Không đụng đến thông tin bí mật thật. Khi test dùng `django.core.mail.backends.locmem.EmailBackend`.

---

## 1. Luồng nghiệp vụ (bắt buộc làm đúng)

### Bước 1 – Nhập email `/quen-mat-khau/` (giữ nguyên tên route `accounts:password_reset`)
- Form 1 ô **Email** (chuẩn hóa: `strip().lower()`), nút **"Gửi mã xác thực"**, link "Về đăng nhập", dòng nhỏ "Chưa có tài khoản? Đăng ký".
- Khi POST hợp lệ:
  1. Tìm `User` theo email (không phân biệt hoa thường), `is_active=True`.
  2. Kiểm tra giới hạn gửi (mục 3). Vượt giới hạn → hiển thị lỗi thân thiện ngay trên form, **không** sang bước 2.
  3. Nếu có user hợp lệ → tạo OTP + gửi email (mục 2, mục 4). Nếu **không** có user → **không gửi gì**, nhưng vẫn ghi nhận 1 lượt yêu cầu theo IP (để giới hạn theo IP vẫn hoạt động).
  4. Lưu vào session: `pwreset_email` (email đã chuẩn hóa), `pwreset_started_at`. **Luôn** chuyển sang bước 2 với cùng một thông báo:
     *"Nếu email này đã đăng ký tài khoản tại iParts Store, mã xác thực 6 số đã được gửi tới **a\*\*\*@gmail.com**. Mã có hiệu lực trong 10 phút."*
     (hàm `mask_email()` che email: giữ ký tự đầu + `***` + `@` + tên miền; ví dụ `dtc235320040@ictu.edu.vn` → `d***@ictu.edu.vn`).
- Nếu **gửi email thất bại** (SMTP lỗi) với user có thật → ghi log `logger.exception`, đánh dấu OTP vừa tạo là vô hiệu, ở lại bước 1 và báo: *"Hệ thống gửi email đang gặp sự cố, vui lòng thử lại sau ít phút hoặc liên hệ hotline."*

### Bước 2 – Nhập mã `/quen-mat-khau/xac-minh/` (route `accounts:password_reset_verify`)
- Không có `pwreset_email` trong session → redirect về bước 1.
- Giao diện **6 ô nhập** (giống Clickbuy): mỗi ô 1 số, tự nhảy ô kế tiếp, Backspace lùi ô, **dán (paste) cả 6 số** vào ô đầu thì tự điền hết, `inputmode="numeric"`, `autocomplete="one-time-code"`, chỉ nhận chữ số. Có 1 input ẩn `code` gom 6 số để submit (vẫn submit được khi tắt JavaScript: fallback 1 ô nhập 6 số).
- Hiển thị email đã che, dòng "Không nhận được mã? Kiểm tra cả thư mục **Spam/Quảng cáo**".
- Nút **"Xác nhận mã"**; nút **"Gửi lại mã"** bị khóa và đếm ngược **60 giây** (thời gian còn lại lấy từ server, không chỉ từ JS); link "Đổi email khác" (xóa session, về bước 1); link "Về đăng nhập".
- POST mã:
  - Lấy OTP **mới nhất còn hiệu lực** (chưa dùng, chưa hủy, chưa hết hạn) của user ứng với `pwreset_email`.
  - Sai mã → `attempts += 1`, báo *"Mã không đúng. Bạn còn N lần thử."*; đạt **5 lần sai** → hủy OTP, báo *"Bạn đã nhập sai quá nhiều lần. Vui lòng gửi lại mã mới."*
  - Hết hạn / không có OTP (kể cả trường hợp email không tồn tại) → báo *"Mã đã hết hạn hoặc không hợp lệ. Vui lòng gửi lại mã."* (cùng câu cho mọi trường hợp – không lộ email có tồn tại hay không).
  - Đúng mã → đánh dấu `verified_at`, sinh `reset_token = secrets.token_urlsafe(32)`, lưu **bản băm** token vào OTP, lưu token gốc vào session `pwreset_token` và `pwreset_otp_id`; redirect bước 3.
- So sánh mã bằng `hmac.compare_digest` trên giá trị băm.

### Gửi lại mã – POST `/quen-mat-khau/gui-lai/` (route `accounts:password_reset_resend`)
- Chỉ POST, có CSRF. Cần `pwreset_email` trong session.
- Áp dụng đúng giới hạn ở mục 3 (cooldown 60 giây, tối đa 5 mã/giờ/email, giới hạn IP).
- Tạo mã mới → **mọi mã cũ của user bị hủy**. Trả về redirect bước 2 với thông báo chung (hoặc JSON `{ok, message, cooldown}` nếu là request AJAX – dùng `apiFetch()` sẵn có trong `static/js/core/api.js`).

### Bước 3 – Đặt mật khẩu mới `/quen-mat-khau/dat-lai/` (route `accounts:password_reset_set`)
- Chỉ vào được khi session có `pwreset_token` + `pwreset_otp_id` hợp lệ: OTP đó đã `verified_at`, chưa `used_at`, chưa hủy, `verified_at` trong vòng **10 phút**, băm token khớp. Sai bất kỳ điều kiện nào → xóa session reset, về bước 1 kèm thông báo *"Phiên đặt lại mật khẩu đã hết hạn, vui lòng thực hiện lại."*
- Form: **Mật khẩu mới** + **Nhập lại mật khẩu mới** (có nút con mắt hiện/ẩn, thanh độ mạnh dùng lại `static/js/store/password-strength.js`). Dùng lại `IPartsSetPasswordForm` / validators hiện có (≥ 8 ký tự, có chữ và số, các validator trong `AUTH_PASSWORD_VALIDATORS`).
- Khi lưu thành công (trong `transaction.atomic()`):
  1. `user.set_password(...)`, `user.save()` → các phiên đăng nhập cũ trên thiết bị khác **tự mất hiệu lực** (Django đổi session auth hash). Viết test chứng minh.
  2. Đánh dấu OTP `used_at = now`; hủy mọi OTP khác của user.
  3. Xóa bộ đếm đăng nhập sai (`accounts.services.reset_login_failures`) cho email và username của user với IP hiện tại.
  4. Gửi email thông báo **"Mật khẩu tài khoản iParts Store của bạn vừa được thay đổi"** (thời gian, IP, trình duyệt rút gọn; "Nếu không phải bạn, hãy liên hệ ngay hotline …"). Lỗi gửi email này **không** được làm hỏng việc đổi mật khẩu (chỉ ghi log).
  5. Xóa toàn bộ khóa session `pwreset_*`.
  6. Redirect tới trang **hoàn tất** `/quen-mat-khau/hoan-tat/` (route `accounts:password_reset_complete`): thông báo thành công + nút "Đăng nhập ngay" (điền sẵn email vào ô đăng nhập qua query `?email=` nếu trang đăng nhập hỗ trợ; nếu chưa thì thêm hỗ trợ đọc `email` để prefill).
- Không tự đăng nhập sau khi đổi mật khẩu (người dùng đăng nhập lại bằng mật khẩu mới).

### Route cũ
- `dat-lai-mat-khau/<uidb64>/<token>/` (link cũ) và `quen-mat-khau/da-gui/`: giữ lại dạng **redirect 302 về `/quen-mat-khau/`** kèm thông báo "Liên kết cũ không còn dùng, vui lòng nhận mã OTP mới." để link trong email cũ không bị 404. Xóa `IPartsPasswordResetView`, `IPartsPasswordResetConfirmView` và template/email kiểu link không còn dùng (cập nhật mọi chỗ tham chiếu, ví dụ `templates/accounts/password_reset_confirm.html`).
- Link "Quên mật khẩu?" ở `templates/accounts/login.html` giữ nguyên `{% url 'accounts:password_reset' %}`.
- Trang đăng nhập **quản trị** (`/quan-tri/dang-nhap/`): nếu có link quên mật khẩu thì trỏ về cùng luồng này; nếu chưa có thì thêm link nhỏ "Quên mật khẩu?".
- **Nút quản trị "Gửi email đặt lại mật khẩu" cho khách** (`dashboard/views/sales.py`, đang dùng `PasswordResetForm` kiểu link với template `emails/password_reset*.txt/html`): chuyển sang gọi service `request_otp()` cho email của khách (vẫn tôn trọng giới hạn gửi; nếu bị giới hạn thì báo cho admin). Email OTP trong trường hợp này kèm nút/đường dẫn tới `/quen-mat-khau/xac-minh/?email=<email>`.
- Bước 2 hỗ trợ tham số `?email=`: nếu session chưa có `pwreset_email` thì lấy email từ query (chuẩn hóa, kiểm tra định dạng) để khởi tạo session – **không gửi mã, không tiết lộ** email có tồn tại hay không.

---

## 2. Dữ liệu – model `PasswordResetOTP` (app `accounts`)

```python
class PasswordResetOTP(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='password_reset_otps')
    email = models.EmailField()                       # email lúc yêu cầu (đã chuẩn hóa)
    code_hash = models.CharField(max_length=128)      # HMAC-SHA256(SECRET_KEY, f'{user.pk}:{code}') – KHÔNG lưu mã gốc
    token_hash = models.CharField(max_length=128, blank=True)  # băm reset_token sau khi xác minh
    attempts = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    expires_at = models.DateTimeField()
    verified_at = models.DateTimeField(null=True, blank=True)
    used_at = models.DateTimeField(null=True, blank=True)
    invalidated_at = models.DateTimeField(null=True, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['user', '-created_at']), models.Index(fields=['ip_address', '-created_at'])]
```
- Thêm model ghi nhận **yêu cầu theo IP cho email không tồn tại** (hoặc dùng chung bảng với `user=None` – nếu chọn cách này thì cho `user` `null=True` và xử lý cẩn thận). Mục tiêu: giới hạn theo IP phải tính **cả** yêu cầu với email không tồn tại.
- Mã OTP: `f'{secrets.randbelow(10**6):06d}'` (6 chữ số, có thể bắt đầu bằng 0).
- **Không dùng cache để giới hạn** (CACHES đang là LocMemCache, Gunicorn chạy 2 worker nên cache không dùng chung) → mọi giới hạn đếm **từ bảng trong CSDL**.
- Đăng ký model vào Django admin (chỉ đọc, không hiển thị hash).
- Tạo migration (`python manage.py makemigrations accounts`).
- Lệnh dọn dẹp: `accounts/management/commands/don_otp_het_han.py` xóa OTP tạo quá 7 ngày. Ghi chú trong `deploy/` (file cron/README hiện có) cách thêm vào cron hằng ngày.

Toàn bộ logic đặt trong **`accounts/password_reset.py`** (service), view chỉ gọi service:
`mask_email()`, `request_otp(email, ip, user_agent) -> RequestResult`, `can_resend(email, ip) -> (ok, seconds_left, message)`, `verify_otp(email, code) -> VerifyResult`, `check_reset_session(session) -> user | None`, `complete_reset(user, otp, new_password, request)`.

---

## 3. Cấu hình & giới hạn (đặt trong `config/settings.py`, đọc được từ `.env`)

```python
PASSWORD_RESET_OTP_TTL_MINUTES = int(env('PASSWORD_RESET_OTP_TTL_MINUTES', '10') or 10)    # hạn mã
PASSWORD_RESET_OTP_MAX_ATTEMPTS = 5          # số lần nhập sai tối đa cho 1 mã
PASSWORD_RESET_RESEND_COOLDOWN_SECONDS = 60  # chờ giữa 2 lần gửi
PASSWORD_RESET_MAX_PER_HOUR_EMAIL = 5        # tối đa mã / email / giờ
PASSWORD_RESET_MAX_PER_HOUR_IP = 20          # tối đa yêu cầu / IP / giờ
PASSWORD_RESET_SESSION_MINUTES = 10          # thời gian được phép ở bước 3 sau khi xác minh
```
- Lấy IP bằng hàm tiện ích sẵn có của dự án (đang dùng cho chatbot/đăng nhập – ví dụ `client_ip`); nếu chưa có hàm dùng chung thì đưa vào `core/utils.py` và đọc đúng `X-Forwarded-For` (site chạy sau Nginx).

**Cấu hình gửi email (SMTP)** – settings hiện đã đọc các biến này; chỉ cần đảm bảo:
- `.env.example` cập nhật đầy đủ, có chú thích tiếng Việt:
  ```
  # Gửi email thật qua Gmail / Google Workspace (cần bật Xác minh 2 bước + tạo Mật khẩu ứng dụng 16 ký tự)
  EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
  EMAIL_HOST=smtp.gmail.com
  EMAIL_PORT=587
  EMAIL_USE_TLS=True
  EMAIL_HOST_USER=dia-chi-gui@example.com
  EMAIL_HOST_PASSWORD=mat-khau-ung-dung-16-ky-tu
  DEFAULT_FROM_EMAIL=iParts Store <dia-chi-gui@example.com>
  EMAIL_TIMEOUT=15
  ```
- Thêm `EMAIL_TIMEOUT = int(env('EMAIL_TIMEOUT', '15') or 15)` để SMTP treo không làm treo worker.
- Nếu `DEFAULT_FROM_EMAIL` để trống nhưng có `EMAIL_HOST_USER` → mặc định `iParts Store <EMAIL_HOST_USER>` (Gmail từ chối/đổi người gửi nếu khác tài khoản đăng nhập).
- Khi `DEBUG=False` mà vẫn dùng backend `console` → ghi `logger.warning` lúc khởi động (một lần) để biết email không được gửi thật.

**Trang quản trị – kiểm tra gửi email:** trong trang `dashboard/system_info` (mục "SMTP Email" đã có) thêm nút **"Gửi email thử"** (POST, chỉ Super Admin, có CSRF) gửi 1 email thử tới email của chính admin đang đăng nhập; hiển thị kết quả thành công / lỗi (thông báo lỗi rút gọn, **không** in mật khẩu). Giới hạn 5 lần/giờ.

---

## 4. Email OTP (HTML + text)

Tạo `templates/emails/password_reset_otp.html`, `password_reset_otp.txt`, `password_reset_otp_subject.txt`, `password_changed.html`, `password_changed.txt`. Gửi bằng `EmailMultiAlternatives` (có cả bản text).
- Tiêu đề: `[iParts Store] Mã xác thực đặt lại mật khẩu`.
- Nội dung HTML (inline CSS, rộng tối đa 520px, hiển thị tốt trên Gmail điện thoại, màu chủ đạo `#D70019`, chữ `#0F172A`):
  - Logo chữ "iParts Store", lời chào theo tên khách.
  - Mã 6 số **to, đậm, giãn chữ** (ví dụ `font-size:32px; letter-spacing:8px`).
  - "Mã có hiệu lực trong 10 phút." – "Tuyệt đối **không chia sẻ** mã cho bất kỳ ai, kể cả nhân viên iParts Store."
  - "Nếu bạn không yêu cầu đặt lại mật khẩu, hãy bỏ qua email này – tài khoản của bạn vẫn an toàn."
  - Chân thư: hotline, địa chỉ website (lấy từ `StoreSetting`), dòng "Đây là email tự động, vui lòng không trả lời."
- **Không** đặt mã OTP trong tiêu đề email.

---

## 5. Giao diện (Tailwind – dùng đúng Design System hiện có)

- Dùng layout `templates/accounts/_auth_base.html` (khung 2 cột như trang đăng nhập/đăng ký hiện tại; cột trái nền đỏ đậm giới thiệu, cột phải form). Trên điện thoại chỉ còn form.
- Tạo `templates/accounts/password_reset/` gồm: `_stepper.html` (thanh 3 bước: 1 Email – 2 Mã xác thực – 3 Mật khẩu mới; bước đã qua/đang làm tô màu `primary`), `step_email.html`, `step_verify.html`, `step_set.html`, `complete.html`.
- 6 ô OTP: ô vuông ~48–56px, bo góc `rounded-btn`, viền `border`, ô đang nhập viền `primary` + vòng sáng; chữ số to giữa ô; trạng thái lỗi viền `danger` + rung nhẹ (CSS animation, tôn trọng `prefers-reduced-motion`).
- JS: `static/js/store/otp-input.js` (ES module, không thư viện ngoài): xử lý nhập/xóa/dán, gom giá trị, tự submit khi đủ 6 số, đếm ngược nút "Gửi lại mã" theo `data-cooldown` server trả về, khóa nút khi đang gửi.
- Thông báo dùng hệ thống message/toast sẵn có. Mọi văn bản tiếng Việt có dấu.
- Vùng bấm tối thiểu 44px, kiểm tra ở bề rộng 375px không tràn ngang.
- Sau khi thêm class mới: `npm run build` để biên dịch `static/css/tailwind.css` và **tăng số `?v=`** của file CSS trong các template base (`base.html`, `base_admin.html` và layout auth nếu có) như các lần trước.

---

## 6. Bảo mật – checklist bắt buộc

- [ ] Không lưu mã OTP / token gốc trong CSDL (chỉ lưu HMAC-SHA256 với `SECRET_KEY`).
- [ ] So sánh bằng `hmac.compare_digest`.
- [ ] Thông báo ở bước 1 và lỗi "mã hết hạn/không hợp lệ" ở bước 2 **giống hệt nhau** dù email có tồn tại hay không.
- [ ] Mỗi mã chỉ dùng 1 lần; mã mới hủy mã cũ; đổi mật khẩu xong hủy mọi mã.
- [ ] Giới hạn: cooldown 60 giây, 5 mã/giờ/email, 20 yêu cầu/giờ/IP, 5 lần nhập sai/mã – đếm trong CSDL.
- [ ] Bước 3 chỉ vào được bằng token trong session, hết hạn sau 10 phút, dùng 1 lần.
- [ ] Mọi POST có CSRF; các view nhạy cảm thêm `@never_cache`; trang bước 2, 3 không cho trình duyệt lưu đệm.
- [ ] Không ghi mã OTP, mật khẩu, token vào log (chỉ log "đã gửi OTP cho user id=…").
- [ ] Đổi mật khẩu → phiên cũ ở thiết bị khác bị đăng xuất; gửi email thông báo.
- [ ] Tài khoản `is_active=False` không nhận mã.
- [ ] Người **đang đăng nhập** vào `/quen-mat-khau/` → vẫn cho dùng (hoặc gợi ý "Đổi mật khẩu" trong trang tài khoản) – chọn 1 cách, ghi rõ trong README.

---

## 7. Kiểm thử tự động (BẮT BUỘC) – `accounts/tests/test_password_reset_otp.py`

Tạo package `accounts/tests/` (có `__init__.py`). Dùng `@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')`, đọc mã từ `mail.outbox`. Dùng `freezegun` **không có sẵn** → giả lập thời gian bằng cách sửa `created_at/expires_at/verified_at` trong DB hoặc `unittest.mock.patch('django.utils.timezone.now')`. Tối thiểu các ca sau (mỗi ca 1 test):

1. GET bước 1 trả 200, có ô email.
2. Email tồn tại → gửi đúng 1 email tới đúng địa chỉ, có mã 6 số, tạo 1 bản ghi OTP, **không** lưu mã gốc (code_hash ≠ mã).
3. Email viết HOA/khoảng trắng vẫn tìm đúng user.
4. Email **không tồn tại** → không gửi email, không tạo OTP cho user nào, vẫn redirect bước 2 với **cùng nội dung thông báo** như ca 2.
5. Tài khoản `is_active=False` → không gửi email.
6. Tài khoản Google không có mật khẩu (`set_unusable_password`) → vẫn nhận mã và đặt được mật khẩu.
7. Vào bước 2 khi chưa qua bước 1 → redirect bước 1.
8. Nhập đúng mã → sang bước 3.
9. Nhập sai mã → tăng attempts, báo số lần còn lại.
10. Sai 5 lần → mã bị hủy; nhập đúng mã sau đó vẫn bị từ chối.
11. Mã hết hạn (quá 10 phút) → bị từ chối.
12. Gửi lại trong vòng 60 giây → bị từ chối, trả thời gian còn lại.
13. Gửi lại sau 60 giây → mã mới gửi, **mã cũ không dùng được nữa**.
14. Quá 5 mã/giờ cho 1 email → bị chặn.
15. Quá 20 yêu cầu/giờ cho 1 IP (gồm cả email không tồn tại) → bị chặn.
16. Vào bước 3 khi chưa xác minh / token sai / quá 10 phút → về bước 1.
17. Mật khẩu yếu hoặc 2 ô không khớp → báo lỗi, không đổi mật khẩu.
18. Đổi mật khẩu thành công → đăng nhập được bằng mật khẩu mới, **không** đăng nhập được bằng mật khẩu cũ.
19. Sau khi đổi: OTP `used_at` có giá trị; dùng lại cùng phiên/mã để đổi lần nữa → bị từ chối.
20. Phiên đăng nhập cũ (client khác đã login trước đó) bị đăng xuất sau khi đổi mật khẩu.
21. Gửi email thông báo "mật khẩu đã thay đổi" tới đúng email.
22. Bộ đếm đăng nhập sai được xóa sau khi đổi mật khẩu (tài khoản đang bị khóa 15 phút đăng nhập lại được).
23. SMTP lỗi (mock `send` raise `SMTPException`) → ở lại bước 1, báo lỗi hệ thống email, OTP bị vô hiệu.
24. Link cũ `dat-lai-mat-khau/<uid>/<token>/` → redirect 302 về `/quen-mat-khau/`.
25. POST không có CSRF token (dùng `Client(enforce_csrf_checks=True)`) → 403.
26. Email HTML có mã to, có dòng "không chia sẻ", tiêu đề **không** chứa mã.
27. `mask_email()` che đúng cho các dạng email (ngắn 1 ký tự, có dấu chấm, tên miền trường học).
28. Trang quản trị "Gửi email thử": Super Admin gửi được (locmem có 1 email), quản trị viên thường/khách bị 403 hoặc redirect.
29. Lệnh `don_otp_het_han` xóa OTP cũ hơn 7 ngày, giữ OTP mới.
30. Nút quản trị "Gửi email đặt lại mật khẩu" cho khách → khách nhận email OTP; mở `/quen-mat-khau/xac-minh/?email=…` nhập đúng mã thì sang bước 3.
31. Kiểm tra lại các trang khác vẫn gửi email bình thường với backend locmem (email chào mừng khi đăng ký, email xác nhận đơn hàng) – không bị ảnh hưởng bởi thay đổi cấu hình email.

**Chạy và phải đạt 100%:**
```
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test --noinput
```
Toàn bộ test **cũ (275 ca) và mới** phải đạt. Nếu test cũ về quên mật khẩu kiểu link (nếu có) không còn đúng nghiệp vụ → sửa test cho đúng luồng OTP, không xóa bừa test của chức năng khác.

---

## 8. Tài liệu

- Cập nhật `README.md`: mục **"Quên mật khẩu bằng OTP qua email"** – mô tả luồng 3 bước, các giới hạn, cách cấu hình SMTP Gmail/Google Workspace (bật Xác minh 2 bước → tạo Mật khẩu ứng dụng tại myaccount.google.com/apppasswords → điền `.env` → khởi động lại Gunicorn), cách kiểm tra bằng nút "Gửi email thử".
- Không ghi bất kỳ mật khẩu/khóa thật nào vào code, README, test hay commit.

---

## 9. Giới hạn của agent

- **KHÔNG** `git push`, **KHÔNG** commit (người dùng sẽ tự Commit & Sync để deploy).
- **KHÔNG** sửa file `.env` thật, không tạo file chứa mật khẩu thật.
- Không thay đổi các chức năng khác ngoài phạm vi trên (đơn hàng, thanh toán, chatbot…), trừ việc dùng chung hàm lấy IP / gửi email nếu cần.
- Cuối cùng in ra **báo cáo ngắn**: danh sách file đã tạo/sửa, migration mới, kết quả 3 lệnh kiểm tra (số test đạt), và các bước người dùng cần làm trên máy chủ (thêm biến SMTP vào `.env`, `sudo systemctl restart` dịch vụ Gunicorn, thêm cron `don_otp_het_han`).
