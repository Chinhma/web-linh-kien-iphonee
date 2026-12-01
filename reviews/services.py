"""Nghiệp vụ đánh giá (SPEC_DANH_GIA_SAN_PHAM) – MỌI thay đổi trạng thái đánh giá và điểm sản phẩm đi qua file này.

- Chỉ khách (không phải staff) có OrderItem trong đơn đã giao, trong 30 ngày kể từ lúc giao, mới được đánh giá; mỗi
  OrderItem đúng 1 lần.
- Đánh giá mới / vừa sửa ở trạng thái "Chờ duyệt"; chỉ "Đã đăng" mới hiện công khai và được tính điểm.
- Điểm sản phẩm luôn tính LẠI TỪ ĐẦU bằng aggregate (không cộng/trừ dần) -> không bao giờ lệch.
- Ảnh: kiểm tra định dạng thật bằng Pillow, xoay theo EXIF, XÓA EXIF (GPS), thu nhỏ ≤1280px, JPEG q82, thumbnail 300px.
- Video: kiểm tra chữ ký file (mp4/mov/webm), ≤20 MB, ≤30 giây (ffprobe nếu có, không thì đọc header MP4/MOV).
"""

import io
import json
import logging
import shutil
import struct
import subprocess
import tempfile
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from django.core.cache import cache
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Count
from django.utils import timezone
from PIL import Image, ImageOps, UnidentifiedImageError

from orders.models import Order, OrderItem
from products.models import Product

from .models import Review, ReviewHelpful, ReviewMedia

logger = logging.getLogger('iparts')

REVIEW_WINDOW_DAYS = 30
EDIT_WINDOW_DAYS = 7
MAX_IMAGES = 5
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_VIDEOS = 1
MAX_VIDEO_BYTES = 20 * 1024 * 1024
MAX_VIDEO_SECONDS = 30
IMAGE_MAX_SIDE = 1280
THUMB_SIDE = 300
REJECT_REASONS = ['Nội dung không phù hợp / thô tục', 'Spam / quảng cáo', 'Không liên quan đến sản phẩm',
                  'Ảnh/video không phù hợp']
RATING_LABELS = {1: 'Rất tệ', 2: 'Tệ', 3: 'Bình thường', 4: 'Tốt', 5: 'Tuyệt vời'}
S = Review.Status

try:  # Ảnh HEIC của iPhone: chỉ nhận được khi máy chủ cài pillow-heif
    from pillow_heif import register_heif_opener

    register_heif_opener()
    HEIF_SUPPORTED = True
except ImportError:  # pragma: no cover - tùy môi trường
    HEIF_SUPPORTED = False

ALLOWED_IMAGE_FORMATS = {'JPEG', 'PNG', 'WEBP', 'MPO'} | ({'HEIF'} if HEIF_SUPPORTED else set())


class ReviewError(Exception):
    def __init__(self, message: str, field: str = ''):
        super().__init__(message)
        self.message = message
        self.field = field


# ---------------------------------------------------------------- quyền đánh giá
def review_deadline(order: Order):
    return order.delivered_at + timezone.timedelta(days=REVIEW_WINDOW_DAYS) if order.delivered_at else None


def reviewable_items(user):
    """OrderItem của đơn đã giao (còn trong hạn 30 ngày) mà user chưa đánh giá."""
    if not user.is_authenticated or user.is_staff:
        return OrderItem.objects.none()
    since = timezone.now() - timezone.timedelta(days=REVIEW_WINDOW_DAYS)
    return (OrderItem.objects.filter(order__user=user, order__status=Order.Status.DELIVERED, order__delivered_at__gte=since,
                                     review__isnull=True, product__isnull=False)
            .select_related('order', 'product'))


def can_review_product(user, product) -> OrderItem | None:
    return reviewable_items(user).filter(product=product).first()


def item_review_state(item: OrderItem) -> str:
    """Trạng thái nút ở chi tiết đơn: 'reviewed' | 'can' | 'expired' | '' (chưa giao / sản phẩm đã xóa)."""
    if getattr(item, 'review', None) is not None:
        return 'reviewed'
    order = item.order
    if order.status != Order.Status.DELIVERED or not item.product_id:
        return ''
    deadline = review_deadline(order)
    return 'can' if deadline and timezone.now() <= deadline else 'expired'


