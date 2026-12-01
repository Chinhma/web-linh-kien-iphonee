"""Nhập / cập nhật linh kiện BẤT KỲ (pin, camera, loa, kính lưng...) từ file JSON + tự gắn 1 ẢNH CHUNG.

Đặt file này vào:  products/management/commands/import_linh_kien.py
(Dùng lại toàn bộ logic của lệnh import_man_hinh đã chạy được trên máy, chỉ thêm phần gắn ảnh chung.)

Chạy thử:  python manage.py import_linh_kien --file data/pin_iphone.json --dry-run
Chạy thật: python manage.py import_linh_kien --file data/pin_iphone.json --an-san-pham-cu

Ảnh chung:
- Lấy từ khóa "anh_chung" trong file JSON (vd "data/anh/pin.jpg"), hoặc truyền --anh-chung đường/dẫn.jpg
- Chấp nhận .jpg / .jpeg / .png / .webp (nếu file pin.jpg không có, tự tìm pin.png, pin.webp...).
- CHỈ gắn cho sản phẩm CHƯA có ảnh nào. Sản phẩm đã có ảnh (admin tự tải) -> giữ nguyên, không ghi đè.
- Khi --dry-run: chỉ đếm số sản phẩm sẽ được gắn ảnh, không ghi file.
"""

import json
from pathlib import Path

from django.conf import settings
from django.core.files import File

from products.management.commands.import_man_hinh import Command as ImportManHinh
from products.models import ProductImage

IMG_EXTS = ('.jpg', '.jpeg', '.png', '.webp')


class Command(ImportManHinh):
    help = 'Nhập/cập nhật linh kiện bất kỳ từ file JSON (loại × màu, giá, KM, mô tả) + tự gắn 1 ảnh chung cho SP chưa có ảnh.'

    def add_arguments(self, parser):
        super().add_arguments(parser)
        parser.add_argument('--anh-chung', default='', help='Đường dẫn ảnh dùng chung (mặc định lấy "anh_chung" trong file JSON)')

    def handle(self, *args, **opts):
        path = Path(opts['file'])
        data = {}
        if path.exists():
            data = json.loads(path.read_text(encoding='utf-8'))
        self.anh_chung = self._find_image(opts.get('anh_chung') or data.get('anh_chung') or '')
        self.img_stats = dict(added=0, kept=0)
        if self.anh_chung:
            self.stdout.write(f'Ảnh chung: {self.anh_chung}')
        else:
            self.stdout.write(self.style.WARNING(
                'Không tìm thấy ảnh chung -> bỏ qua bước gắn ảnh (dữ liệu vẫn được nhập bình thường).'))
        super().handle(*args, **opts)
        verb = 'sẽ gắn' if opts.get('dry_run') else 'đã gắn'
        self.stdout.write(self.style.SUCCESS(
            f'Ảnh: {verb} ảnh chung cho {self.img_stats["added"]} SP, giữ nguyên ảnh cũ của {self.img_stats["kept"]} SP.'))

    # ------------------------------------------------------------ helpers
    def _find_image(self, rel):
        if not rel:
            return None
        p = Path(rel)
        if not p.is_absolute():
            p = Path(settings.BASE_DIR) / p
        if p.is_file():
            return p
        for ext in IMG_EXTS:
            q = p.with_suffix(ext)
            if q.is_file():
                return q
        return None

    def _product(self, p, category, opts):
        product = super()._product(p, category, opts)
        if not self.anh_chung:
            return product
        if product.images.exists():
            self.img_stats['kept'] += 1
            return product
        if not opts.get('dry_run'):
            with self.anh_chung.open('rb') as fh:
                ProductImage.objects.create(
                    product=product, image=File(fh, name=self.anh_chung.name),
                    alt_text=product.name, is_primary=True, display_order=0,
                )
        self.img_stats['added'] += 1
        return product
