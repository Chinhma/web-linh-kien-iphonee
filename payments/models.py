from django.conf import settings
from django.db import models


class Payment(models.Model):
    """Một lần thanh toán của đơn hàng. Một đơn có thể có nhiều Payment (thanh toán lại). Không lưu dữ liệu thẻ."""

    class Status(models.TextChoices):
        PENDING = 'pending', 'Đang chờ'
        SUCCESS = 'success', 'Thành công'
        FAILED = 'failed', 'Thất bại'
        CANCELLED = 'cancelled', 'Đã hủy'
        REFUNDED = 'refunded', 'Đã hoàn tiền'

    order = models.ForeignKey('orders.Order', on_delete=models.CASCADE, related_name='payments')
    method = models.CharField('Phương thức', max_length=20)
    amount = models.PositiveIntegerField('Số tiền')
    status = models.CharField('Trạng thái', max_length=20, choices=Status.choices, default=Status.PENDING, db_index=True)
    transaction_ref = models.CharField('Mã giao dịch nội bộ', max_length=64, unique=True)
    gateway_transaction_id = models.CharField('Mã giao dịch cổng', max_length=100, blank=True)
    gateway_response_code = models.CharField('Mã phản hồi', max_length=20, blank=True)
    raw_response = models.JSONField('Dữ liệu phản hồi', default=dict, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Giao dịch thanh toán'
        verbose_name_plural = 'Giao dịch thanh toán'
        ordering = ['-created_at']

    def __str__(self):
        return self.transaction_ref


class BankTransaction(models.Model):
    """Mọi giao dịch SePay gửi về qua webhook (kể cả giao dịch không khớp đơn nào) – để đối soát."""

    class Status(models.TextChoices):
        MATCHED = 'matched', 'Khớp đơn'
        UNMATCHED = 'unmatched', 'Không tìm thấy đơn'
        AMOUNT_MISMATCH = 'amount_mismatch', 'Sai số tiền'
        LATE = 'late', 'Đơn đã hủy / quá hạn'
        DUPLICATE = 'duplicate', 'Đơn đã thanh toán trước đó'

    sepay_id = models.BigIntegerField('Mã giao dịch SePay', unique=True)
    gateway = models.CharField('Ngân hàng', max_length=50, blank=True)
    account_number = models.CharField('Số tài khoản', max_length=50, blank=True)
    transaction_date = models.DateTimeField('Thời gian giao dịch', null=True, blank=True)
    amount_in = models.BigIntegerField('Số tiền vào', default=0)
    content = models.TextField('Nội dung CK', blank=True)
    reference_code = models.CharField('Mã tham chiếu NH', max_length=100, blank=True)
    code = models.CharField('Mã thanh toán', max_length=30, blank=True, db_index=True)
    raw_payload = models.JSONField('Dữ liệu gốc', default=dict, blank=True)
    order = models.ForeignKey('orders.Order', verbose_name='Đơn hàng', null=True, blank=True, on_delete=models.SET_NULL,
                              related_name='bank_transactions')
    status = models.CharField('Trạng thái', max_length=20, choices=Status.choices, db_index=True)
    note = models.CharField('Ghi chú', max_length=500, blank=True)
    handled_by = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name='Admin xử lý', null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField('Nhận lúc', auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = 'Giao dịch chuyển khoản'
        verbose_name_plural = 'Giao dịch chuyển khoản'
        ordering = ['-created_at']

    def __str__(self):
        return f'SePay #{self.sepay_id} – {self.amount_in:,}đ'
