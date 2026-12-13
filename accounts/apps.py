import sys

from django.apps import AppConfig


class AccountsConfig(AppConfig):
    name = 'accounts'
    verbose_name = 'Khách hàng & tài khoản'

    def ready(self):
        _warn_console_email_backend()


def _warn_console_email_backend():
    """DEBUG=False mà vẫn dùng backend console -> email (OTP quên mật khẩu...) KHÔNG được gửi thật. Cảnh báo 1 lần khi khởi động.

    Bỏ qua các lệnh manage.py khác (cron chạy mỗi 5 phút) để không làm đầy log.
    """
    from django.conf import settings

    if settings.DEBUG or 'console' not in settings.EMAIL_BACKEND:
        return
    argv = sys.argv
    if argv and argv[0].endswith('manage.py') and (len(argv) < 2 or argv[1] != 'runserver'):
        return
    import logging

    logging.getLogger('iparts').warning(
        'EMAIL_BACKEND đang là console khi DEBUG=False: email (mã OTP quên mật khẩu, xác nhận đơn...) KHÔNG được gửi thật. '
        'Cấu hình SMTP trong .env (xem README mục "Quên mật khẩu bằng OTP qua email").')
