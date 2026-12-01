"""Trang "Duyệt đơn" + API cập nhật trạng thái đơn không cần F5 (SPEC_DUYET_DON_VA_TRANG_THAI)."""

import json
from datetime import datetime, timezone as dt_timezone

from django.db.models import Count, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from core.permissions import staff_required
from core.utils import api_error, api_ok
from orders.models import Order
from orders.services import REJECT_REASONS, OrderError, change_order_status, maybe_advance_due_orders

S = Order.Status
OTHER = 'Khác'


def _pending_qs(params):
    qs = (Order.objects.filter(status=S.PENDING).select_related('user')
          .prefetch_related('items__product', 'items__variant').order_by('created_at', 'id'))  # FIFO
    q = (params.get('q') or '').strip()
    if q:
        qs = qs.filter(Q(code__icontains=q) | Q(recipient_name__icontains=q) | Q(recipient_phone__icontains=q)
                       | Q(user__email__icontains=q))
    if params.get('payment_method'):
        qs = qs.filter(payment_method=params['payment_method'])
    return qs


def _stock_rows(order: Order) -> list[dict]:
    """Sản phẩm + tồn kho hiện tại (hàng của đơn đã được giữ lúc đặt, nên số này là phần CÒN LẠI sau khi giữ)."""
    rows = []
    for item in order.items.all():
        product, variant = item.product, item.variant
        if product is None:
            stock, problem = None, 'Sản phẩm không còn trong hệ thống'
        else:
            stock = variant.stock if variant is not None else product.stock_quantity
            problem = '' if product.status == 'active' else 'Sản phẩm đang ngừng bán'
            if stock < 0:
                problem = f'Tồn kho âm ({stock}) – không đủ hàng'
        rows.append({'item': item, 'stock': stock, 'problem': problem})
    return rows


@staff_required
def approval_list(request):
    maybe_advance_due_orders()
    orders = list(_pending_qs(request.GET))
    cards = [{'order': o, 'rows': _stock_rows(o), 'has_problem': False} for o in orders]
    for card in cards:
        card['has_problem'] = any(r['problem'] for r in card['rows'])
    return render(request, 'dashboard/order_approval.html', {
        'page_title': 'Duyệt đơn',
        'page_description': 'Các đơn mới cần xác nhận trước khi chuẩn bị và giao hàng.',
        'cards': cards, 'total_pending': Order.objects.filter(status=S.PENDING).count(),
        'payment_methods': Order.PaymentMethod.choices, 'reject_reasons': REJECT_REASONS + [OTHER],
        'filtered': bool(request.GET.get('q') or request.GET.get('payment_method')),
        'shown_codes': [c['order'].code for c in cards],
    })


def _reason_from(data) -> str:
    reason = (data.get('reason') or '').strip()
    other = (data.get('reason_other') or data.get('note') or '').strip()
    if reason == OTHER or not reason:
        return other[:500]
    return reason[:500] if not other else f'{reason}. {other}'[:500]


def _payload(request) -> dict:
    if request.content_type == 'application/json':
        try:
            return json.loads(request.body or b'{}')
        except ValueError:
            return {}
    return {'action': request.POST.get('action'), 'codes': request.POST.getlist('codes'),
            'reason': request.POST.get('reason'), 'reason_other': request.POST.get('reason_other')}


@staff_required
@require_POST
def approval_action(request):
    """Duyệt / từ chối 1 hoặc nhiều đơn. Mỗi đơn xử lý trong transaction riêng; đơn lỗi bị bỏ qua và báo lại."""
    data = _payload(request)
    action = data.get('action')
    codes = [str(c) for c in (data.get('codes') or [])][:200]
    if action not in ('approve', 'reject') or not codes:
        return api_error('INVALID', 'Thiếu thao tác hoặc chưa chọn đơn nào.')
    reason = _reason_from(data) if action == 'reject' else ''
    if action == 'reject' and not reason:
        return api_error('REASON_REQUIRED', 'Vui lòng chọn hoặc nhập lý do từ chối.', errors={'reason': 'Bắt buộc'})
    orders = {o.code: o for o in Order.objects.filter(code__in=codes)}
    done, failed = [], []
    for code in codes:
        order = orders.get(code)
        if order is None:
            failed.append({'code': code, 'message': 'không tìm thấy đơn', 'gone': True})
            continue
        if order.status != S.PENDING:
            failed.append({'code': code, 'message': _why_not_pending(order), 'gone': True})
            continue
        try:
            if action == 'approve':
                change_order_status(order, S.CONFIRMED, request.user, 'Admin duyệt đơn')
            else:
                change_order_status(order, S.CANCELLED, request.user, reason,
                                    cancel_reason=Order.CancelReason.REJECTED_BY_ADMIN)
            done.append(code)
        except OrderError as exc:
            order.refresh_from_db(fields=['status', 'cancelled_by'])
            gone = order.status != S.PENDING
            failed.append({'code': code, 'message': _why_not_pending(order) if gone else exc.message, 'gone': gone})
    verb = 'duyệt' if action == 'approve' else 'từ chối'
    message = f'Đã {verb} {len(done)} đơn' if done else f'Không {verb} được đơn nào'
    if failed:
        detail = ', '.join(f"{f['code']} ({f['message']})" for f in failed[:5])
        more = f' và {len(failed) - 5} đơn khác' if len(failed) > 5 else ''
        message += f', {len(failed)} đơn không {verb} được: {detail}{more}'
    message += '.'
    return api_ok({'done': done, 'failed': failed, 'pending_count': Order.objects.filter(status=S.PENDING).count()},
                  message)


