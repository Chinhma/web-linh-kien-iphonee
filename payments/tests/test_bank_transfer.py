"""Test chuyển khoản VietQR + webhook SePay (SPEC_THANH_TOAN_VIETQR_SEPAY mục 9: VQ01–VQ13)."""

import json
import uuid
from datetime import timedelta
from io import StringIO
from urllib.parse import parse_qs, urlsplit

from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from cart.services import add_to_cart
from core.models import StoreSetting
from core.tests.factories import make_admin, make_customer, make_product
from orders.models import Order, OrderStatusHistory, make_payment_code
from orders.services import CheckoutData, change_order_status, create_order
from payments import bank_transfer as bt
from payments.models import BankTransaction, Payment

KEY = 'test-sepay-key'
BANK = dict(BANK_TRANSFER_ENABLED=True, BANK_BIN_CODE='MB', BANK_ACCOUNT_NO='0889400470',
            BANK_ACCOUNT_NAME='SUNG A CHINH', SEPAY_WEBHOOK_API_KEY=KEY, PAYMENT_CODE_PREFIX='IPS',
            BANK_TRANSFER_EXPIRE_MINUTES=15)
WEBHOOK = '/thanh-toan/webhook/sepay/'


def checkout_data(method='bank_transfer'):
    return CheckoutData(recipient_name='Khách', recipient_phone='0889400470', recipient_email='k@example.com',
                        province_code='01', province_name='Thành phố Hà Nội', ward_code='00166',
                        ward_name='Phường Cầu Giấy', street_address='1 Xuân Thủy', payment_method=method)


@override_settings(**BANK)
class BankTransferBase(TestCase):
    def setUp(self):
        cache.clear()  # StoreSetting được cache – tránh dính cài đặt của test khác
        self.addCleanup(cache.clear)
        self.user = make_customer('khachck')
        self.product = make_product(name='Pin iPhone 11', sku='IP-BAT-11-TST', price=500000, stock=10)
        self.order = self.make_order()

    def make_order(self, method='bank_transfer', user=None):
        user = user or self.user
        add_to_cart(user, self.product.pk, 1)
        return create_order(user, checkout_data(method), str(uuid.uuid4()))

    def payload(self, code=None, amount=None, sepay_id=1001, content=None, transfer_type='in', account='0889400470'):
        code = self.order.payment_code if code is None else code
        return {'id': sepay_id, 'gateway': 'MBBank', 'transactionDate': '2026-12-01 10:00:00', 'accountNumber': account,
                'subAccount': '', 'code': code, 'content': content if content is not None else f'{code} chuyen tien',
                'transferType': transfer_type, 'description': 'test', 'accumulated': 0, 'referenceCode': f'FT{sepay_id}',
                'transferAmount': self.order.total if amount is None else amount}

    def hook(self, payload, key=KEY):
        headers = {'HTTP_AUTHORIZATION': f'Apikey {key}'} if key is not None else {}
        return self.client.post(WEBHOOK, json.dumps(payload), content_type='application/json', **headers)

    def refresh(self):
        self.order.refresh_from_db()
        return self.order


class PaymentCodeTests(BankTransferBase):
    def test_dinh_dang_ma_thanh_toan(self):
        self.assertEqual(make_payment_code(5), 'IPS000005')
        self.assertEqual(make_payment_code(123), 'IPS000123')
        self.assertEqual(make_payment_code(1_234_567), 'IPS1234567')
        self.assertEqual(self.order.payment_code, f'IPS{self.order.pk:06d}')
        self.assertRegex(self.order.payment_code, r'^IPS\d{6,7}$')

    def test_khong_bat_nham_ma_don(self):
        # Nội dung có cả mã đơn (IPS261119A7K3Q – chữ số dính chữ cái) lẫn mã thanh toán thật
        content = f'IPS261119A7K3Q {self.order.payment_code.lower()} cam on'
        self.assertEqual(bt.extract_payment_code(None, content), self.order.payment_code)
        self.assertEqual(bt.extract_payment_code('', 'khong co ma'), '')


