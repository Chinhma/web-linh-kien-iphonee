"""Test ký/xác minh VNPay, MoMo và xử lý callback (Phần 19.1)."""

import uuid

from django.test import TestCase, override_settings

from cart.services import add_to_cart
from core.tests.factories import make_customer, make_product
from orders.services import CheckoutData, create_order
from payments.gateways import GatewayResult, momo, vnpay
from payments.services import apply_gateway_result, create_payment_record

SECRET = 'TESTSECRET'


class SignatureTests(TestCase):
    def test_vnpay_sign_verify(self):
        params = {'vnp_Amount': '100000', 'vnp_TxnRef': 'IPS1', 'vnp_ResponseCode': '00', 'vnp_OrderInfo': 'Thanh toan don'}
        params['vnp_SecureHash'] = vnpay.sign(params, SECRET)
        self.assertTrue(vnpay.verify_signature(params, SECRET))
        params['vnp_Amount'] = '1'
        self.assertFalse(vnpay.verify_signature(params, SECRET))

    def test_momo_sign_verify(self):
        params = {'amount': '100000', 'orderId': 'IPS1', 'resultCode': '0', 'partnerCode': 'P', 'requestId': 'r', 'transId': '9'}
        params['signature'] = momo.response_signature(params, 'ACCESS', SECRET)
        self.assertTrue(momo.verify_signature(params, 'ACCESS', SECRET))
        params['resultCode'] = '1'
        self.assertFalse(momo.verify_signature(params, 'ACCESS', SECRET))


@override_settings(VNPAY_TMN_CODE='TMN', VNPAY_HASH_SECRET=SECRET)
class CallbackTests(TestCase):
    def setUp(self):
        user = make_customer()
        add_to_cart(user, make_product(price=500000).pk, 1)
        data = CheckoutData(recipient_name='A', recipient_phone='0889400470', recipient_email='a@a.vn', province_code='01', province_name='Thành phố Hà Nội', ward_code='00166', ward_name='Phường Cầu Giấy', street_address='d', payment_method='vnpay')
        self.order = create_order(user, data, str(uuid.uuid4()))
        self.payment = create_payment_record(self.order)

    def params(self, amount=None, code='00'):
        p = {'vnp_TxnRef': self.payment.transaction_ref, 'vnp_Amount': str((amount or self.payment.amount) * 100),
             'vnp_ResponseCode': code, 'vnp_TransactionStatus': code, 'vnp_TransactionNo': '123'}
        p['vnp_SecureHash'] = vnpay.sign(p, SECRET)
        return p

    def test_invalid_signature_rejected(self):
        p = self.params()
        p['vnp_SecureHash'] = 'sai'
        r = self.client.get('/thanh-toan/vnpay/ipn/', p)
        self.assertEqual(r.json()['RspCode'], '97')
        self.order.refresh_from_db()
        self.assertEqual(self.order.payment_status, 'pending')

    def test_success_and_duplicate_callback(self):
        r1 = self.client.get('/thanh-toan/vnpay/ipn/', self.params())
        r2 = self.client.get('/thanh-toan/vnpay/ipn/', self.params())
        self.assertEqual(r1.json()['RspCode'], '00')
        self.assertEqual(r2.json()['RspCode'], '02')
        self.order.refresh_from_db()
        self.assertEqual(self.order.payment_status, 'paid')
        self.assertEqual(self.order.status, 'pending')  # Vẫn chờ Admin xác nhận

    def test_wrong_amount_rejected(self):
        r = self.client.get('/thanh-toan/vnpay/ipn/', self.params(amount=1000))
        self.assertEqual(r.json()['RspCode'], '04')

    def test_apply_result_requires_valid_signature(self):
        result = GatewayResult(valid_signature=False, transaction_ref=self.payment.transaction_ref, amount=self.payment.amount, success=True)
        self.assertEqual(apply_gateway_result(result), 'invalid')


# ---------------------------------------------------------------- bổ sung (sandbox, key giả, không gọi mạng thật)
import urllib.parse
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.urls import reverse

from payments.gateways import GATEWAYS
from payments.models import Payment

MOMO_KEYS = dict(MOMO_PARTNER_CODE='MOMOTEST', MOMO_ACCESS_KEY='ACCESSTEST', MOMO_SECRET_KEY='MOMOSECRETTEST')


