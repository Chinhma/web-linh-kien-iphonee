"""Duyệt đơn, tự chuyển trạng thái, giao không thành công & hoàn hàng (SPEC_DUYET_DON_VA_TRANG_THAI mục 9: DD01–DD22).

Không sleep thật: lùi `status_changed_at` để giả lập thời gian trôi.
"""

import json
import re
import uuid
from datetime import timedelta
from io import StringIO
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from cart.services import add_to_cart
from core.tests.factories import make_admin, make_customer, make_product
from dashboard.services.revenue import revenue_between
from inventory.models import InventoryTransaction
from orders.models import Order, OrderStatusHistory
from orders.services import (CheckoutData, OrderError, advance_due_orders, change_order_status, create_order,
                             expire_unpaid_orders, maybe_advance_due_orders)
from payments.gateways.base import GatewayResult
from payments.models import Payment
from payments.services import apply_gateway_result, create_payment_record

S = Order.Status
APPROVE_URL = '/quan-tri/don-hang/duyet/'
ACTION_URL = '/quan-tri/don-hang/duyet/thao-tac/'
BANK = dict(BANK_TRANSFER_ENABLED=True, BANK_BIN_CODE='MB', BANK_ACCOUNT_NO='0889400470', BANK_ACCOUNT_NAME='SUNG A CHINH',
            SEPAY_WEBHOOK_API_KEY='k', PAYMENT_CODE_PREFIX='IPS', BANK_TRANSFER_EXPIRE_MINUTES=15)


def checkout_data(method='cod'):
    return CheckoutData(recipient_name='Khách Test', recipient_phone='0889400470', recipient_email='k@example.com',
                        province_code='01', province_name='Thành phố Hà Nội', ward_code='00166',
                        ward_name='Phường Cầu Giấy', street_address='1 Xuân Thủy', payment_method=method)


@override_settings(ORDER_AUTO_PROGRESS_SECONDS=15, **BANK)
class FlowBase(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.customer = make_customer('khachduyet')
        self.admin = make_admin('quantriduyet')
        self.product = make_product(name='Pin iPhone 12', sku='IP-BAT-12-DD', price=400000, stock=20)

    def order(self, method='cod', qty=1, user=None):
        user = user or self.customer
        add_to_cart(user, self.product.pk, qty)
        return create_order(user, checkout_data(method), str(uuid.uuid4()))

    def stock(self):
        self.product.refresh_from_db()
        return self.product.stock_quantity

    def pay_online(self, order):
        """Giả lập IPN thành công (chữ ký hợp lệ)."""
        payment = create_payment_record(order)
        result = GatewayResult(valid_signature=True, success=True, transaction_ref=payment.transaction_ref,
                               amount=payment.amount, gateway_transaction_id='GW1', response_code='00')
        self.assertEqual(apply_gateway_result(result, 'ipn'), 'ok')
        order.refresh_from_db()
        return order

    def age(self, order, seconds=16):
        """Lùi mốc đổi trạng thái gần nhất -> như thể đã trôi qua `seconds` giây."""
        Order.objects.filter(pk=order.pk).update(status_changed_at=timezone.now() - timedelta(seconds=seconds))

    def admin_post(self, data):
        self.client.force_login(self.admin)
        return self.client.post(ACTION_URL, json.dumps(data), content_type='application/json',
                                HTTP_X_REQUESTED_WITH='XMLHttpRequest')

    def approve(self, order):
        return change_order_status(order, S.CONFIRMED, self.admin, 'Admin duyệt đơn')


class EntryTests(FlowBase):
    def test_dd01_cod_vao_cho_duyet(self):
        order = self.order('cod')
        self.assertEqual(order.status, S.PENDING)
        self.assertIsNotNone(order.status_changed_at)
        self.client.force_login(self.admin)
        r = self.client.get(APPROVE_URL)
        self.assertContains(r, order.code)
        self.assertContains(r, 'Thu khi nhận hàng')
        # Badge sidebar "Duyệt đơn" = 1
        self.assertRegex(r.content.decode(), r'data-side-badge="orders"[^>]*>1<')

    def test_dd02_online_chua_tra_khong_vao_duyet(self):
        orders = [self.order(m) for m in ('vnpay', 'momo', 'bank_transfer')]
        self.client.force_login(self.admin)
        r = self.client.get(APPROVE_URL)
        for o in orders:
            self.assertEqual(o.status, S.AWAITING_PAYMENT)
            self.assertNotContains(r, o.code)
        self.assertContains(r, 'Không có đơn nào cần duyệt')

    def test_dd03_online_thanh_toan_xong_vao_duyet_va_co_thong_bao(self):
        order = self.pay_online(self.order('vnpay'))
        self.assertEqual(order.status, S.PENDING)
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)
        self.assertTrue(order.status_history.filter(from_status=S.AWAITING_PAYMENT, to_status=S.PENDING,
                                                    source='payment').exists())
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(APPROVE_URL), order.code)
        notif = self.client.get('/quan-tri/api/thong-bao/').json()['data']
        self.assertTrue(any(order.code in i['text'] and 'cần duyệt' in i['text'] for i in notif['items']))

    def test_dd03b_chuyen_khoan_webhook_vao_duyet(self):
        order = self.order('bank_transfer')
        r = self.client.post('/thanh-toan/webhook/sepay/', json.dumps({
            'id': 77, 'gateway': 'MBBank', 'transactionDate': '2026-12-01 10:00:00', 'accountNumber': '0889400470',
            'code': order.payment_code, 'content': order.payment_code, 'transferType': 'in',
            'transferAmount': order.total, 'referenceCode': 'FT77'}), content_type='application/json',
            HTTP_AUTHORIZATION='Apikey k')
        self.assertEqual(r.status_code, 200)
        order.refresh_from_db()
        self.assertEqual((order.status, order.payment_status), (S.PENDING, 'paid'))

    def test_dd04_online_qua_han_bi_huy_tra_kho(self):
        order = self.order('momo', qty=2)
        self.assertEqual(self.stock(), 18)
        Order.objects.filter(pk=order.pk).update(payment_expires_at=timezone.now() - timedelta(minutes=1))
        self.assertEqual(expire_unpaid_orders(), 1)
        order.refresh_from_db()
        self.assertEqual((order.status, order.cancel_reason), (S.CANCELLED, Order.CancelReason.PAYMENT_EXPIRED))
        self.assertEqual(self.stock(), 20)


