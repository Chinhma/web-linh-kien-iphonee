from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from django.urls import reverse

from .validators import validate_banner_image, validate_banner_video, validate_image_file

STORE_SETTING_CACHE_KEY = 'iparts:store_setting'


class SingletonModel(models.Model):
    """Model chỉ có đúng một bản ghi (pk=1)."""

    cache_key = ''

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)
        if self.cache_key:
            cache.delete(self.cache_key)

    def delete(self, *args, **kwargs):  # Không cho xóa singleton
        return None

    @classmethod
    def get_solo(cls):
        if cls.cache_key:
            obj = cache.get(cls.cache_key)
            if obj is not None:
                return obj
        obj, _ = cls.objects.get_or_create(pk=1)
        if cls.cache_key:
            cache.set(cls.cache_key, obj, 300)
        return obj


class StoreSetting(SingletonModel):
    cache_key = STORE_SETTING_CACHE_KEY

    store_name = models.CharField('Tên cửa hàng', max_length=100, default='iParts Store')
    logo = models.ImageField('Logo', upload_to='brand/', max_length=300, blank=True, validators=[validate_image_file])
    hotline = models.CharField('Hotline', max_length=20, default='0889400470')
    email = models.EmailField('Email', default='achinhofficial@gmail.com')
    address = models.CharField('Địa chỉ', max_length=255, blank=True)
    working_hours = models.CharField('Giờ làm việc', max_length=100, default='8:00 – 21:00, Thứ 2 – Chủ nhật')
    about_short = models.TextField(
        'Giới thiệu ngắn', blank=True,
        default='iParts Store chuyên cung cấp linh kiện thay thế iPhone: màn hình, pin, camera, chân sạc, loa... '
                'được tra cứu tương thích theo từng dòng máy.',
    )
    facebook_url = models.URLField('Facebook', blank=True, default='https://www.facebook.com/achinh.gaming')
    zalo_url = models.URLField('Zalo', blank=True, default='https://zalo.me/0889400470')
    messenger_url = models.URLField('Messenger', blank=True, default='https://m.me/achinh.gaming')
    telegram_url = models.URLField('Telegram', blank=True)
    shipping_fee_standard = models.PositiveIntegerField('Phí giao tiêu chuẩn', default=30000)
    shipping_fee_express = models.PositiveIntegerField('Phí giao nhanh', default=50000)
    free_shipping_threshold = models.PositiveIntegerField('Ngưỡng miễn phí ship', default=2000000)
    announcement_text = models.CharField('Thanh thông báo', max_length=255, blank=True)
    show_sample_data_notice = models.BooleanField('Hiện thông báo dữ liệu mẫu', default=True)
    enable_cod = models.BooleanField('Bật thanh toán khi nhận hàng (COD)', default=True)
    enable_vnpay = models.BooleanField('Bật VNPay', default=True, help_text='Chỉ có tác dụng khi đã cấu hình VNPay trong .env')
    enable_momo = models.BooleanField('Bật MoMo', default=True, help_text='Chỉ có tác dụng khi đã cấu hình MoMo trong .env')
    enable_bank_transfer = models.BooleanField('Bật chuyển khoản ngân hàng (VietQR)', default=True,
                                               help_text='Cần cấu hình tài khoản ngân hàng + SEPAY_WEBHOOK_API_KEY trong .env')
    bank_bin_code = models.CharField('Mã ngân hàng (VietQR)', max_length=20, blank=True,
                                     help_text='Vd MB, VCB, TCB. Để trống = dùng BANK_BIN_CODE trong .env')
    bank_account_no = models.CharField('Số tài khoản nhận tiền', max_length=30, blank=True,
                                       help_text='Để trống = dùng BANK_ACCOUNT_NO trong .env')
    bank_account_name = models.CharField('Tên chủ tài khoản', max_length=100, blank=True,
                                         help_text='IN HOA, không dấu. Để trống = dùng BANK_ACCOUNT_NAME trong .env')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Cài đặt cửa hàng'
        verbose_name_plural = 'Cài đặt cửa hàng'

    def __str__(self):
        return self.store_name

    @property
    def hotline_display(self) -> str:
        digits = ''.join(ch for ch in self.hotline if ch.isdigit())
        if len(digits) == 10:
            return f'{digits[:4]} {digits[4:7]} {digits[7:]}'
        return self.hotline

    @property
    def has_social(self) -> bool:
        return bool(self.facebook_url or self.zalo_url or self.messenger_url or self.telegram_url)


