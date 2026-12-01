import uuid

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.shortcuts import redirect, render
from django.template.loader import render_to_string
from django.views.decorators.http import require_GET, require_POST

from accounts.models import Address
from cart.services import COUPON_SESSION_KEY, build_cart_summary
from core.models import StoreSetting
from core.permissions import customer_required, get_object_owned_or_404
from core.utils import api_ok
from payments.gateways import GATEWAYS

from . import services
from .forms import CANCEL_REASONS, CheckoutForm
from .models import Order
from .services import CheckoutData, OrderError

S = Order.Status
STATUS_TABS = [
    ('', 'Tất cả', None),
    ('awaiting', 'Chờ thanh toán', ['awaiting_payment']),
    ('pending', 'Chờ xác nhận', ['pending']),
    ('processing', 'Đang xử lý', ['confirmed', 'preparing']),
    ('shipping', 'Đang giao', ['shipping']),
    ('delivered', 'Đã giao', ['delivered']),
    ('returned', 'Hoàn hàng', ['delivery_failed', 'returning', 'returned']),
    ('cancelled', 'Đã hủy', ['cancelled']),
]
# Thanh tiến trình 5 bước; nhánh đỏ khi giao không thành công / hủy
MAIN_STEPS = [(S.PENDING, 'Đặt hàng'), (S.CONFIRMED, 'Xác nhận'), (S.PREPARING, 'Chuẩn bị'),
              (S.SHIPPING, 'Đang giao'), (S.DELIVERED, 'Giao thành công')]
MAIN_INDEX = {code: i for i, (code, _) in enumerate(MAIN_STEPS)}
FAILED_BRANCH = {S.DELIVERY_FAILED, S.RETURNING, S.RETURNED}
CUSTOMER_CANCELLABLE = {S.AWAITING_PAYMENT, S.PENDING}


STEP_ICONS = {S.AWAITING_PAYMENT: 'wallet', S.PENDING: 'receipt-text', S.CONFIRMED: 'clipboard-check',
              S.PREPARING: 'package', S.SHIPPING: 'truck', S.DELIVERED: 'package-check',
              S.DELIVERY_FAILED: 'triangle-alert', S.RETURNING: 'undo-2', S.RETURNED: 'undo-2', S.CANCELLED: 'x'}


def build_progress(order: Order) -> dict:
    """Các bước của thanh tiến trình: state = done | current | todo | fail | fail_current."""
    data = _build_progress(order)
    for st in data['steps']:
        st['icon'] = 'check' if st['state'] == 'done' else 'circle' if st['state'] == 'todo' else STEP_ICONS[st['code']]
    return data


def _build_progress(order: Order) -> dict:
    reached = {}
    for h in order.status_history.all():
        reached.setdefault(h.to_status, h.created_at)
    reached[S.PENDING] = reached.get(S.PENDING) or order.created_at

    def step(code, label, state):
        return {'code': code, 'label': label, 'state': state, 'time': reached.get(code) if state != 'todo' else None}

    status = order.status
    if status == S.AWAITING_PAYMENT:
        steps = [{'code': S.AWAITING_PAYMENT, 'label': 'Đặt hàng', 'sub': 'Chờ thanh toán', 'state': 'current',
                  'time': order.created_at}]
        steps += [step(c, label, 'todo') for c, label in MAIN_STEPS[1:]]
        return {'steps': steps, 'branch': ''}
    if status in MAIN_INDEX:
        cur = MAIN_INDEX[status]
        steps = [step(c, label, 'done' if i < cur else 'current' if i == cur else 'todo')
                 for i, (c, label) in enumerate(MAIN_STEPS)]
        if status == S.PENDING:
            steps[0]['sub'] = 'Chờ shop xác nhận'
        return {'steps': steps, 'branch': ''}
    if status in FAILED_BRANCH:
        steps = [step(c, label, 'done') for c, label in MAIN_STEPS[:4]]
        steps.append(step(S.DELIVERY_FAILED, 'Giao không thành công',
                          'fail_current' if status == S.DELIVERY_FAILED else 'fail'))
        back = {S.DELIVERY_FAILED: 'todo', S.RETURNING: 'fail_current', S.RETURNED: 'fail_current'}[status]
        node = step(S.RETURNED if status == S.RETURNED else S.RETURNING, 'Hoàn về shop', back)
        node['sub'] = {S.RETURNING: 'Đang hoàn về', S.RETURNED: 'Đã hoàn về'}.get(status, '')
        steps.append(node)
        return {'steps': steps, 'branch': 'failed'}
    # Đã hủy: các bước đã qua + nút đỏ "Đã hủy"
    last = max((MAIN_INDEX[c] for c in reached if c in MAIN_INDEX), default=0)
    steps = [step(c, label, 'done') for c, label in MAIN_STEPS[:last + 1]]
    steps.append({'code': S.CANCELLED, 'label': 'Đã hủy', 'state': 'fail_current', 'time': order.cancelled_at})
    return {'steps': steps, 'branch': 'cancelled'}