class ApprovalPageTests(FlowBase):
    def test_dd05_duyet_mot_don(self):
        order = self.order()
        r = self.admin_post({'action': 'approve', 'codes': [order.code]})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()['data']['done'], [order.code])
        order.refresh_from_db()
        self.assertEqual(order.status, S.CONFIRMED)
        h = order.status_history.get(to_status=S.CONFIRMED)
        self.assertEqual((h.changed_by, h.source), (self.admin, 'admin'))
        self.assertNotContains(self.client.get(APPROVE_URL), order.code)

    def test_dd06_duyet_hang_loat_mot_don_vua_bi_khach_huy(self):
        orders = [self.order() for _ in range(5)]
        change_order_status(orders[2], S.CANCELLED, self.customer, 'Đổi ý')
        r = self.admin_post({'action': 'approve', 'codes': [o.code for o in orders]})
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertEqual(len(data['data']['done']), 4)
        self.assertEqual([f['code'] for f in data['data']['failed']], [orders[2].code])
        self.assertIn('Đã duyệt 4 đơn, 1 đơn không duyệt được', data['message'])
        self.assertIn('khách đã hủy', data['message'])
        self.assertEqual(Order.objects.filter(status=S.CONFIRMED).count(), 4)

    def test_dd07_tu_choi_khong_ly_do_bi_chan(self):
        order = self.order()
        r = self.admin_post({'action': 'reject', 'codes': [order.code]})
        self.assertEqual(r.status_code, 400)
        r = self.admin_post({'action': 'reject', 'codes': [order.code], 'reason': 'Khác', 'reason_other': '  '})
        self.assertEqual(r.status_code, 400)
        order.refresh_from_db()
        self.assertEqual(order.status, S.PENDING)
        with self.assertRaises(OrderError):  # service cũng chặn
            change_order_status(order, S.CANCELLED, self.admin, '')

    def test_dd08_tu_choi_cod_co_ly_do(self):
        order = self.order(qty=3)
        self.assertEqual(self.stock(), 17)
        r = self.admin_post({'action': 'reject', 'codes': [order.code], 'reason': 'Hết hàng'})
        self.assertEqual(r.status_code, 200)
        order.refresh_from_db()
        self.assertEqual((order.status, order.cancel_reason, order.cancel_note),
                         (S.CANCELLED, Order.CancelReason.REJECTED_BY_ADMIN, 'Hết hàng'))
        self.assertEqual(self.stock(), 20)
        self.client.force_login(self.customer)
        r = self.client.get(order.get_absolute_url())
        self.assertContains(r, 'Shop đã từ chối đơn hàng')
        self.assertContains(r, 'Lý do: Hết hàng')

    def test_dd09_tu_choi_don_da_thanh_toan_online(self):
        order = self.pay_online(self.order('vnpay'))
        r = self.admin_post({'action': 'reject', 'codes': [order.code], 'reason': 'Nghi ngờ đơn ảo'})
        self.assertEqual(r.status_code, 200)
        order.refresh_from_db()
        self.assertEqual(order.status, S.CANCELLED)
        self.assertEqual(order.refund_status, Order.RefundStatus.PENDING_REFUND)
        self.client.force_login(self.customer)
        self.assertContains(self.client.get(order.get_absolute_url()), 'Shop sẽ hoàn tiền cho bạn trong thời gian sớm nhất')


