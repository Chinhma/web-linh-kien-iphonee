"""Nghiệp vụ đơn hàng: tạo đơn (checkout), máy trạng thái, hủy đơn quá hạn thanh toán.

Mọi thay đổi `Order.status` đều phải đi qua `change_order_status()` (= transition_order) – không nơi nào khác gán trực tiếp.
Luồng: Chờ thanh toán (online) → Chờ duyệt → Đã xác nhận → Chuẩn bị → Đang giao → Giao thành công,
nhánh lỗi: Đang giao → Giao không thành công → Đang hoàn về → Đã hoàn về; hủy: Chờ thanh toán / Chờ duyệt → Đã hủy.
"""

from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from cart.models import CartItem
from cart.services import variant_is_sellable
from core.models import StoreSetting
from inventory.models import InventoryTransaction
from inventory.services import StockError, adjust_stock
from core.constants import WARRANTY_MONTHS
from products.models import Product, ProductVariant
from promotions import services as coupon_services

from .models import Order, OrderItem, OrderStatusHistory

S = Order.Status
PS = Order.PaymentStatus


class OrderError(Exception):
    def __init__(self, message: str, errors: dict | None = None, code: str = 'ORDER_ERROR'):
        super().__init__(message)
        self.message = message
        self.errors = errors or {}
        self.code = code


# ---------------------------------------------------------------- Phí vận chuyển
def calculate_shipping_fee(shipping_method: str, amount_after_discount: int) -> int:
    """Tiêu chuẩn: miễn phí nếu (tạm tính – giảm giá) ≥ ngưỡng. Nhanh: luôn tính phí."""
    store = StoreSetting.get_solo()
    if shipping_method == Order.ShippingMethod.EXPRESS:
        return store.shipping_fee_express
    if amount_after_discount >= store.free_shipping_threshold:
        return 0
    return store.shipping_fee_standard


@dataclass
class CheckoutData:
    recipient_name: str
    recipient_phone: str
    recipient_email: str
    province_code: str
    province_name: str
    ward_code: str
    ward_name: str
    street_address: str
    note: str = ''
    shipping_method: str = Order.ShippingMethod.STANDARD
    payment_method: str = Order.PaymentMethod.COD
    coupon_code: str = ''


