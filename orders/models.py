import secrets
import string

from django.conf import settings
from django.db import models
from django.urls import reverse
from django.utils import timezone


def generate_order_code() -> str:
    """Mã đơn: IPS + YYMMDD + 5 ký tự ngẫu nhiên in hoa, ví dụ IPS261119A7K3Q."""
    alphabet = string.ascii_uppercase + string.digits
    while True:
        code = 'IPS' + timezone.localtime().strftime('%y%m%d') + ''.join(secrets.choice(alphabet) for _ in range(5))
        if not Order.objects.filter(code=code).exists():
            return code


def make_payment_code(order_id: int) -> str:
    """Mã thanh toán chuyển khoản: tiền tố + ID đơn, tối thiểu 6 chữ số (IPS000005, IPS000123; từ đơn 1.000.000 là 7 số).
    Khớp cấu hình SePay "tiền tố IPS + hậu tố số 3–10 ký tự". Không dấu cách / gạch ngang (ngân hàng có thể cắt bỏ)."""
    return f'{settings.PAYMENT_CODE_PREFIX}{order_id:06d}'


class Order(models.Model):
    class Status(models.TextChoices):
        AWAITING_PAYMENT = 'awaiting_payment', 'Chờ thanh toán'   # online chưa trả tiền – KHÔNG vào hàng chờ duyệt
        PENDING = 'pending', 'Chờ duyệt'                          # COD vừa đặt / online đã thanh toán
        CONFIRMED = 'confirmed', 'Đã xác nhận'
        PREPARING = 'preparing', 'Đang chuẩn bị hàng'
        SHIPPING = 'shipping', 'Đang giao hàng'
        DELIVERED = 'delivered', 'Giao thành công'
        DELIVERY_FAILED = 'delivery_failed', 'Giao không thành công'
        RETURNING = 'returning', 'Đang hoàn về shop'
        RETURNED = 'returned', 'Đã hoàn về shop'
        CANCELLED = 'cancelled', 'Đã hủy'

    class CancelReason(models.TextChoices):
        CUSTOMER_CANCELLED = 'customer_cancelled', 'Khách hủy'
        REJECTED_BY_ADMIN = 'rejected_by_admin', 'Shop từ chối'
        PAYMENT_EXPIRED = 'payment_expired', 'Quá hạn thanh toán'
        OTHER = 'other', 'Khác'

    class PaymentMethod(models.TextChoices):
        COD = 'cod', 'Thanh toán khi nhận hàng (COD)'
        VNPAY = 'vnpay', 'VNPay'
        MOMO = 'momo', 'Ví MoMo'
        BANK_TRANSFER = 'bank_transfer', 'Chuyển khoản ngân hàng (VietQR)'

    class PaymentStatus(models.TextChoices):
        UNPAID = 'unpaid', 'Chưa thanh toán'
        PENDING = 'pending', 'Đang chờ thanh toán'
        PAID = 'paid', 'Đã thanh toán'
        FAILED = 'failed', 'Thanh toán thất bại'
        REFUND_PENDING = 'refund_pending', 'Chờ hoàn tiền'
        REFUNDED = 'refunded', 'Đã hoàn tiền'

    class ShippingMethod(models.TextChoices):
        STANDARD = 'standard', 'Giao tiêu chuẩn (3–5 ngày)'
        EXPRESS = 'express', 'Giao nhanh (1–2 ngày)'

    class RefundStatus(models.TextChoices):
        NONE = 'none', 'Không'
        PENDING_REFUND = 'pending_refund', 'Cần hoàn tiền'
        REFUNDED = 'refunded', 'Đã hoàn tiền'

    class CancelledBy(models.TextChoices):
        CUSTOMER = 'customer', 'Khách hàng'
        ADMIN = 'admin', 'Quản trị viên'
        SYSTEM = 'system', 'Hệ thống'

    code = models.CharField('Mã đơn', max_length=20, unique=True, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name='Khách hàng', on_delete=models.PROTECT, related_name='orders')
    status = models.CharField('Trạng thái', max_length=20, choices=Status.choices, default=Status.PENDING, db_index=True)
    payment_method = models.CharField('Thanh toán', max_length=20, choices=PaymentMethod.choices, default=PaymentMethod.COD)
    payment_code = models.CharField('Mã thanh toán (nội dung CK)', max_length=20, unique=True, null=True, blank=True,
                                    editable=False, help_text='Tiền tố + ID đơn, vd IPS000123 – dùng làm nội dung chuyển khoản.')
    payment_status = models.CharField('Trạng thái thanh toán', max_length=20, choices=PaymentStatus.choices,
                                      default=PaymentStatus.UNPAID, db_index=True)
    shipping_method = models.CharField('Vận chuyển', max_length=10, choices=ShippingMethod.choices, default=ShippingMethod.STANDARD)
    recipient_name = models.CharField('Người nhận', max_length=100)
    recipient_phone = models.CharField('SĐT người nhận', max_length=15)
    recipient_email = models.EmailField('Email người nhận')
    # Snapshot địa chỉ 2 cấp (sau 01/07/2025)
    province_code = models.CharField('Mã tỉnh/thành', max_length=5, blank=True)
    province_name = models.CharField('Tỉnh/Thành phố', max_length=100)
    ward_code = models.CharField('Mã phường/xã', max_length=10, blank=True)
    ward_name = models.CharField('Phường/Xã', max_length=100)
    street_address = models.CharField('Địa chỉ', max_length=255)
    note = models.CharField('Ghi chú', max_length=500, blank=True)
    subtotal = models.PositiveIntegerField('Tạm tính')
    discount_amount = models.PositiveIntegerField('Giảm giá', default=0)
    shipping_fee = models.PositiveIntegerField('Phí vận chuyển', default=0)
    total = models.PositiveIntegerField('Tổng thanh toán')
    coupon = models.ForeignKey('promotions.Coupon', null=True, blank=True, on_delete=models.SET_NULL, related_name='orders')
    coupon_code = models.CharField('Mã giảm giá', max_length=20, blank=True)
    cancel_reason = models.CharField('Kiểu hủy', max_length=20, choices=CancelReason.choices, blank=True)
    cancel_note = models.TextField('Lý do hủy / từ chối', blank=True)
    failed_reason = models.CharField('Lý do giao không thành công', max_length=255, blank=True)
    status_changed_at = models.DateTimeField('Đổi trạng thái lúc', null=True, blank=True, db_index=True)
    returned_at = models.DateTimeField('Hoàn về shop lúc', null=True, blank=True)
    admin_notes = models.JSONField('Ghi chú nội bộ (Admin)', default=list, blank=True)
    cancelled_by = models.CharField('Hủy bởi', max_length=10, choices=CancelledBy.choices, blank=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    shipped_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True, db_index=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    payment_expires_at = models.DateTimeField('Hạn thanh toán', null=True, blank=True)
    # Ghi nhận hoàn tiền chuyển khoản (admin tự chuyển trả trong app ngân hàng)
    refund_status = models.CharField('Hoàn tiền', max_length=20, choices=RefundStatus.choices, default=RefundStatus.NONE,
                                     db_index=True)
    refunded_at = models.DateTimeField('Thời điểm hoàn tiền', null=True, blank=True)
    refund_note = models.CharField('Ghi chú hoàn tiền', max_length=500, blank=True)
    idempotency_key = models.CharField(max_length=64, unique=True, null=True, blank=True, editable=False)
    created_at = models.DateTimeField('Ngày đặt', default=timezone.now, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Đơn hàng'
        verbose_name_plural = 'Đơn hàng'
        ordering = ['-created_at']
        constraints = [models.CheckConstraint(condition=models.Q(total__gte=0), name='order_total_non_negative')]

    def __str__(self):
        return self.code

    def save(self, *args, **kwargs):
        if not self.code:
            self.code = generate_order_code()
        super().save(*args, **kwargs)
        if not self.payment_code and self.pk:  # cần ID đơn -> sinh ngay sau lần lưu đầu
            self.payment_code = make_payment_code(self.pk)
            Order.objects.filter(pk=self.pk).update(payment_code=self.payment_code)

    def get_absolute_url(self):
        return reverse('orders:detail', args=[self.code])

    @property
    def full_address(self) -> str:
        from core.address import format_address

        return format_address(self.street_address, self.ward_name, self.province_name)

    CUSTOMER_LABELS = {'pending': 'Chờ shop xác nhận'}  # khách thấy "Chờ shop xác nhận" thay cho "Chờ duyệt"

    @property
    def customer_status_label(self) -> str:
        return self.CUSTOMER_LABELS.get(self.status, self.get_status_display())

    # Badge thanh toán hiển thị ở Admin: (mã, nhãn, màu badge)
    PAYMENT_BADGES = {
        'awaiting': ('Chờ thanh toán', 'muted'), 'paid': ('Đã thanh toán', 'success'),
        'cod': ('Thu khi nhận hàng', 'muted'), 'need_refund': ('Cần hoàn tiền', 'warning'),
        'refunded': ('Đã hoàn tiền', 'muted'), 'failed': ('Thanh toán thất bại', 'danger'),
        'unpaid': ('Chưa thanh toán', 'muted'),
    }
    PAYMENT_FILTERS = ['awaiting', 'paid', 'cod', 'need_refund', 'refunded']

    @classmethod
    def payment_badge_q(cls, key: str):
        """Q lọc theo badge thanh toán (bộ lọc "Trạng thái TT" ở danh sách đơn)."""
        from django.db.models import Q

        PS, RS = cls.PaymentStatus, cls.RefundStatus
        return {
            'need_refund': Q(refund_status=RS.PENDING_REFUND),
            'refunded': Q(refund_status=RS.REFUNDED) | Q(payment_status=PS.REFUNDED),
            'paid': Q(payment_status=PS.PAID) & ~Q(refund_status__in=[RS.PENDING_REFUND, RS.REFUNDED]),
            'cod': Q(payment_method=cls.PaymentMethod.COD) & ~Q(payment_status__in=[PS.PAID, PS.REFUNDED]),
            'awaiting': Q(status=cls.Status.AWAITING_PAYMENT),
        }.get(key)

    @property
    def payment_badge_key(self) -> str:
        PS, RS = self.PaymentStatus, self.RefundStatus
        if self.refund_status == RS.PENDING_REFUND:
            return 'need_refund'
        if self.refund_status == RS.REFUNDED or self.payment_status == PS.REFUNDED:
            return 'refunded'
        if self.payment_status == PS.PAID:
            return 'paid'
        if not self.is_online_payment:
            return 'cod'
        if self.status == self.Status.AWAITING_PAYMENT:
            return 'awaiting'
        return 'failed' if self.payment_status == PS.FAILED else 'unpaid'

    @property
    def payment_badge(self) -> tuple:
        key = self.payment_badge_key
        label, color = self.PAYMENT_BADGES[key]
        return key, label, color

    @property
    def needs_refund(self) -> bool:
        return self.refund_status == self.RefundStatus.PENDING_REFUND

    @property
    def is_bank_transfer(self) -> bool:
        return self.payment_method == self.PaymentMethod.BANK_TRANSFER

    @property
    def is_online_payment(self) -> bool:
        return self.payment_method != self.PaymentMethod.COD

    @property
    def can_retry_payment(self) -> bool:
        return (
            self.is_online_payment
            and self.status == self.Status.AWAITING_PAYMENT
            and self.payment_status in (self.PaymentStatus.PENDING, self.PaymentStatus.FAILED)
            and self.payment_expires_at is not None
            and timezone.now() < self.payment_expires_at
        )

    @property
    def item_count(self) -> int:
        return sum(item.quantity for item in self.items.all())


class OrderItem(models.Model):
    """Snapshot sản phẩm tại thời điểm đặt hàng."""

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name='items')
    product = models.ForeignKey('products.Product', null=True, on_delete=models.PROTECT, related_name='order_items')
    product_name = models.CharField('Tên sản phẩm', max_length=200)
    product_sku = models.CharField('SKU', max_length=50)
    option = models.ForeignKey('products.ProductOption', verbose_name='Loại (cũ)', null=True, blank=True,
                               on_delete=models.SET_NULL, related_name='order_items')
    variant = models.ForeignKey('products.ProductVariant', verbose_name='Biến thể', null=True, blank=True,
                                on_delete=models.SET_NULL, related_name='order_items')
    option_name = models.CharField('Phân loại', max_length=100, blank=True)
    color_name = models.CharField('Màu sắc', max_length=60, blank=True)
    warranty_name = models.CharField('Gói bảo hành', max_length=80, blank=True)
    warranty_months = models.PositiveSmallIntegerField('Bảo hành (tháng)', null=True, blank=True)
    warranty_price = models.PositiveIntegerField('Phí bảo hành', default=0)
    product_image = models.CharField('Ảnh', max_length=255, blank=True)
    unit_price = models.PositiveIntegerField('Đơn giá')
    quantity = models.PositiveIntegerField('Số lượng')
    line_total = models.PositiveIntegerField('Thành tiền')

    class Meta:
        verbose_name = 'Sản phẩm trong đơn'
        verbose_name_plural = 'Sản phẩm trong đơn'
        ordering = ['id']

    def __str__(self):
        return f'{self.display_name} × {self.quantity}'

    @property
    def variant_label(self) -> str:
        """"Zin bóc máy – Đen – BH 12 tháng" (bản chụp lúc mua)."""
        warranty = f'BH {self.warranty_months} tháng' if self.warranty_months else ''
        return ' – '.join(p for p in (self.option_name, self.color_name, warranty) if p)

    @property
    def display_name(self) -> str:
        return f'{self.product_name} – {self.variant_label}' if self.variant_label else self.product_name


class OrderStatusHistory(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name='status_history')
    from_status = models.CharField('Từ', max_length=20, blank=True)
    to_status = models.CharField('Sang', max_length=20)
    class Source(models.TextChoices):
        ADMIN = 'admin', 'Quản trị viên'
        SYSTEM = 'system', 'Hệ thống'
        CUSTOMER = 'customer', 'Khách hàng'
        PAYMENT = 'payment', 'Cổng thanh toán'

    changed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    source = models.CharField('Nguồn', max_length=10, choices=Source.choices, blank=True)
    note = models.CharField('Ghi chú', max_length=500, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = 'Lịch sử trạng thái'
        verbose_name_plural = 'Lịch sử trạng thái'
        ordering = ['created_at', 'id']

    def __str__(self):
        return f'{self.order}: {self.from_status or "—"} → {self.to_status}'

    @property
    def actor_label(self) -> str:
        """Người thực hiện hiển thị ở Admin: tên admin / khách, "Hệ thống" cho bước tự động."""
        if self.source == self.Source.PAYMENT:
            return 'Cổng thanh toán'
        if self.changed_by_id and self.source != self.Source.SYSTEM:
            return self.changed_by.display_name
        return 'Hệ thống'

    @property
    def customer_actor_label(self) -> str:
        if self.source == self.Source.CUSTOMER or (self.changed_by_id and not self.changed_by.is_staff
                                                    and self.source != self.Source.SYSTEM):
            return 'Bạn'
        if self.source == self.Source.ADMIN or (self.changed_by_id and self.changed_by.is_staff):
            return 'Shop'
        return 'Cổng thanh toán' if self.source == self.Source.PAYMENT else 'Hệ thống'

    @property
    def customer_to_status_label(self) -> str:
        return Order.CUSTOMER_LABELS.get(self.to_status) or self.to_status_label

    @property
    def to_status_label(self) -> str:
        return Order.Status(self.to_status).label if self.to_status in Order.Status.values else self.to_status
