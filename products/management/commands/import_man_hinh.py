"""Nhập / cập nhật toàn bộ danh mục MÀN HÌNH iPhone từ file JSON (loại màn × màu, giá, khuyến mãi, mô tả, thông số).

Đặt file này vào:  products/management/commands/import_man_hinh.py
Đặt dữ liệu vào:    data/man_hinh_iphone.json   (hoặc truyền --file)

Chạy thử (không ghi gì):   python manage.py import_man_hinh --dry-run
Chạy thật:                 python manage.py import_man_hinh
Ẩn các SP màn hình cũ:     python manage.py import_man_hinh --an-san-pham-cu

Bản 2: iPhone X -> iPhone 18 Pro Max, mọi đời 1 màu "Đen". iPhone 8 Plus KHÔNG có trong file và được giữ nguyên
(kể cả khi chạy --an-san-pham-cu, nhờ danh sách "giu_lai_slugs" trong file JSON).

Chạy lại nhiều lần an toàn:
- Tìm sản phẩm theo slug (và match_slugs) -> cập nhật, không tạo trùng.
- KHÔNG đụng tới ẢNH (ảnh sản phẩm, ảnh màu, ảnh biến thể) – admin tự tải lên.
- KHÔNG ghi đè tồn kho của biến thể đã có (trừ khi --ghi-de-ton-kho). Biến thể mới tạo lấy tồn kho trong file.
- SKU giữ nguyên nếu sản phẩm đã có; sản phẩm mới tự sinh SKU theo quy tắc của web.
- Nếu trước đó đã nhập bản 1 (biến thể không có màu): biến thể cũ không màu / loại màn cũ không còn trong file
  sẽ bị TẮT (không xóa) để tồn kho không bị cộng trùng.
"""

import json
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from core.utils import strip_accents, vi_slugify
from products.models import (Category, Compatibility, IPhoneModel, Product, ProductColor, ProductOption,
                             ProductVariant)

DEFAULT_FILE = Path(settings.BASE_DIR) / 'data' / 'man_hinh_iphone.json'


class DryRun(Exception):
    pass


def _dt(value):
    if not value:
        return None
    dt = datetime.fromisoformat(value)
    return dt if timezone.is_aware(dt) else timezone.make_aware(dt)


def _color_key(name: str) -> str:
    """"màu trắng" / "Trắng" / "Mau Trang" -> "trang" (để khớp màu admin đã tạo, giữ nguyên ảnh màu)."""
    key = vi_slugify(name)
    return key[4:] if key.startswith('mau-') else key