# ---------------------------------------------------------------- Tạo đơn
def create_order(user, data: CheckoutData, idempotency_key: str) -> Order:
    """Tạo đơn hàng từ các sản phẩm đã chọn trong giỏ – toàn bộ trong một transaction.

    1. Cùng idempotency_key -> trả lại đơn đã tạo (chống bấm Đặt hàng 2 lần).
    2. Khóa sản phẩm, kiểm tra còn bán & đủ tồn kho (lỗi -> rollback toàn bộ).
    3. Trừ kho bằng UPDATE có điều kiện (chống bán vượt tồn kho), ghi InventoryTransaction.
    4. Tính lại giá, coupon, phí ship HOÀN TOÀN ở backend (bỏ qua giá trình duyệt gửi lên).
    5. Tạo Order + OrderItem (snapshot) + lịch sử trạng thái + CouponUsage, xóa dòng giỏ đã đặt.
    """
    if idempotency_key:
        existing = Order.objects.filter(idempotency_key=idempotency_key, user=user).first()
        if existing:
            return existing

    with transaction.atomic():
        cart_items = list(CartItem.objects.filter(cart__user=user, is_selected=True).select_related('product'))
        if not cart_items:
            raise OrderError('Vui lòng chọn sản phẩm để thanh toán.', code='EMPTY_SELECTION')
        product_ids = [ci.product_id for ci in cart_items]
        products = {p.pk: p for p in Product.objects.select_for_update().select_related('category').filter(pk__in=product_ids)}
        # Khóa biến thể để kiểm tra & trừ tồn kho theo biến thể (không tin dữ liệu trình duyệt)
        variants = {v.pk: v for v in ProductVariant.objects.select_for_update().select_related('option', 'color').filter(
            pk__in=[ci.variant_id for ci in cart_items if ci.variant_id])}
        for ci in cart_items:
            if ci.variant_id:
                ci.variant = variants[ci.variant_id]

        errors = {}
        for ci in cart_items:
            product = products.get(ci.product_id)
            if product is None or product.status != Product.Status.ACTIVE or not product.category.is_active:
                errors[str(ci.product_id)] = f'"{ci.product.name}" đã ngừng kinh doanh.'
            elif product.stock_quantity < ci.quantity:
                errors[str(ci.product_id)] = f'"{product.name}" chỉ còn {product.stock_quantity} sản phẩm.'
            elif ci.variant_id and not variant_is_sellable(ci.variant):
                errors[str(ci.product_id)] = f'"{product.name} – {ci.variant.label}" đã ngừng bán.'
            elif ci.variant_id and ci.variant.stock < ci.quantity:
                errors[str(ci.product_id)] = f'"{product.name} – {ci.variant.label}" chỉ còn {ci.variant.stock} sản phẩm.'
            elif not ci.variant_id and product.variants.filter(is_active=True).exists():
                errors[str(ci.product_id)] = f'Vui lòng chọn lại loại màn / màu cho "{product.name}".'
        if errors:
            raise OrderError('Một số sản phẩm không đủ điều kiện đặt hàng.', errors, code='OUT_OF_STOCK')

        def unit_price(ci) -> int:  # Giá luôn tính lại ở backend theo biến thể (BH 12 tháng miễn phí)
            ci.product = products[ci.product_id]
            return ci.unit_price

        subtotal = sum(unit_price(ci) * ci.quantity for ci in cart_items)
        discount, coupon = 0, None
        if data.coupon_code:
            ok, discount, message, coupon = coupon_services.validate_coupon(data.coupon_code, user, subtotal)
            if not ok:
                raise OrderError(message, {'coupon': message}, code='COUPON_INVALID')
        shipping_fee = calculate_shipping_fee(data.shipping_method, subtotal - discount)
        total = subtotal - discount + shipping_fee

        now = timezone.now()
        online = data.payment_method != Order.PaymentMethod.COD
        order = Order.objects.create(
            user=user,
            status=S.AWAITING_PAYMENT if online else S.PENDING,  # online chưa trả tiền KHÔNG vào hàng chờ duyệt
            status_changed_at=now,
            payment_method=data.payment_method,
            payment_status=PS.PENDING if online else PS.UNPAID,
            payment_expires_at=(now + timedelta(minutes=settings.BANK_TRANSFER_EXPIRE_MINUTES
                                                if data.payment_method == Order.PaymentMethod.BANK_TRANSFER
                                                else settings.PAYMENT_TIMEOUT_MINUTES)) if online else None,
            shipping_method=data.shipping_method,
            recipient_name=data.recipient_name, recipient_phone=data.recipient_phone,
            recipient_email=data.recipient_email, province_code=data.province_code, province_name=data.province_name,
            ward_code=data.ward_code, ward_name=data.ward_name, street_address=data.street_address, note=data.note,
            subtotal=subtotal, discount_amount=discount, shipping_fee=shipping_fee, total=total,
            coupon=coupon, coupon_code=coupon.code if coupon else '',
            idempotency_key=idempotency_key or None,
        )
        for ci in cart_items:
            product = products[ci.product_id]
            try:
                adjust_stock(product, -ci.quantity, InventoryTransaction.Type.EXPORT_ORDER, user,
                             f'Xuất kho cho đơn {order.code}', order=order)
            except StockError as exc:
                raise OrderError(str(exc), {str(product.pk): str(exc)}, code='OUT_OF_STOCK')
            if ci.variant_id:  # Trừ tồn biến thể bằng UPDATE có điều kiện (chống bán vượt tồn)
                if not ProductVariant.objects.filter(pk=ci.variant_id, stock__gte=ci.quantity).update(
                        stock=F('stock') - ci.quantity):
                    msg = f'"{product.name} – {ci.variant.label}" không đủ hàng.'
                    raise OrderError(msg, {str(product.pk): msg}, code='OUT_OF_STOCK')
            v = ci.variant if ci.variant_id else None
            image = product.primary_image
            OrderItem.objects.create(  # Bản chụp lúc mua: loại màn, màu, số tháng BH, giá
                order=order, product=product, product_name=product.name, product_sku=(v.sku if v and v.sku else product.sku),
                variant=v, option=v.option if v else None,
                option_name=v.option.name if v and v.option_id else '', color_name=v.color.name if v and v.color_id else '',
                warranty_months=WARRANTY_MONTHS,
                product_image=(v.image.name if v and v.image else (image.image.name if image else '')),
                unit_price=unit_price(ci), quantity=ci.quantity,
                line_total=unit_price(ci) * ci.quantity,
            )
        OrderStatusHistory.objects.create(order=order, from_status='', to_status=order.status, changed_by=user,
                                          source='customer', note='Khách hàng đặt hàng', created_at=now)
        if coupon:
            coupon_services.record_usage(coupon, user, order, discount)
        CartItem.objects.filter(pk__in=[ci.pk for ci in cart_items]).delete()
    return order


