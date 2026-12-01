"""Test lệnh xoa_san_pham_demo: chỉ xóa sản phẩm demo của seed_data, không bao giờ đụng sản phẩm thật."""

import json
import shutil
import tempfile
import uuid
from io import StringIO
from pathlib import Path
from unittest import mock

from django.core.files.base import ContentFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from cart.services import add_to_cart
from core.management.commands.seed_data import PRODUCTS
from core.tests.factories import make_category, make_customer, make_product
from orders.services import create_order
from products.models import Product, ProductImage

from orders.tests.test_orders import checkout_data

DEMO = [p['name'] for p in PRODUCTS]
PNG = (b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89'
       b'\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82')


class XoaSanPhamDemoTests(TestCase):
    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.data_dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.media, ignore_errors=True)
        self.addCleanup(shutil.rmtree, self.data_dir, ignore_errors=True)
        self.settings_ctx = override_settings(MEDIA_ROOT=self.media)
        self.settings_ctx.enable()
        self.addCleanup(self.settings_ctx.disable)

        self.cat = make_category('Chân sạc', 'CHG')
        self.demo1 = self.product(DEMO[0], 'IP-CHG-D1-001')
        self.demo2 = self.product(DEMO[1], 'IP-CHG-D2-001')
        self.demo_order = self.product(DEMO[2], 'IP-CHG-D3-001')
        # Sản phẩm thật 1: TÊN trùng danh sách demo nhưng slug nằm trong file JSON (bị import ghi đè thành hàng thật)
        self.real_json = self.product(DEMO[3], 'IP-CHG-R1-001', slug='camera-sau-iphone-11')
        # Sản phẩm thật 2: tên tự đặt
        self.real_own = self.product('Cụm chân sạc iPhone 16 Pro Max hàng thật', 'IP-CHG-R2-001')
        (self.data_dir / 'camera_sau_iphone.json').write_text(
            json.dumps({'products': [{'slug': 'camera-sau-iphone-11', 'match_slugs': []}], 'giu_lai_slugs': []}),
            encoding='utf-8')

        # Khách THẬT mua sản phẩm demo -> không được xóa, chỉ ẩn
        customer = make_customer('khachthat', email='khachthat@gmail.com')
        add_to_cart(customer, self.demo_order.pk, 1)
        create_order(customer, checkout_data(), str(uuid.uuid4()))

    def product(self, name, sku, **kw):
        p = make_product(name=name, sku=sku, price=300000, stock=5, category=self.cat, is_featured=True, **kw)
        ProductImage.objects.create(product=p, image=ContentFile(PNG, name=f'{sku}.png'), is_primary=True)
        return p

    def run_cmd(self, *args):
        out = StringIO()
        with self.captureOnCommitCallbacks(execute=True):
            call_command('xoa_san_pham_demo', *args, f'--thu-muc-du-lieu={self.data_dir}', stdout=out)
        return out.getvalue()

    def snapshot(self, p):
        p.refresh_from_db()
        img = p.images.get()
        return (p.name, p.slug, p.status, p.price, p.is_featured, img.image.name, Path(img.image.path).exists())

    def test_chay_thu_khong_xoa_gi(self):
        before = Product.objects.count()
        out = self.run_cmd()
        self.assertIn('CHẠY THỬ', out)
        self.assertEqual(Product.objects.count(), before)
        self.assertEqual(Product.objects.get(pk=self.demo_order.pk).status, Product.Status.ACTIVE)
        self.assertTrue(Path(self.demo1.images.get().image.path).exists())

    def test_chay_that(self):
        real = {p.pk: self.snapshot(p) for p in (self.real_json, self.real_own)}
        demo_file = Path(self.demo1.images.get().image.path)
        out = self.run_cmd('--thuc-hien')
        self.assertFalse(Product.objects.filter(pk__in=[self.demo1.pk, self.demo2.pk]).exists())
        self.assertFalse(demo_file.exists(), 'File ảnh của sản phẩm demo phải bị xóa')
        hidden = Product.objects.get(pk=self.demo_order.pk)
        self.assertEqual(hidden.status, Product.Status.DISCONTINUED)
        self.assertFalse(hidden.is_featured)
        for p in (self.real_json, self.real_own):  # sản phẩm thật: không đổi trạng thái, giá, ảnh
            self.assertEqual(self.snapshot(p), real[p.pk])
        self.assertIn('đã xóa 2 sản phẩm demo, ẩn 1', out)

    def test_xoa_ca_don_mau_khong_dung_don_khach_that(self):
        demo_customer = make_customer('khach99', email='khach99@example.com')
        add_to_cart(demo_customer, self.demo1.pk, 1)
        order = create_order(demo_customer, checkout_data(), str(uuid.uuid4()))
        # Khách mẫu đánh giá 1 sản phẩm THẬT -> bị xóa đánh giá, điểm sao sản phẩm thật được tính lại
        add_to_cart(demo_customer, self.real_own.pk, 1)
        order2 = create_order(demo_customer, checkout_data(), str(uuid.uuid4()))
        from reviews.models import Review
        Review.objects.create(user=demo_customer, product=self.real_own, order_item=order2.items.get(), rating=1,
                              content='Đánh giá mẫu', status=Review.Status.APPROVED)
        from reviews.services import refresh_product_rating
        refresh_product_rating(self.real_own.pk)
        self.assertEqual(Product.objects.get(pk=self.real_own.pk).rating_count, 1)
        self.run_cmd('--thuc-hien', '--xoa-ca-don-mau')
        self.assertFalse(Review.objects.filter(user__username='khach99').exists())
        self.assertEqual(Product.objects.get(pk=self.real_own.pk).rating_count, 0)
        self.assertEqual(Product.objects.get(pk=self.real_own.pk).status, Product.Status.ACTIVE)
        del order
        self.assertFalse(Product.objects.filter(pk=self.demo1.pk).exists())  # chỉ có đơn khách mẫu -> xóa được
        self.assertEqual(Product.objects.get(pk=self.demo_order.pk).status, Product.Status.DISCONTINUED)  # đơn khách thật
        self.assertTrue(self.demo_order.order_items.filter(order__user__username='khachthat').exists())
        from accounts.models import User
        self.assertFalse(User.objects.filter(username='khach99').exists())
        self.assertTrue(User.objects.filter(username='khachthat').exists())

    def test_chot_an_toan_qua_nhieu_san_pham(self):
        make_product(name=DEMO[0], sku='IP-CHG-D1-002', slug='trung-ten-demo', category=self.cat)
        with mock.patch('products.management.commands.xoa_san_pham_demo.demo_names', return_value={DEMO[0]}):
            with self.assertRaises(CommandError):
                self.run_cmd('--thuc-hien')
        self.assertEqual(Product.objects.filter(name=DEMO[0]).count(), 2)

    def test_rollback_khi_san_pham_that_bi_doi(self):
        from products.management.commands import xoa_san_pham_demo as cmd
        demo_file = Path(self.demo1.images.get().image.path)
        real_snapshot = cmd.Command.real_snapshot
        calls = []

        def fake(demo_ids):
            calls.append(1)
            rows, per_cat = real_snapshot(demo_ids)
            if len(calls) == 2:  # lần chụp SAU khi chạy: giả lập 1 sản phẩm thật bị đổi
                per_cat = per_cat.copy()
                per_cat['Chân sạc'] -= 1
            return rows, per_cat

        with mock.patch.object(cmd.Command, 'real_snapshot', staticmethod(fake)):
            with self.assertRaises(CommandError):
                self.run_cmd('--thuc-hien')
        self.assertTrue(Product.objects.filter(pk=self.demo1.pk).exists(), 'Phải rollback toàn bộ')
        self.assertTrue(demo_file.exists(), 'Rollback thì file ảnh phải còn nguyên')