class Command(BaseCommand):
    help = 'Nhập/cập nhật danh mục màn hình iPhone (loại màn × màu, giá, khuyến mãi) từ file JSON.'

    def add_arguments(self, parser):
        parser.add_argument('--file', default=str(DEFAULT_FILE), help='Đường dẫn file JSON dữ liệu')
        parser.add_argument('--dry-run', action='store_true', help='Chạy thử, rollback toàn bộ, không ghi gì')
        parser.add_argument('--an-san-pham-cu', action='store_true',
                            help='Chuyển các SP màn hình KHÔNG có trong file sang "Ngừng kinh doanh" (không xóa)')
        parser.add_argument('--ghi-de-ton-kho', action='store_true',
                            help='Ghi đè tồn kho biến thể đã có bằng số trong file')
        parser.add_argument('--chi', default='', help='Chỉ nhập 1 dòng máy, ví dụ --chi "iPhone 13 Pro Max"')

    # ------------------------------------------------------------------ main
    def handle(self, *args, **opts):
        path = Path(opts['file'])
        if not path.exists():
            raise CommandError(f'Không thấy file dữ liệu: {path}')
        data = json.loads(path.read_text(encoding='utf-8'))
        products = data['products']
        if opts['chi']:
            products = [p for p in products if p['model'].lower() == opts['chi'].lower()]
            if not products:
                raise CommandError(f'Không có dòng máy "{opts["chi"]}" trong file.')
        self._validate(products)

        self.stats = dict(created=0, updated=0, options=0, colors=0, variants_new=0, variants_off=0, models_new=0, hidden=0)
        try:
            with transaction.atomic():
                category = self._category(data.get('category') or {})
                done_ids = [self._product(p, category, opts).pk for p in products]
                if opts['an_san_pham_cu'] and not opts['chi']:
                    keep_slugs = data.get('giu_lai_slugs') or []
                    done_ids += list(Product.objects.filter(slug__in=keep_slugs).values_list('pk', flat=True))
                    self._hide_old(category, done_ids)
                if opts['dry_run']:
                    raise DryRun
        except DryRun:
            self.stdout.write(self.style.WARNING('DRY-RUN: đã rollback, không có gì được ghi vào database.'))
        s = self.stats
        self.stdout.write(self.style.SUCCESS(
            f'Xong: tạo mới {s["created"]} SP, cập nhật {s["updated"]} SP, {s["options"]} loại màn, {s["colors"]} màu, '
            f'{s["variants_new"]} biến thể mới, tắt {s["variants_off"]} biến thể cũ, {s["models_new"]} dòng iPhone mới, '
            f'ẩn {s["hidden"]} SP cũ.'))

    # ------------------------------------------------------------ validate
    def _validate(self, products):
        errors = []
        for p in products:
            opts = p.get('options') or []
            if not opts:
                errors.append(f'{p["model"]}: không có loại màn nào')
            if sum(1 for o in opts if o.get('is_default')) != 1:
                errors.append(f'{p["model"]}: phải có đúng 1 loại màn mặc định')
            for o in opts:
                price, sale = o.get('price'), o.get('sale_price')
                if not price or price <= 0:
                    errors.append(f'{p["model"]} / {o["name"]}: giá bán phải > 0')
                # Giá KM = giá bán là hợp lệ (KM 0%); chỉ cấm giá KM > giá bán
                if sale is not None and (sale <= 0 or sale > price):
                    errors.append(f'{p["model"]} / {o["name"]}: giá KM {sale} không hợp lệ (giá bán {price})')
        if errors:
            raise CommandError('Dữ liệu lỗi:\n- ' + '\n- '.join(errors))

    # ------------------------------------------------------------ helpers
    def _category(self, cfg):
        code = (cfg.get('code') or 'SCR').upper()
        cat = Category.objects.filter(code=code).first() or Category.objects.filter(name__iexact=cfg.get('name', 'Màn hình')).first()
        if cat is None:
            cat = Category.objects.create(name=cfg.get('name', 'Màn hình'), code=code, icon='monitor-smartphone')
            self.stdout.write(f'+ Tạo danh mục {cat.name}')
        return cat

    def _iphone(self, name, series, year):
        obj = IPhoneModel.objects.filter(name__iexact=name).first()
        if obj is None:
            # Sửa bản ghi đặt tên sai kiểu "Màn hình Iphone 8 plus" (series 1) -> "iPhone 8 Plus"
            wanted = strip_accents(name).lower().replace('iphone', '').strip()
            for cand in IPhoneModel.objects.all():
                text = strip_accents(cand.name).lower()
                if text.startswith('man hinh') and text.replace('man hinh', '').replace('iphone', '').strip() == wanted:
                    obj = cand
                    break
        last = IPhoneModel.objects.order_by('-display_order').values_list('display_order', flat=True).first() or 0
        if obj is None:
            obj = IPhoneModel.objects.create(name=name, series=series, release_year=year, display_order=last + 1)
            self.stats['models_new'] += 1
            self.stdout.write(f'  + Dòng iPhone mới: {name}')
        else:
            changed = False
            for field, value in (('name', name), ('series', series), ('release_year', year)):
                if getattr(obj, field) != value:
                    setattr(obj, field, value)
                    changed = True
            if not obj.is_active:
                obj.is_active, changed = True, True
            if changed:
                obj.save()
        return obj

    def _find_product(self, p, category):
        for slug in [p['slug'], *p.get('match_slugs', [])]:
            obj = Product.objects.filter(slug=slug).first()
            if obj:
                return obj
        return Product.objects.filter(name__iexact=p['name'], category=category).order_by('-updated_at').first()

    # ------------------------------------------------------------ product
    def _product(self, p, category, opts):
        default = next(o for o in p['options'] if o['is_default'])
        product = self._find_product(p, category)
        is_new = product is None
        if is_new:
            product = Product(slug=p['slug'], sku='', category=category, price=default['price'])
        fields = dict(
            name=p['name'], category=category, quality_grade=p['quality_grade'],
            short_description=p['short_description'], description=p['description'],
            specifications=p['specifications'], highlights=p['highlights'], usage_guide=p['usage_guide'],
            requires_technician=p['requires_technician'], install_difficulty=p['install_difficulty'],
            warranty_months=12, status=Product.Status.ACTIVE, is_featured=p['is_featured'],
            low_stock_threshold=p['low_stock_threshold'], option_label=p['option_label'],
        )
        for k, v in fields.items():
            setattr(product, k, v)
        if is_new:
            product.cost_price = default['cost_price']
        iphone = self._iphone(p['model'], p['series'], p['release_year'])  # Tạo trước để SKU tự sinh đúng mã máy
        product.save()  # SKU trống -> model tự sinh IP-SCR-<MODEL>-00N
        self.stats['created' if is_new else 'updated'] += 1
        self.stdout.write(f'{"+ Tạo" if is_new else "~ Cập nhật"}: {product.name} ({product.sku})')

        # Tương thích
        for c in p.get('compatibility', []):
            target = iphone if c['model'] == p['model'] else IPhoneModel.objects.filter(name__iexact=c['model']).first()
            if target is None:
                continue
            comp, _ = Compatibility.objects.get_or_create(product=product, iphone_model=target)
            comp.status, comp.note, comp.source = c['status'], c.get('note', ''), 'import_man_hinh'
            if c['status'] == Compatibility.Status.VERIFIED and not comp.verified_at:
                comp.verified_at = timezone.now()
            comp.save()

        # Loại màn (khớp theo slug -> giữ nguyên id, link ?loai= cũ vẫn chạy)
        existing = {o.slug: o for o in ProductOption.objects.filter(product=product)}
        keep_opts, stock_for = set(), {}
        for o in p['options']:
            slug = vi_slugify(o['name'])[:110]
            obj = existing.get(slug) or ProductOption(product=product)
            obj.name, obj.description = o['name'], o['description'][:300]
            obj.price, obj.cost_price = o['price'], o.get('cost_price')
            obj.sale_price = o.get('sale_price')
            obj.sale_start, obj.sale_end = _dt(o.get('sale_start')), _dt(o.get('sale_end'))
            if obj.sale_price is None:
                obj.sale_start = obj.sale_end = None
            obj.is_default, obj.is_active, obj.display_order = o['is_default'], True, o['display_order']
            obj.save()
            keep_opts.add(obj.pk)
            stock_for[obj.pk] = int(o.get('stock_moi_bien_the') or 0)
            self.stats['options'] += 1
        # Loại màn có trong DB mà không có trong file -> ẩn (không xóa: có thể đang nằm trong giỏ/đơn)
        ProductOption.objects.filter(product=product).exclude(pk__in=keep_opts).update(is_active=False, is_default=False)

        # Màu (khớp theo tên không dấu, bỏ chữ "màu" -> giữ ảnh màu admin đã tải)
        existing_colors = {_color_key(c.name): c for c in ProductColor.objects.filter(product=product)}
        keep_colors = set()
        for c in p.get('colors', []):
            obj = existing_colors.get(_color_key(c['name'])) or ProductColor(product=product)
            obj.name, obj.hex_code = c['name'], c['hex_code']
            obj.is_default, obj.is_active, obj.display_order = c['is_default'], True, c['display_order']
            obj.save()
            keep_colors.add(obj.pk)
            self.stats['colors'] += 1
        if p.get('colors'):
            ProductColor.objects.filter(product=product).exclude(pk__in=keep_colors).update(is_active=False, is_default=False)

        # Biến thể = loại màn × màu
        before = set(ProductVariant.objects.filter(product=product).values_list('pk', flat=True))
        product.ensure_variants()
        has_colors = bool(p.get('colors'))
        for v in ProductVariant.objects.filter(product=product).select_related('option', 'color'):
            stale = (v.option_id not in keep_opts
                     or (has_colors and (v.color_id is None or v.color_id not in keep_colors)))
            if stale:  # Biến thể của loại màn/màu không còn trong file, hoặc biến thể cũ chưa có màu -> tắt
                if v.is_active:
                    ProductVariant.objects.filter(pk=v.pk).update(is_active=False)
                    self.stats['variants_off'] += 1
                continue
            is_new_variant = v.pk not in before
            if is_new_variant or opts['ghi_de_ton_kho']:
                v.stock = stock_for.get(v.option_id, 0)
            v.is_active = True
            v.save()  # save() tự lấy giá theo loại màn
            if is_new_variant:
                self.stats['variants_new'] += 1
        product.apply_option_prices()
        product.sync_from_variants()  # Giá hiển thị = tổ hợp mặc định; tồn kho SP = tổng biến thể
        return product

    # ------------------------------------------------------------ hide old
    def _hide_old(self, category, keep_ids):
        qs = Product.objects.filter(category_id__in=category.descendant_ids(), status=Product.Status.ACTIVE).exclude(pk__in=keep_ids)
        for prod in qs:
            self.stdout.write(f'  - Ngừng kinh doanh: {prod.name} ({prod.sku})')
        self.stats['hidden'] = qs.update(status=Product.Status.DISCONTINUED)