class CustomerFlowTests(BankTransferBase):
    def test_vq01_dat_don_chuyen_khoan_vao_trang_qr(self):
        add_to_cart(self.user, self.product.pk, 1)
        self.client.force_login(self.user)
        r = self.client.post(reverse('orders:checkout'), {
            'recipient_name': 'Khách', 'recipient_phone': '0889400470', 'recipient_email': 'k@e.com', 'province_code': '01',
            'ward_code': '00166', 'street_address': '1', 'shipping_method': 'standard', 'payment_method': 'bank_transfer',
            'agree': 'on', 'idempotency_key': str(uuid.uuid4())}, follow=True)
        order = Order.objects.filter(user=self.user).latest('created_at')
        self.assertEqual(order.payment_method, 'bank_transfer')
        self.assertRegex(order.payment_code, r'^IPS\d{6}$')
        self.assertEqual(order.payment_status, 'pending')
        self.assertAlmostEqual((order.payment_expires_at - order.created_at).total_seconds() / 60, 15, delta=0.1)
        self.assertEqual(r.redirect_chain[-1][0], reverse('payments:bank_transfer', args=[order.code]))
        qr = urlsplit(r.context['qr_url'])
        self.assertTrue(qr.path.startswith('/image/MB-0889400470-compact2.png'))
        q = parse_qs(qr.query)
        self.assertEqual(q['amount'], [str(order.total)])
        self.assertEqual(q['addInfo'], [order.payment_code])
        self.assertEqual(q['accountName'], ['SUNG A CHINH'])
        self.assertContains(r, order.payment_code)
        self.assertTrue(Payment.objects.filter(order=order, transaction_ref=order.payment_code, method='bank_transfer').exists())

    def test_vq02_nguoi_khac_khong_xem_duoc(self):
        self.client.force_login(make_customer('nguoikhac'))
        for name in ('payments:bank_transfer', 'payments:bank_transfer_status'):
            self.assertEqual(self.client.get(reverse(name, args=[self.order.code])).status_code, 404)
        self.client.logout()
        r = self.client.get(reverse('payments:bank_transfer', args=[self.order.code]))
        self.assertEqual(r.status_code, 302)  # chưa đăng nhập -> trang đăng nhập

    def test_vq03_webhook_dung_thi_da_thanh_toan_va_trang_bao_thanh_cong(self):
        self.client.force_login(self.user)
        status_url = reverse('payments:bank_transfer_status', args=[self.order.code])
        self.assertEqual(self.client.get(status_url).json()['status'], 'unpaid')
        r = self.hook(self.payload())
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {'success': True})
        order = self.refresh()
        self.assertEqual(order.payment_status, 'paid')
        self.assertIsNotNone(order.paid_at)
        tx = BankTransaction.objects.get()
        self.assertEqual((tx.status, tx.order_id, tx.amount_in), ('matched', order.pk, order.total))
        self.assertTrue(OrderStatusHistory.objects.filter(order=order, note__contains='SePay #1001').exists())
        self.assertEqual(Payment.objects.get(order=order).status, 'success')
        self.assertEqual(self.client.get(status_url).json()['status'], 'paid')

    def test_vq10_qua_han_bi_huy_va_tra_ton_kho(self):
        self.product.refresh_from_db()
        stock_before = self.product.stock_quantity
        Order.objects.filter(pk=self.order.pk).update(payment_expires_at=timezone.now() - timedelta(minutes=1))
        out = StringIO()
        call_command('expire_bank_transfer_orders', stdout=out)
        self.assertIn('Đã hủy 1', out.getvalue())
        order = self.refresh()
        self.assertEqual(order.status, 'cancelled')
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, stock_before + 1)
        # Hết hạn xử lý ngay khi khách mở trang (không phụ thuộc cron)
        other = self.make_order()
        Order.objects.filter(pk=other.pk).update(payment_expires_at=timezone.now() - timedelta(seconds=1))
        self.client.force_login(self.user)
        r = self.client.get(reverse('payments:bank_transfer_status', args=[other.code]))
        self.assertEqual(r.json()['status'], 'expired')
        other.refresh_from_db()
        self.assertEqual(other.status, 'cancelled')


