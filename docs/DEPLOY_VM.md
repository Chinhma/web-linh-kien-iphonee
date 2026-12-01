# Deploy iParts Store lên Azure Virtual Machine (Ubuntu 24.04)

## 1. Kiến trúc

```
Trình duyệt ──HTTPS──> Nginx :80/:443 (Let's Encrypt)
                         ├─ /static/  -> /home/iparts/app/staticfiles/   (collectstatic)
                         ├─ /media/   -> /home/iparts/data/media/        (ảnh/video người dùng)
                         └─ /         -> Gunicorn (unix:/run/gunicorn/iparts.sock, 2 worker x 2 thread)
                                            └─ Django (config.wsgi) ── SQLite WAL /home/iparts/data/db.sqlite3
systemd: iparts.service      cron (user iparts): hủy đơn quá hạn + tự chuyển trạng thái mỗi 5 phút, sao lưu 3h sáng
GitHub Actions: push main -> chạy test -> SSH vào VM -> deploy/deploy.sh
```

| Thành phần | Đường dẫn |
|---|---|
| Code (git clone) | `/home/iparts/app` |
| Môi trường ảo | `/home/iparts/app/venv` |
| Cấu hình bí mật | `/home/iparts/app/.env` (không commit, `chmod 600`) |
| Database | `/home/iparts/data/db.sqlite3` |
| Media | `/home/iparts/data/media/` |
| Bản sao lưu DB | `/home/iparts/data/backups/` (giữ 14 bản) |
| Log cron | `/home/iparts/data/logs/cron.log` |

VM: B1s (1 vCPU, 1 GB RAM) + swap 2 GB, vùng Korea Central, Python 3.12 (có sẵn trên Ubuntu 24.04).

## 2. Cài lần đầu

1. **Azure Portal**:
   - Tạo VM Ubuntu Server 24.04 LTS, đăng nhập bằng SSH key, user `iparts`.
   - Network Security Group: mở cổng **22, 80, 443**.
   - Chưa có tên miền: vào Public IP › Configuration › **DNS name label** để có tên miền miễn phí dạng `iparts.koreacentral.cloudapp.azure.com`.
2. SSH vào VM rồi chạy:
   ```bash
   curl -fsSL https://raw.githubusercontent.com/Chinhma/web-linh-kien-iphonee/main/deploy/server_setup.sh -o setup.sh
   bash setup.sh <TÊN_MIỀN>
   ```
   Script này làm sẵn: swap, cài gói, múi giờ VN, thư mục dữ liệu, clone code + venv, systemd, Nginx, sudoers (chỉ cho phép `systemctl restart iparts`), firewall `ufw`, crontab. Chạy lại nhiều lần vẫn an toàn.
3. Tạo `.env` (mục 3): `cp .env.example .env && nano .env && chmod 600 .env`.
4. (Tùy chọn) Đưa dữ liệu từ máy Windows lên. **Tắt `runserver` trước**, rồi tạo bản sao gọn của DB (gộp file WAL):
   ```powershell
   python -c "import sqlite3; s=sqlite3.connect('db.sqlite3'); d=sqlite3.connect('db-upload.sqlite3'); s.backup(d); d.close()"
   scp db-upload.sqlite3 iparts@<IP>:/home/iparts/data/db.sqlite3
   scp -r media/* iparts@<IP>:/home/iparts/data/media/
   ```
5. Deploy lần đầu: `bash /home/iparts/app/deploy/deploy.sh`. Nếu chưa có DB cũ thì tạo admin: `cd ~/app && venv/bin/python manage.py createsuperuser`.
6. Bật HTTPS: `sudo certbot --nginx -d <TÊN_MIỀN> --redirect -m <email> --agree-tos -n`. Certbot tự gia hạn chứng chỉ.
7. Thêm GitHub secrets (Settings › Secrets and variables › Actions):

   | Secret | Giá trị |
   |---|---|
   | `VM_HOST` | IP public |
   | `VM_USER` | `iparts` |
   | `VM_SSH_KEY` | Private key. Nên tạo key riêng cho deploy: `ssh-keygen -t ed25519 -f deploy_key`, thêm `deploy_key.pub` vào `~/.ssh/authorized_keys` trên VM, dán nội dung `deploy_key` vào secret |
   | `VM_PORT` | Không bắt buộc, mặc định 22 |

   Từ đó mỗi lần push lên `main`, workflow chạy test rồi deploy. Test fail thì không deploy. Chưa có secrets thì bước deploy được bỏ qua.

## 3. Biến `.env` trên server

