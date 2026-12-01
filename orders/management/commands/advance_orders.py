"""Tự chuyển các đơn đã duyệt sang bước kế tiếp (Đã xác nhận -> Chuẩn bị -> Đang giao -> Giao thành công,
Giao không thành công -> Đang hoàn về -> Đã hoàn về) theo ORDER_AUTO_PROGRESS_SECONDS.

    python manage.py advance_orders          # chạy 1 lần (dùng cho cron / Task Scheduler)
    python manage.py advance_orders --loop   # chạy liên tục, kiểm tra mỗi 5 giây

Không bắt buộc: trang quản trị và trang đơn hàng của khách cũng tự cập nhật khi đang mở.
"""
import time

from django.conf import settings
from django.core.management.base import BaseCommand

from orders.services import advance_due_orders


class Command(BaseCommand):
    help = 'Tự chuyển trạng thái các đơn đã duyệt theo ORDER_AUTO_PROGRESS_SECONDS.'

    def add_arguments(self, parser):
        parser.add_argument('--loop', action='store_true', help='Chạy liên tục (kiểm tra mỗi --interval giây).')
        parser.add_argument('--interval', type=int, default=5, help='Số giây giữa 2 lần kiểm tra khi --loop (mặc định 5).')

    def handle(self, *args, **opts):
        seconds = int(getattr(settings, 'ORDER_AUTO_PROGRESS_SECONDS', 0) or 0)
        if seconds <= 0:
            self.stdout.write(self.style.WARNING('ORDER_AUTO_PROGRESS_SECONDS = 0: tự chuyển trạng thái đang tắt.'))
            return
        if not opts['loop']:
            moved = advance_due_orders(catch_up=True)
            self.stdout.write(self.style.SUCCESS(f'Đã chuyển {moved} bước trạng thái.'))
            return
        self.stdout.write(f'Đang chạy: mỗi {seconds}s đơn chuyển 1 bước, kiểm tra mỗi {opts["interval"]}s. Ctrl+C để dừng.')
        try:
            while True:
                moved = advance_due_orders(catch_up=True)
                if moved:
                    self.stdout.write(f'  Đã chuyển {moved} bước trạng thái.')
                time.sleep(max(1, opts['interval']))
        except KeyboardInterrupt:
            self.stdout.write('Đã dừng.')