def _check_rating_content(rating, content) -> tuple[int, str]:
    try:
        rating = int(rating)
    except (TypeError, ValueError):
        rating = 0
    if not 1 <= rating <= 5:
        raise ReviewError('Vui lòng chọn số sao từ 1 đến 5.', 'rating')
    content = (content or '').strip()  # không bắt buộc: chỉ chọn sao (kèm/không kèm ảnh) cũng gửi được
    if len(content) > 1000:
        raise ReviewError('Nội dung đánh giá tối đa 1000 ký tự.', 'content')
    return rating, content


def rate_limited(user, action: str, limit: int = 10, window: int = 60) -> bool:
    """Giới hạn tốc độ theo người dùng (cache): True = vượt giới hạn."""
    key = f'review-rate:{action}:{user.pk}'
    if cache.add(key, 1, window):
        return False
    try:
        return cache.incr(key) > limit
    except ValueError:
        cache.set(key, 1, window)
        return False


# ---------------------------------------------------------------- ảnh / video
def _size(f) -> int:
    return getattr(f, 'size', None) or len(f.read())


def process_image(upload) -> dict:
    """Kiểm tra + xử lý 1 ảnh. Trả về {'file','thumb','width','height','size'} (ContentFile JPEG, không EXIF)."""
    name = getattr(upload, 'name', 'ảnh')
    if upload.size > MAX_IMAGE_BYTES:
        raise ReviewError(f'Ảnh "{name}" quá lớn ({upload.size / 1024 / 1024:.1f} MB). Mỗi ảnh tối đa 5 MB.', 'images')
    try:
        upload.seek(0)
        probe = Image.open(upload)
        fmt = probe.format
        probe.verify()
        upload.seek(0)
        img = Image.open(upload)
        img.load()
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        raise ReviewError(f'Tệp "{name}" không phải ảnh hợp lệ. Chỉ nhận ảnh JPG, PNG hoặc WEBP.', 'images')
    if fmt not in ALLOWED_IMAGE_FORMATS:
        if fmt == 'HEIF' or str(name).lower().endswith(('.heic', '.heif')):
            raise ReviewError(f'Ảnh "{name}" ở định dạng HEIC chưa được hỗ trợ. Vui lòng chọn ảnh JPG/PNG '
                              '(trên iPhone: Cài đặt › Camera › Định dạng › Tương thích nhất).', 'images')
        raise ReviewError(f'Ảnh "{name}" có định dạng {fmt} không được hỗ trợ. Chỉ nhận JPG, PNG hoặc WEBP.', 'images')
    img = ImageOps.exif_transpose(img)  # xoay đúng chiều trước khi bỏ EXIF
    if img.mode in ('RGBA', 'LA', 'P'):
        img = img.convert('RGBA')
        bg = Image.new('RGB', img.size, (255, 255, 255))
        bg.paste(img, mask=img.split()[-1])
        img = bg
    else:
        img = img.convert('RGB')
    # Tạo ảnh MỚI từ dữ liệu điểm ảnh -> không mang theo EXIF / GPS / thông tin máy
    clean = Image.new('RGB', img.size)
    clean.paste(img)
    clean.thumbnail((IMAGE_MAX_SIDE, IMAGE_MAX_SIDE), Image.LANCZOS)
    out = io.BytesIO()
    clean.save(out, 'JPEG', quality=82, optimize=True, progressive=True)
    thumb = clean.copy()
    thumb.thumbnail((THUMB_SIDE, THUMB_SIDE), Image.LANCZOS)
    tout = io.BytesIO()
    thumb.save(tout, 'JPEG', quality=80, optimize=True)
    return {'file': ContentFile(out.getvalue(), name='review.jpg'), 'thumb': ContentFile(tout.getvalue(), name='t.jpg'),
            'width': clean.width, 'height': clean.height, 'size': out.tell()}