class WebhookTests(BankTransferBase):
    def test_vq04_sai_hoac_thieu_key(self):
        for key in (None, 'sai-key', f'{KEY} '):
            self.assertEqual(self.hook(self.payload(), key=key).status_code, 401)
        r = self.client.post(WEBHOOK, json.dumps(self.payload()), content_type='application/json', HTTP_AUTHORIZATION=KEY)
        self.assertEqual(r.status_code, 401)  # thiếu chữ "Apikey "
        self.assertFalse(BankTransaction.objects.exists())
        self.assertEqual(self.refresh().payment_status, 'pending')
        with override_settings(SEPAY_WEBHOOK_API_KEY=''):  # chưa cấu hình key -> luôn từ chối
            self.assertEqual(self.hook(self.payload(), key='').status_code, 401)

    def test_vq05_gui_trung_id_chi_xu_ly_1_lan(self):
        self.hook(self.payload(sepay_id=5005))
        r = self.hook(self.payload(sepay_id=5005))
        self.assertEqual(r.json(), {'success': True})
        self.assertEqual(BankTransaction.objects.count(), 1)
        self.assertEqual(OrderStatusHistory.objects.filter(order=self.order, note__contains='SePay').count(), 1)
        # Giao dịch khác (id khác) cho đơn đã thanh toán -> duplicate, cần hoàn tiền
        self.hook(self.payload(sepay_id=5006))
        self.assertEqual(BankTransaction.objects.get(sepay_id=5006).status, 'duplicate')

    def test_vq06_chuyen_thieu_tien(self):
        self.hook(self.payload(amount=self.order.total - 1000))
        tx = BankTransaction.objects.get()
        self.assertEqual(tx.status, 'amount_mismatch')
        self.assertEqual(tx.order_id, self.order.pk)
        self.assertEqual(self.refresh().payment_status, 'pending')

    def test_chuyen_du_hoac_thua_tien(self):
        self.hook(self.payload(amount=self.order.total + 5000))
        self.assertEqual(BankTransaction.objects.get().status, 'matched')
        self.assertEqual(self.refresh().payment_status, 'paid')

    def test_vq07_khong_co_ma_admin_gan_tay(self):
        self.hook(self.payload(code='', content='chuyen tien mua pin'))
        tx = BankTransaction.objects.get()
        self.assertEqual((tx.status, tx.order_id), ('unmatched', None))
        admin = make_admin()
        self.client.force_login(admin)
        r = self.client.post(reverse('dashboard:bank_transaction_assign', args=[tx.pk]), {'order_code': self.order.code})
        self.assertEqual(r.status_code, 302)
        tx.refresh_from_db()
        self.assertEqual((tx.status, tx.order_id, tx.handled_by_id), ('matched', self.order.pk, admin.pk))
        self.assertEqual(self.refresh().payment_status, 'paid')
        self.assertTrue(OrderStatusHistory.objects.filter(order=self.order, changed_by=admin, note__contains='gán').exists())
        # Gán lại lần nữa -> bị chặn
        r = self.client.post(reverse('dashboard:bank_transaction_assign', args=[tx.pk]), {'order_code': self.order.code}, follow=True)
        self.assertTrue(any('Chỉ gán được giao dịch' in str(m) for m in r.context['messages']))

    def test_vq08_noi_dung_viet_thuong_co_chu_xung_quanh(self):
        code = self.order.payment_code.lower()
        self.hook(self.payload(code=None, content=f'ck {code} cam on'))
        tx = BankTransaction.objects.get()
        self.assertEqual((tx.status, tx.code), ('matched', self.order.payment_code))
        self.assertEqual(self.refresh().payment_status, 'paid')

    def test_vq09_tien_ra_bo_qua(self):
        r = self.hook(self.payload(transfer_type='out'))
        self.assertEqual(r.json(), {'success': True})
        self.assertFalse(BankTransaction.objects.exists())
        self.assertEqual(self.refresh().payment_status, 'pending')

    def test_vq11_tien_ve_sau_khi_huy(self):
        change_order_status(self.order, Order.Status.CANCELLED, None, 'Quá hạn thanh toán')
        self.hook(self.payload())
        tx = BankTransaction.objects.get()
        self.assertEqual(tx.status, 'late')
        order = self.refresh()
        self.assertEqual(order.status, 'cancelled')
        self.assertNotEqual(order.payment_status, 'paid')

    def test_sai_tai_khoan_nhan_va_ma_cua_don_cod(self):
        self.hook(self.payload(account='999999999', sepay_id=7001))
        self.assertEqual(BankTransaction.objects.get(sepay_id=7001).status, 'unmatched')
        cod = self.make_order('cod')
        self.hook(self.payload(code=cod.payment_code, sepay_id=7002, amount=cod.total))
        tx = BankTransaction.objects.get(sepay_id=7002)
        self.assertEqual(tx.status, 'unmatched')
        cod.refresh_from_db()
        self.assertEqual(cod.payment_status, 'unpaid')

    def test_payload_loi(self):
        self.assertEqual(self.client.post(WEBHOOK, 'khong phai json', content_type='application/json',
                                          HTTP_AUTHORIZATION=f'Apikey {KEY}').status_code, 400)
        p = self.payload()
        del p['id']
        self.assertEqual(self.hook(p).status_code, 400)

    def test_fake_sepay_webhook_command_gui_dung_dinh_dang(self):
        from unittest import mock
        out = StringIO()
        fake = mock.Mock(status_code=200, text='{"success": true}')
        with mock.patch('requests.post', return_value=fake) as post:
            call_command('fake_sepay_webhook', self.order.payment_code, '150000', '--khong-code', stdout=out)
        kwargs = post.call_args.kwargs
        self.assertEqual(kwargs['headers'], {'Authorization': f'Apikey {KEY}'})
        self.assertIsNone(kwargs['json']['code'])
        self.assertEqual(kwargs['json']['transferAmount'], 150000)
        self.assertTrue(post.call_args.args[0].endswith('/thanh-toan/webhook/sepay/'))
        self.assertNotIn(KEY, out.getvalue())


