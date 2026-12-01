"""Xóa sản phẩm DEMO (do seed_data tạo), GIỮ NGUYÊN sản phẩm thật.

    python manage.py xoa_san_pham_demo                                 # CHẠY THỬ (mặc định): chỉ in bảng xem trước
    python manage.py xoa_san_pham_demo --thuc-hien                     # xóa thật
    python manage.py xoa_san_pham_demo --thuc-hien --xoa-ca-don-mau    # xóa luôn đơn/khách/đánh giá MẪU

Sản phẩm DEMO = tên trùng KHỚP CHÍNH XÁC một tên trong seed_data.PRODUCTS  VÀ  slug KHÔNG nằm trong danh sách giữ lại
(slug trong các file data/*.json + man-hinh-iphone-8-plussss). Không bao giờ lọc theo sku__startswith / ngày tạo / giá...

An toàn:
- Mọi thay đổi DB nằm trong 1 transaction; kiểm tra sau khi chạy sai -> rollback toàn bộ.
- File ảnh chỉ bị xóa SAU KHI transaction commit (rollback thì ảnh vẫn còn).
- Sản phẩm còn nằm trong đơn hàng (OrderItem.product = PROTECT) -> chỉ ẨN (Ngừng kinh doanh), giữ lịch sử đơn.
"""

import json
from collections import Counter
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from cart.models import CartItem
from chatbot.models import ChatConversation
from core.management.commands.seed_data import DEMO_EMAIL_DOMAIN, PRODUCTS
from inventory.models import InventoryTransaction
from orders.models import Order, OrderItem
from payments.models import Payment
from products.models import Category, Product
from promotions.models import CouponUsage
from reviews.models import Review

DATA_FILES = ('man_hinh_iphone.json', 'pin_iphone.json', 'camera_sau_iphone.json', 'camera_truoc_iphone.json',
              'kinh_lung_iphone.json')
KEEP_EXTRA_SLUGS = {'man-hinh-iphone-8-plussss'}  # màn hình iPhone 8 Plus admin tự làm
JUNK_CATEGORY_NAMES = ('Màn hình Iphone 8 plus', 'Màn hình iPhone11')


class Rollback(Exception):
    pass


def demo_names() -> set[str]:
    return {p['name'] for p in PRODUCTS}


def keep_slugs(data_dir: Path) -> set[str]:
    """Slug sản phẩm THẬT lấy từ các file dữ liệu của admin (file nào không có thì bỏ qua)."""
    slugs = set(KEEP_EXTRA_SLUGS)
    for name in DATA_FILES:
        path = data_dir / name
        if not path.exists():
            continue
        data = json.loads(path.read_text(encoding='utf-8'))
        slugs.update(data.get('giu_lai_slugs') or [])
        for p in data.get('products', []):
            if p.get('slug'):
                slugs.add(p['slug'])
            slugs.update(p.get('match_slugs') or [])
    return slugs