def _video_kind(head: bytes) -> str:
    if len(head) >= 12 and head[4:8] == b'ftyp':
        return 'mov' if head[8:12] == b'qt  ' else 'mp4'
    if head[:4] == b'\x1a\x45\xdf\xa3':
        return 'webm'
    return ''


def _mp4_duration(f) -> float | None:
    """Đọc thời lượng từ hộp moov/mvhd của MP4/MOV (không cần ffprobe)."""
    def boxes(start, end):
        pos = start
        while pos + 8 <= end:
            f.seek(pos)
            header = f.read(8)
            if len(header) < 8:
                return
            size, kind = struct.unpack('>I4s', header)
            hlen = 8
            if size == 1:
                size = struct.unpack('>Q', f.read(8))[0]
                hlen = 16
            elif size == 0:
                size = end - pos
            if size < hlen:
                return
            yield kind, pos + hlen, pos + size
            pos += size

    f.seek(0, 2)
    total = f.tell()
    for kind, body, end in boxes(0, total):
        if kind != b'moov':
            continue
        for sub, sbody, _ in boxes(body, end):
            if sub == b'mvhd':
                f.seek(sbody)
                version = f.read(1)[0]
                if version == 1:
                    f.seek(sbody + 20)
                    timescale, duration = struct.unpack('>IQ', f.read(12))
                else:
                    f.seek(sbody + 12)
                    timescale, duration = struct.unpack('>II', f.read(8))
                return duration / timescale if timescale else None
    return None


def _ffprobe_duration(path: str) -> float | None:
    exe = shutil.which('ffprobe')
    if not exe:
        return None
    try:
        out = subprocess.run([exe, '-v', 'error', '-show_entries', 'format=duration', '-of', 'json', path],
                             capture_output=True, timeout=15, check=False)
        return float(json.loads(out.stdout or b'{}').get('format', {}).get('duration'))
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        return None


def _ffmpeg_poster(path: str) -> ContentFile | None:
    exe = shutil.which('ffmpeg')
    if not exe:
        return None
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / 'poster.jpg'
        try:
            subprocess.run([exe, '-v', 'error', '-ss', '0.5', '-i', path, '-frames:v', '1', '-vf', 'scale=480:-2',
                            str(target)], capture_output=True, timeout=20, check=False)
            return ContentFile(target.read_bytes(), name='poster.jpg') if target.exists() else None
        except (OSError, subprocess.SubprocessError):
            return None


def process_video(upload) -> dict:
    name = getattr(upload, 'name', 'video')
    if upload.size > MAX_VIDEO_BYTES:
        raise ReviewError(f'Video "{name}" quá lớn ({upload.size / 1024 / 1024:.1f} MB). Tối đa 20 MB.', 'videos')
    upload.seek(0)
    kind = _video_kind(upload.read(16))
    if not kind:
        raise ReviewError(f'Tệp "{name}" không phải video hợp lệ. Chỉ nhận MP4, WEBM hoặc MOV.', 'videos')
    duration, poster = None, None
    local = getattr(upload, 'temporary_file_path', None)
    with tempfile.TemporaryDirectory() as tmp:
        path = local() if local else None
        if (shutil.which('ffprobe') or shutil.which('ffmpeg')) and not path:
            path = str(Path(tmp) / f'v.{kind}')
            upload.seek(0)
            Path(path).write_bytes(upload.read())
        if path:
            duration = _ffprobe_duration(path)
            poster = _ffmpeg_poster(path)
        if duration is None and kind in ('mp4', 'mov'):
            try:
                duration = _mp4_duration(upload)
            except (struct.error, IndexError, OSError):
                duration = None
    if duration is None:
        logger.warning('Không xác định được thời lượng video đánh giá "%s" (không có ffprobe) – chỉ chặn theo dung lượng.',
                       name)
    elif duration > MAX_VIDEO_SECONDS + 0.5:
        raise ReviewError(f'Video "{name}" dài {round(duration)} giây. Video tối đa 30 giây.', 'videos')
    upload.seek(0)
    data = upload.read()
    result = {'file': ContentFile(data, name=f'review.{kind}'), 'duration': duration, 'size': len(data), 'thumb': None}
    if poster is not None:
        result['thumb'] = poster
    return result