# ---------------------------------------------------------------- Máy trạng thái
# Vai trò thực hiện bước chuyển (ghi vào OrderStatusHistory.source)
ADMIN, CUSTOMER, SYSTEM, PAYMENT = 'admin', 'customer', 'system', 'payment'

# (từ, sang) -> tập vai trò được phép. Mọi bước khác bị từ chối.
TRANSITIONS: dict[tuple[str, str], set[str]] = {
    (S.AWAITING_PAYMENT, S.PENDING): {PAYMENT, SYSTEM},      # thanh toán online thành công
    (S.AWAITING_PAYMENT, S.CANCELLED): {CUSTOMER, SYSTEM},   # khách hủy / quá hạn thanh toán
    (S.PENDING, S.CONFIRMED): {ADMIN},                       # admin duyệt
    (S.PENDING, S.CANCELLED): {ADMIN, CUSTOMER},             # admin từ chối / khách hủy
    (S.CONFIRMED, S.PREPARING): {SYSTEM, ADMIN},
    (S.PREPARING, S.SHIPPING): {SYSTEM, ADMIN},
    (S.SHIPPING, S.DELIVERED): {SYSTEM, ADMIN},
    (S.SHIPPING, S.DELIVERY_FAILED): {ADMIN},                # admin báo giao không thành công
    (S.DELIVERY_FAILED, S.RETURNING): {SYSTEM, ADMIN},
    (S.RETURNING, S.RETURNED): {SYSTEM, ADMIN},
}
# Bước tự động (đơn vị vận chuyển cập nhật) sau khi admin duyệt
AUTO_NEXT = {S.CONFIRMED: S.PREPARING, S.PREPARING: S.SHIPPING, S.SHIPPING: S.DELIVERED,
             S.DELIVERY_FAILED: S.RETURNING, S.RETURNING: S.RETURNED}
CARRIER_NOTE = 'Đơn vị vận chuyển cập nhật'
FINAL_STATUSES = {S.DELIVERED, S.RETURNED, S.CANCELLED}

ACTION_LABELS = {
    S.CONFIRMED: 'Duyệt đơn', S.PREPARING: 'Chuyển sang Chuẩn bị hàng', S.SHIPPING: 'Chuyển sang Đang giao',
    S.DELIVERED: 'Xác nhận giao thành công', S.DELIVERY_FAILED: 'Báo giao không thành công',
    S.RETURNING: 'Chuyển sang Đang hoàn về', S.RETURNED: 'Xác nhận đã hoàn về shop', S.CANCELLED: 'Từ chối đơn',
}
REJECT_REASONS = ['Hết hàng', 'Không liên hệ được khách', 'Thông tin giao hàng không hợp lệ', 'Nghi ngờ đơn ảo']
FAILED_REASONS = ['Khách không nghe máy', 'Khách từ chối nhận', 'Sai địa chỉ']


def actor_role(actor, source: str | None = None) -> str:
    if source:
        return source
    if actor is None:
        return SYSTEM
    return ADMIN if actor.is_staff else CUSTOMER


def can_transition(order: Order, new_status: str, actor, source: str | None = None) -> tuple[bool, str]:
    role = actor_role(actor, source)
    allowed = TRANSITIONS.get((order.status, new_status))
    if not allowed:
        new_label = S(new_status).label if new_status in S.values else new_status
        return False, f'Không thể chuyển trạng thái từ "{order.get_status_display()}" sang "{new_label}".'
    if role not in allowed:
        return False, 'Bạn không có quyền thực hiện thao tác này với đơn hàng.'
    if role == CUSTOMER and (actor is None or order.user_id != actor.pk):
        return False, 'Không tìm thấy đơn hàng.'
    if new_status == S.CONFIRMED and order.is_online_payment and order.payment_status != PS.PAID:
        return False, 'Đơn thanh toán online phải được thanh toán trước khi duyệt.'
    return True, ''


def available_transitions(order: Order, actor) -> list[tuple[str, str]]:
    """Các nút hợp lệ cho actor trên trang chi tiết đơn (admin chuyển tay khi cần)."""
    return [(to_status, ACTION_LABELS[to_status]) for (from_status, to_status) in TRANSITIONS
            if from_status == order.status and can_transition(order, to_status, actor)[0]]