| Biến | Giá trị gợi ý | Ghi chú |
|---|---|---|
| `SECRET_KEY` | chuỗi ngẫu nhiên 50+ ký tự | `python3 -c "import secrets; print(secrets.token_urlsafe(50))"` |
| `DEBUG` | `False` | **bắt buộc**; `deploy.sh` từ chối deploy nếu khác |
| `ALLOWED_HOSTS` | `iparts.koreacentral.cloudapp.azure.com` | thêm IP nếu muốn vào bằng IP |
| `CSRF_TRUSTED_ORIGINS` | `https://iparts.koreacentral.cloudapp.azure.com` | |
| `SITE_URL` | `https://iparts.koreacentral.cloudapp.azure.com` | không có `/` cuối |
| `SQLITE_PATH` | `/home/iparts/data/db.sqlite3` | |
| `MEDIA_ROOT` | `/home/iparts/data/media` | |
| `LOG_TO_FILE` | `False` | xem log bằng `journalctl` |
| `LOG_LEVEL` | `INFO` | |
| `SESSION_COOKIE_SECURE` / `CSRF_COOKIE_SECURE` | `True` | |
| `SECURE_SSL_REDIRECT` | `False` | Nginx đã chuyển http sang https |
| `SECURE_HSTS_SECONDS` | `0`, khi HTTPS ổn định thì `2592000` | |
| `EMAIL_BACKEND` | `django.core.mail.backends.smtp.EmailBackend` | hoặc giữ console nếu chưa cần gửi mail |
| `EMAIL_HOST` / `EMAIL_PORT` / `EMAIL_USE_TLS` | `smtp.gmail.com` / `587` / `True` | |
| `EMAIL_HOST_USER` / `EMAIL_HOST_PASSWORD` | Gmail + App Password | |
| `DEFAULT_FROM_EMAIL` | `iParts Store <...@gmail.com>` | |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` | từ Google Cloud Console | thêm Redirect URI `https://<miền>/accounts/google/login/callback/` |
| `GEMINI_API_KEY` / `GEMINI_MODEL` / `GEMINI_TIMEOUT_SECONDS` | key Gemini / `gemini-3.8-flash` / `20` | |
| `VNPAY_TMN_CODE` / `VNPAY_HASH_SECRET` | mã sandbox | |
| `VNPAY_PAYMENT_URL` | `https://sandbox.vnpaytest.vn/paymentv2/vpcpay.html` | |
| `VNPAY_RETURN_URL` | để trống | tự ghép `<SITE_URL>/thanh-toan/vnpay/return/` |
| `MOMO_PARTNER_CODE` / `MOMO_ACCESS_KEY` / `MOMO_SECRET_KEY` | key sandbox | |
| `MOMO_ENDPOINT` | `https://test-payment.momo.vn/v2/gateway/api/create` | |
| `MOMO_REDIRECT_URL` / `MOMO_IPN_URL` | để trống | tự ghép từ `SITE_URL`; IPN thật hoạt động khi có HTTPS public |
| `MOMO_REQUEST_TYPE` | `payWithATM` hoặc `captureWallet` | |
| `BANK_TRANSFER_ENABLED` | `True` | |
| `BANK_BIN_CODE` / `BANK_ACCOUNT_NO` / `BANK_ACCOUNT_NAME` | `MB` / số TK / tên IN HOA không dấu | |
| `PAYMENT_CODE_PREFIX` / `BANK_TRANSFER_EXPIRE_MINUTES` | `IPS` / `15` | |
| `SEPAY_WEBHOOK_API_KEY` | API key webhook SePay | webhook: `https://<miền>/thanh-toan/webhook/sepay/` |
| `ORDER_AUTO_PROGRESS_SECONDS` | `15` | `0` = tắt tự chuyển trạng thái |
| `DEMO_ADMIN_PASSWORD` / `DEMO_CUSTOMER_PASSWORD` | để trống | chỉ dùng cho lệnh `create_demo_accounts` |

Kiểm tra cấu hình thanh toán sau khi điền: `cd ~/app && venv/bin/python manage.py kiem_tra_thanh_toan`.

## 4. Vận hành

```bash
sudo journalctl -u iparts -f                  # log Django / Gunicorn
sudo tail -f /var/log/nginx/iparts.error.log  # log Nginx (hoặc /var/log/nginx/error.log)
tail -f ~/data/logs/cron.log                  # log cron
sudo systemctl restart iparts                 # khởi động lại web
sudo systemctl status iparts
bash ~/app/deploy/deploy.sh                   # deploy tay (giống GitHub Actions)
bash ~/app/deploy/backup.sh manual            # sao lưu DB ngay
```

## 5. Tải bản sao lưu DB về máy

```powershell
scp iparts@<IP>:/home/iparts/data/backups/db-2026-12-01-0300-daily.sqlite3 .
# lấy bản mới nhất:
ssh iparts@<IP> "ls -1t ~/data/backups/db-*.sqlite3 | head -1"
```

## 6. Rollback

**Khôi phục DB** từ bản sao lưu:
```bash
sudo systemctl stop iparts
bash ~/app/deploy/backup.sh truoc-khoi-phuc      # giữ lại trạng thái hiện tại phòng khi cần
ls -1t ~/data/backups/                           # chọn bản cần khôi phục
cp ~/data/backups/db-YYYY-MM-DD-HHMM-*.sqlite3 ~/data/db.sqlite3
rm -f ~/data/db.sqlite3-wal ~/data/db.sqlite3-shm
sudo systemctl start iparts
```

**Quay lại code cũ:**
- Cách nên dùng: `git revert <commit>` trên máy rồi push. Workflow sẽ tự deploy bản đã revert.
- Cách gấp (trên server): `cd ~/app && git reset --hard <commit_cũ> && sudo systemctl restart iparts`. Lần push `main` kế tiếp sẽ ghi đè.
- Nếu commit lỗi có migration: khôi phục DB từ bản `*-deploy.sqlite3` được tạo ngay trước lần deploy đó.