def prepare_media(images=(), videos=(), keep_images: int = 0, keep_videos: int = 0) -> list[tuple[str, dict]]:
    """Kiểm tra số lượng + xử lý toàn bộ file TRƯỚC khi ghi DB. Lỗi ở bất kỳ file nào -> không lưu gì."""
    images, videos = [f for f in images if f], [f for f in videos if f]
    if keep_images + len(images) > MAX_IMAGES:
        raise ReviewError(f'Tối đa {MAX_IMAGES} ảnh cho mỗi đánh giá.', 'images')
    if keep_videos + len(videos) > MAX_VIDEOS:
        raise ReviewError('Tối đa 1 video cho mỗi đánh giá.', 'videos')
    prepared = [('image', process_image(f)) for f in images]
    prepared += [('video', process_video(f)) for f in videos]
    return prepared


def _save_media(review: Review, prepared, start: int = 0) -> list[ReviewMedia]:
    saved = []
    try:
        for i, (kind, data) in enumerate(prepared, start=start):
            media = ReviewMedia(review=review, media_type=kind, width=data.get('width'), height=data.get('height'),
                                duration=data.get('duration'), size=data['size'], order=i)
            saved.append(media)
            media.file.save(data['file'].name, data['file'], save=False)
            if data.get('thumb') is not None:
                media.thumbnail.save('thumb.jpg', data['thumb'], save=False)
            media.save()
    except Exception:
        for m in saved:  # không để lại file mồ côi khi lỗi giữa chừng
            m.delete_files()
        raise
    return saved


def _delete_media(medias) -> None:
    medias = list(medias)
    for m in medias:
        m.delete_files()
        m.delete()


# ---------------------------------------------------------------- điểm trung bình
def recalculate_product_rating(product_id: int) -> Product:
    """Tính lại rating_avg / rating_count / rating_1..5 TỪ DB (chỉ đánh giá Đã đăng), làm tròn 2 số ROUND_HALF_UP."""
    with transaction.atomic():
        product = Product.objects.select_for_update().get(pk=product_id)
        counts = {n: 0 for n in range(1, 6)}
        for rating, c in (Review.objects.filter(product_id=product_id, status=S.APPROVED)
                          .values_list('rating').annotate(c=Count('id'))):
            counts[rating] = c
        total = sum(counts.values())
        avg = Decimal('0')
        if total:
            avg = (Decimal(sum(n * c for n, c in counts.items())) / total).quantize(Decimal('0.01'), ROUND_HALF_UP)
        fields = {'rating_avg': avg, 'rating_count': total, **{f'rating_{n}': counts[n] for n in range(1, 6)}}
        Product.objects.filter(pk=product_id).update(**fields)
        for k, v in fields.items():
            setattr(product, k, v)
    return product


refresh_product_rating = recalculate_product_rating  # tên cũ


def recalc_all_ratings() -> int:
    n = 0
    for pk in Product.objects.values_list('pk', flat=True):
        recalculate_product_rating(pk)
        n += 1
    return n


# ---------------------------------------------------------------- phía khách
def create_review(user, order_item_id, rating, content, images=(), videos=()) -> Review:
    if not user.is_authenticated or user.is_staff:
        raise ReviewError('Chỉ khách hàng đã mua sản phẩm mới được đánh giá.')
    try:
        order_item_id = int(order_item_id)
    except (TypeError, ValueError):
        order_item_id = 0
    owned = OrderItem.objects.filter(pk=order_item_id, order__user=user).select_related('order').first()
    if owned is not None and hasattr(owned, 'review'):
        raise ReviewError('Bạn đã đánh giá sản phẩm này trong đơn hàng rồi.')
    if owned is not None and owned.order.status == Order.Status.DELIVERED and item_review_state(owned) == 'expired':
        raise ReviewError(f'Đã hết hạn đánh giá (chỉ đánh giá trong {REVIEW_WINDOW_DAYS} ngày kể từ khi nhận hàng).')
    item = reviewable_items(user).filter(pk=order_item_id).first()
    if item is None:
        raise ReviewError('Bạn chỉ có thể đánh giá sản phẩm đã mua và đã nhận hàng (mỗi sản phẩm trong đơn một lần).')
    rating, content = _check_rating_content(rating, content)
    prepared = prepare_media(images, videos)
    with transaction.atomic():
        if Review.objects.filter(order_item=item).exists():  # gửi 2 lần cùng lúc
            raise ReviewError('Bạn đã đánh giá sản phẩm này trong đơn hàng rồi.')
        review = Review.objects.create(user=user, product=item.product, order_item=item, rating=rating, content=content,
                                       variant_label=item.variant_label.replace(' – ', ' · ')[:200])
        _save_media(review, prepared)
    return review