class Page(models.Model):
    title = models.CharField('Tiêu đề', max_length=200)
    slug = models.SlugField('Slug', unique=True)
    content = models.TextField('Nội dung (Markdown đơn giản)')
    is_published = models.BooleanField('Hiển thị', default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Trang nội dung'
        verbose_name_plural = 'Trang nội dung'
        ordering = ['title']

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse('core:page', args=[self.slug])


class FAQ(models.Model):
    question = models.CharField('Câu hỏi', max_length=255)
    answer = models.TextField('Trả lời')
    display_order = models.PositiveIntegerField('Thứ tự', default=0)
    is_active = models.BooleanField('Hiển thị', default=True)

    class Meta:
        verbose_name = 'Câu hỏi thường gặp'
        verbose_name_plural = 'Câu hỏi thường gặp'
        ordering = ['display_order', 'id']

    def __str__(self):
        return self.question


class BannerQuerySet(models.QuerySet):
    def visible(self):
        """Banner đang hiển thị: bật và đang trong khoảng start_at – end_at (trống = không giới hạn)."""
        now = timezone.now()
        return (self.filter(is_active=True)
                .filter(models.Q(start_at__isnull=True) | models.Q(start_at__lte=now))
                .filter(models.Q(end_at__isnull=True) | models.Q(end_at__gt=now)))


class Banner(models.Model):
    """Slide banner đầu trang chủ (ảnh hoặc video), admin tự quản lý ở /quan-tri/banner/."""

    class MediaType(models.TextChoices):
        IMAGE = 'image', 'Ảnh'
        VIDEO = 'video', 'Video'

    class TextPosition(models.TextChoices):
        LEFT = 'left', 'Trái'
        CENTER = 'center', 'Giữa'
        RIGHT = 'right', 'Phải'

    title = models.CharField('Tiêu đề', max_length=150, blank=True, help_text='Để trống nếu banner chỉ có ảnh.')
    subtitle = models.CharField('Mô tả', max_length=255, blank=True)
    media_type = models.CharField('Loại banner', max_length=10, choices=MediaType.choices, default=MediaType.IMAGE)
    image = models.ImageField('Ảnh (máy tính)', upload_to='banners/images/', max_length=300, blank=True,
                              validators=[validate_banner_image])
    image_mobile = models.ImageField('Ảnh cho điện thoại', upload_to='banners/images/', max_length=300, blank=True,
                                     validators=[validate_banner_image], help_text='Tùy chọn. Không có thì dùng ảnh máy tính.')
    video = models.FileField('Video', upload_to='banners/videos/', max_length=300, blank=True, validators=[validate_banner_video])
    video_poster = models.ImageField('Ảnh chờ của video', upload_to='banners/images/', max_length=300, blank=True,
                                     validators=[validate_banner_image],
                                     help_text='Hiện trong lúc video đang tải hoặc khi trình duyệt không phát được.')
    button_text = models.CharField('Chữ trên nút', max_length=50, blank=True, help_text='Để trống thì không hiện nút.')
    button_url = models.CharField('Link nút', max_length=255, blank=True,
                                  help_text='Đường dẫn nội bộ (vd /danh-muc/pin/) hoặc URL đầy đủ.')
    text_position = models.CharField('Vị trí chữ', max_length=10, choices=TextPosition.choices, default=TextPosition.LEFT)
    overlay = models.BooleanField('Lớp phủ tối', default=True, help_text='Phủ lớp tối mờ để chữ trắng dễ đọc.')
    display_order = models.PositiveIntegerField('Thứ tự', default=0, help_text='Số nhỏ hiện trước.')
    is_active = models.BooleanField('Hiển thị', default=True)
    start_at = models.DateTimeField('Bắt đầu hiển thị', null=True, blank=True, help_text='Trống = hiện ngay.')
    end_at = models.DateTimeField('Kết thúc hiển thị', null=True, blank=True, help_text='Trống = không giới hạn.')
    created_at = models.DateTimeField('Ngày tạo', default=timezone.now, editable=False)
    updated_at = models.DateTimeField('Cập nhật', auto_now=True)

    objects = BannerQuerySet.as_manager()

    class Meta:
        verbose_name = 'Banner'
        verbose_name_plural = 'Banner'
        ordering = ['display_order', '-created_at']

    def __str__(self):
        return self.title or f'Banner #{self.pk}'

    def clean(self):
        errors = {}
        if self.media_type == self.MediaType.IMAGE and not self.image:
            errors['image'] = 'Banner loại Ảnh cần chọn ảnh.'
        if self.media_type == self.MediaType.VIDEO and not self.video:
            errors['video'] = 'Banner loại Video cần chọn file video.'
        if self.start_at and self.end_at and self.end_at <= self.start_at:
            errors['end_at'] = 'Thời gian kết thúc phải sau thời gian bắt đầu.'
        if errors:
            raise ValidationError(errors)

    @property
    def is_video(self) -> bool:
        return self.media_type == self.MediaType.VIDEO

    @property
    def thumbnail_url(self) -> str:
        f = (self.video_poster or self.image) if self.is_video else self.image
        return f.url if f else ''

    @property
    def state(self) -> tuple[str, str]:
        """(mã, nhãn) trạng thái thực tế: on | off | scheduled | expired."""
        now = timezone.now()
        if not self.is_active:
            return 'off', 'Đã tắt'
        if self.end_at and self.end_at <= now:
            return 'expired', 'Hết hạn'
        if self.start_at and self.start_at > now:
            return 'scheduled', 'Chờ đến giờ'
        return 'on', 'Đang hiển thị'


class NewsletterSubscriber(models.Model):
    email = models.EmailField('Email', unique=True)
    created_at = models.DateTimeField('Ngày đăng ký', auto_now_add=True)

    class Meta:
        verbose_name = 'Người đăng ký nhận tin'
        verbose_name_plural = 'Người đăng ký nhận tin'
        ordering = ['-created_at']

    def __str__(self):
        return self.email


class ContactMessage(models.Model):
    name = models.CharField('Họ tên', max_length=100)
    email = models.EmailField('Email')
    phone = models.CharField('Số điện thoại', max_length=20, blank=True)
    message = models.TextField('Nội dung', max_length=2000)
    is_read = models.BooleanField('Đã đọc', default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Tin nhắn liên hệ'
        verbose_name_plural = 'Tin nhắn liên hệ'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.name} – {self.email}'
