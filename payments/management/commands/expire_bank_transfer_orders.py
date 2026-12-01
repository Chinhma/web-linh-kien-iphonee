"""Hủy các đơn chuyển khoản chưa thanh toán đã quá hạn, trả lại tồn kho.

    python manage.py expire_bank_transfer_orders

(Trang QR / API trạng thái cũng tự xử lý hết hạn khi khách mở – lệnh này để chạy định kỳ cho các đơn khách bỏ dở.)
"""
from django.core.management.base import BaseCommand

from payments.bank_transfer import expire_overdue_orders


class Command(BaseCommand):
    help = 'Hủy đơn chuyển khoản quá hạn thanh toán (trả lại tồn kho).'

    def handle(self, *args, **opts):
        count = expire_overdue_orders()
        self.stdout.write(self.style.SUCCESS(f'Đã hủy {count} đơn chuyển khoản quá hạn.'))
