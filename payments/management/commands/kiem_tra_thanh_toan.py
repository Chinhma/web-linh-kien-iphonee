"""Kiểm tra cấu hình VNPay / MoMo sandbox – KHÔNG in giá trị key.

    python manage.py kiem_tra_thanh_toan                 # cấu hình, URL, tạo thử URL VNPay đã ký (đơn ảo, không lưu DB)
    python manage.py kiem_tra_thanh_toan --goi-thu-momo  # thêm: gọi thử API create của MoMo với đơn ảo 10.000đ
"""

import secrets
import urllib.parse
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from core.models import StoreSetting
from payments.gateways import GATEWAYS, momo, vnpay

EXPECTED_PORT = 8888
TEST_AMOUNT = 10_000


class Command(BaseCommand):
    help = 'Kiểm tra cấu hình cổng thanh toán VNPay / MoMo (không in giá trị key).'

    def add_arguments(self, parser):
        parser.add_argument('--goi-thu-momo', action='store_true', help='Gọi thử API create của MoMo với đơn ảo 10.000đ')

    def ok(self, text):
        self.stdout.write(self.style.SUCCESS(f'  ✔ {text}'))

    def warn(self, text):
        self.stdout.write(self.style.WARNING(f'  ⚠ {text}'))

    def err(self, text):
        self.stdout.write(self.style.ERROR(f'  ✘ {text}'))

    def handle(self, *args, **opts):
        store = StoreSetting.get_solo()
        problems = 0

        # 1. Key: chỉ báo "đã có" / "thiếu"
        self.stdout.write(self.style.MIGRATE_HEADING('1. Key trong .env (không in giá trị)'))
        for gw_code, names in (('vnpay', ('VNPAY_TMN_CODE', 'VNPAY_HASH_SECRET')),
                               ('momo', ('MOMO_PARTNER_CODE', 'MOMO_ACCESS_KEY', 'MOMO_SECRET_KEY'))):
            for name in names:
                (self.ok if getattr(settings, name, '') else self.err)(f'{name}: {"đã có" if getattr(settings, name, "") else "thiếu"}')
            gw = GATEWAYS[gw_code]
            enabled = getattr(store, f'enable_{gw_code}')
            if gw.is_configured():
                self.ok(f'{gw.name}: đã cấu hình, {"đang BẬT" if enabled else "đang TẮT"} trong Dashboard')
            else:
                problems += 1
                self.err(f'{gw.name}: chưa đủ key → khách thấy "Đang bảo trì" ở checkout')

        # 2. URL return / IPN
        self.stdout.write(self.style.MIGRATE_HEADING('2. URL quay về / IPN'))
        rt = momo.request_type()
        raw_rt = getattr(settings, 'MOMO_REQUEST_TYPE', '')
        if raw_rt and raw_rt != rt:
            problems += 1
            self.warn(f'MOMO_REQUEST_TYPE="{raw_rt}" không hợp lệ → dùng {rt} (chỉ nhận {", ".join(momo.REQUEST_TYPES)})')
        else:
            self.ok(f'MOMO_REQUEST_TYPE = {rt}')
        for name in ('VNPAY_RETURN_URL', 'MOMO_REDIRECT_URL', 'MOMO_IPN_URL'):
            url = getattr(settings, name, '')
            parts = urllib.parse.urlsplit(url)
            self.stdout.write(f'  {name} = {url}')
            if parts.hostname == 'localhost':
                problems += 1
                self.warn(f'{name} dùng "localhost": hãy dùng 127.0.0.1 và luôn mở web bằng http://127.0.0.1:{EXPECTED_PORT}')
            if parts.hostname in ('127.0.0.1', 'localhost') and parts.port != EXPECTED_PORT:
                problems += 1
                self.warn(f'{name} đang dùng port {parts.port or 80}, server chạy ở {EXPECTED_PORT} → sửa thành :{EXPECTED_PORT}')
            if name == 'MOMO_IPN_URL' and parts.hostname in ('127.0.0.1', 'localhost'):
                self.stdout.write('    (IPN trỏ về máy local: MoMo không gọi tới được – bình thường, Return URL đã cập nhật đơn)')

        # 3. URL VNPay đã ký (đơn ảo, không lưu DB)
        self.stdout.write(self.style.MIGRATE_HEADING('3. Tạo thử URL VNPay đã ký (đơn ảo, KHÔNG lưu DB)'))
        if GATEWAYS['vnpay'].is_configured():
            now = timezone.localtime()
            ref = f'KIEMTRA{secrets.token_hex(3).upper()}'
            url = vnpay.build_payment_url(ref, TEST_AMOUNT, 'Kiem tra cau hinh', '127.0.0.1', now, now + timedelta(minutes=15))
            query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
            checks = [
                ('URL cổng', url.startswith(settings.VNPAY_PAYMENT_URL + '?')),
                ('vnp_Amount = số tiền × 100', query.get('vnp_Amount') == str(TEST_AMOUNT * 100)),
                ('vnp_Version 2.1.0', query.get('vnp_Version') == '2.1.0'),
                ('chữ ký HMAC-SHA512 (128 ký tự hex)', len(query.get('vnp_SecureHash', '')) == 128),
                ('tự kiểm lại chữ ký khớp', vnpay.verify_signature(query, settings.VNPAY_HASH_SECRET)),
            ]
            for label, passed in checks:
                (self.ok if passed else self.err)(label)
                problems += 0 if passed else 1
            self.stdout.write(f'  Mã đơn ảo: {ref} – chữ ký đã được che, không in ra.')
        else:
            self.warn('Bỏ qua: VNPay chưa có key.')

        # 4. Gọi thử MoMo (chỉ khi có cờ)
        self.stdout.write(self.style.MIGRATE_HEADING('4. Gọi thử MoMo create (đơn ảo 10.000đ)'))
        if not opts['goi_thu_momo']:
            self.stdout.write('  Bỏ qua (thêm --goi-thu-momo để gọi thử).')
        elif not GATEWAYS['momo'].is_configured():
            self.warn('Bỏ qua: MoMo chưa có key.')
        else:
            import requests

            body = momo.create_request_body(f'KIEMTRA{secrets.token_hex(4).upper()}', TEST_AMOUNT, 'Kiem tra cau hinh')
            try:
                result = requests.post(settings.MOMO_ENDPOINT, json=body, timeout=15).json()
            except Exception as exc:  # mạng / firewall
                problems += 1
                self.err(f'Không kết nối được MoMo ({type(exc).__name__}). Kiểm tra mạng / firewall.')
            else:
                code, message = result.get('resultCode'), result.get('message', '')
                if code == 0 and result.get('payUrl'):
                    self.ok(f'resultCode=0 – {message} (có payUrl → key hợp lệ)')
                else:
                    problems += 1
                    self.err(f'resultCode={code} – {message}')

        self.stdout.write('')
        if problems:
            self.stdout.write(self.style.WARNING(f'Có {problems} mục cần xem lại (xem ✘ / ⚠ ở trên).'))
        else:
            self.stdout.write(self.style.SUCCESS('Cấu hình thanh toán ổn.'))
