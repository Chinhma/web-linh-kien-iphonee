import json
import logging

from django.contrib import messages
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from core.permissions import customer_required, get_object_owned_or_404
from orders.models import Order

from .gateways import GatewayError, get_gateway
from .models import Payment
from .services import apply_gateway_result, create_payment_record

logger = logging.getLogger('iparts')


@customer_required
def start_payment(request, code):
    """Tạo Payment mới và chuyển khách tới cổng (dùng cho lần đầu và "Thanh toán lại")."""
    order = get_object_owned_or_404(Order, request.user, code=code)
    if not order.can_retry_payment:
        messages.error(request, 'Đơn hàng không còn trong thời hạn thanh toán online.')
        return redirect('orders:detail', code=code)
    if order.is_bank_transfer:  # Chuyển khoản: luôn dùng 1 mã thanh toán, chỉ cần mở lại trang QR
        return redirect('payments:bank_transfer', code=code)
    gateway = get_gateway(order.payment_method)
    if not gateway.is_configured():
        messages.error(request, f'Cổng {gateway.name} đang bảo trì, vui lòng liên hệ cửa hàng.')
        return redirect('orders:detail', code=code)
    error = gateway.amount_error(order.total)
    if error:  # Chặn trước khi tạo giao dịch / gọi cổng
        messages.error(request, error)
        return redirect('orders:detail', code=code)
    order.payments.filter(status=Payment.Status.PENDING).update(status=Payment.Status.CANCELLED)
    payment = create_payment_record(order)
    logger.info('Tạo thanh toán: đơn=%s cổng=%s số tiền=%s ref=%s', order.code, gateway.code, payment.amount,
                payment.transaction_ref)
    try:
        return redirect(gateway.create_payment(payment, request))
    except GatewayError as exc:
        payment.status = Payment.Status.FAILED
        payment.save(update_fields=['status'])
        messages.error(request, str(exc))
        return redirect('orders:detail', code=code)


def _result_page(request, gateway_code: str, params: dict):
    gateway = get_gateway(gateway_code)
    result = gateway.verify_return(params)
    if not result.valid_signature:
        logger.warning('Return URL %s sai chữ ký', gateway_code)
        return render(request, 'checkout/result.html', {'success': False, 'order': None,
                                                        'reason': 'Dữ liệu trả về không hợp lệ (sai chữ ký).'}, status=400)
    # Môi trường localhost: cổng không gọi được IPN, nên Return URL (đã xác minh chữ ký) cũng cập nhật
    # trạng thái qua CÙNG một hàm idempotent.
    apply_gateway_result(result, source='return')
    payment = Payment.objects.select_related('order').filter(transaction_ref=result.transaction_ref).first()
    order = payment.order if payment else None
    if order and request.user.is_authenticated and order.user_id != request.user.pk:
        order = None
    if order:
        order.refresh_from_db()
    return render(request, 'checkout/result.html', {
        'order': order, 'success': result.success and order is not None and order.payment_status == 'paid',
        'reason': result.message, 'online': True,
    })


@require_GET
def vnpay_return(request):
    return _result_page(request, 'vnpay', request.GET.dict())


@csrf_exempt  # IPN do VNPay gọi, đã xác minh chữ ký HMAC-SHA512
@require_GET
def vnpay_ipn(request):
    _, response = get_gateway('vnpay').handle_ipn(request.GET.dict())
    return JsonResponse(response)


@require_GET
def momo_return(request):
    return _result_page(request, 'momo', request.GET.dict())


@csrf_exempt  # IPN do MoMo gọi, đã xác minh chữ ký HMAC-SHA256
@require_POST
def momo_ipn(request):
    try:
        params = json.loads(request.body or '{}')
    except ValueError:
        return HttpResponse(status=400)
    get_gateway('momo').handle_ipn(params)
    return HttpResponse(status=204)


# ---------------------------------------------------------------- Chuyển khoản VietQR + webhook SePay
@customer_required
def bank_transfer_page(request, code):
    """Trang quét VietQR – chỉ chủ đơn xem được (người khác: 404)."""
    from . import bank_transfer as bt

    order = get_object_owned_or_404(Order, request.user, code=code)
    if not order.is_bank_transfer:
        raise Http404
    order = bt.expire_if_overdue(order)  # hết hạn xử lý ngay, không chờ cron
    state = bt.payment_state(order)
    if state == 'unpaid':
        bt.ensure_payment_record(order)
    return render(request, 'checkout/bank_transfer.html', {
        'order': order, 'state': state, 'bank': bt.bank_config(), 'qr_url': bt.qr_image_url(order),
        'status_url': reverse('payments:bank_transfer_status', args=[order.code]),
        'breadcrumbs': [('Đơn hàng của tôi', reverse('orders:list')), (f'Thanh toán đơn {order.code}', None)],
    })


@customer_required
@require_GET
def bank_transfer_status(request, code):
    """JS gọi mỗi 3 giây: {status: unpaid | paid | expired}."""
    from . import bank_transfer as bt

    order = get_object_owned_or_404(Order, request.user, code=code)
    if not order.is_bank_transfer:
        raise Http404
    order = bt.expire_if_overdue(order)
    return JsonResponse({'ok': True, 'status': bt.payment_state(order),
                         'expires_at': order.payment_expires_at.isoformat() if order.payment_expires_at else None,
                         'detail_url': order.get_absolute_url()})


@csrf_exempt  # SePay gọi từ server của họ – xác thực bằng API key, không dùng CSRF/đăng nhập
@require_POST
def sepay_webhook(request):
    import hmac

    from django.conf import settings

    from . import bank_transfer as bt

    expected = settings.SEPAY_WEBHOOK_API_KEY
    received = request.headers.get('Authorization', '')
    if not expected or not hmac.compare_digest(received.encode(), f'Apikey {expected}'.encode()):
        logger.warning('Webhook SePay bị từ chối: sai hoặc thiếu API key (IP %s)', request.META.get('REMOTE_ADDR'))
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    try:
        payload = json.loads(request.body or b'{}')
        if not isinstance(payload, dict):
            raise ValueError
    except ValueError:
        return JsonResponse({'success': False, 'message': 'Invalid JSON'}, status=400)
    try:
        bt.process_sepay_webhook(payload)
    except bt.WebhookError as exc:
        logger.warning('Webhook SePay không hợp lệ: %s', exc)
        return JsonResponse({'success': False, 'message': str(exc)}, status=400)
    # Đã lưu (kể cả không khớp đơn) -> luôn báo thành công để SePay không gửi lại mãi
    return JsonResponse({'success': True})