def _default_cancel_reason(role: str, old_status: str) -> str:
    if role == CUSTOMER:
        return Order.CancelReason.CUSTOMER_CANCELLED
    if role == ADMIN and old_status == S.PENDING:
        return Order.CancelReason.REJECTED_BY_ADMIN
    return Order.CancelReason.OTHER


def change_order_status(order: Order, new_status: str, actor=None, note: str = '', *, source: str | None = None,
                        cancel_reason: str = '', failed_reason: str = '', at=None) -> Order:
    """Hàm DUY NHẤT đổi trạng thái đơn (= transition_order): kiểm tra bảng chuyển trạng thái, ghi mốc thời gian, lịch sử,
    xử lý kho / coupon / thanh toán / hoàn tiền – tất cả trong transaction.atomic().

    Chống chạy trùng (2 request cùng lúc, gọi lại 2 lần): khóa đơn (select_for_update) VÀ đổi trạng thái bằng UPDATE có
    điều kiện `status = trạng thái cũ` (SQLite không có khóa dòng) – request đến sau cập nhật 0 dòng -> bị từ chối,
    nên không trừ/cộng kho hay ghi lịch sử 2 lần.
    """
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order.pk)
        ok, message = can_transition(order, new_status, actor, source)
        if not ok:
            raise OrderError(message, code='INVALID_TRANSITION')
        role = actor_role(actor, source)
        old_status = order.status
        note = (note or '').strip()
        failed_reason = (failed_reason or '').strip() or (note if new_status == S.DELIVERY_FAILED else '')
        if (old_status, new_status) == (S.PENDING, S.CANCELLED) and role == ADMIN and not note:
            raise OrderError('Vui lòng chọn hoặc nhập lý do từ chối đơn.', {'note': 'Bắt buộc'}, code='REASON_REQUIRED')
        if new_status == S.DELIVERY_FAILED and not failed_reason:
            raise OrderError('Vui lòng chọn lý do giao không thành công.', {'note': 'Bắt buộc'}, code='REASON_REQUIRED')
        now = at or timezone.now()
        # Compare-and-swap: chỉ đổi nếu đơn VẪN ở trạng thái cũ
        if not Order.objects.filter(pk=order.pk, status=old_status).update(status=new_status, status_changed_at=now):
            raise OrderError('Đơn vừa được cập nhật bởi thao tác khác, vui lòng tải lại trang.', code='CONFLICT')
        order.status, order.status_changed_at = new_status, now
        fields = ['updated_at']
        if new_status == S.CONFIRMED:
            order.confirmed_at = now
            fields.append('confirmed_at')
        elif new_status == S.SHIPPING:
            order.shipped_at = now
            fields.append('shipped_at')
        elif new_status == S.DELIVERED:
            order.delivered_at = now
            fields.append('delivered_at')
            if order.payment_method == Order.PaymentMethod.COD:  # shipper đã thu tiền
                order.payment_status = PS.PAID
                order.paid_at = now
                fields += ['payment_status', 'paid_at']
                order.payments.filter(status='pending').update(status='success', paid_at=now)
            for item in order.items.all():
                if item.product_id:
                    Product.objects.filter(pk=item.product_id).update(sold_count=F('sold_count') + item.quantity)
        elif new_status == S.DELIVERY_FAILED:
            order.failed_reason = failed_reason[:255]
            fields.append('failed_reason')
        elif new_status == S.RETURNED:
            order.returned_at = now
            fields.append('returned_at')
            _restock(order, actor, InventoryTransaction.Type.RETURN_SHIPMENT, f'Hoàn hàng về kho – đơn {order.code}')
            fields += _flag_refund_if_paid(order)
        elif new_status == S.CANCELLED:
            order.cancelled_at = now
            order.cancel_note = note
            order.cancel_reason = cancel_reason or _default_cancel_reason(role, old_status)
            order.cancelled_by = {CUSTOMER: 'customer', ADMIN: 'admin'}.get(role, 'system')
            fields += ['cancelled_at', 'cancel_note', 'cancel_reason', 'cancelled_by']
            _restock(order, actor)
            coupon_services.release_usage(order)
            if order.payment_status == PS.PAID:
                fields += _flag_refund_if_paid(order)
            elif order.payment_status in (PS.PENDING, PS.FAILED):
                order.payment_status = PS.FAILED if order.payment_status == PS.FAILED else PS.UNPAID
                order.payments.filter(status='pending').update(status='cancelled')
                fields.append('payment_status')
        order.save(update_fields=sorted(set(fields)))
        OrderStatusHistory.objects.create(order=order, from_status=old_status, to_status=new_status, changed_by=actor,
                                          source=role, note=(note or failed_reason)[:500], created_at=now)
        transaction.on_commit(lambda: _notify_customer(order.pk, new_status))
    return order


