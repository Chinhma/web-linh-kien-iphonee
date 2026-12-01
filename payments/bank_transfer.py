"""Chuyển khoản ngân hàng VietQR + xác nhận tự động qua webhook SePay.

Luồng: khách quét VietQR (nội dung = order.payment_code, vd IPS000123) -> tiền vào tài khoản chủ shop -> SePay gọi
POST /thanh-toan/webhook/sepay/ -> process_sepay_webhook(): lưu BankTransaction, khớp mã + số tiền, đánh dấu đơn đã thanh toán.

An toàn:
- Mọi giao dịch đều được lưu (kể cả không khớp) để đối soát; chống xử lý trùng theo id SePay (unique).
- Khóa đơn bằng select_for_update; đơn đã hủy / quá hạn không tự mở lại (status = late, admin xử lý).
- Chuyển thiếu tiền -> amount_mismatch, đơn vẫn chưa thanh toán. Sai số tài khoản nhận -> unmatched.
"""
import logging
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from urllib.parse import quote, urlencode

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from orders.models import Order, OrderStatusHistory

from .models import BankTransaction, Payment

logger = logging.getLogger('iparts')
PS = Order.PaymentStatus
TX = BankTransaction.Status

BANK_NAMES = {
    'MB': 'MB Bank (Quân Đội)', 'VCB': 'Vietcombank', 'TCB': 'Techcombank', 'ACB': 'ACB', 'BIDV': 'BIDV',
    'ICB': 'VietinBank', 'VBA': 'Agribank', 'TPB': 'TPBank', 'VPB': 'VPBank', 'STB': 'Sacombank', 'VIB': 'VIB',
    'MSB': 'MSB', 'SHB': 'SHB', 'OCB': 'OCB', 'HDB': 'HDBank', 'SCB': 'SCB', 'EIB': 'Eximbank', 'LPB': 'LPBank',
}


class WebhookError(Exception):
    """Payload không hợp lệ (thiếu id...)."""


# ---------------------------------------------------------------- cấu hình
def bank_config() -> dict:
    """Thông tin tài khoản nhận tiền: ưu tiên Cài đặt cửa hàng (DB), trống thì lấy .env. API key KHÔNG ở đây."""
    from core.models import StoreSetting

    store = StoreSetting.get_solo()
    bin_code = (store.bank_bin_code or settings.BANK_BIN_CODE or '').strip().upper()
    return {
        'bin': bin_code,
        'bank_name': BANK_NAMES.get(bin_code, bin_code),
        'account_no': (store.bank_account_no or settings.BANK_ACCOUNT_NO or '').strip().replace(' ', ''),
        'account_name': (store.bank_account_name or settings.BANK_ACCOUNT_NAME or '').strip().upper(),
    }


def is_configured() -> bool:
    cfg = bank_config()
    return bool(settings.BANK_TRANSFER_ENABLED and cfg['bin'] and cfg['account_no'] and cfg['account_name']
                and settings.SEPAY_WEBHOOK_API_KEY)


def qr_image_url(order: Order) -> str:
    """Ảnh VietQR (img.vietqr.io) – số tiền + nội dung chuyển khoản điền sẵn, tham số đã URL-encode."""
    cfg = bank_config()
    query = urlencode({'amount': int(order.total), 'addInfo': order.payment_code, 'accountName': cfg['account_name']})
    return f"https://img.vietqr.io/image/{quote(cfg['bin'], safe='')}-{quote(cfg['account_no'], safe='')}-compact2.png?{query}"


# ---------------------------------------------------------------- mã thanh toán
def code_regex():
    """IPS + 3–10 chữ số, không phân biệt hoa thường; không ăn tiếp chữ số phía sau."""
    return re.compile(rf'{re.escape(settings.PAYMENT_CODE_PREFIX)}(\d{{3,10}})(?!\d)', re.IGNORECASE)