def enabled_payment_methods() -> dict:
    """Phương thức dùng được = đã cấu hình .env VÀ Admin đang bật trong Cài đặt cửa hàng."""
    from core.models import StoreSetting

    store = StoreSetting.get_solo()
    return {code: gw.is_configured() and getattr(store, f'enable_{code}', True) for code, gw in GATEWAYS.items()}


@customer_required
def checkout(request):
    if request.method == 'POST':  # Bấm "Đặt hàng" lần 2 với cùng idempotency_key -> về đơn đã tạo
        existing = Order.objects.filter(user=request.user, idempotency_key=request.POST.get('idempotency_key') or '-').first()
        if existing:
            return redirect('payments:start' if existing.can_retry_payment else 'orders:success', code=existing.code)
    summary = build_cart_summary(request.user, request.session)
    if not summary.has_valid_selection:
        messages.warning(request, 'Vui lòng chọn sản phẩm hợp lệ trong giỏ hàng để thanh toán.')
        return redirect('cart:cart')
    methods = enabled_payment_methods()
    enabled = {m for m, ok in methods.items() if ok}
    addresses = list(Address.objects.filter(user=request.user))
    default = next((a for a in addresses if a.is_default), addresses[0] if addresses else None)
    initial = {'recipient_email': request.user.email, 'recipient_name': request.user.display_name,
               'recipient_phone': request.user.phone, 'shipping_method': 'standard', 'payment_method': 'cod',
               'idempotency_key': uuid.uuid4()}
    if default:
        initial.update({'recipient_name': default.full_name, 'recipient_phone': default.phone,
                        'province_code': default.province_code, 'ward_code': default.ward_code,
                        'street_address': default.street_address})
    form = CheckoutForm(request.POST or None, initial=initial, enabled_methods=enabled)
    if request.method == 'POST' and form.is_valid():
        cd = form.cleaned_data
        data = CheckoutData(
            recipient_name=cd['recipient_name'], recipient_phone=cd['recipient_phone'],
            recipient_email=cd['recipient_email'], province_code=cd['province_code'], province_name=cd['province_name'],
            ward_code=cd['ward_code'], ward_name=cd['ward_name'],
            street_address=cd['street_address'], note=cd['note'], shipping_method=cd['shipping_method'],
            payment_method=cd['payment_method'], coupon_code=request.session.get(COUPON_SESSION_KEY, ''),
        )
        try:
            order = services.create_order(request.user, data, str(cd['idempotency_key']))
        except OrderError as exc:
            messages.error(request, exc.message)
            for detail in exc.errors.values():
                messages.error(request, detail)
            if exc.code in ('OUT_OF_STOCK', 'EMPTY_SELECTION'):
                return redirect('cart:cart')
            if exc.code == 'COUPON_INVALID':
                request.session.pop(COUPON_SESSION_KEY, None)
            return redirect('orders:checkout')
        request.session.pop(COUPON_SESSION_KEY, None)
        if cd['save_address'] and Address.objects.filter(user=request.user).count() < 10:
            exists = Address.objects.filter(user=request.user, street_address=cd['street_address'],
                                            ward_code=cd['ward_code'], province_code=cd['province_code']).exists()
            if not exists:
                Address.objects.create(user=request.user, full_name=cd['recipient_name'], phone=cd['recipient_phone'],
                                       province_code=cd['province_code'], province_name=cd['province_name'],
                                       ward_code=cd['ward_code'], ward_name=cd['ward_name'],
                                       street_address=cd['street_address'], is_default=not addresses)
        _send_order_email(order)
        if order.is_online_payment:
            return redirect('payments:start', code=order.code)
        return redirect('orders:success', code=order.code)
    store = StoreSetting.get_solo()
    # Admin đã TẮT trong Cài đặt -> ẩn hẳn khỏi checkout (bật mà .env chưa cấu hình -> hiện "Đang bảo trì")
    hidden_methods = {code for code in GATEWAYS if not getattr(store, f'enable_{code}', True)}
    after_discount = summary.subtotal - summary.discount
    shipping_fees = {
        'standard': services.calculate_shipping_fee('standard', after_discount),
        'express': services.calculate_shipping_fee('express', after_discount),
    }
    return render(request, 'checkout/checkout.html', {
        'form': form, 'summary': summary, 'addresses': addresses, 'default_address': default,
        'methods': methods, 'hidden_methods': hidden_methods, 'shipping_fees': shipping_fees, 'store': store,
        'checkout_data': {'subtotal': summary.subtotal, 'discount': summary.discount, 'fees': shipping_fees},
        'breadcrumbs': [('Giỏ hàng', '/gio-hang/'), ('Thanh toán', None)],
    })