class Command(BaseCommand):
    help = 'Xóa sản phẩm demo của seed_data (mặc định CHẠY THỬ). Không bao giờ đụng sản phẩm thật.'

    def add_arguments(self, parser):
        parser.add_argument('--thuc-hien', action='store_true', help='Xóa thật (không có cờ này = chỉ chạy thử)')
        parser.add_argument('--xoa-ca-don-mau', action='store_true',
                            help='Xóa luôn đơn hàng / đánh giá / chat / tài khoản của KHÁCH MẪU để xóa được sản phẩm demo có đơn')
        parser.add_argument('--thu-muc-du-lieu', default=str(Path(settings.BASE_DIR) / 'data'),
                            help='Thư mục chứa các file JSON sản phẩm thật (mặc định: data/)')

    # ------------------------------------------------------------------ helpers
    def out(self, text=''):
        self.stdout.write(text)

    @staticmethod
    def demo_users():
        User = get_user_model()
        return User.objects.filter(email__iendswith=DEMO_EMAIL_DOMAIN, is_staff=False, is_superuser=False)

    @staticmethod
    def real_snapshot(demo_ids):
        """Ảnh chụp sản phẩm THẬT: dùng để kiểm tra không có gì bị đổi."""
        qs = Product.objects.exclude(pk__in=demo_ids).select_related('category')
        rows = {p.pk: (p.category.name, p.status, p.price, p.sale_price, p.is_featured, p.images.count()) for p in qs}
        per_cat = Counter(v[0] for v in rows.values())
        return rows, per_cat

    def print_counts(self, title, per_cat):
        self.out(self.style.MIGRATE_HEADING(title))
        for cat, n in sorted(per_cat.items()):
            self.out(f'  {cat:<30} {n:>4}')
        self.out(f'  {"TỔNG":<30} {sum(per_cat.values()):>4}')

    # ------------------------------------------------------------------ main
    def handle(self, *args, **opts):
        run, with_demo_orders = opts['thuc_hien'], opts['xoa_ca_don_mau']
        names = demo_names()
        keep = keep_slugs(Path(opts['thu_muc_du_lieu']))
        demo = list(Product.objects.filter(name__in=names).exclude(slug__in=keep)
                    .select_related('category').order_by('category__name', 'name'))
        demo_ids = [p.pk for p in demo]

        # 1. Chốt an toàn
        if len(demo) > len(names):
            raise CommandError(f'DỪNG: tìm thấy {len(demo)} sản phẩm demo > {len(names)} tên trong PRODUCTS. Không làm gì cả.')
        clash = [p for p in demo if p.slug in keep]
        if clash:
            raise CommandError('DỪNG: sản phẩm vừa là demo vừa nằm trong danh sách GIỮ LẠI: '
                               + ', '.join(f'{p.pk}/{p.slug}' for p in clash))
        protected = Product.objects.filter(name__in=names, slug__in=keep)

        # 2. Bảng xem trước
        demo_user_ids = set(self.demo_users().values_list('pk', flat=True))
        plan = {}
        self.out(self.style.MIGRATE_HEADING(
            f'=== {"THỰC HIỆN" if run else "CHẠY THỬ (không xóa gì)"} – {len(demo)} sản phẩm demo / {len(names)} tên trong PRODUCTS ==='))
        self.out(f'{"ID":>4}  {"Tên":<42} {"SKU":<24} {"Danh mục":<24} {"Trạng thái":<13} {"Đơn":>4} {"Đơn KH thật":>11}  Hành động')
        for p in demo:
            order_rows = set(OrderItem.objects.filter(product=p).values_list('order_id', 'order__user_id'))
            n_orders = len({o for o, _ in order_rows})
            n_real = len({o for o, u in order_rows if u not in demo_user_ids})  # đơn của khách THẬT
            if n_orders == 0 or (with_demo_orders and n_real == 0):
                action = 'XÓA'
            else:
                action = 'ẨN'
            plan[p.pk] = action
            self.out(f'{p.pk:>4}  {p.name[:42]:<42} {p.sku[:24]:<24} {p.category.name[:24]:<24} '
                     f'{p.get_status_display()[:13]:<13} {n_orders:>4} {n_real:>11}  {action}')
        c = Counter(plan.values())
        self.out(f'→ Dự kiến: XÓA {c["XÓA"]}, ẨN {c["ẨN"]}.')
        if protected.exists():
            self.out(self.style.WARNING('Tên trùng danh sách demo nhưng slug nằm trong danh sách GIỮ LẠI (KHÔNG đụng tới):'))
            for p in protected:
                self.out(f'   giữ: {p.pk} {p.slug} – {p.name}')
        if with_demo_orders:
            demo_orders = Order.objects.filter(user_id__in=demo_user_ids)
            self.out(self.style.WARNING(
                f'--xoa-ca-don-mau: sẽ xóa {len(demo_user_ids)} tài khoản khách mẫu (email *{DEMO_EMAIL_DOMAIN}, không phải admin), '
                f'{demo_orders.count()} đơn, {Review.objects.filter(user_id__in=demo_user_ids).count()} đánh giá, '
                f'{ChatConversation.objects.filter(title__startswith="[Mẫu]").count()} hội thoại chat mẫu.'))
        before_rows, before_cat = self.real_snapshot(demo_ids)
        self.print_counts('Sản phẩm THẬT theo danh mục (trước khi chạy):', before_cat)

        if not run:
            self.out(self.style.WARNING('CHẠY THỬ: chưa xóa gì. Thêm --thuc-hien để xóa thật.'))
            return

        # 3–5. Thực hiện trong 1 transaction, kiểm tra sau khi chạy
        files_to_delete: list[str] = []
        stats = Counter()
        try:
            with transaction.atomic():
                if with_demo_orders:
                    self.remove_demo_orders(demo_user_ids, stats)
                for p in demo:
                    if plan[p.pk] == 'XÓA' and not p.order_items.exists():
                        files_to_delete += self.collect_files(p)
                        InventoryTransaction.objects.filter(product=p).delete()
                        CartItem.objects.filter(product=p).delete()
                        p.delete()
                        stats['deleted'] += 1
                    else:  # còn trong đơn hàng -> ẩn, giữ lịch sử đơn
                        Product.objects.filter(pk=p.pk).update(status=Product.Status.DISCONTINUED, is_featured=False)
                        stats['hidden'] += 1
                cleaned = self.clean_categories(stats)

                after_rows, after_cat = self.real_snapshot(demo_ids)
                self.print_counts('Sản phẩm THẬT theo danh mục (sau khi chạy):', after_cat)
                if after_cat != before_cat or after_rows != before_rows:
                    changed = [pk for pk in before_rows if before_rows[pk] != after_rows.get(pk)]
                    raise Rollback(f'Sản phẩm thật bị thay đổi (id: {changed[:20]}).')
                transaction.on_commit(lambda: self.delete_files(files_to_delete, stats))
        except Rollback as exc:
            raise CommandError(f'ĐÃ ROLLBACK TOÀN BỘ, không có gì bị xóa. Lý do: {exc}')

        # 6. Tổng kết
        self.out(self.style.SUCCESS(
            f'Xong: đã xóa {stats["deleted"]} sản phẩm demo, ẩn {stats["hidden"]}, xóa {stats["files"]} file ảnh, '
            f'dọn danh mục: {", ".join(cleaned) or "không có"}.'))
        if with_demo_orders:
            self.out(f'Đơn mẫu: xóa {stats["orders"]} đơn, {stats["reviews"]} đánh giá, {stats["chats"]} hội thoại, '
                     f'{stats["users"]} tài khoản khách mẫu.')
        empty = [c.name for c in Category.objects.filter(is_active=True)
                 if not Product.objects.filter(category_id__in=c.descendant_ids(), status=Product.Status.ACTIVE).exists()]
        if empty:
            self.out(self.style.WARNING('Danh mục hiện không còn sản phẩm đang bán: ' + ', '.join(empty)))

    # ------------------------------------------------------------------ steps
    @staticmethod
    def collect_files(product) -> list[str]:
        names = [img.image.name for img in product.images.all() if img.image]
        names += [c.image.name for c in product.colors.all() if c.image]
        names += [v.image.name for v in product.variants.all() if v.image]
        return names

    @staticmethod
    def delete_files(names, stats):
        for name in names:
            try:
                if default_storage.exists(name):
                    default_storage.delete(name)
                    stats['files'] += 1
            except OSError:
                pass

    def remove_demo_orders(self, demo_user_ids, stats):
        """Chỉ dữ liệu của KHÁCH MẪU (email *@example.com, không phải admin). Đơn khách thật không đụng."""
        from reviews.services import refresh_product_rating

        User = get_user_model()
        users = User.objects.filter(pk__in=demo_user_ids, is_staff=False, is_superuser=False)
        orders = Order.objects.filter(user__in=users)
        reviewed = set(Review.objects.filter(user__in=users).values_list('product_id', flat=True))
        stats['reviews'] = Review.objects.filter(user__in=users).delete()[1].get('reviews.Review', 0)
        CouponUsage.objects.filter(order__in=orders).delete()
        Payment.objects.filter(order__in=orders).delete()
        stats['orders'] = orders.count()
        orders.delete()
        stats['chats'] = ChatConversation.objects.filter(title__startswith='[Mẫu]').delete()[1].get('chatbot.ChatConversation', 0)
        stats['users'] = users.count()
        users.delete()
        for product_id in Product.objects.filter(pk__in=reviewed).values_list('pk', flat=True):
            refresh_product_rating(product_id)

    def clean_categories(self, stats) -> list[str]:
        cleaned = []
        for cat in Category.objects.filter(name__in=JUNK_CATEGORY_NAMES):
            if cat.products.exists() or cat.children.exists():
                self.out(self.style.WARNING(f'Giữ danh mục "{cat.name}": vẫn còn sản phẩm hoặc danh mục con.'))
                continue
            cleaned.append(cat.name)
            cat.delete()
        return cleaned