def extract_payment_code(code_field, content) -> str:
    """Ưu tiên trường `code` SePay đã tách; trống (null / "") thì tìm trong nội dung chuyển khoản.
    Nhiều ứng viên (vd nội dung có cả mã đơn IPS261119A7K3Q) -> chọn mã đang thuộc về một đơn có thật."""
    code = str(code_field or '').strip().upper()
    if code and code_regex().fullmatch(code):
        return code
    candidates = [f'{settings.PAYMENT_CODE_PREFIX}{m.group(1)}' for m in code_regex().finditer(str(content or ''))]
    if not candidates:
        return ''
    existing = set(Order.objects.filter(payment_code__in=candidates).values_list('payment_code', flat=True))
    return next((c for c in candidates if c in existing), candidates[0])


# ---------------------------------------------------------------- hết hạn
def is_overdue(order: Order) -> bool:
    return (order.is_bank_transfer and order.status == Order.Status.AWAITING_PAYMENT
            and order.payment_status in (PS.PENDING, PS.FAILED, PS.UNPAID)
            and order.payment_expires_at is not None and order.payment_expires_at <= timezone.now())


def expire_if_overdue(order: Order) -> Order:
    """Xử lý hết hạn ngay khi khách mở trang / hỏi trạng thái (không phụ thuộc cron): hủy đơn + hoàn kho."""
    from orders.services import OrderError, change_order_status

    if is_overdue(order):
        try:
            order = change_order_status(order, Order.Status.CANCELLED, None, 'Quá hạn thanh toán chuyển khoản',
                                        cancel_reason=Order.CancelReason.PAYMENT_EXPIRED)
        except OrderError:
            order.refresh_from_db()
    return order


def expire_overdue_orders() -> int:
    """Dùng cho lệnh expire_bank_transfer_orders."""
    count = 0
    qs = Order.objects.filter(payment_method=Order.PaymentMethod.BANK_TRANSFER, status=Order.Status.AWAITING_PAYMENT,
                              payment_status__in=[PS.PENDING, PS.FAILED, PS.UNPAID], payment_expires_at__lte=timezone.now())
    for order in qs:
        if expire_if_overdue(order).status == Order.Status.CANCELLED:
            count += 1
    return count


def payment_state(order: Order) -> str:
    """'paid' | 'expired' | 'unpaid' cho trang QR của khách."""
    if order.payment_status in (PS.PAID, PS.REFUND_PENDING, PS.REFUNDED):
        return 'paid'
    if order.status == Order.Status.CANCELLED:
        return 'expired'
    return 'unpaid'


# ---------------------------------------------------------------- ghi nhận thanh toán
def ensure_payment_record(order: Order) -> Payment:
    """Mỗi đơn chuyển khoản có đúng 1 Payment (transaction_ref = payment_code) để hiện ở trang Thanh toán của Admin."""
    payment, _ = Payment.objects.get_or_create(
        transaction_ref=order.payment_code,
        defaults={'order': order, 'method': Order.PaymentMethod.BANK_TRANSFER, 'amount': order.total})
    return payment


def mark_paid(order: Order, actor=None, note: str = '', bank_tx: BankTransaction | None = None) -> bool:
    """Đánh dấu đơn đã thanh toán (gọi trong transaction, đơn đã khóa). Trả False nếu đơn đã thanh toán trước đó."""
    order = Order.objects.select_for_update().get(pk=order.pk)
    if order.payment_status == PS.PAID:
        return False
    now = timezone.now()
    order.payment_status = PS.PAID
    order.paid_at = now
    order.save(update_fields=['payment_status', 'paid_at', 'updated_at'])
    payment = ensure_payment_record(order)
    payment.status = Payment.Status.SUCCESS
    payment.paid_at = now
    if bank_tx is not None:
        payment.gateway_transaction_id = bank_tx.reference_code or str(bank_tx.sepay_id)
        payment.gateway_response_code = bank_tx.status
        payment.raw_response = {'sepay_id': bank_tx.sepay_id, 'amount_in': bank_tx.amount_in, 'content': bank_tx.content}
    payment.save()
    OrderStatusHistory.objects.create(order=order, from_status=order.status, to_status=order.status, changed_by=actor,
                                      source='admin' if actor else 'payment', note=(note or 'Đã nhận tiền chuyển khoản')[:500])
    from orders.services import on_payment_success
    on_payment_success(order, 'Đã nhận tiền chuyển khoản – đơn chuyển sang chờ shop duyệt')
    return True


