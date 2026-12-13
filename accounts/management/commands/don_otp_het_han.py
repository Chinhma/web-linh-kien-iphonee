"""Xóa mã OTP quên mật khẩu (và lượt yêu cầu) tạo quá N ngày. Cron hằng ngày: deploy/crontab.txt."""

from django.core.management.base import BaseCommand

from accounts.password_reset import purge_old


class Command(BaseCommand):
    help = 'Xóa mã OTP đặt lại mật khẩu và lượt yêu cầu cũ hơn 7 ngày.'

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=7, help='Giữ lại dữ liệu trong bao nhiêu ngày (mặc định 7).')

    def handle(self, *args, **options):
        otps, requests_ = purge_old(max(1, options['days']))
        self.stdout.write(self.style.SUCCESS(f'Đã xóa {otps} mã OTP và {requests_} lượt yêu cầu cũ.'))
