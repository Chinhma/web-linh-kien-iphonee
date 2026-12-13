"""Quên mật khẩu bằng mã OTP 6 số qua email (PROMPT_QUEN_MAT_KHAU_OTP_EMAIL mục 7: 31 ca)."""

import re
import uuid
from datetime import timedelta
from io import StringIO
from smtplib import SMTPException
from unittest import mock

from django.contrib.messages import get_messages
from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from accounts.models import PasswordResetOTP, PasswordResetRequest
from accounts.password_reset import mask_email
from accounts.services import login_locked_seconds, register_login_failure
from core.tests.factories import PASSWORD, make_admin, make_customer, make_product

STEP1 = '/quen-mat-khau/'
STEP2 = '/quen-mat-khau/xac-minh/'
RESEND = '/quen-mat-khau/gui-lai/'
STEP3 = '/quen-mat-khau/dat-lai/'
DONE = '/quen-mat-khau/hoan-tat/'
NEW_PASSWORD = 'MatKhauMoi2026'
CODE_RE = re.compile(r'Mã xác thực của bạn: (\d{6})')


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class PasswordResetOTPTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = make_customer('khach', email='khach@example.com')

    # ---------------- tiện ích
    def request_code(self, email='khach@example.com', client=None):
        return (client or self.client).post(STEP1, {'email': email})

    def last_code(self):
        return CODE_RE.search(mail.outbox[-1].body).group(1)

    def msgs(self, response):
        return [str(m) for m in get_messages(response.wsgi_request)]

    def verify(self, code, client=None):
        return (client or self.client).post(STEP2, {'code': code})

    def age_requests(self, seconds):
        """Lùi thời gian các lượt yêu cầu (giả lập đã trôi qua `seconds` giây)."""
        for r in PasswordResetRequest.objects.all():
            PasswordResetRequest.objects.filter(pk=r.pk).update(created_at=r.created_at - timedelta(seconds=seconds))

    def reach_step3(self, email='khach@example.com', client=None):
        self.request_code(email, client)
        response = self.verify(self.last_code(), client)
        self.assertRedirects(response, STEP3, fetch_redirect_response=False)
        return response

    def set_password(self, client=None, p1=NEW_PASSWORD, p2=NEW_PASSWORD):
        return (client or self.client).post(STEP3, {'new_password1': p1, 'new_password2': p2})

    # 1
    def test_01_step1_page(self):
        response = self.client.get(STEP1)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="email"')
        self.assertContains(response, 'Gửi mã xác thực')

    # 2
    def test_02_existing_email_sends_one_code(self):
        response = self.request_code()
        self.assertRedirects(response, STEP2, fetch_redirect_response=False)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['khach@example.com'])
        code = self.last_code()
        self.assertRegex(code, r'^\d{6}$')
        otp = PasswordResetOTP.objects.get()
        self.assertEqual(otp.user, self.user)
        self.assertNotEqual(otp.code_hash, code)
        self.assertNotIn(code, otp.code_hash)

    # 3
    def test_03_email_case_and_spaces(self):
        self.request_code('  KHACH@Example.COM ')
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(PasswordResetOTP.objects.get().user, self.user)

    # 4
    def test_04_unknown_email_same_message_no_mail(self):
        known = self.request_code('khach@example.com')
        other = Client()
        unknown = self.request_code('khong-ton-tai@example.com', client=other)
        self.assertRedirects(unknown, STEP2, fetch_redirect_response=False)
        self.assertEqual(len(mail.outbox), 1)  # chỉ email của tài khoản thật
        self.assertEqual(PasswordResetOTP.objects.count(), 1)
        self.assertEqual(self.msgs(known), self.msgs(unknown))  # cùng "k***@example.com"
        self.assertIn('k***@example.com', self.msgs(unknown)[0])
        self.assertEqual(PasswordResetRequest.objects.count(), 2)  # vẫn ghi nhận lượt yêu cầu theo IP

    # 5
    def test_05_inactive_account_no_mail(self):
        self.user.is_active = False
        self.user.save()
        self.request_code()
        self.assertEqual(len(mail.outbox), 0)
        self.assertFalse(PasswordResetOTP.objects.exists())

    # 6
    def test_06_google_account_without_password(self):
        self.user.set_unusable_password()
        self.user.save()
        self.reach_step3()
        self.assertRedirects(self.set_password(), DONE, fetch_redirect_response=False)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(NEW_PASSWORD))

    # 7
    def test_07_step2_requires_step1(self):
        self.assertRedirects(self.client.get(STEP2), STEP1, fetch_redirect_response=False)

    # 8
    def test_08_correct_code_goes_to_step3(self):
        self.reach_step3()
        otp = PasswordResetOTP.objects.get()
        self.assertIsNotNone(otp.verified_at)
        self.assertTrue(otp.token_hash)
        self.assertNotEqual(otp.token_hash, self.client.session['pwreset_token'])
        self.assertEqual(self.client.get(STEP3).status_code, 200)

    def wrong_code(self):
        return f'{(int(self.last_code()) + 1) % 10 ** 6:06d}'

    # 9
    def test_09_wrong_code_counts_attempts(self):
        self.request_code()
        response = self.verify(self.wrong_code())
        self.assertContains(response, 'Mã không đúng. Bạn còn 4 lần thử.', status_code=400)
        self.assertEqual(PasswordResetOTP.objects.get().attempts, 1)

    # 10
    def test_10_five_wrong_codes_invalidate(self):
        self.request_code()
        code, wrong = self.last_code(), self.wrong_code()
        for _ in range(4):
            self.verify(wrong)
        response = self.verify(wrong)
        self.assertContains(response, 'Bạn đã nhập sai quá nhiều lần. Vui lòng gửi lại mã mới.', status_code=400)
        self.assertIsNotNone(PasswordResetOTP.objects.get().invalidated_at)
        response = self.verify(code)
        self.assertContains(response, 'Mã đã hết hạn hoặc không hợp lệ', status_code=400)

    # 11
    def test_11_expired_code_rejected(self):
        self.request_code()
        PasswordResetOTP.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertContains(self.verify(self.last_code()), 'Mã đã hết hạn hoặc không hợp lệ', status_code=400)

    # 12
    def test_12_resend_within_cooldown_blocked(self):
        self.request_code()
        response = self.client.post(RESEND, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(response.status_code, 429)
        data = response.json()
        self.assertFalse(data['ok'])
        self.assertTrue(0 < data['cooldown'] <= 60)
        self.assertEqual(len(mail.outbox), 1)
        # Trang bước 2 lấy thời gian còn lại từ server
        self.assertContains(self.client.get(STEP2), 'data-cooldown="')

    # 13
    def test_13_resend_after_cooldown_invalidates_old(self):
        self.request_code()
        old = self.last_code()
        self.age_requests(61)
        response = self.client.post(RESEND, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['data']['cooldown'], 60)
        self.assertEqual(len(mail.outbox), 2)
        new = self.last_code()
        if new != old:  # (xác suất trùng 1/10^6)
            self.assertContains(self.verify(old), 'Mã', status_code=400)
        self.assertRedirects(self.verify(new), STEP3, fetch_redirect_response=False)

    # 14
    def test_14_max_codes_per_hour_per_email(self):
        for _ in range(5):
            self.request_code()
            self.age_requests(61)
        self.assertEqual(len(mail.outbox), 5)
        response = self.request_code()
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'quá nhiều mã cho email này')
        self.assertEqual(len(mail.outbox), 5)

    # 15
    def test_15_max_requests_per_hour_per_ip(self):
        for i in range(20):  # cả email KHÔNG tồn tại cũng được tính
            self.assertEqual(self.request_code(f'nguoi-la-{i}@example.com').status_code, 302)
        response = self.request_code('khach@example.com')
        self.assertContains(response, 'quá nhiều yêu cầu từ mạng của bạn')
        self.assertEqual(len(mail.outbox), 0)

    # 16
    def test_16_step3_guarded(self):
        self.assertRedirects(self.client.get(STEP3), STEP1, fetch_redirect_response=False)  # chưa xác minh
        self.reach_step3()
        session = self.client.session
        session['pwreset_token'] = 'sai-token'
        session.save()
        self.assertRedirects(self.client.get(STEP3), STEP1, fetch_redirect_response=False)  # token sai
        self.age_requests(61)
        self.reach_step3()
        PasswordResetOTP.objects.filter(verified_at__isnull=False).update(verified_at=timezone.now() - timedelta(minutes=11))
        response = self.client.get(STEP3)
        self.assertRedirects(response, STEP1, fetch_redirect_response=False)  # quá 10 phút
        self.assertIn('Phiên đặt lại mật khẩu đã hết hạn', ' '.join(self.msgs(response)))

    # 17
    def test_17_weak_or_mismatched_password(self):
        self.reach_step3()
        self.assertEqual(self.set_password(p1='12345678', p2='12345678').status_code, 200)
        self.assertEqual(self.set_password(p1=NEW_PASSWORD, p2=NEW_PASSWORD + 'x').status_code, 200)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(PASSWORD))
        self.assertIsNone(PasswordResetOTP.objects.get().used_at)

    # 18
    def test_18_login_with_new_password_only(self):
        self.reach_step3()
        self.assertRedirects(self.set_password(), DONE, fetch_redirect_response=False)
        self.assertFalse(Client().login(username='khach@example.com', password=PASSWORD))
        self.assertTrue(Client().login(username='khach@example.com', password=NEW_PASSWORD))
        done = self.client.get(DONE)
        self.assertContains(done, '/dang-nhap/?email=khach%40example.com')
        login_page = Client().get('/dang-nhap/?email=khach@example.com')
        self.assertContains(login_page, 'value="khach@example.com"')

    # 19
    def test_19_code_single_use(self):
        self.reach_step3()
        session_data = dict(self.client.session)
        self.set_password()
        self.assertIsNotNone(PasswordResetOTP.objects.get().used_at)
        self.assertNotIn('pwreset_token', self.client.session)
        # Phát lại đúng phiên cũ (token + otp id) -> bị từ chối
        session = self.client.session
        for key in ('pwreset_email', 'pwreset_token', 'pwreset_otp_id'):
            session[key] = session_data[key]
        session.save()
        response = self.set_password(p1='KhacNua2026', p2='KhacNua2026')
        self.assertRedirects(response, STEP1, fetch_redirect_response=False)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(NEW_PASSWORD))

    # 20
    def test_20_other_sessions_logged_out(self):
        other = Client()
        other.login(username='khach@example.com', password=PASSWORD)
        self.assertEqual(other.get('/tai-khoan/').status_code, 200)
        self.reach_step3()
        self.set_password()
        response = other.get('/tai-khoan/')
        self.assertEqual(response.status_code, 302)
        self.assertIn('/dang-nhap/', response['Location'])

    # 21
    def test_21_password_changed_email(self):
        self.reach_step3()
        self.set_password()
        notice = mail.outbox[-1]
        self.assertEqual(notice.to, ['khach@example.com'])
        self.assertIn('Mật khẩu tài khoản iParts Store của bạn vừa được thay đổi', notice.subject)
        self.assertIn('Nếu không phải bạn', notice.body)

    # 22
    def test_22_login_lock_cleared(self):
        for _ in range(5):
            register_login_failure('127.0.0.1', 'khach@example.com')
        self.assertGreater(login_locked_seconds('127.0.0.1', 'khach@example.com'), 0)
        self.reach_step3()
        self.set_password()
        self.assertEqual(login_locked_seconds('127.0.0.1', 'khach@example.com'), 0)
        response = Client().post('/dang-nhap/', {'identifier': 'khach@example.com', 'password': NEW_PASSWORD})
        self.assertEqual(response.status_code, 302)

    # 23
    def test_23_smtp_failure(self):
        with mock.patch('django.core.mail.backends.locmem.EmailBackend.send_messages', side_effect=SMTPException('boom')):
            with self.assertLogs('iparts', level='ERROR'):
                response = self.request_code()
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Hệ thống gửi email đang gặp sự cố')
        self.assertIsNotNone(PasswordResetOTP.objects.get().invalidated_at)
        self.assertNotIn('pwreset_email', self.client.session)

    # 24
    def test_24_legacy_links_redirect(self):
        for url in ('/dat-lai-mat-khau/MQ/abc-123/', '/quen-mat-khau/da-gui/'):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 302, url)
            self.assertEqual(response['Location'], STEP1)

    # 25
    def test_25_csrf_required(self):
        response = Client(enforce_csrf_checks=True).post(STEP1, {'email': 'khach@example.com'})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(len(mail.outbox), 0)

    # 26
    def test_26_email_content(self):
        self.request_code()
        message = mail.outbox[0]
        code = self.last_code()
        self.assertEqual(message.subject, '[iParts Store] Mã xác thực đặt lại mật khẩu')
        self.assertNotIn(code, message.subject)
        html = message.alternatives[0][0]
        self.assertIn(code, html)
        self.assertIn('font-size:32px', html)
        self.assertIn('letter-spacing:8px', html)
        self.assertIn('không chia sẻ', html)
        self.assertIn('KHÔNG CHIA SẺ', message.body)

    # 27
    def test_27_mask_email(self):
        self.assertEqual(mask_email('dtc235320040@ictu.edu.vn'), 'd***@ictu.edu.vn')
        self.assertEqual(mask_email('a@gmail.com'), 'a***@gmail.com')
        self.assertEqual(mask_email('nguyen.van.a@gmail.com'), 'n***@gmail.com')
        self.assertEqual(mask_email(' Khach@Example.com '), 'k***@example.com')
        self.assertEqual(mask_email('khong-hop-le'), '***')

    # 28
    def test_28_admin_test_email(self):
        url = '/quan-tri/he-thong/gui-email-thu/'
        superuser = make_admin('sieuquantri', superuser=True)
        self.client.force_login(superuser)
        self.assertContains(self.client.get('/quan-tri/he-thong/'), 'Gửi email thử')
        response = self.client.post(url)
        self.assertRedirects(response, '/quan-tri/he-thong/', fetch_redirect_response=False)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [superuser.email])
        staff = make_admin('quantrithuong', superuser=False)
        c = Client()
        c.force_login(staff)
        self.assertEqual(c.post(url).status_code, 403)
        c.force_login(self.user)
        self.assertEqual(c.post(url).status_code, 403)
        self.assertEqual(len(mail.outbox), 1)

    # 29
    def test_29_purge_command(self):
        self.request_code()
        self.age_requests(61)
        self.request_code()
        old = PasswordResetOTP.objects.order_by('created_at').first()
        PasswordResetOTP.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=8))
        out = StringIO()
        call_command('don_otp_het_han', stdout=out)
        self.assertFalse(PasswordResetOTP.objects.filter(pk=old.pk).exists())
        self.assertEqual(PasswordResetOTP.objects.count(), 1)
        self.assertIn('Đã xóa 1 mã OTP', out.getvalue())

    # 30
    def test_30_admin_sends_otp_to_customer(self):
        admin = make_admin()
        self.client.force_login(admin)
        response = self.client.post(f'/quan-tri/khach-hang/{self.user.pk}/dat-lai-mat-khau/')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, ['khach@example.com'])
        self.assertIn('/quen-mat-khau/xac-minh/?email=khach%40example.com', message.body)
        customer = Client()
        response = customer.get(f'{STEP2}?email=khach%40example.com')
        self.assertRedirects(response, STEP2, fetch_redirect_response=False)
        self.assertEqual(len(mail.outbox), 1)  # mở link không gửi thêm mã
        self.assertRedirects(self.verify(self.last_code(), customer), STEP3, fetch_redirect_response=False)

    # 31
    def test_31_other_emails_still_sent(self):
        response = Client().post('/dang-ky/', {
            'full_name': 'Khách Mới', 'email': 'moi@example.com', 'phone': '0912345678',
            'password1': 'MatKhau2026', 'password2': 'MatKhau2026', 'terms': 'on'})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(any(m.to == ['moi@example.com'] and 'Chào mừng' in m.subject for m in mail.outbox))

        from cart.services import add_to_cart
        from orders.services import CheckoutData, create_order
        from orders.views import _send_order_email

        add_to_cart(self.user, make_product().pk, 1)
        order = create_order(self.user, CheckoutData(
            recipient_name='A', recipient_phone='0889400470', recipient_email='khach@example.com', province_code='01',
            province_name='Thành phố Hà Nội', ward_code='00166', ward_name='Phường Cầu Giấy', street_address='d'),
            str(uuid.uuid4()))
        _send_order_email(order)
        self.assertTrue(any(order.code in m.subject for m in mail.outbox))