def _to_int_amount(value) -> int:
    try:
        return int(Decimal(str(value)))
    except (InvalidOperation, ValueError, TypeError):
        return 0


def _parse_date(value):
    try:
        dt = datetime.strptime(str(value), '%Y-%m-%d %H:%M:%S')
    except (TypeError, ValueError):
        return None
    return timezone.make_aware(dt) if timezone.is_naive(dt) else dt


def process_sepay_webhook(payload: dict) -> BankTransaction | None:
    """Xử lý 1 webhook SePay. Trả về BankTransaction đã lưu, hoặc None nếu bỏ qua (tiền ra / id đã xử lý)."""
    if str(payload.get('transferType', '')).lower() != 'in':
        return None  # chỉ quan tâm tiền vào
    try:
        sepay_id = int(payload['id'])
    except (KeyError, TypeError, ValueError):
        raise WebhookError('Thiếu hoặc sai trường id')

    try:
        with transaction.atomic():
            if BankTransaction.objects.filter(sepay_id=sepay_id).exists():
                logger.info('SePay #%s đã xử lý trước đó – bỏ qua (gửi lại).', sepay_id)
                return None
            amount = _to_int_amount(payload.get('transferAmount'))
            tx = BankTransaction.objects.create(
                sepay_id=sepay_id, gateway=str(payload.get('gateway') or '')[:50],
                account_number=str(payload.get('accountNumber') or '')[:50],
                transaction_date=_parse_date(payload.get('transactionDate')), amount_in=amount,
                content=str(payload.get('content') or ''), reference_code=str(payload.get('referenceCode') or '')[:100],
                code=str(payload.get('code') or '')[:30], raw_payload=payload, status=TX.UNMATCHED)
            _match(tx, payload)
            tx.save()
    except IntegrityError:  # 2 request cùng id chạy song song
        logger.info('SePay #%s trùng (song song) – bỏ qua.', sepay_id)
        return None
    logger.info('SePay #%s: %sđ, mã=%s -> %s%s', sepay_id, tx.amount_in, tx.code or '-', tx.status,
                f' (đơn {tx.order.code})' if tx.order_id else '')
    return tx


def _match(tx: BankTransaction, payload: dict) -> None:
    """Khớp giao dịch với đơn (đang ở trong transaction). Gán tx.status / tx.order / tx.note."""
    cfg = bank_config()
    account = str(payload.get('accountNumber') or '').replace(' ', '')
    if cfg['account_no'] and account and account != cfg['account_no']:
        tx.note = f'Tiền vào tài khoản {account}, không phải tài khoản nhận tiền đang cấu hình.'
        return
    code = extract_payment_code(payload.get('code'), payload.get('content'))
    tx.code = code
    if not code:
        tx.note = 'Không tìm thấy mã thanh toán trong nội dung chuyển khoản.'
        return
    order = Order.objects.select_for_update().filter(payment_code=code).first()
    if order is None:
        tx.note = f'Không có đơn nào có mã {code}.'
        return
    tx.order = order
    if not order.is_bank_transfer:
        tx.order = None
        tx.note = f'Đơn {order.code} ({code}) không chọn chuyển khoản – cần admin kiểm tra và gán tay.'
        return
    order = expire_if_overdue(order)
    if order.status == Order.Status.CANCELLED:
        tx.status = TX.LATE
        tx.note = 'Tiền về sau khi đơn đã hủy / quá hạn – không tự mở lại đơn, admin xử lý (hoàn tiền hoặc tạo lại đơn).'
        return
    if order.payment_status == PS.PAID:
        tx.status = TX.DUPLICATE
        tx.note = 'Đơn đã được thanh toán trước đó – có thể khách chuyển 2 lần, cần hoàn tiền.'
        return
    if tx.amount_in < order.total:
        tx.status = TX.AMOUNT_MISMATCH
        tx.note = f'Chuyển {tx.amount_in:,}đ, đơn cần {order.total:,}đ (thiếu {order.total - tx.amount_in:,}đ).'.replace(',', '.')
        return
    tx.status = TX.MATCHED
    extra = f' (thừa {tx.amount_in - order.total:,}đ)'.replace(',', '.') if tx.amount_in > order.total else ''
    mark_paid(order, None, f'Đã nhận chuyển khoản {tx.amount_in:,}đ qua SePay #{tx.sepay_id}{extra}'.replace(',', '.'), tx)