class AutoProgressTests(FlowBase):
    def test_dd10_tu_chuyen_moi_15_giay(self):
        order = self.approve(self.order())
        self.assertEqual(advance_due_orders(), 0)  # chưa đủ 15 giây
        for expected in (S.PREPARING, S.SHIPPING, S.DELIVERED):
            self.age(order)
            self.assertEqual(advance_due_orders(), 1)
            order.refresh_from_db()
            self.assertEqual(order.status, expected)
            h = order.status_history.filter(to_status=expected).get()
            self.assertEqual((h.source, h.changed_by), ('system', None))
        self.age(order, 999)
        self.assertEqual(advance_due_orders(), 0)  # trạng thái cuối

    def test_dd11_cod_giao_xong_thanh_paid_va_tinh_doanh_thu(self):
        today = timezone.localdate()
        before = revenue_between(today, today)
        order = self.approve(self.order(qty=2))
        for _ in range(3):
            self.age(order)
            advance_due_orders()
        order.refresh_from_db()
        self.assertEqual((order.status, order.payment_status), (S.DELIVERED, 'paid'))
        self.assertEqual(revenue_between(today, today), before + order.total)

    def test_dd12_giao_khong_thanh_cong_roi_hoan_ve_cong_kho(self):
        order = self.approve(self.order(qty=4))
        self.assertEqual(self.stock(), 16)
        for _ in range(2):
            self.age(order)
            advance_due_orders()
        order.refresh_from_db()
        self.assertEqual(order.status, S.SHIPPING)
        with self.assertRaises(OrderError):  # bắt buộc lý do
            change_order_status(order, S.DELIVERY_FAILED, self.admin, '')
        self.client.force_login(self.admin)
        self.client.post(f'/quan-tri/don-hang/{order.code}/giao-khong-thanh-cong/', {'reason': 'Khách từ chối nhận'})
        order.refresh_from_db()
        self.assertEqual((order.status, order.failed_reason), (S.DELIVERY_FAILED, 'Khách từ chối nhận'))
        self.age(order)
        advance_due_orders()
        order.refresh_from_db()
        self.assertEqual(order.status, S.RETURNING)
        self.assertEqual(self.stock(), 16)  # chưa về kho
        self.age(order)
        advance_due_orders()
        order.refresh_from_db()
        self.assertEqual(order.status, S.RETURNED)
        self.assertIsNotNone(order.returned_at)
        self.assertEqual(self.stock(), 20)
        self.assertTrue(InventoryTransaction.objects.filter(order=order, type='return_shipment', quantity_change=4).exists())
        self.assertEqual(order.refund_status, Order.RefundStatus.NONE)  # COD chưa thu tiền -> không hoàn

    def test_dd13_don_online_hoan_ve_can_hoan_tien(self):
        order = self.approve(self.pay_online(self.order('momo')))
        for _ in range(2):
            self.age(order)
            advance_due_orders()
        change_order_status(order, S.DELIVERY_FAILED, self.admin, failed_reason='Sai địa chỉ')
        for _ in range(2):
            self.age(order)
            advance_due_orders()
        order.refresh_from_db()
        self.assertEqual((order.status, order.refund_status), (S.RETURNED, Order.RefundStatus.PENDING_REFUND))
        self.client.force_login(self.admin)
        r = self.client.get('/quan-tri/')
        self.assertEqual(r.context['stats']['refund_count'], 1)
        self.assertEqual(r.context['stats']['refund_sum'], order.total)
        r = self.client.get('/quan-tri/don-hang/?payment_status=need_refund')
        self.assertContains(r, order.code)

    def test_dd14_hoan_va_huy_khong_tinh_doanh_thu(self):
        today = timezone.localdate()
        before = revenue_between(today, today)
        returned = self.approve(self.pay_online(self.order('vnpay')))
        for _ in range(2):
            self.age(returned)
            advance_due_orders()
        change_order_status(returned, S.DELIVERY_FAILED, self.admin, failed_reason='Khách không nghe máy')
        for _ in range(2):
            self.age(returned)
            advance_due_orders()
        cancelled = self.order()
        change_order_status(cancelled, S.CANCELLED, self.customer, 'Đổi ý')
        self.assertEqual(Order.objects.get(pk=returned.pk).status, S.RETURNED)
        self.assertEqual(revenue_between(today, today), before)

    def test_dd15_buoc_chuyen_khong_hop_le(self):
        order = self.order()
        for bad in (S.SHIPPING, S.DELIVERED, S.RETURNED, S.DELIVERY_FAILED):
            with self.assertRaises(OrderError):
                change_order_status(order, bad, self.admin, 'x')
        with self.assertRaises(OrderError):  # khách không tự duyệt được
            change_order_status(order, S.CONFIRMED, self.customer)
        with self.assertRaises(OrderError):  # đơn online chưa trả: admin không duyệt được
            change_order_status(self.order('vnpay'), S.CONFIRMED, self.admin)

    def test_dd16_goi_hai_lan_khong_chuyen_trung(self):
        order = self.approve(self.order())
        self.age(order)
        self.assertEqual(advance_due_orders(), 1)
        self.assertEqual(advance_due_orders(), 0)
        self.assertEqual(order.status_history.filter(to_status=S.PREPARING).count(), 1)
        # Lazy: khóa cache -> lần gọi thứ 2 trong 3 giây không chạy
        self.age(order)
        cache.clear()
        self.assertEqual(maybe_advance_due_orders(), 1)
        self.age(order)
        self.assertEqual(maybe_advance_due_orders(), 0)
        # Request "song song" giữ bản đơn cũ (đang giao): request sau bị từ chối, không ghi/cộng 2 lần
        stale = Order.objects.get(pk=order.pk)
        self.assertEqual(stale.status, S.SHIPPING)
        self.age(order)
        self.assertEqual(advance_due_orders(), 1)
        with self.assertRaises(OrderError):
            change_order_status(stale, S.DELIVERED, None, source='system')
        self.assertEqual(order.status_history.filter(to_status=S.DELIVERED).count(), 1)
        self.product.refresh_from_db()
        self.assertEqual(self.product.sold_count, 1)

    def test_dd16b_lenh_advance_orders_xu_ly_don_bi_bo_lau(self):
        order = self.approve(self.order())
        self.age(order, 50)  # quá 3 bước
        out = StringIO()
        call_command('advance_orders', stdout=out)
        order.refresh_from_db()
        self.assertEqual(order.status, S.DELIVERED)
        times = list(order.status_history.filter(source='system').order_by('created_at').values_list('created_at', flat=True))
        self.assertEqual(len(times), 3)
        self.assertEqual(times[1] - times[0], timedelta(seconds=15))  # mỗi bước lùi đúng mốc

    @override_settings(ORDER_AUTO_PROGRESS_SECONDS=0)
    def test_dd17_tat_tu_dong(self):
        order = self.approve(self.order())
        self.age(order, 9999)
        self.assertEqual(advance_due_orders(), 0)
        self.assertEqual(maybe_advance_due_orders(), 0)
        self.client.force_login(self.admin)
        self.client.post(f'/quan-tri/don-hang/{order.code}/trang-thai/', {'status': S.PREPARING})
        order.refresh_from_db()
        self.assertEqual(order.status, S.PREPARING)


