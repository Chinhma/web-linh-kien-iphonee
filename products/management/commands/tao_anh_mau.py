"""Tạo (hoặc làm lại) ảnh theo màu cho sản phẩm từ ảnh chính.

python manage.py tao_anh_mau                          # mọi SP thuộc danh mục bật nhuộm màu (mặc định Kính lưng KLG)
python manage.py tao_anh_mau --danh-muc KLG           # chỉ 1 danh mục
python manage.py tao_anh_mau --sp kinh-lung-iphone-13 # chỉ 1 sản phẩm (slug)
python manage.py tao_anh_mau --lam-lai                # làm lại ảnh do hệ thống tạo (ảnh tay vẫn giữ)
python manage.py tao_anh_mau --ghi-de-ca-anh-tay      # làm lại TẤT CẢ ảnh màu, kể cả ảnh tải tay (cẩn thận)
"""
from django.core.management.base import BaseCommand

from products.models import Category, Product
from products.recolor import RECOLOR_CATEGORY_CODES, tao_anh_mau_cho_san_pham


class Command(BaseCommand):
    help = 'Tự nhuộm ảnh chính của sản phẩm sang từng màu và gắn vào ảnh của màu đó.'

    def add_arguments(self, parser):
        parser.add_argument('--danh-muc', default='', help='Mã danh mục (mặc định: các mã trong RECOLOR_CATEGORY_CODES)')
        parser.add_argument('--sp', default='', help='Slug 1 sản phẩm')
        parser.add_argument('--lam-lai', action='store_true', help='Làm lại ảnh màu do hệ thống tạo trước đó')
        parser.add_argument('--ghi-de-ca-anh-tay', action='store_true', help='Ghi đè cả ảnh màu admin tải tay')

    def handle(self, *args, **o):
        if o['sp']:
            qs = Product.objects.filter(slug=o['sp'])
        else:
            codes = [o['danh_muc'].upper()] if o['danh_muc'] else list(RECOLOR_CATEGORY_CODES)
            cats = Category.objects.filter(code__in=codes)
            ids = set()
            for c in cats:
                ids.update(c.descendant_ids())
            qs = Product.objects.filter(category_id__in=ids)
        total = skipped = 0
        for p in qs.order_by('name'):
            if not p.images.exists():
                skipped += 1
                self.stdout.write(f'  - {p.name}: chưa có ảnh chính -> bỏ qua')
                continue
            n = tao_anh_mau_cho_san_pham(p, lam_lai_anh_tu_dong=o['lam_lai'], ghi_de_ca_anh_tay=o['ghi_de_ca_anh_tay'])
            total += n
            self.stdout.write(f'  + {p.name}: tạo {n} ảnh màu')
        self.stdout.write(self.style.SUCCESS(f'Xong: tạo {total} ảnh màu, {skipped} SP chưa có ảnh chính.'))
