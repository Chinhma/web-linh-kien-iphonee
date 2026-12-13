"""Quản lý đơn hàng, thanh toán, khách hàng, đánh giá, mã giảm giá."""

import json

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.db.models import Avg, Count, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import CustomerProfile
from core.permissions import staff_required
from core.utils import to_int
from orders.models import Order
from orders.services import (AUTO_NEXT, FAILED_REASONS, REJECT_REASONS, OrderError, change_order_status,
                             expire_unpaid_orders, mark_refunded, maybe_advance_due_orders)
from payments.models import Payment
from promotions.models import Coupon
from reviews.models import Review

from ..forms import CustomerNoteForm
from .common import csv_response, table

User = get_user_model()
ORDER_TABS = [('', 'Tất cả')] + list(Order.Status.choices)
ORDER_GROUPS = {'processing': ['confirmed', 'preparing', 'shipping'],
                'failed_group': ['delivery_failed', 'returning', 'returned']}


# ------------------------------------------------------------------ Đơn hàng
@staff_required
def order_list(request):
    g = request.GET
    if list(g.items()) == [('status', 'pending')]:  # link cũ "Chờ xác nhận" -> trang Duyệt đơn
        return redirect('dashboard:order_approval')
    expire_unpaid_orders()
    maybe_advance_due_orders()
    from .approval import status_counts

    qs = Order.objects.select_related('user').annotate(items_count=Sum('items__quantity'))
    counts = status_counts()
    if g.get('status') in ORDER_GROUPS:
        qs = qs.filter(status__in=ORDER_GROUPS[g['status']])
    elif g.get('status'):
        qs = qs.filter(status=g['status'])
    if g.get('payment_method'):
        qs = qs.filter(payment_method=g['payment_method'])
    if Order.payment_badge_q(g.get('payment_status', '')) is not None:
        qs = qs.filter(Order.payment_badge_q(g['payment_status']))
    if g.get('from'):
        qs = qs.filter(created_at__date__gte=g['from'])
    if g.get('to'):
        qs = qs.filter(created_at__date__lte=g['to'])
    if g.get('export') == 'csv':
        return _orders_csv(qs.order_by('-created_at'))
    ctx = table(request, qs, ('code', 'recipient_name', 'recipient_phone', 'user__email'),
                {'code': 'code', 'date': 'created_at', 'total': 'total'}, '-date')
    titles = {'pending': 'Đơn chờ duyệt', 'processing': 'Đơn đang xử lý & đang giao', 'delivered': 'Đơn đã giao',
              'cancelled': 'Đơn đã hủy', 'failed_group': 'Giao không thành công / Hoàn hàng'}
    return render(request, 'dashboard/orders.html', {
        **ctx, 'page_title': titles.get(g.get('status'), 'Tất cả đơn hàng'),
        'page_description': 'Quy trình: Chờ duyệt → Đã xác nhận → Chuẩn bị hàng → Đang giao → Giao thành công',
        'tabs': [(k, v, counts.get(k, 0)) for k, v in ORDER_TABS], 'current_status': g.get('status', ''),
        'pending_count': counts['pending'],
        'payment_methods': Order.PaymentMethod.choices,
        'payment_statuses': [(k, Order.PAYMENT_BADGES[k][0]) for k in Order.PAYMENT_FILTERS]})


@staff_required
def order_detail(request, code):
    maybe_advance_due_orders()
    order = get_object_or_404(Order.objects.select_related('user').prefetch_related(
        'items', 'payments', 'status_history__changed_by'), code=code)
    from orders.views import build_progress

    next_step = AUTO_NEXT.get(order.status) if order.status in ('confirmed', 'preparing') else None
    return render(request, 'dashboard/order_detail.html', {
        'page_title': f'Đơn hàng {order.code}', 'extra_crumb': order.code, 'order': order,
        'progress': build_progress(order), 'history': order.status_history.all(),
        'next_step': next_step, 'next_step_label': Order.Status(next_step).label if next_step else '',
        'reject_reasons': REJECT_REASONS + ['Khác'], 'failed_reasons': FAILED_REASONS + ['Khác'],
        'order_paid': order.payment_status == Order.PaymentStatus.PAID,
        # Chuyển khoản: tiền thiếu / tiền về sau khi hủy / chuyển 2 lần -> cảnh báo; có nhận tiền -> cho đánh dấu hoàn tiền
        'bank_alerts': order.bank_transactions.exclude(status='matched') if order.is_bank_transfer else [],
        'bank_received': order.is_bank_transfer and (order.payment_status in ('paid', 'refund_pending')
                                                     or order.bank_transactions.exists()),
    })