class PermissionAndCustomerTests(FlowBase):
    def test_dd18_khach_khong_vao_duoc_trang_duyet(self):
        self.client.force_login(self.customer)
        for url in (APPROVE_URL, '/quan-tri/don-hang/trang-thai-moi/'):
            r = self.client.get(url)
            self.assertIn(r.status_code, (302, 403))
        r = self.client.post(ACTION_URL, json.dumps({'action': 'approve', 'codes': ['x']}), content_type='application/json')
        self.assertIn(r.status_code, (302, 403))
        self.client.logout()
        self.assertIn(self.client.get(APPROVE_URL).status_code, (302, 403))

    def test_dd19_khach_huy_o_pending_nhung_khong_o_confirmed(self):
        order = self.order(qty=2)
        self.client.force_login(self.customer)
        self.assertContains(self.client.get(order.get_absolute_url()), 'data-modal-open="cancel-modal"')
        self.client.post(f'/tai-khoan/don-hang/{order.code}/huy/', {'reason': 'Đặt nhầm sản phẩm'})
        order.refresh_from_db()
        self.assertEqual((order.status, order.cancel_reason), (S.CANCELLED, Order.CancelReason.CUSTOMER_CANCELLED))
        self.assertEqual(self.stock(), 20)
        other = self.approve(self.order())
        self.assertNotContains(self.client.get(other.get_absolute_url()), 'data-modal-open="cancel-modal"')
        self.client.post(f'/tai-khoan/don-hang/{other.code}/huy/', {'reason': 'Đổi ý'})
        other.refresh_from_db()
        self.assertEqual(other.status, S.CONFIRMED)

    def test_dd20_api_trang_thai_cho_khach(self):
        order = self.approve(self.order())
        self.client.force_login(self.customer)
        url = f'/don-hang/{order.code}/trang-thai/'
        d = self.client.get(url).json()['data']
        self.assertEqual(d['status'], S.CONFIRMED)
        self.assertFalse(d['final'])
        self.assertIn('Xác nhận', d['top_html'])
        self.age(order)
        cache.delete('orders:auto-advance-lock')  # lần gọi trước vừa giữ khóa 3 giây
        d = self.client.get(url).json()['data']  # API tự gọi advance_due_orders (lazy)
        self.assertEqual(d['status'], S.PREPARING)
        self.assertIn('Đang chuẩn bị hàng', d['history_html'])
        # Không phải chủ đơn -> 404
        self.client.force_login(make_customer('nguoikhac'))
        self.assertEqual(self.client.get(url).status_code, 404)
        # Trang khách có script tự cập nhật
        self.client.force_login(self.customer)
        self.assertContains(self.client.get(order.get_absolute_url()), 'data-status-url="/don-hang/')

    def test_dd20b_feed_admin(self):
        since = timezone.now().timestamp() - 1
        order = self.order()
        self.client.force_login(self.admin)
        d = self.client.get(f'/quan-tri/don-hang/trang-thai-moi/?since={since}').json()['data']
        self.assertEqual(d['counts']['pending'], 1)
        self.assertIn(order.code, d['new_pending'])

    def test_dd21_khong_co_chu_demo_mo_phong(self):
        order = self.approve(self.order())
        self.client.force_login(self.admin)
        pages = [APPROVE_URL, '/quan-tri/', '/quan-tri/don-hang/', f'/quan-tri/don-hang/{order.code}/']
        texts = [self.client.get(u).content.decode() for u in pages]
        self.client.force_login(self.customer)
        texts += [self.client.get(u).content.decode() for u in ('/tai-khoan/don-hang/', order.get_absolute_url())]
        for text in texts:
            visible = re.sub(r'<script.*?</script>|<[^>]+>', ' ', text, flags=re.S).lower()
            self.assertNotIn('demo', visible)
            self.assertNotIn('mô phỏng', visible)
        for tpl in Path(settings.BASE_DIR, 'templates').rglob('*.html'):
            content = tpl.read_text(encoding='utf-8').lower()
            self.assertNotIn('mô phỏng', content, tpl)

    def test_dd22_sidebar_va_link_cu(self):
        self.client.force_login(self.admin)
        r = self.client.get('/quan-tri/don-hang/?status=pending')
        self.assertRedirects(r, APPROVE_URL)
        r = self.client.get('/quan-tri/don-hang/?status=pending&xem=danh-sach')
        self.assertContains(r, 'Đi tới Duyệt đơn')
        html = self.client.get(APPROVE_URL).content.decode()
        self.assertIn('Duyệt đơn', html)
        self.assertIn('Giao không thành công / Hoàn hàng', html)
        self.assertNotIn('Chờ xác nhận', html)
