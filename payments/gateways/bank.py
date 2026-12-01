"""Chuyển khoản ngân hàng VietQR – không chuyển hướng sang cổng ngoài, khách quét QR ở trang của shop."""
from django.urls import reverse

from .base import PaymentGateway


class BankTransferGateway(PaymentGateway):
    code = 'bank_transfer'
    name = 'Chuyển khoản ngân hàng (VietQR)'
    min_amount = 1_000

    def limit_message(self) -> str:
        return 'Chuyển khoản chỉ nhận đơn từ 1.000đ.'

    def is_configured(self) -> bool:
        from payments.bank_transfer import is_configured

        return is_configured()

    def create_payment(self, payment, request) -> str:
        return reverse('payments:bank_transfer', args=[payment.order.code])
