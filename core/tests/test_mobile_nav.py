"""Thanh điều hướng đáy cho điện thoại (PROMPT_MOBILE_BOTTOM_NAV)."""

import uuid

from django.core.cache import cache
from django.test import TestCase

from cart.services import add_to_cart
from core.tests.factories import PASSWORD, make_admin, make_customer, make_model, make_product
from orders.models import Order
from orders.services import CheckoutData, change_order_status, create_order
from products.selectors import on_sale_products

LABELS = ('Trang chủ', 'Danh mục', 'Ưu đãi', 'Đơn hàng', 'Liên hệ')
ORDERS_URL = '/tai-khoan/don-hang/'


def checkout_data():
    return CheckoutData(recipient_name='A', recipient_phone='0889400470', recipient_email='a@a.vn', province_code='01',
                        province_name='Thành phố Hà Nội', ward_code='00166', ward_name='Phường Cầu Giấy',
                        street_address='d', payment_method='cod')


class MobileBottomNavTests(TestCase):
    def setUp(self):
        cache.clear()
        self.product = make_product()

    def nav_html(self, response):
        html = response.content.decode()
        start = html.find('data-mobile-nav')
        self.assertNotEqual(start, -1, 'không thấy thanh điều hướng')
        return html[start:html.find('</nav>', start)]

    def test_home_has_nav_with_five_items(self):
        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-bottom-bar')
        nav = self.nav_html(response)
        for label in LABELS:
            self.assertIn(label, nav)
        self.assertIn('aria-current="page"', nav)  # Trang chủ đang được chọn
        self.assertContains(response, 'id="nav-category-sheet"')
        self.assertContains(response, 'id="nav-contact-sheet"')
        self.assertEqual(response.content.decode().count('data-bottom-bar'), 1)

    def test_guest_orders_link_goes_to_login(self):
        nav = self.nav_html(self.client.get('/'))
        self.assertIn(f'/dang-nhap/?next={ORDERS_URL}', nav)

    def test_customer_orders_link_and_active_badge(self):
        user = make_customer()
        self.client.login(username=user.username, password=PASSWORD)
        nav = self.nav_html(self.client.get('/'))
        self.assertIn(f'href="{ORDERS_URL}"', nav)
        self.assertNotIn('data-active-order-count', nav)

        add_to_cart(user, self.product.pk, 1)
        order = create_order(user, checkout_data(), str(uuid.uuid4()))
        nav = self.nav_html(self.client.get('/'))
        self.assertIn('data-active-order-count>1<', nav)

        change_order_status(order, Order.Status.CANCELLED, actor=user, note='test',
                            cancel_reason=Order.CancelReason.CUSTOMER_CANCELLED)
        nav = self.nav_html(self.client.get('/'))
        self.assertNotIn('data-active-order-count', nav)

    def test_admin_does_not_see_nav(self):
        admin = make_admin()
        self.client.force_login(admin)
        response = self.client.get('/')
        self.assertNotContains(response, 'data-mobile-nav')

    def test_product_detail_has_no_buy_bar_but_keeps_buy_now(self):
        response = self.client.get(self.product.get_absolute_url())
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'data-buy-bar')
        self.assertContains(response, 'data-buy-now')
        self.assertEqual(response.content.decode().count('data-bottom-bar'), 1)  # chỉ còn thanh điều hướng

    def test_checkout_hides_nav(self):
        user = make_customer()
        self.client.login(username=user.username, password=PASSWORD)
        add_to_cart(user, self.product.pk, 1)
        for url in ('/gio-hang/', '/thanh-toan/'):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)
            self.assertNotContains(response, 'data-mobile-nav')
            self.assertLessEqual(response.content.decode().count('data-bottom-bar'), 1, url)

    def test_empty_cart_keeps_nav(self):
        user = make_customer()
        self.client.login(username=user.username, password=PASSWORD)
        self.assertContains(self.client.get('/gio-hang/'), 'data-mobile-nav')

    def test_iphone_chips_link_to_compatibility(self):
        make_model('iPhone 15 Pro', 15)
        nav_sheet = self.client.get('/').content.decode()
        self.assertIn('/tra-cuu-tuong-thich/?model=iphone-15-pro', nav_sheet)
        make_model('iPhone 16', 16)  # cache được xoá khi thêm dòng máy
        self.assertIn('?model=iphone-16', self.client.get('/').content.decode())


class SalePageTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_sale_page_ok_and_empty_state(self):
        make_product()
        response = self.client.get('/khuyen-mai/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Ưu đãi hôm nay')
        self.assertContains(response, 'Hiện chưa có sản phẩm nào đang giảm giá')
        self.assertIn('aria-current="page"', response.content.decode().split('data-mobile-nav', 1)[1].split('</nav>')[0])

    def test_sale_sorted_by_biggest_discount(self):
        small = make_product(name='Pin giảm ít', sku='IP-S-1', price=1000000, sale_price=900000)
        big = make_product(name='Pin giảm nhiều', sku='IP-S-2', price=1000000, sale_price=500000)
        make_product(name='Pin bằng giá', sku='IP-S-3', price=1000000, sale_price=1000000)
        response = self.client.get('/khuyen-mai/')
        self.assertEqual(response.context['sort'], 'discount')
        self.assertEqual([p.pk for p in response.context['products']], [big.pk, small.pk])
        self.assertEqual(response.context['sale_total'], 2)
        self.assertEqual(on_sale_products().count(), 2)  # giá KM = giá gốc không tính là giảm