@staff_required
@require_POST
def order_change_status(request, code):
    order = get_object_or_404(Order, code=code)
    try:
        change_order_status(order, request.POST.get('status', ''), request.user, request.POST.get('note', '').strip())
        messages.success(request, 'Đã cập nhật trạng thái đơn hàng.')
    except OrderError as exc:
        messages.error(request, exc.message)
    return redirect('dashboard:order_detail', code=code)


@staff_required
@require_POST
def order_add_note(request, code):
    """Thêm ghi chú nội bộ (chỉ Admin thấy) vào đơn hàng."""
    order = get_object_or_404(Order, code=code)
    text = request.POST.get('text', '').strip()[:1000]
    if text:
        notes = list(order.admin_notes or [])
        notes.append({'text': text, 'by': request.user.display_name, 'at': timezone.localtime().strftime('%d/%m/%Y %H:%M')})
        Order.objects.filter(pk=order.pk).update(admin_notes=notes)
        messages.success(request, 'Đã thêm ghi chú nội bộ.')
    return redirect('dashboard:order_detail', code=code)


@staff_required
@require_POST
def order_bulk(request):
    """Thao tác hàng loạt: xác nhận các đơn đã chọn (chỉ đơn hợp lệ) hoặc xuất CSV."""
    codes = request.POST.getlist('ids')
    orders = Order.objects.filter(code__in=codes).select_related('user')
    if request.POST.get('action') == 'export':
        return _orders_csv(orders.order_by('-created_at'))
    return redirect(request.POST.get('next') or 'dashboard:order_list')  # duyệt / từ chối hàng loạt: trang Duyệt đơn


def _orders_csv(qs):
    return csv_response('don-hang', ['Mã đơn', 'Ngày đặt', 'Khách hàng', 'Email', 'SĐT nhận', 'Địa chỉ', 'Tổng tiền', 'Thanh toán',
                                     'TT thanh toán', 'Trạng thái'],
                        ([o.code, timezone.localtime(o.created_at).strftime('%d/%m/%Y %H:%M'), o.recipient_name, o.user.email,
                          o.recipient_phone, o.full_address, o.total, o.get_payment_method_display(),
                          o.get_payment_status_display(), o.get_status_display()] for o in qs))


@staff_required
@require_POST
def order_refunded(request, code):
    order = get_object_or_404(Order, code=code)
    try:
        mark_refunded(order, request.user, request.POST.get('note', '').strip())
        messages.success(request, 'Đã đánh dấu đã hoàn tiền.')
    except OrderError as exc:
        messages.error(request, exc.message)
    return redirect('dashboard:order_detail', code=code)


@staff_required
def order_print(request, code):
    order = get_object_or_404(Order.objects.prefetch_related('items'), code=code)
    return render(request, 'dashboard/order_print.html', {'order': order})


# ------------------------------------------------------------------ Thanh toán (chỉ xem)
@staff_required
def payment_list(request):
    qs = Payment.objects.select_related('order', 'order__user')
    g = request.GET
    if g.get('method'):
        qs = qs.filter(method=g['method'])
    if g.get('status'):
        qs = qs.filter(status=g['status'])
    if g.get('from'):
        qs = qs.filter(created_at__date__gte=g['from'])
    if g.get('to'):
        qs = qs.filter(created_at__date__lte=g['to'])
    totals = {row['method']: row['s'] for row in Payment.objects.filter(status='success').values('method').annotate(s=Sum('amount'))}
    ctx = table(request, qs, ('transaction_ref', 'gateway_transaction_id', 'order__code', 'order__user__email'),
                {'time': 'created_at', 'amount': 'amount'}, '-time')
    return render(request, 'dashboard/payments.html', {
        **ctx, 'menu': 'payment', 'page_title': 'Thanh toán', 'totals': totals,
        'failed_count': Payment.objects.filter(status='failed').count(),
        'refund_pending': Order.objects.filter(payment_status='refund_pending').count(),
        'methods': Order.PaymentMethod.choices, 'statuses': Payment.Status.choices})


@staff_required
def payment_detail(request, pk):
    payment = get_object_or_404(Payment.objects.select_related('order', 'order__user'), pk=pk)
    return render(request, 'dashboard/payment_detail.html', {
        'menu': 'payment', 'page_title': f'Giao dịch {payment.transaction_ref}', 'payment': payment,
        'raw_json': json.dumps(payment.raw_response, ensure_ascii=False, indent=2)})


# ------------------------------------------------------------------ Khách hàng
def _customers():
    return User.objects.filter(is_staff=False).annotate(
        order_total=Count('orders', distinct=True),
        spent=Sum('orders__total', filter=Q(orders__status='delivered')),
    )