transition_order = change_order_status  # tên theo spec


def _flag_refund_if_paid(order: Order) -> list[str]:
    """Đơn đã thu tiền mà bị hủy / hoàn về -> Cần hoàn tiền (admin tự chuyển trả rồi bấm "Đánh dấu đã hoàn tiền")."""
    if order.payment_status != PS.PAID or order.refund_status == Order.RefundStatus.REFUNDED:
        return []
    order.payment_status = PS.REFUND_PENDING
    order.refund_status = Order.RefundStatus.PENDING_REFUND
    return ['payment_status', 'refund_status']


def _restock(order: Order, actor, tx_type=InventoryTransaction.Type.RETURN_CANCEL, note: str = '') -> None:
    for item in order.items.select_related('product'):
        if item.product_id:
            adjust_stock(item.product, item.quantity, tx_type, actor, note or f'Hoàn kho do hủy đơn {order.code}', order=order)
            if item.variant_id:
                ProductVariant.objects.filter(pk=item.variant_id).update(stock=F('stock') + item.quantity)


CUSTOMER_MAIL = {
    S.CONFIRMED: ('đã được xác nhận', 'Shop đã xác nhận đơn hàng và đang chuẩn bị hàng cho bạn.'),
    S.SHIPPING: ('đang được giao', 'Đơn hàng đã được bàn giao cho đơn vị vận chuyển.'),
    S.DELIVERED: ('đã giao thành công', 'Cảm ơn bạn đã mua sắm tại iParts Store!'),
    S.DELIVERY_FAILED: ('giao không thành công', 'Đơn vị vận chuyển chưa giao được đơn hàng. Shop sẽ liên hệ với bạn.'),
}


def _notify_customer(order_pk: int, new_status: str) -> None:
    """Email cho khách (dùng EMAIL_BACKEND đang cấu hình; lỗi gửi mail không ảnh hưởng đơn)."""
    from django.core.mail import send_mail

    order = Order.objects.filter(pk=order_pk).first()
    if order is None or not order.recipient_email:
        return
    if new_status in CUSTOMER_MAIL:
        title, body = CUSTOMER_MAIL[new_status]
        if new_status == S.DELIVERY_FAILED and order.failed_reason:
            body += f'\nLý do: {order.failed_reason}'
    elif new_status == S.CANCELLED and order.cancel_reason == Order.CancelReason.REJECTED_BY_ADMIN:
        title = 'bị từ chối'
        body = f'Lý do: {order.cancel_note}'
        if order.needs_refund:
            body += '\nShop sẽ hoàn tiền cho bạn trong thời gian sớm nhất.'
    else:
        return
    send_mail(f'[iParts Store] Đơn hàng {order.code} {title}', f'{body}\nMã đơn: {order.code}', None,
              [order.recipient_email], fail_silently=True)


def on_payment_success(order: Order, note: str = 'Thanh toán online thành công') -> Order:
    """Gọi SAU khi đã đánh dấu đơn paid (IPN / return / webhook): Chờ thanh toán -> Chờ duyệt."""
    if order.status == S.AWAITING_PAYMENT:
        return change_order_status(order, S.PENDING, None, note, source=PAYMENT)
    return order


def mark_refunded(order: Order, actor, note: str) -> Order:
    """Admin xác nhận đã hoàn tiền ngoài hệ thống (Cần hoàn tiền -> Đã hoàn tiền)."""
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order.pk)
        if order.payment_status != PS.REFUND_PENDING and order.refund_status != Order.RefundStatus.PENDING_REFUND:
            raise OrderError('Đơn không ở trạng thái cần hoàn tiền.')
        now = timezone.now()
        order.payment_status = PS.REFUNDED
        order.refund_status = Order.RefundStatus.REFUNDED
        order.refunded_at = now
        order.refund_note = (note or '')[:500]
        order.save(update_fields=['payment_status', 'refund_status', 'refunded_at', 'refund_note', 'updated_at'])
        order.payments.filter(status='success').update(status='refunded')
        OrderStatusHistory.objects.create(order=order, from_status=order.status, to_status=order.status,
                                          changed_by=actor, source=ADMIN, note=f'Đã hoàn tiền. {note}'.strip()[:500])
    return order