def edit_review(user, review: Review, rating, content, images=(), videos=(), remove_ids=()) -> Review:
    """Sửa 1 lần trong 7 ngày -> quay về Chờ duyệt (ẩn khỏi trang sản phẩm) và tính lại điểm."""
    if review.user_id != user.pk:
        raise ReviewError('Bạn không thể sửa đánh giá này.')
    if not review.can_edit:
        raise ReviewError(f'Mỗi đánh giá chỉ được sửa 1 lần, trong {EDIT_WINDOW_DAYS} ngày sau khi gửi.')
    rating, content = _check_rating_content(rating, content)
    remove_ids = {int(i) for i in remove_ids if str(i).isdigit()}
    current = list(review.media.all())
    keep = [m for m in current if m.pk not in remove_ids]
    prepared = prepare_media(images, videos, keep_images=sum(not m.is_video for m in keep),
                             keep_videos=sum(m.is_video for m in keep))
    with transaction.atomic():
        locked = Review.objects.select_for_update().get(pk=review.pk)
        if locked.edit_count:
            raise ReviewError('Đánh giá này đã được sửa trước đó.')
        was_approved = locked.status == S.APPROVED
        now = timezone.now()
        Review.objects.filter(pk=review.pk).update(rating=rating, content=content, status=S.PENDING, edited_at=now,
                                                   edit_count=locked.edit_count + 1, reject_reason='', updated_at=now)
        _delete_media([m for m in current if m.pk in remove_ids])
        _save_media(review, prepared, start=len(current))
        if was_approved:
            recalculate_product_rating(review.product_id)
    review.refresh_from_db()
    return review


def delete_review(review: Review) -> None:
    """Xóa đánh giá + file ảnh/video, tính lại điểm."""
    product_id = review.product_id
    with transaction.atomic():
        _delete_media(review.media.all())
        review.delete()
        recalculate_product_rating(product_id)


def toggle_helpful(user, review: Review) -> tuple[bool, int]:
    """Bấm "Hữu ích" lần 1 -> +1, bấm lại -> bỏ. Không tự bấm cho đánh giá của mình."""
    if review.user_id == user.pk:
        raise ReviewError('Bạn không thể bấm "Hữu ích" cho đánh giá của chính mình.')
    if review.status != S.APPROVED:
        raise ReviewError('Không tìm thấy đánh giá.')
    with transaction.atomic():
        vote = ReviewHelpful.objects.filter(review=review, user=user).first()
        if vote:
            vote.delete()
            voted = False
        else:
            ReviewHelpful.objects.create(review=review, user=user)
            voted = True
        count = ReviewHelpful.objects.filter(review=review).count()
        Review.objects.filter(pk=review.pk).update(helpful_count=count)
    return voted, count


# ---------------------------------------------------------------- kiểm duyệt (admin)
NOTIFY = {
    'approved': ('Đánh giá của bạn đã được đăng', 'Đánh giá của bạn về "{product}" đã được đăng. Cảm ơn bạn đã chia sẻ!'),
    'rejected': ('Đánh giá của bạn chưa được đăng',
                 'Đánh giá của bạn về "{product}" chưa được đăng. Lý do: {reason}\nBạn có thể sửa đánh giá trong mục '
                 '"Đánh giá của tôi".'),
    'reply': ('iParts Store đã trả lời đánh giá của bạn', 'iParts Store đã trả lời đánh giá của bạn về "{product}":\n\n{reply}'),
}


