"""Admin – Duyệt đánh giá / Tất cả đánh giá (SPEC_DANH_GIA_SAN_PHAM mục 7). Mọi thay đổi đi qua reviews.services."""

import json

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from core.permissions import staff_required
from core.utils import api_error, api_ok, is_ajax, to_int
from reviews.models import Review
from reviews.services import REJECT_REASONS, ReviewError, delete_review, moderate, set_shop_reply

from .common import table

S = Review.Status
OTHER = 'Khác'
ACTIONS = {'approve': S.APPROVED, 'reject': S.REJECTED, 'hide': S.HIDDEN, 'unhide': S.APPROVED}
VERBS = {'approve': 'duyệt', 'reject': 'từ chối', 'hide': 'ẩn', 'unhide': 'hiện lại'}


def _filtered(request, qs):
    g = request.GET
    if g.get('rating') in {'1', '2', '3', '4', '5'}:
        qs = qs.filter(rating=int(g['rating']))
    if g.get('media') == '1':
        qs = qs.filter(media__isnull=False).distinct()
    if g.get('product'):
        qs = qs.filter(product_id=to_int(g['product']))
    q = (g.get('q') or '').strip()
    if q:
        qs = qs.filter(Q(product__name__icontains=q) | Q(user__full_name__icontains=q) | Q(user__email__icontains=q)
                       | Q(content__icontains=q))
    return qs


def _base():
    return Review.objects.select_related('product', 'user', 'order_item__order').prefetch_related('media', 'product__images')


def _common_ctx():
    return {'reject_reasons': REJECT_REASONS + [OTHER], 'hide_reasons': REJECT_REASONS + [OTHER]}


@staff_required
def review_moderation(request):
    """Duyệt đánh giá: chỉ đánh giá Chờ duyệt, cũ nhất lên đầu."""
    qs = _filtered(request, _base().filter(status=S.PENDING)).order_by('created_at', 'id')
    reviews = list(qs[:100])
    return render(request, 'dashboard/review_moderation.html', {
        **_common_ctx(), 'page_title': 'Duyệt đánh giá', 'reviews': reviews,
        'page_description': 'Đánh giá của khách đã nhận hàng – duyệt mới hiển thị trên trang sản phẩm.',
        'total_pending': Review.objects.filter(status=S.PENDING).count(),
        'filtered': any(request.GET.get(k) for k in ('rating', 'media', 'q', 'product')),
    })


@staff_required
def review_list(request):
    """Tất cả đánh giá theo tab trạng thái: ẩn / hiện lại, trả lời, xóa hẳn (superuser)."""
    status = request.GET.get('status', S.APPROVED)
    if status not in S.values:
        status = S.APPROVED
    counts = dict(Review.objects.values_list('status').annotate(c=Count('id')))
    qs = _filtered(request, _base().filter(status=status))
    ctx = table(request, qs, (), {'date': 'created_at', 'rating': 'rating', 'helpful': 'helpful_count'}, '-date')
    return render(request, 'dashboard/reviews.html', {
        **ctx, **_common_ctx(), 'page_title': 'Tất cả đánh giá', 'status': status,
        'page_description': 'Ẩn / hiện lại, trả lời hoặc xóa đánh giá. Mọi thay đổi tự tính lại điểm sản phẩm.',
        'tabs': [(k, v, counts.get(k, 0)) for k, v in S.choices],
    })


def _payload(request) -> dict:
    if request.content_type == 'application/json':
        try:
            return json.loads(request.body or b'{}')
        except ValueError:
            return {}
    return {'action': request.POST.get('action'), 'ids': request.POST.getlist('ids'),
            'reason': request.POST.get('reason'), 'reason_other': request.POST.get('reason_other')}


def _reason(data) -> str:
    reason = (data.get('reason') or '').strip()
    other = (data.get('reason_other') or '').strip()
    if reason == OTHER or not reason:
        return other[:500]
    return f'{reason}. {other}'[:500] if other else reason


@staff_required
@require_POST
def review_moderate(request):
    """Duyệt / từ chối / ẩn / hiện lại 1 hoặc nhiều đánh giá (JSON). Lý do bắt buộc khi từ chối / ẩn."""
    data = _payload(request)
    action = data.get('action')
    ids = [to_int(i) for i in (data.get('ids') or []) if to_int(i)][:200]
    if action not in ACTIONS or not ids:
        return api_error('INVALID', 'Thiếu thao tác hoặc chưa chọn đánh giá nào.')
    try:
        done, failed = moderate(ids, ACTIONS[action], request.user, _reason(data))
    except ReviewError as exc:
        return api_error('REASON_REQUIRED' if exc.field == 'reason' else 'INVALID', exc.message,
                         errors={exc.field: exc.message} if exc.field else None)
    verb = VERBS[action]
    message = f'Đã {verb} {len(done)} đánh giá' if done else f'Không {verb} được đánh giá nào'
    if failed:
        message += f', {len(failed)} đánh giá không {verb} được (' + '; '.join(
            f"#{f['id']}: {f['message']}" for f in failed[:5]) + ')'
    return api_ok({'done': done, 'failed': failed, 'pending_count': Review.objects.filter(status=S.PENDING).count()},
                  message + '.')


@staff_required
@require_POST
def review_reply(request, pk):
    review = get_object_or_404(Review, pk=pk)
    text = request.POST.get('reply', '')
    if request.content_type == 'application/json':
        text = (json.loads(request.body or b'{}').get('reply') or '')
    try:
        set_shop_reply(review, request.user, text)
    except ReviewError as exc:
        if is_ajax(request):
            return api_error('INVALID', exc.message)
        messages.error(request, exc.message)
        return redirect(request.POST.get('next') or 'dashboard:review_list')
    message = 'Đã lưu phản hồi.' if review.shop_reply else 'Đã xóa phản hồi.'
    if is_ajax(request):
        return api_ok({'reply': review.shop_reply}, message)
    messages.success(request, message)
    return redirect(request.POST.get('next') or 'dashboard:review_list')


@staff_required
@require_POST
def review_delete(request, pk):
    if not request.user.is_superuser:
        raise PermissionDenied
    review = get_object_or_404(Review, pk=pk)
    delete_review(review)
    if is_ajax(request):
        return api_ok({'done': [pk]}, 'Đã xóa hẳn đánh giá.')
    messages.success(request, 'Đã xóa hẳn đánh giá.')
    return redirect(request.POST.get('next') or 'dashboard:review_list')