def _send_order_email(order: Order) -> None:
    from django.core.mail import send_mail

    from core.templatetags.iparts import vnd

    send_mail(f'[iParts Store] Xác nhận đơn hàng {order.code}',
              f'Cảm ơn bạn đã đặt hàng tại iParts Store.\nMã đơn: {order.code}\nTổng thanh toán: {vnd(order.total)}\n'
              f'Phương thức: {order.get_payment_method_display()}', None, [order.recipient_email], fail_silently=True)


@customer_required
def order_success(request, code):
    order = get_object_owned_or_404(Order, request.user, code=code)
    return render(request, 'checkout/result.html', {'order': order, 'success': True})


@customer_required
def order_list(request):
    services.expire_unpaid_orders()
    orders = Order.objects.filter(user=request.user)
    counts = orders.aggregate(**{key or 'all': Count('id', filter=Q(status__in=sts)) if sts else Count('id')
                                 for key, _, sts in STATUS_TABS})
    tab = request.GET.get('tab', '')
    statuses = dict((k, s) for k, _, s in STATUS_TABS).get(tab)
    if statuses:
        orders = orders.filter(status__in=statuses)
    q = (request.GET.get('q') or '').strip()
    if q:
        orders = orders.filter(code__icontains=q)
    page = Paginator(orders.prefetch_related('items').order_by('-created_at'), 10).get_page(request.GET.get('page'))
    services.maybe_advance_due_orders()
    return render(request, 'customer/orders.html', {
        'account_active': 'orders', 'page_obj': page, 'tabs': [(k, label, counts[k or 'all']) for k, label, _ in STATUS_TABS],
        'tab': tab, 'q': q,
    })


def _live_context(request, order: Order) -> dict:
    return {'order': order, 'progress': build_progress(order),
            'can_cancel': order.status in CUSTOMER_CANCELLABLE
            and services.can_transition(order, S.CANCELLED, request.user)[0],
            'is_final': order.status in services.FINAL_STATUSES, 'request': request}


@customer_required
def order_detail(request, code):
    services.expire_unpaid_orders()
    services.maybe_advance_due_orders()
    order = get_object_owned_or_404(Order.objects.prefetch_related('items__review', 'status_history', 'payments'),
                                    request.user, code=code)
    return render(request, 'customer/order_detail.html', {
        'account_active': 'orders', **_live_context(request, order), 'cancel_reasons': CANCEL_REASONS,
        'cancel_possible': order.status in CUSTOMER_CANCELLABLE,
    })


@customer_required
@require_GET
def order_status_api(request, code):
    """GET /don-hang/<ma_don>/trang-thai/ – chỉ chủ đơn: trạng thái + HTML thanh tiến trình & lịch sử (trang tự cập nhật)."""
    services.expire_unpaid_orders()
    services.maybe_advance_due_orders()
    order = get_object_owned_or_404(Order.objects.prefetch_related('status_history', 'items__review'), request.user, code=code)
    ctx = _live_context(request, order)
    return api_ok({
        'status': order.status, 'status_label': order.customer_status_label, 'final': ctx['is_final'],
        'steps': [{'code': s['code'], 'label': s['label'], 'state': s['state']} for s in ctx['progress']['steps']],
        'top_html': render_to_string('customer/_order_live_top.html', ctx, request=request),
        'history_html': render_to_string('customer/_order_history.html', ctx, request=request),
    })


@customer_required
@require_POST
def order_cancel(request, code):
    order = get_object_owned_or_404(Order, request.user, code=code)
    reason = request.POST.get('reason', '').strip()
    if reason == 'Lý do khác' or not reason:
        reason = request.POST.get('reason_other', '').strip() or 'Lý do khác'
    if order.status not in CUSTOMER_CANCELLABLE:
        messages.error(request, 'Đơn đã được shop xác nhận nên không thể hủy. Vui lòng liên hệ hotline nếu cần hỗ trợ.')
        return redirect('orders:detail', code=code)
    try:
        services.change_order_status(order, Order.Status.CANCELLED, request.user, reason[:500],
                                     cancel_reason=Order.CancelReason.CUSTOMER_CANCELLED)
        messages.success(request, f'Đã hủy đơn hàng {order.code}.')
    except OrderError as exc:
        messages.error(request, exc.message)
    return redirect('orders:detail', code=code)


@customer_required
@require_POST
def order_reorder(request, code):
    order = get_object_owned_or_404(Order, request.user, code=code)
    added = services.reorder(request.user, order)
    if added:
        messages.success(request, f'Đã thêm {added} sản phẩm vào giỏ hàng.')
    else:
        messages.warning(request, 'Các sản phẩm trong đơn hiện không còn bán hoặc đã hết hàng.')
    return redirect('cart:cart')