# ---------------------------------------------------------------- thao tác của admin
class BankTransferError(Exception):
    pass


def admin_confirm_paid(order: Order, actor, note: str = '') -> None:
    """Nút "Xác nhận đã nhận tiền" ở chi tiết đơn."""
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order.pk)
        if order.status == Order.Status.CANCELLED:
            raise BankTransferError('Đơn đã hủy – không thể xác nhận thanh toán.')
        if not mark_paid(order, actor, f'Admin xác nhận đã nhận tiền chuyển khoản (thủ công). {note}'.strip()):
            raise BankTransferError('Đơn đã được thanh toán trước đó.')


def assign_transaction(tx: BankTransaction, order_code: str, actor) -> Order:
    """Nút "Gán vào đơn" cho giao dịch unmatched / amount_mismatch: xác nhận thanh toán thủ công."""
    code = (order_code or '').strip().upper()
    with transaction.atomic():
        tx = BankTransaction.objects.select_for_update().get(pk=tx.pk)
        if tx.status not in (TX.UNMATCHED, TX.AMOUNT_MISMATCH):
            raise BankTransferError('Chỉ gán được giao dịch "Không tìm thấy đơn" hoặc "Sai số tiền".')
        order = Order.objects.select_for_update().filter(code=code).first() or \
            Order.objects.select_for_update().filter(payment_code=code).first()
        if order is None:
            raise BankTransferError(f'Không tìm thấy đơn "{code}".')
        if order.status == Order.Status.CANCELLED:
            raise BankTransferError(f'Đơn {order.code} đã hủy – không thể gán.')
        if order.payment_status == PS.PAID:
            raise BankTransferError(f'Đơn {order.code} đã được thanh toán.')
        mark_paid(order, actor, f'Admin gán giao dịch SePay #{tx.sepay_id} ({tx.amount_in:,}đ) vào đơn.'.replace(',', '.'), tx)
        tx.order = order
        tx.status = TX.MATCHED
        tx.handled_by = actor
        tx.note = (f'Gán tay bởi {actor.display_name if hasattr(actor, "display_name") else actor} lúc '
                   f'{timezone.localtime().strftime("%d/%m/%Y %H:%M")}. {tx.note}')[:500]
        tx.save(update_fields=['order', 'status', 'handled_by', 'note'])
    return order


def mark_bank_refunded(order: Order, actor, note: str) -> None:
    """Nút "Đánh dấu đã hoàn tiền": chỉ ghi nhận – admin tự chuyển trả trong app ngân hàng."""
    if not note.strip():
        raise BankTransferError('Vui lòng nhập ghi chú hoàn tiền (vd số tiền, mã giao dịch chuyển trả).')
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order.pk)
        if order.refund_status == Order.RefundStatus.REFUNDED:
            raise BankTransferError('Đơn đã được đánh dấu hoàn tiền.')
        received = order.payment_status in (PS.PAID, PS.REFUND_PENDING) or order.bank_transactions.exists()
        if not received:
            raise BankTransferError('Đơn chưa nhận được tiền – không có gì để hoàn.')
        now = timezone.now()
        order.refund_status = Order.RefundStatus.REFUNDED
        order.refunded_at = now
        order.refund_note = note.strip()[:500]
        fields = ['refund_status', 'refunded_at', 'refund_note', 'updated_at']
        if order.payment_status in (PS.PAID, PS.REFUND_PENDING):
            order.payment_status = PS.REFUNDED
            fields.append('payment_status')
            order.payments.filter(status=Payment.Status.SUCCESS).update(status=Payment.Status.REFUNDED)
        order.save(update_fields=fields)
        OrderStatusHistory.objects.create(order=order, from_status=order.status, to_status=order.status, changed_by=actor,
                                          note=f'Đã hoàn tiền chuyển khoản. {note.strip()}'[:500])