def _notify(review_pk: int, kind: str) -> None:
    def send():
        from django.core.mail import send_mail

        r = Review.objects.filter(pk=review_pk).select_related('user', 'product').first()
        if r is None or not r.user.email:
            return
        subject, body = NOTIFY[kind]
        try:
            send_mail(f'[iParts Store] {subject}', body.format(product=r.product.name, reason=r.reject_reason,
                                                               reply=r.shop_reply), None, [r.user.email])
        except Exception:  # lỗi gửi mail không ảnh hưởng thao tác của admin
            logger.exception('Không gửi được email thông báo đánh giá #%s', review_pk)

    transaction.on_commit(send)


ALLOWED = {  # trạng thái mới -> trạng thái cũ được phép
    S.APPROVED: {S.PENDING, S.REJECTED, S.HIDDEN},
    S.REJECTED: {S.PENDING},
    S.HIDDEN: {S.APPROVED},
    S.PENDING: {S.APPROVED, S.REJECTED, S.HIDDEN},
}


def moderate(review_ids, new_status: str, actor=None, reason: str = '') -> tuple[list[int], list[dict]]:
    """Duyệt / từ chối / ẩn / hiện lại nhiều đánh giá: mỗi đánh giá kiểm tra riêng, điểm tính lại 1 lần cho mỗi sản phẩm."""
    reason = (reason or '').strip()[:500]
    if new_status in (S.REJECTED, S.HIDDEN) and not reason:
        raise ReviewError('Vui lòng chọn hoặc nhập lý do.', 'reason')
    if new_status not in ALLOWED:
        raise ReviewError('Thao tác không hợp lệ.')
    done, failed, products = [], [], set()
    now = timezone.now()
    with transaction.atomic():
        reviews = {r.pk: r for r in Review.objects.select_for_update().filter(pk__in=list(review_ids))}
        for pk in review_ids:
            r = reviews.get(pk)
            if r is None:
                failed.append({'id': pk, 'message': 'không tìm thấy (có thể khách vừa xóa)', 'gone': True})
                continue
            if r.status not in ALLOWED[new_status]:
                failed.append({'id': pk, 'message': f'đang ở trạng thái "{r.get_status_display()}"', 'gone': True})
                continue
            fields = {'status': new_status, 'moderated_by': actor if actor and actor.is_authenticated else None,
                      'moderated_at': now, 'updated_at': now}
            if new_status in (S.REJECTED, S.HIDDEN):
                fields['reject_reason'] = reason
            elif new_status == S.APPROVED:
                fields['reject_reason'] = ''
            Review.objects.filter(pk=pk).update(**fields)
            if new_status in (S.APPROVED, S.REJECTED):
                _notify(pk, new_status)
            if S.APPROVED in (r.status, new_status):
                products.add(r.product_id)
            done.append(pk)
        for product_id in products:
            recalculate_product_rating(product_id)
    return done, failed


def set_review_status(review_ids, status: str, actor=None, reason: str = '') -> int:
    """Tương thích code cũ (Django admin): trả về số đánh giá đã đổi."""
    if status in (S.REJECTED, S.HIDDEN) and not reason:
        reason = 'Quản trị viên ẩn đánh giá'
    return len(moderate(list(review_ids), status, actor, reason)[0])


def set_shop_reply(review: Review, actor, text: str) -> Review:
    """Lưu / sửa / xóa (text rỗng) phản hồi của shop – hiện ngay, không cần duyệt."""
    text = (text or '').strip()
    if len(text) > 1000:
        raise ReviewError('Phản hồi tối đa 1000 ký tự.', 'reply')
    first_time = not review.shop_reply and bool(text)
    review.shop_reply = text
    review.shop_reply_at = timezone.now() if text else None
    review.shop_reply_by = actor if text else None
    review.save(update_fields=['shop_reply', 'shop_reply_at', 'shop_reply_by', 'updated_at'])
    if first_time:
        _notify(review.pk, 'reply')
    return review