def make_order(method='vnpay', price=500000, username='khachtt'):
    user = make_customer(username)
    add_to_cart(user, make_product(price=price, sku=f'IP-TST-{username.upper()}-001').pk, 1)
    data = CheckoutData(recipient_name='A', recipient_phone='0889400470', recipient_email='a@a.vn', province_code='01',
                        province_name='Thành phố Hà Nội', ward_code='00166', ward_name='Phường Cầu Giấy', street_address='d',
                        payment_method=method)
    return user, create_order(user, data, str(uuid.uuid4()))


@override_settings(VNPAY_TMN_CODE='TMN', VNPAY_HASH_SECRET=SECRET)
class VNPayReturnTests(TestCase):
    def setUp(self):
        self.user, self.order = make_order('vnpay')
        self.payment = create_payment_record(self.order)

    def params(self):
        p = {'vnp_TxnRef': self.payment.transaction_ref, 'vnp_Amount': str(self.payment.amount * 100),
             'vnp_ResponseCode': '00', 'vnp_TransactionStatus': '00', 'vnp_TransactionNo': '999'}
        p['vnp_SecureHash'] = vnpay.sign(p, SECRET)
        return p

    def test_return_dung_chu_ky_thi_don_da_thanh_toan(self):
        self.client.force_login(self.user)
        r = self.client.get(reverse('payments:vnpay_return'), self.params())
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.context['success'])
        self.order.refresh_from_db()
        self.assertEqual(self.order.payment_status, 'paid')
        # F5 lại trang return: không xử lý lần 2
        self.client.get(reverse('payments:vnpay_return'), self.params())
        self.assertEqual(Payment.objects.filter(order=self.order, status='success').count(), 1)

    def test_return_sai_chu_ky_tra_400_don_khong_doi(self):
        p = self.params()
        p['vnp_Amount'] = '100'  # khách sửa số tiền trên thanh địa chỉ
        r = self.client.get(reverse('payments:vnpay_return'), p)
        self.assertEqual(r.status_code, 400)
        self.assertContains(r, 'sai chữ ký', status_code=400)
        self.order.refresh_from_db()
        self.assertEqual(self.order.payment_status, 'pending')
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, 'pending')

    def test_url_vnpay_so_nguyen_ky_dung_va_log_khong_lo_bi_mat(self):
        self.client.force_login(self.user)
        with self.assertLogs('iparts', level='INFO') as logs:
            r = self.client.get(reverse('payments:start', args=[self.order.code]))
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(r['Location']).query))
        self.assertEqual(q['vnp_Amount'], str(self.order.total * 100))
        self.assertTrue(vnpay.verify_signature(q, SECRET))
        log_text = '\n'.join(logs.output)
        self.assertIn(self.order.code, log_text)
        self.assertNotIn(SECRET, log_text)
        self.assertNotIn(q['vnp_SecureHash'], log_text)  # không log chữ ký / URL đầy đủ


