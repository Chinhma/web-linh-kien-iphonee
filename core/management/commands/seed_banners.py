"""Tạo dữ liệu banner ban đầu = đúng các slide trang chủ đang có (chạy lại nhiều lần không tạo trùng).

    python manage.py seed_banners

- Chép video nền đang dùng (static/videos/gioi-thieu.mp4) vào media/banners/videos/ một lần.
- Chưa có banner nào -> tạo 3 slide mặc định (tiêu đề, mô tả, nút như trang chủ cũ), loại Video.
- Banner cũ chưa có ảnh/video (từ trước khi có mục quản lý) -> gắn video nền đó để trang chủ trông y như cũ.
"""
import shutil
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from core.models import Banner

SOURCE_VIDEO = Path(settings.BASE_DIR) / 'static' / 'videos' / 'gioi-thieu.mp4'
VIDEO_NAME = 'banners/videos/gioi-thieu.mp4'

DEFAULT_SLIDES = [
    ('Linh kiện iPhone chính xác cho từng dòng máy', 'Tra cứu theo model, bảo hành rõ ràng, giao hàng toàn quốc.',
     'Tra cứu ngay', '/tra-cuu-tuong-thich/'),
    ('Màn hình OLED chính hãng tháo máy', 'Hiển thị chuẩn màu, bảo hành đến 12 tháng.', 'Xem màn hình', '/danh-muc/man-hinh/'),
    ('Thay pin – máy khỏe như mới', 'Pin dung lượng chuẩn và dung lượng cao cho iPhone X đến 15 series.', 'Xem pin',
     '/danh-muc/pin/'),
]


class Command(BaseCommand):
    help = 'Tạo các slide banner mặc định (như trang chủ hiện tại) và chép video nền vào media/.'

    def handle(self, *args, **opts):
        video = self.copy_video()
        created = updated = 0
        if not Banner.objects.exists():
            for order, (title, subtitle, button, url) in enumerate(DEFAULT_SLIDES):
                Banner.objects.create(title=title, subtitle=subtitle, button_text=button, button_url=url,
                                      media_type=Banner.MediaType.VIDEO, video=video, display_order=order,
                                      text_position=Banner.TextPosition.LEFT, overlay=True, is_active=True)
                created += 1
        elif video:
            for banner in Banner.objects.filter(image='', video=''):
                banner.media_type = Banner.MediaType.VIDEO
                banner.video = video
                banner.save(update_fields=['media_type', 'video', 'updated_at'])
                updated += 1
        self.stdout.write(self.style.SUCCESS(
            f'Xong: tạo {created} banner, gắn video nền cho {updated} banner cũ. Tổng: {Banner.objects.count()} banner.'))

    def copy_video(self) -> str:
        target = Path(settings.MEDIA_ROOT) / VIDEO_NAME
        if target.exists():
            return VIDEO_NAME
        if not SOURCE_VIDEO.exists():
            self.stdout.write(self.style.WARNING(f'Không thấy {SOURCE_VIDEO} – bỏ qua phần video.'))
            return ''
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(SOURCE_VIDEO, target)
        self.stdout.write(f'Đã chép video nền vào media/{VIDEO_NAME}')
        return VIDEO_NAME