def _why_not_pending(order: Order) -> str:
    if order.status == S.CANCELLED:
        return 'khách đã hủy' if order.cancelled_by == 'customer' else 'đơn đã bị hủy'
    return f'đơn đang ở "{order.get_status_display()}"'


# ------------------------------------------------------------------ Chi tiết đơn: duyệt / từ chối / giao không thành công
@staff_required
@require_POST
def order_reject(request, code):
    order = get_object_or_404(Order, code=code)
    from django.contrib import messages

    reason = _reason_from(request.POST)
    if not reason:
        messages.error(request, 'Vui lòng chọn hoặc nhập lý do từ chối.')
    else:
        try:
            change_order_status(order, S.CANCELLED, request.user, reason, cancel_reason=Order.CancelReason.REJECTED_BY_ADMIN)
            messages.success(request, f'Đã từ chối đơn {order.code}.')
        except OrderError as exc:
            messages.error(request, exc.message)
    return redirect('dashboard:order_detail', code=code)


@staff_required
@require_POST
def order_delivery_failed(request, code):
    order = get_object_or_404(Order, code=code)
    from django.contrib import messages

    reason = _reason_from(request.POST)
    if not reason:
        messages.error(request, 'Vui lòng chọn lý do giao không thành công.')
    else:
        try:
            change_order_status(order, S.DELIVERY_FAILED, request.user, reason, failed_reason=reason)
            messages.success(request, f'Đã ghi nhận đơn {order.code} giao không thành công.')
        except OrderError as exc:
            messages.error(request, exc.message)
    return redirect('dashboard:order_detail', code=code)


# ------------------------------------------------------------------ API cập nhật trạng thái (polling)
PROCESSING = [S.CONFIRMED, S.PREPARING, S.SHIPPING]
FAILED_GROUP = [S.DELIVERY_FAILED, S.RETURNING, S.RETURNED]


def status_counts() -> dict:
    counts = {code: 0 for code in S.values}
    counts.update(dict(Order.objects.values_list('status').annotate(c=Count('id'))))
    counts[''] = sum(v for k, v in counts.items() if k)
    counts['processing'] = sum(counts[s] for s in PROCESSING)
    counts['failed_group'] = sum(counts[s] for s in FAILED_GROUP)
    return counts


def _parse_since(value):
    try:
        return datetime.fromtimestamp(float(value), tz=dt_timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def kpi_data() -> dict:
    """Thẻ chỉ số Dashboard cần cập nhật định kỳ (10 giây)."""
    from dashboard.services.revenue import recognized_orders

    today = timezone.localdate()
    refund = Order.objects.filter(refund_status=Order.RefundStatus.PENDING_REFUND).aggregate(c=Count('id'), s=Sum('total'))
    rev_today = recognized_orders().filter(delivered_at__date=today).aggregate(s=Sum('total'))['s'] or 0
    return {'pending': Order.objects.filter(status=S.PENDING).count(),
            'shipping': Order.objects.filter(status=S.SHIPPING).count(),
            'refund_count': refund['c'] or 0, 'refund_sum': refund['s'] or 0, 'revenue_today': rev_today}


@staff_required
@require_GET
def status_feed(request):
    """GET /quan-tri/don-hang/trang-thai-moi/?since=<unix>: số đếm từng tab + đơn vừa đổi trạng thái từ `since`."""
    maybe_advance_due_orders()
    now = timezone.now()
    since = _parse_since(request.GET.get('since'))
    changed, new_pending = [], []
    if since is not None:
        qs = Order.objects.filter(status_changed_at__gt=since).order_by('status_changed_at')[:100]
        for o in qs:
            key, label, color = o.payment_badge
            changed.append({'code': o.code, 'status': o.status, 'status_label': o.get_status_display(),
                            'payment_key': key, 'payment_label': label, 'payment_color': color,
                            'url': reverse('dashboard:order_detail', args=[o.code])})
            if o.status == S.PENDING:
                new_pending.append(o.code)
    from core.templatetags.iparts import badge_color

    data = {'now': now.timestamp(), 'counts': status_counts(), 'changed': changed, 'new_pending': new_pending,
            'colors': {code: badge_color(code) for code in S.values}}
    if request.GET.get('kpi'):
        data['kpi'] = kpi_data()
    return api_ok(data)