@override_settings(**MOMO_KEYS)
class MoMoTests(TestCase):
    def setUp(self):
        self.user, self.order = make_order('momo', username='khachmomo')
        self.payment = create_payment_record(self.order)

    def ipn_params(self, result_code=0):
        p = {'partnerCode': 'MOMOTEST', 'orderId': self.payment.transaction_ref, 'requestId': 'r1',
             'amount': self.payment.amount, 'orderInfo': 'x', 'orderType': 'momo_wallet', 'transId': 123,
             'resultCode': result_code, 'message': 'ok', 'payType': 'qr', 'responseTime': 1, 'extraData': ''}
        p['signature'] = momo.response_signature(p, 'ACCESSTEST', 'MOMOSECRETTEST')
        return p

    def test_ipn_dung_chu_ky_tra_204_va_da_thanh_toan(self):
        r = self.client.post(reverse('payments:momo_ipn'), self.ipn_params(), content_type='application/json')
        self.assertEqual(r.status_code, 204)
        self.order.refresh_from_db()
        self.assertEqual(self.order.payment_status, 'paid')

    def test_ipn_result_code_khac_0_la_that_bai(self):
        self.client.post(reverse('payments:momo_ipn'), self.ipn_params(result_code=1006), content_type='application/json')
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, 'failed')
        self.order.refresh_from_db()
        self.assertNotEqual(self.order.payment_status, 'paid')

    def test_ipn_sai_chu_ky_khong_doi(self):
        p = self.ipn_params()
        p['amount'] = 1000
        self.client.post(reverse('payments:momo_ipn'), p, content_type='application/json')
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, 'pending')

    @override_settings(MOMO_REQUEST_TYPE='payWithATM')
    def test_create_dung_request_type_va_so_tien_nguyen(self):
        self.client.force_login(self.user)
        fake = mock.Mock()
        fake.json.return_value = {'resultCode': 0, 'payUrl': 'https://test-payment.momo.vn/pay/abc'}
        with mock.patch('requests.post', return_value=fake) as post:
            r = self.client.get(reverse('payments:start', args=[self.order.code]))
        self.assertEqual(r['Location'], 'https://test-payment.momo.vn/pay/abc')
        body = post.call_args.kwargs['json']
        self.assertEqual(body['requestType'], 'payWithATM')
        self.assertEqual(body['amount'], str(self.order.total))
        self.assertNotIn('accessKey', body)
        self.assertEqual(body['signature'], momo.create_signature({**body, 'accessKey': 'ACCESSTEST'}, 'MOMOSECRETTEST'))

    def test_request_type_khong_hop_le_thi_fallback(self):
        for value in ('', 'abc', 'PAYWITHATM'):
            with override_settings(MOMO_REQUEST_TYPE=value):
                self.assertEqual(momo.request_type(), 'captureWallet')
        for value in momo.REQUEST_TYPES:
            with override_settings(MOMO_REQUEST_TYPE=value):
                self.assertEqual(momo.request_type(), value)

    def test_vuot_gioi_han_so_tien_khong_goi_api(self):
        big_user, big = make_order('momo', price=10_000_000, username='khachto')
        big.total = 60_000_000
        big.save(update_fields=['total'])
        self.client.force_login(big_user)
        with mock.patch('requests.post') as post:
            r = self.client.get(reverse('payments:start', args=[big.code]), follow=True)
        post.assert_not_called()
        self.assertTrue(any('MoMo chỉ nhận 1.000đ – 50.000.000đ' in str(m) for m in r.context['messages']))
        self.assertFalse(Payment.objects.filter(order=big).exists())

    def test_gioi_han_so_tien_cac_cong(self):
        self.assertTrue(GATEWAYS['momo'].amount_error(999))
        self.assertEqual(GATEWAYS['momo'].amount_error(1000), '')
        self.assertEqual(GATEWAYS['momo'].amount_error(50_000_000), '')
        self.assertTrue(GATEWAYS['momo'].amount_error(50_000_001))
        self.assertTrue(GATEWAYS['vnpay'].amount_error(4_999))
        self.assertEqual(GATEWAYS['vnpay'].amount_error(5_000), '')
        self.assertTrue(GATEWAYS['vnpay'].amount_error(5000.5))  # không nhận số lẻ
        self.assertEqual(GATEWAYS['cod'].amount_error(1), '')


@override_settings(VNPAY_TMN_CODE='TMN', VNPAY_HASH_SECRET=SECRET,
                   VNPAY_RETURN_URL='http://localhost:8000/thanh-toan/vnpay/return/', MOMO_REQUEST_TYPE='sai', **MOMO_KEYS)
class KiemTraThanhToanCommandTests(TestCase):
    def test_khong_in_key_va_canh_bao_port(self):
        out = StringIO()
        with mock.patch('requests.post') as post:
            call_command('kiem_tra_thanh_toan', stdout=out)
        post.assert_not_called()  # không có --goi-thu-momo thì không gọi mạng
        text = out.getvalue()
        for secret in (SECRET, 'MOMOSECRETTEST', 'ACCESSTEST'):
            self.assertNotIn(secret, text)
        self.assertIn('dùng "localhost"', text)
        self.assertIn('port 8000', text)
        self.assertIn('tự kiểm lại chữ ký khớp', text)
        self.assertIn('không hợp lệ', text)  # MOMO_REQUEST_TYPE sai

    def test_goi_thu_momo(self):
        out = StringIO()
        fake = mock.Mock()
        fake.json.return_value = {'resultCode': 0, 'message': 'Thành công.', 'payUrl': 'https://x'}
        with mock.patch('requests.post', return_value=fake) as post:
            call_command('kiem_tra_thanh_toan', '--goi-thu-momo', stdout=out)
        self.assertEqual(post.call_args.kwargs['json']['amount'], '10000')
        self.assertIn('resultCode=0', out.getvalue())