class AdminTests(BankTransferBase):
    def test_vq12_admin_xac_nhan_tay_va_hoan_tien(self):
        admin = make_admin()
        self.client.force_login(admin)
        r = self.client.post(reverse('dashboard:order_bank_confirm', args=[self.order.code]), {'note': 'Đã kiểm tra app MB'})
        self.assertEqual(r.status_code, 302)
        order = self.refresh()
        self.assertEqual(order.payment_status, 'paid')
        self.assertTrue(OrderStatusHistory.objects.filter(order=order, changed_by=admin, note__contains='thủ công').exists())
        # Hoàn tiền: bắt buộc ghi chú
        self.client.post(reverse('dashboard:order_bank_refund', args=[order.code]), {'note': ''})
        self.assertEqual(self.refresh().refund_status, 'none')
        self.client.post(reverse('dashboard:order_bank_refund', args=[order.code]), {'note': 'Đã CK trả 520.000đ, FT123'})
        order = self.refresh()
        self.assertEqual((order.refund_status, order.payment_status), ('refunded', 'refunded'))
        self.assertIsNotNone(order.refunded_at)
        self.assertEqual(order.refund_note, 'Đã CK trả 520.000đ, FT123')
        self.assertTrue(OrderStatusHistory.objects.filter(order=order, note__contains='hoàn tiền').exists())
        # Trang chi tiết + danh sách giao dịch hiện được
        self.assertEqual(self.client.get(reverse('dashboard:order_detail', args=[order.code])).status_code, 200)
        self.assertEqual(self.client.get(reverse('dashboard:bank_transactions')).status_code, 200)

    def test_customer_khong_dung_duoc_chuc_nang_admin(self):
        self.client.force_login(self.user)
        r = self.client.post(reverse('dashboard:order_bank_confirm', args=[self.order.code]))
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.refresh().payment_status, 'pending')

    def test_vq13_tat_phuong_thuc_thi_khong_hien_o_checkout(self):
        add_to_cart(self.user, self.product.pk, 1)
        self.client.force_login(self.user)
        r = self.client.get(reverse('orders:checkout'))
        self.assertContains(r, 'value="bank_transfer"')
        store = StoreSetting.get_solo()
        store.enable_bank_transfer = False
        store.save()
        r = self.client.get(reverse('orders:checkout'))
        self.assertNotContains(r, 'value="bank_transfer"')
        r = self.client.post(reverse('orders:checkout'), {
            'recipient_name': 'Khách', 'recipient_phone': '0889400470', 'recipient_email': 'k@e.com', 'province_code': '01',
            'ward_code': '00166', 'street_address': '1', 'shipping_method': 'standard', 'payment_method': 'bank_transfer',
            'agree': 'on', 'idempotency_key': str(uuid.uuid4())})
        self.assertEqual(Order.objects.filter(user=self.user).count(), 1)  # không tạo được đơn mới

    def test_chua_cau_hinh_thi_dang_bao_tri(self):
        with override_settings(SEPAY_WEBHOOK_API_KEY=''):
            self.assertFalse(bt.is_configured())
        with override_settings(BANK_TRANSFER_ENABLED=False):
            self.assertFalse(bt.is_configured())
        self.assertTrue(bt.is_configured())