def expire_unpaid_orders() -> int:
    """Hủy các đơn online quá hạn thanh toán (hoàn kho, hoàn lượt coupon). Trả về số đơn đã hủy."""
    expired = Order.objects.filter(
        status=S.AWAITING_PAYMENT, payment_status__in=[PS.PENDING, PS.FAILED],
        payment_expires_at__lt=timezone.now(),
    ).exclude(payment_method=Order.PaymentMethod.COD)
    count = 0
    for order in expired:
        try:
            change_order_status(order, S.CANCELLED, None, 'Quá hạn thanh toán', cancel_reason=Order.CancelReason.PAYMENT_EXPIRED)
            count += 1
        except OrderError:
            continue
    return count


# ---------------------------------------------------------------- Tự động chuyển trạng thái (đơn vị vận chuyển)
ADVANCE_LOCK_KEY = 'orders:auto-advance-lock'


def advance_due_orders(now=None, catch_up: bool = False) -> int:
    """Chuyển các đơn đã quá ORDER_AUTO_PROGRESS_SECONDS giây kể từ lần đổi trạng thái gần nhất sang bước kế tiếp.

    - Mặc định: mỗi đơn đi ĐÚNG MỘT bước mỗi lần gọi (mốc thời gian = lúc gọi).
    - catch_up=True (lệnh advance_orders): đơn bị bỏ lâu đi dồn đủ số bước đã quá hạn, mỗi bước ghi lịch sử lùi đúng mốc.
    - ORDER_AUTO_PROGRESS_SECONDS = 0 -> không làm gì (admin chuyển tay).
    Trả về số bước đã chuyển.
    """
    seconds = int(getattr(settings, 'ORDER_AUTO_PROGRESS_SECONDS', 0) or 0)
    if seconds <= 0:
        return 0
    now = now or timezone.now()
    step = timedelta(seconds=seconds)
    pks = list(Order.objects.filter(status__in=list(AUTO_NEXT), status_changed_at__lte=now - step)
               .order_by('status_changed_at').values_list('pk', flat=True)[:200])
    moved = 0
    for pk in pks:
        while True:
            order = Order.objects.filter(pk=pk).only('pk', 'status', 'status_changed_at').first()
            if order is None or order.status not in AUTO_NEXT or not order.status_changed_at \
                    or order.status_changed_at > now - step:
                break
            at = order.status_changed_at + step if catch_up else now
            try:
                change_order_status(order, AUTO_NEXT[order.status], None, CARRIER_NOTE, source=SYSTEM, at=at)
            except OrderError:  # đơn vừa bị request khác chuyển -> bỏ qua
                break
            moved += 1
            if not catch_up:
                break
    return moved


def maybe_advance_due_orders() -> int:
    """Gọi "lười" khi mở trang / API polling – tối đa 1 lần mỗi 3 giây (khóa bằng cache)."""
    from django.core.cache import cache

    if int(getattr(settings, 'ORDER_AUTO_PROGRESS_SECONDS', 0) or 0) <= 0:
        return 0
    if not cache.add(ADVANCE_LOCK_KEY, 1, 3):
        return 0
    try:
        return advance_due_orders()
    except Exception:  # không bao giờ làm hỏng trang vì lỗi chuyển trạng thái tự động
        import logging
        logging.getLogger('iparts').exception('Lỗi khi tự chuyển trạng thái đơn')
        return 0


def reorder(user, order: Order) -> int:
    """Mua lại: thêm các sản phẩm của đơn cũ vào giỏ (bỏ qua sản phẩm không còn bán)."""
    from cart.services import CartError, add_to_cart

    added = 0
    for item in order.items.all():
        if not item.product_id:
            continue
        # Đúng biến thể cũ; nếu đã bị xóa thì tìm biến thể cùng tên loại màn + màu
        variant_id = (item.product.variants.filter(pk=item.variant_id, is_active=True).values_list('pk', flat=True).first()
                      or item.product.variants.filter(option__name=item.option_name or None, color__name=item.color_name or None,
                                                      is_active=True).values_list('pk', flat=True).first())
        try:
            add_to_cart(user, item.product_id, item.quantity, variant_id=variant_id)
            added += 1
        except CartError:
            continue
    return added
