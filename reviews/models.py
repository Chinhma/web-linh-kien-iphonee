import uuid

from django.conf import settings
from django.core.validators import MaxLengthValidator, MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone


def mask_name(full_name: str) -> str:
    """Tên hiển thị công khai đã che bớt: 'Sung A Chính' -> 'Chính S.'; 'Chinh' -> 'Ch***'. Không lộ email/SĐT."""
    parts = (full_name or '').split()
    if not parts or '@' in full_name:
        return 'Khách hàng'
    if len(parts) == 1:
        return parts[0][:2] + '***'
    return f'{parts[-1]} {parts[0][0].upper()}.'


class Review(models.Model):
    class Status(models.TextChoices):
        PENDING = 'pending', 'Chờ duyệt'
        APPROVED = 'approved', 'Đã đăng'
        REJECTED = 'rejected', 'Bị từ chối'
        HIDDEN = 'hidden', 'Đã ẩn'

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='reviews')
    product = models.ForeignKey('products.Product', on_delete=models.CASCADE, related_name='reviews')
    order_item = models.OneToOneField('orders.OrderItem', on_delete=models.CASCADE, related_name='review')
    variant_label = models.CharField('Phiên bản đã mua', max_length=200, blank=True)
    rating = models.PositiveSmallIntegerField('Số sao', validators=[MinValueValidator(1), MaxValueValidator(5)])
    content = models.TextField('Nội dung', blank=True, validators=[MaxLengthValidator(1000)])  # không bắt buộc
    status = models.CharField('Trạng thái', max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    reject_reason = models.TextField('Lý do từ chối / ẩn', blank=True)
    moderated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name='+', verbose_name='Người duyệt')
    moderated_at = models.DateTimeField('Duyệt lúc', null=True, blank=True)
    shop_reply = models.TextField('Phản hồi của cửa hàng', blank=True)
    shop_reply_at = models.DateTimeField('Phản hồi lúc', null=True, blank=True)
    shop_reply_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                      related_name='+', verbose_name='Người phản hồi')
    helpful_count = models.PositiveIntegerField('Lượt hữu ích', default=0)
    edited_at = models.DateTimeField('Sửa lúc', null=True, blank=True)
    edit_count = models.PositiveSmallIntegerField('Số lần sửa', default=0)
    created_at = models.DateTimeField('Ngày viết', auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Đánh giá'
        verbose_name_plural = 'Đánh giá'
        ordering = ['-created_at']
        constraints = [models.CheckConstraint(condition=models.Q(rating__gte=1, rating__lte=5), name='review_rating_1_5')]
        indexes = [models.Index(fields=['product', 'status', '-created_at'], name='review_product_status')]

    def __str__(self):
        return f'{self.rating}★ {self.product} – {self.user}'

    @property
    def author_display(self) -> str:
        return mask_name(self.user.display_name)

    @property
    def is_edited(self) -> bool:
        return bool(self.edit_count)

    @property
    def can_edit(self) -> bool:
        from .services import EDIT_WINDOW_DAYS

        return (self.edit_count == 0 and self.status != self.Status.HIDDEN
                and timezone.now() - self.created_at <= timezone.timedelta(days=EDIT_WINDOW_DAYS))

    @property
    def media_list(self) -> list:
        return list(self.media.all())


def review_media_path(instance, filename):
    now = timezone.now()
    ext = filename.rsplit('.', 1)[-1].lower() if '.' in filename else 'bin'
    folder = 'reviews/videos' if instance.media_type == ReviewMedia.Type.VIDEO else f'reviews/{now:%Y}/{now:%m}'
    return f'{folder}/{uuid.uuid4().hex}.{ext}'


def review_thumb_path(instance, filename):
    now = timezone.now()
    return f'reviews/{now:%Y}/{now:%m}/thumbs/{uuid.uuid4().hex}.jpg'


class ReviewMedia(models.Model):
    class Type(models.TextChoices):
        IMAGE = 'image', 'Ảnh'
        VIDEO = 'video', 'Video'

    review = models.ForeignKey(Review, on_delete=models.CASCADE, related_name='media')
    media_type = models.CharField('Loại', max_length=5, choices=Type.choices)
    file = models.FileField('Tệp', upload_to=review_media_path, max_length=255)
    thumbnail = models.ImageField('Ảnh nhỏ', upload_to=review_thumb_path, blank=True, max_length=255)
    width = models.PositiveIntegerField(null=True, blank=True)
    height = models.PositiveIntegerField(null=True, blank=True)
    duration = models.FloatField('Thời lượng (giây)', null=True, blank=True)
    size = models.PositiveIntegerField('Dung lượng (byte)', default=0)
    order = models.PositiveSmallIntegerField('Thứ tự', default=0)

    class Meta:
        verbose_name = 'Ảnh/video đánh giá'
        verbose_name_plural = 'Ảnh/video đánh giá'
        ordering = ['order', 'id']

    @property
    def is_video(self) -> bool:
        return self.media_type == self.Type.VIDEO

    def delete_files(self):
        for f in (self.file, self.thumbnail):
            if f:
                f.storage.delete(f.name)


class ReviewHelpful(models.Model):
    review = models.ForeignKey(Review, on_delete=models.CASCADE, related_name='helpful_votes')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Lượt hữu ích'
        constraints = [models.UniqueConstraint(fields=['review', 'user'], name='review_helpful_once')]
