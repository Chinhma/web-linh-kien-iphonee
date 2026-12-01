"""Đánh giá phía khách: viết / sửa / xóa, "Hữu ích", danh sách công khai (AJAX) và trang "Đánh giá của tôi"."""

from django.contrib import messages
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.views.decorators.http import require_GET, require_POST

from core.permissions import customer_required, safe_next_url
from core.utils import api_error, api_ok, is_ajax
from products.models import Product

from .models import Review, ReviewHelpful
from .services import (EDIT_WINDOW_DAYS, MAX_IMAGES, MAX_VIDEO_SECONDS, RATING_LABELS, REVIEW_WINDOW_DAYS, ReviewError,
                       create_review, delete_review, edit_review, rate_limited, review_deadline, reviewable_items,
                       toggle_helpful)

PAGE_SIZE = 10
SORTS = {'new': ('Mới nhất', ['-created_at', '-id']), 'helpful': ('Hữu ích nhất', ['-helpful_count', '-created_at']),
         'high': ('Sao cao → thấp', ['-rating', '-created_at']), 'low': ('Sao thấp → cao', ['rating', '-created_at'])}
SUCCESS_MESSAGE = 'Cảm ơn bạn! Đánh giá đang chờ shop duyệt và sẽ hiển thị sau khi được duyệt.'


# ---------------------------------------------------------------- danh sách công khai
def public_reviews(product, star: str = '', media: bool = False, sort: str = 'new'):
    """CHỈ đánh giá Đã đăng – không bao giờ lộ đánh giá chờ duyệt / bị từ chối / đã ẩn."""
    qs = (Review.objects.filter(product=product, status=Review.Status.APPROVED)
          .select_related('user').prefetch_related('media'))
    if star in {'1', '2', '3', '4', '5'}:
        qs = qs.filter(rating=int(star))
    if media:
        qs = qs.filter(media__isnull=False).distinct()
    return qs.order_by(*SORTS.get(sort, SORTS['new'])[1])


def review_filter_counts(product) -> dict:
    with_media = (Review.objects.filter(product=product, status=Review.Status.APPROVED, media__isnull=False)
                  .values('pk').distinct().count())
    return {'all': product.rating_count, 'media': with_media,
            **{str(n): getattr(product, f'rating_{n}') for n in range(1, 6)}}


def review_list_context(request, product, page: int = 1) -> dict:
    star = request.GET.get('sao', '')
    media = request.GET.get('media') == '1'
    sort = request.GET.get('sort', 'new') if request.GET.get('sort') in SORTS else 'new'
    qs = public_reviews(product, star, media, sort)
    start = (page - 1) * PAGE_SIZE
    items = list(qs[start:start + PAGE_SIZE + 1])
    has_more = len(items) > PAGE_SIZE
    items = items[:PAGE_SIZE]
    voted = set()
    if request.user.is_authenticated and items:
        voted = set(ReviewHelpful.objects.filter(user=request.user, review__in=items).values_list('review_id', flat=True))
    return {'reviews': items, 'has_more': has_more, 'page': page, 'star': star, 'media_only': media, 'sort': sort,
            'voted_ids': voted, 'sorts': [(k, v[0]) for k, v in SORTS.items()]}


@require_GET
def product_reviews_api(request, product_id):
    """GET /danh-gia/san-pham/<id>/?sao=&media=1&sort=&page= – lọc/sắp xếp/xem thêm bằng AJAX."""
    product = Product.objects.filter(pk=product_id, status=Product.Status.ACTIVE).first()
    if product is None:
        raise Http404
    try:
        page = max(1, int(request.GET.get('page', 1)))
    except ValueError:
        page = 1
    ctx = review_list_context(request, product, page)
    html = render_to_string('reviews/_review_list_items.html', {**ctx, 'request': request, 'user': request.user},
                            request=request)
    return api_ok({'html': html, 'has_more': ctx['has_more'], 'page': page, 'count': len(ctx['reviews']),
                   'counts': review_filter_counts(product)})


# ---------------------------------------------------------------- viết / sửa / xóa
def _respond(request, ok: bool, message: str, data=None, field: str = ''):
    if is_ajax(request):
        if ok:
            return api_ok(data or {}, message)
        return api_error('REVIEW_ERROR', message, errors={field: message} if field else None)
    (messages.success if ok else messages.error)(request, message)
    return redirect(safe_next_url(request, '/tai-khoan/danh-gia/'))


