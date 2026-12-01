"""Gửi một webhook SePay GIẢ (đúng API key) vào server để test mà không cần chuyển tiền thật.

    python manage.py fake_sepay_webhook IPS000123 150000
    python manage.py fake_sepay_webhook IPS000123 150000 --noi-dung "ck ips000123 cam on" --khong-code
    python manage.py fake_sepay_webhook IPS000123 150000 --url https://abcd.ngrok-free.app --id 99999

Chỉ dùng cho môi trường phát triển. Lệnh gửi HTTP tới server đang chạy (mặc định http://127.0.0.1:8888).
"""
import random

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.urls import reverse
from django.utils import timezone


class Command(BaseCommand):
    help = 'Gửi webhook SePay giả (đúng API key) tới endpoint để test chuyển khoản.'

    def add_arguments(self, parser):
        parser.add_argument('payment_code', help='Mã thanh toán của đơn, vd IPS000123')
        parser.add_argument('so_tien', type=int, help='Số tiền chuyển (VND)')
        parser.add_argument('--url', default='http://127.0.0.1:8888', help='Gốc URL server (mặc định http://127.0.0.1:8888)')
        parser.add_argument('--id', type=int, default=0, help='id giao dịch SePay (mặc định ngẫu nhiên; trùng id để test gửi lặp)')
        parser.add_argument('--noi-dung', default='', help='Nội dung chuyển khoản (mặc định = mã thanh toán)')
        parser.add_argument('--khong-code', action='store_true', help='Để trống trường code (buộc server tìm mã trong nội dung)')
        parser.add_argument('--tien-ra', action='store_true', help='Giao dịch tiền ra (transferType=out)')
        parser.add_argument('--sai-key', action='store_true', help='Gửi API key sai (kiểm tra bị từ chối 401)')

    def handle(self, *args, **o):
        import requests

        key = settings.SEPAY_WEBHOOK_API_KEY
        if not key:
            raise CommandError('Chưa đặt SEPAY_WEBHOOK_API_KEY trong .env.')
        from payments.bank_transfer import bank_config

        code = o['payment_code'].strip().upper()
        sepay_id = o['id'] or random.randint(10_000_000, 99_999_999)
        payload = {
            'id': sepay_id, 'gateway': bank_config()['bank_name'] or 'MBBank',
            'transactionDate': timezone.localtime().strftime('%Y-%m-%d %H:%M:%S'),
            'accountNumber': bank_config()['account_no'], 'subAccount': '',
            'code': None if o['khong_code'] else code, 'content': o['noi_dung'] or f'{code} chuyen tien',
            'transferType': 'out' if o['tien_ra'] else 'in', 'description': 'GIA LAP fake_sepay_webhook',
            'transferAmount': o['so_tien'], 'accumulated': 0, 'referenceCode': f'FAKE{sepay_id}',
        }
        url = o['url'].rstrip('/') + reverse('payments:sepay_webhook')
        headers = {'Authorization': f'Apikey {"sai-" + key if o["sai_key"] else key}'}
        try:
            res = requests.post(url, json=payload, headers=headers, timeout=15)
        except requests.RequestException as exc:
            raise CommandError(f'Không gửi được tới {url}: {type(exc).__name__}. Server đã chạy chưa?')
        self.stdout.write(f'POST {url}  (id={sepay_id}, code={payload["code"]}, {o["so_tien"]:,}đ)')
        style = self.style.SUCCESS if res.status_code == 200 else self.style.ERROR
        self.stdout.write(style(f'HTTP {res.status_code}: {res.text[:300]}'))