@staff_required
def customer_list(request):
    qs = _customers()
    g = request.GET
    if g.get('state') in ('active', 'locked'):
        qs = qs.filter(is_active=g['state'] == 'active')
    if g.get('provider'):
        qs = qs.filter(auth_provider=g['provider'])
    if g.get('from'):
        qs = qs.filter(date_joined__date__gte=g['from'])
    if g.get('to'):
        qs = qs.filter(date_joined__date__lte=g['to'])
    if g.get('export') == 'csv':
        return csv_response('khach-hang', ['Họ tên', 'Email', 'SĐT', 'Đăng ký bằng', 'Ngày đăng ký', 'Số đơn', 'Tổng chi tiêu', 'Trạng thái'],
                            ([u.display_name, u.email, u.phone, u.get_auth_provider_display(),
                              timezone.localtime(u.date_joined).strftime('%d/%m/%Y'), u.order_total, u.spent or 0,
                              'Hoạt động' if u.is_active else 'Đã khóa'] for u in qs))
    ctx = table(request, qs, ('full_name', 'email', 'phone', 'username'),
                {'name': 'full_name', 'joined': 'date_joined', 'orders': 'order_total', 'spent': 'spent'}, '-joined')
    base = User.objects.filter(is_staff=False)
    stats = {
        'total': base.count(),
        'new30': base.filter(date_joined__gte=timezone.now() - timezone.timedelta(days=30)).count(),
        'buyers': base.filter(orders__isnull=False).distinct().count(),
        'locked': base.filter(is_active=False).count(),
    }
    return render(request, 'dashboard/customers.html', {
        **ctx, 'menu': 'customer', 'page_title': 'Khách hàng', 'stats': stats,
        'page_description': 'Tài khoản khách mua hàng (không gồm tài khoản quản trị).'})


@staff_required
def customer_detail(request, pk):
    customer = get_object_or_404(_customers(), pk=pk)
    profile, _ = CustomerProfile.objects.get_or_create(user=customer)
    form = CustomerNoteForm(request.POST or None, initial={'note_by_admin': profile.note_by_admin})
    if request.method == 'POST' and form.is_valid():
        profile.note_by_admin = form.cleaned_data['note_by_admin']
        profile.save()
        messages.success(request, 'Đã lưu ghi chú nội bộ.')
        return redirect('dashboard:customer_detail', pk=pk)
    return render(request, 'dashboard/customer_detail.html', {
        'menu': 'customer', 'page_title': customer.display_name, 'customer': customer, 'profile': profile, 'form': form,
        'orders': customer.orders.order_by('-created_at')[:20], 'addresses': customer.addresses.all(),
        'reviews': customer.reviews.select_related('product')[:20], 'chat_count': customer.chat_conversations.count(),
        'chats': customer.chat_conversations.order_by('-id')[:20], 'extra_crumb': customer.display_name,
        'tab': request.GET.get('tab', 'orders'),
        'aov': (customer.spent or 0) // max(customer.orders.filter(status='delivered').count(), 1)})


def _logout_everywhere(user) -> None:
    for session in Session.objects.filter(expire_date__gte=timezone.now()):
        if str(session.get_decoded().get('_auth_user_id')) == str(user.pk):
            session.delete()


@staff_required
@require_POST
def customer_toggle_active(request, pk):
    customer = get_object_or_404(User, pk=pk, is_staff=False)
    customer.is_active = not customer.is_active
    customer.save(update_fields=['is_active'])
    if not customer.is_active:
        _logout_everywhere(customer)
    messages.success(request, f'Đã {"mở khóa" if customer.is_active else "khóa"} tài khoản {customer.email}.')
    return redirect('dashboard:customer_detail', pk=pk)


@staff_required
@require_POST
def customer_send_reset(request, pk):
    """Gửi mã OTP đặt lại mật khẩu cho khách (cùng luồng /quen-mat-khau/, vẫn tôn trọng giới hạn gửi)."""
    from accounts.password_reset import request_otp

    customer = get_object_or_404(User, pk=pk, is_staff=False)
    if not customer.is_active:
        messages.error(request, 'Tài khoản đang bị khóa, không thể gửi mã đặt lại mật khẩu.')
        return redirect('dashboard:customer_detail', pk=pk)
    result = request_otp(customer.email, None, request.META.get('HTTP_USER_AGENT', ''), via_admin=True)
    if result.ok:
        messages.success(request, f'Đã gửi mã OTP đặt lại mật khẩu tới {customer.email}. Mã có hiệu lực 10 phút.')
    else:
        messages.error(request, f'Chưa gửi được: {result.message}')
    return redirect('dashboard:customer_detail', pk=pk)


# Đánh giá: xem dashboard/views/reviews.py


# ------------------------------------------------------------------ Mã giảm giá – chi tiết
@staff_required
def coupon_detail(request, pk):
    coupon = get_object_or_404(Coupon, pk=pk)
    return render(request, 'dashboard/coupon_detail.html', {
        'menu': 'coupon', 'page_title': f'Mã {coupon.code}', 'coupon': coupon,
        'usages': coupon.usages.select_related('user', 'order')[:100]})