def _files(request):
    return request.FILES.getlist('images'), request.FILES.getlist('videos')


@customer_required
@require_POST
def review_create(request):
    if rate_limited(request.user, 'write'):
        return api_error('RATE_LIMITED', 'Bạn thao tác quá nhanh, vui lòng thử lại sau ít phút.', status=429)
    images, videos = _files(request)
    try:
        review = create_review(request.user, request.POST.get('order_item_id'), request.POST.get('rating'),
                               request.POST.get('content', ''), images, videos)
    except ReviewError as exc:
        return _respond(request, False, exc.message, field=exc.field)
    if not is_ajax(request):
        messages.success(request, SUCCESS_MESSAGE)
        return redirect(safe_next_url(request, '/tai-khoan/danh-gia/'))
    return api_ok({'review_id': review.pk, 'order_item_id': review.order_item_id, 'status': review.status,
                   'status_label': review.get_status_display(), 'url': f'/tai-khoan/danh-gia/#review-{review.pk}'},
                  SUCCESS_MESSAGE)


@customer_required
@require_POST
def review_edit(request, pk):
    review = get_object_or_404(Review, pk=pk, user=request.user)
    if rate_limited(request.user, 'write'):
        return api_error('RATE_LIMITED', 'Bạn thao tác quá nhanh, vui lòng thử lại sau ít phút.', status=429)
    images, videos = _files(request)
    try:
        edit_review(request.user, review, request.POST.get('rating'), request.POST.get('content', ''), images, videos,
                    request.POST.getlist('remove_media'))
    except ReviewError as exc:
        return _respond(request, False, exc.message, field=exc.field)
    message = 'Đã lưu chỉnh sửa. Đánh giá sẽ được shop duyệt lại trước khi hiển thị.'
    if is_ajax(request):
        messages.success(request, message)  # trang tải lại sẽ hiện thông báo
    return _respond(request, True, message, {'review_id': review.pk})


@customer_required
@require_POST
def review_delete(request, pk):
    review = get_object_or_404(Review, pk=pk, user=request.user)
    delete_review(review)
    return _respond(request, True, 'Đã xóa đánh giá.')


@require_POST
def review_helpful(request, pk):
    if not request.user.is_authenticated:
        return api_error('LOGIN_REQUIRED', 'Vui lòng đăng nhập để bấm "Hữu ích".', status=401)
    review = Review.objects.filter(pk=pk, status=Review.Status.APPROVED).first()
    if review is None:
        return api_error('NOT_FOUND', 'Không tìm thấy đánh giá.', status=404)
    if rate_limited(request.user, 'helpful'):
        return api_error('RATE_LIMITED', 'Bạn thao tác quá nhanh, vui lòng thử lại sau ít phút.', status=429)
    try:
        voted, count = toggle_helpful(request.user, review)
    except ReviewError as exc:
        return api_error('REVIEW_ERROR', exc.message, status=400)
    return api_ok({'voted': voted, 'count': count})


# ---------------------------------------------------------------- Đánh giá của tôi
def review_json(review: Review) -> dict:
    """Dữ liệu điền sẵn cho modal sửa đánh giá."""
    return {'id': review.pk, 'rating': review.rating, 'content': review.content,
            'media': [{'id': m.pk, 'type': m.media_type, 'url': m.file.url,
                       'thumb': m.thumbnail.url if m.thumbnail else ''} for m in review.media.all()]}


@customer_required
def my_reviews(request):
    reviews = list(Review.objects.filter(user=request.user)
                   .select_related('product', 'order_item__order').prefetch_related('media'))
    pending = list(reviewable_items(request.user).order_by('-order__delivered_at'))
    for item in pending:
        item.deadline = review_deadline(item.order)
    tab = request.GET.get('tab') or ('cho-danh-gia' if pending and not reviews else 'da-viet')
    return render(request, 'customer/reviews.html', {
        'account_active': 'reviews', 'reviews': reviews, 'pending_items': pending, 'tab': tab,
        'edit_data': {r.pk: review_json(r) for r in reviews if r.can_edit},
        'edit_days': EDIT_WINDOW_DAYS, 'review_days': REVIEW_WINDOW_DAYS,
    })


def modal_context() -> dict:
    return {'rating_labels': RATING_LABELS, 'max_images': MAX_IMAGES, 'max_video_seconds': MAX_VIDEO_SECONDS}
