"""Admin: giao dịch chuyển khoản (SePay) + xác nhận / hoàn tiền thủ công cho đơn chuyển khoản."""
from django.contrib import messages
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from core.permissions import staff_required
from orders.models import Order
from payments import bank_transfer as bt
from payments.models import BankTransaction

from .common import table


@staff_required
def bank_transaction_list(request):
    qs = BankTransaction.objects.select_related('order', 'handled_by')
    status = request.GET.get('status', '')
    if status in BankTransaction.Status.values:
        qs = qs.filter(status=status)
    ctx = table(request, qs, ('content', 'code', 'reference_code', 'order__code', 'sepay_id'),
                {'time': 'created_at', 'amount': 'amount_in'}, '-time')
    counts = dict(BankTransaction.objects.values_list('status').annotate(n=Count('id')))
    return render(request, 'dashboard/bank_transactions.html', {
        **ctx, 'menu': 'payment', 'page_title': 'Giao dịch chuyển khoản', 'status': status,
        'statuses': [(v, label, counts.get(v, 0)) for v, label in BankTransaction.Status.choices],
        'need_action': counts.get('unmatched', 0) + counts.get('amount_mismatch', 0),
    })


@staff_required
@require_POST
def bank_transaction_assign(request, pk):
    tx = get_object_or_404(BankTransaction, pk=pk)
    try:
        order = bt.assign_transaction(tx, request.POST.get('order_code', ''), request.user)
        messages.success(request, f'Đã gán giao dịch SePay #{tx.sepay_id} vào đơn {order.code} và xác nhận đã thanh toán.')
    except bt.BankTransferError as exc:
        messages.error(request, str(exc))
    return redirect(request.POST.get('next') or 'dashboard:bank_transactions')


@staff_required
@require_POST
def order_bank_confirm(request, code):
    order = get_object_or_404(Order, code=code)
    try:
        bt.admin_confirm_paid(order, request.user, request.POST.get('note', '').strip())
        messages.success(request, f'Đã xác nhận nhận tiền cho đơn {order.code}.')
    except bt.BankTransferError as exc:
        messages.error(request, str(exc))
    return redirect('dashboard:order_detail', code=code)


@staff_required
@require_POST
def order_bank_refund(request, code):
    order = get_object_or_404(Order, code=code)
    try:
        bt.mark_bank_refunded(order, request.user, request.POST.get('note', ''))
        messages.success(request, f'Đã ghi nhận hoàn tiền cho đơn {order.code}.')
    except bt.BankTransferError as exc:
        messages.error(request, str(exc))
    return redirect('dashboard:order_detail', code=code)
