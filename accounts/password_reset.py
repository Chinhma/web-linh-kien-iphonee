"""Quên mật khẩu bằng mã OTP 6 số gửi qua email – toàn bộ nghiệp vụ (view chỉ gọi các hàm ở đây).

Luồng: (1) nhập email -> request_otp  (2) nhập mã -> verify_otp  (3) đặt mật khẩu -> check_reset_session + complete_reset.

Bảo mật:
- Không lưu mã / token gốc: chỉ lưu HMAC-SHA256(SECRET_KEY, ...); so sánh bằng hmac.compare_digest.
- Email chưa đăng ký / tài khoản bị khóa: không gửi gì, nhưng giao diện trả CÙNG thông báo (chống dò tài khoản).
- Mọi giới hạn (cooldown, số mã/giờ/email, số yêu cầu/giờ/IP, số lần nhập sai) đếm trong CSDL – không dùng cache
  (LocMemCache không dùng chung giữa các worker Gunicorn).
- Không ghi mã, token, mật khẩu vào log.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets
from dataclasses import dataclass
from datetime import timedelta
from urllib.parse import quote

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.db.models import F
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from .models import PasswordResetOTP, PasswordResetRequest

logger = logging.getLogger('iparts')

STEPS = [(1, 'Email'), (2, 'Mã xác thực'), (3, 'Mật khẩu mới')]  # thanh 3 bước trên giao diện
SESSION_KEYS = ('pwreset_email', 'pwreset_started_at', 'pwreset_token', 'pwreset_otp_id')

MSG_SENT = ('Nếu email này đã đăng ký tài khoản tại iParts Store, mã xác thực 6 số đã được gửi tới {masked}. '
            'Mã có hiệu lực trong {ttl} phút.')
MSG_EMAIL_FAILED = 'Hệ thống gửi email đang gặp sự cố, vui lòng thử lại sau ít phút hoặc liên hệ hotline.'
MSG_INVALID = 'Mã đã hết hạn hoặc không hợp lệ. Vui lòng gửi lại mã.'
MSG_TOO_MANY_ATTEMPTS = 'Bạn đã nhập sai quá nhiều lần. Vui lòng gửi lại mã mới.'
MSG_WRONG = 'Mã không đúng. Bạn còn {left} lần thử.'
MSG_FORMAT = 'Vui lòng nhập đủ 6 chữ số của mã xác thực.'
MSG_SESSION_EXPIRED = 'Phiên đặt lại mật khẩu đã hết hạn, vui lòng thực hiện lại.'


# ------------------------------------------------------------------ tiện ích
def normalize_email(email: str) -> str:
    return (email or '').strip().lower()


def mask_email(email: str) -> str:
    """Che email: giữ ký tự đầu + *** + @tên-miền. 'dtc235320040@ictu.edu.vn' -> 'd***@ictu.edu.vn'."""
    email = normalize_email(email)
    local, sep, domain = email.partition('@')
    if not sep or not local:
        return '***'
    return f'{local[0]}***@{domain}'


def _hmac(value: str) -> str:
    return hmac.new(settings.SECRET_KEY.encode(), value.encode(), hashlib.sha256).hexdigest()


def hash_code(user_id: int, code: str) -> str:
    return _hmac(f'{user_id}:{code}')


def hash_token(token: str) -> str:
    return _hmac(f'pwreset-token:{token}')


def hash_email(email: str) -> str:
    return _hmac(f'pwreset-email:{normalize_email(email)}')


def generate_code() -> str:
    return f'{secrets.randbelow(10 ** 6):06d}'


def _find_user(email: str):
    """Tài khoản đang hoạt động ứng với email (không phân biệt hoa thường) hoặc None."""
    if not email:
        return None
    return get_user_model().objects.filter(email__iexact=email, is_active=True).order_by('pk').first()


def _ttl_minutes() -> int:
    return settings.PASSWORD_RESET_OTP_TTL_MINUTES


def sent_message(email: str) -> str:
    return MSG_SENT.format(masked=mask_email(email), ttl=_ttl_minutes())


def short_user_agent(ua: str) -> str:
    """Rút gọn User-Agent thành 'Chrome trên Windows' cho email thông báo."""
    ua = ua or ''
    browser = next((name for key, name in [('Edg/', 'Edge'), ('OPR/', 'Opera'), ('CocCoc', 'Cốc Cốc'), ('Firefox/', 'Firefox'),
                                            ('Chrome/', 'Chrome'), ('Safari/', 'Safari')] if key in ua), 'Trình duyệt')
    system = next((name for key, name in [('iPhone', 'iPhone'), ('iPad', 'iPad'), ('Android', 'Android'), ('Windows', 'Windows'),
                                           ('Mac OS X', 'macOS'), ('Linux', 'Linux')] if key in ua), '')
    return f'{browser} trên {system}' if system else browser


# ------------------------------------------------------------------ giới hạn gửi (đếm trong CSDL)
def can_resend(email: str, ip: str | None) -> tuple[bool, int, str]:
    """(được gửi?, số giây phải chờ, thông báo lỗi). Áp dụng như nhau dù email có tồn tại hay không."""
    now = timezone.now()
    hour_ago = now - timedelta(hours=1)
    email_hash = hash_email(email)
    last = PasswordResetRequest.objects.filter(email_hash=email_hash).order_by('-created_at').first()
    cooldown = settings.PASSWORD_RESET_RESEND_COOLDOWN_SECONDS
    if last:
        left = int(cooldown - (now - last.created_at).total_seconds())
        if left > 0:
            return False, left, f'Vui lòng chờ {left} giây trước khi gửi lại mã.'
    if PasswordResetRequest.objects.filter(email_hash=email_hash, created_at__gte=hour_ago).count() >= settings.PASSWORD_RESET_MAX_PER_HOUR_EMAIL:
        return False, 0, 'Bạn đã yêu cầu quá nhiều mã cho email này. Vui lòng thử lại sau 1 giờ.'
    if ip and PasswordResetRequest.objects.filter(ip_address=ip, created_at__gte=hour_ago).count() >= settings.PASSWORD_RESET_MAX_PER_HOUR_IP:
        return False, 0, 'Có quá nhiều yêu cầu từ mạng của bạn. Vui lòng thử lại sau ít phút.'
    return True, 0, ''


def cooldown_left(email: str) -> int:
    """Số giây còn phải chờ để bấm "Gửi lại mã" (hiển thị đếm ngược, lấy từ server)."""
    last = PasswordResetRequest.objects.filter(email_hash=hash_email(email)).order_by('-created_at').first()
    if not last:
        return 0
    left = settings.PASSWORD_RESET_RESEND_COOLDOWN_SECONDS - (timezone.now() - last.created_at).total_seconds()
    return max(int(left + 0.999), 0)


# ------------------------------------------------------------------ bước 1: tạo + gửi mã
@dataclass
class RequestResult:
    ok: bool                 # True: chuyển sang bước 2 (kể cả email không tồn tại)
    message: str             # thông báo cho người dùng
    cooldown: int = 0        # giây chờ trước khi gửi lại
    email_failed: bool = False


def _site_url() -> str:
    return settings.SITE_URL or 'http://127.0.0.1:8888'


def _send_otp_email(user, email: str, code: str, via_admin: bool = False) -> None:
    from core.models import StoreSetting

    store = StoreSetting.get_solo()
    ctx = {
        'user': user, 'name': user.display_name, 'code': code, 'ttl': _ttl_minutes(), 'store': store,
        'site_url': _site_url(),
        'verify_url': f'{_site_url()}{reverse("accounts:password_reset_verify")}?email={quote(email)}' if via_admin else '',
    }
    subject = render_to_string('emails/password_reset_otp_subject.txt', ctx).strip()
    message = EmailMultiAlternatives(subject, render_to_string('emails/password_reset_otp.txt', ctx), None, [email])
    message.attach_alternative(render_to_string('emails/password_reset_otp.html', ctx), 'text/html')
    message.send(fail_silently=False)


def request_otp(email: str, ip: str | None, user_agent: str = '', *, via_admin: bool = False) -> RequestResult:
    """Ghi nhận 1 lượt yêu cầu; nếu là tài khoản hợp lệ thì tạo mã mới (hủy mọi mã cũ) và gửi email.

    ip=None khi quản trị viên bấm gửi hộ (không tính vào giới hạn theo IP của admin).
    """
    email = normalize_email(email)
    ok, left, error = can_resend(email, ip)
    if not ok:
        return RequestResult(False, error, cooldown=left)
    cooldown = settings.PASSWORD_RESET_RESEND_COOLDOWN_SECONDS
    PasswordResetRequest.objects.create(email_hash=hash_email(email), ip_address=ip or None)
    user = _find_user(email)
    if user is None:
        return RequestResult(True, sent_message(email), cooldown=cooldown)

    now = timezone.now()
    code = generate_code()
    with transaction.atomic():
        PasswordResetOTP.objects.filter(user=user, used_at__isnull=True, invalidated_at__isnull=True).update(invalidated_at=now)
        otp = PasswordResetOTP.objects.create(
            user=user, email=email, code_hash=hash_code(user.pk, code), expires_at=now + timedelta(minutes=_ttl_minutes()),
            ip_address=ip or None, user_agent=(user_agent or '')[:255])
    try:
        _send_otp_email(user, email, code, via_admin=via_admin)
    except Exception:  # noqa: BLE001 – SMTP lỗi: vô hiệu mã, báo người dùng thử lại
        logger.exception('Gửi email OTP đặt lại mật khẩu thất bại cho user id=%s', user.pk)
        PasswordResetOTP.objects.filter(pk=otp.pk).update(invalidated_at=timezone.now())
        return RequestResult(False, MSG_EMAIL_FAILED, email_failed=True)
    logger.info('Đã gửi OTP đặt lại mật khẩu cho user id=%s%s', user.pk, ' (quản trị viên gửi hộ)' if via_admin else '')
    return RequestResult(True, sent_message(email), cooldown=cooldown)


# ------------------------------------------------------------------ bước 2: xác minh mã
@dataclass
class VerifyResult:
    ok: bool
    message: str = ''
    otp: PasswordResetOTP | None = None
    token: str = ''


def _active_otp_qs(user):
    return PasswordResetOTP.objects.filter(user=user, used_at__isnull=True, invalidated_at__isnull=True,
                                           expires_at__gt=timezone.now())


def verify_otp(email: str, code: str) -> VerifyResult:
    code = re.sub(r'\D', '', code or '')
    if len(code) != 6:
        return VerifyResult(False, MSG_FORMAT)
    user = _find_user(normalize_email(email))
    if user is None:
        return VerifyResult(False, MSG_INVALID)
    max_attempts = settings.PASSWORD_RESET_OTP_MAX_ATTEMPTS
    with transaction.atomic():
        otp = _active_otp_qs(user).select_for_update().order_by('-created_at').first()
        if otp is None or otp.attempts >= max_attempts:
            return VerifyResult(False, MSG_INVALID)
        if not hmac.compare_digest(otp.code_hash, hash_code(user.pk, code)):
            PasswordResetOTP.objects.filter(pk=otp.pk).update(attempts=F('attempts') + 1)
            otp.refresh_from_db(fields=['attempts'])
            left = max_attempts - otp.attempts
            if left <= 0:
                PasswordResetOTP.objects.filter(pk=otp.pk).update(invalidated_at=timezone.now())
                return VerifyResult(False, MSG_TOO_MANY_ATTEMPTS)
            return VerifyResult(False, MSG_WRONG.format(left=left))
        token = secrets.token_urlsafe(32)
        otp.verified_at = timezone.now()
        otp.token_hash = hash_token(token)
        otp.save(update_fields=['verified_at', 'token_hash'])
    return VerifyResult(True, otp=otp, token=token)


def start_session(session, email: str) -> None:
    clear_session(session)
    session['pwreset_email'] = normalize_email(email)
    session['pwreset_started_at'] = timezone.now().isoformat()


def store_verified(session, result: VerifyResult) -> None:
    session['pwreset_token'] = result.token
    session['pwreset_otp_id'] = result.otp.pk


def clear_session(session) -> None:
    for key in SESSION_KEYS:
        session.pop(key, None)


# ------------------------------------------------------------------ bước 3: đặt mật khẩu mới
def check_reset_session(session) -> PasswordResetOTP | None:
    """OTP đã xác minh, chưa dùng/hủy, xác minh trong vòng PASSWORD_RESET_SESSION_MINUTES phút, token khớp. Có .user."""
    token, otp_id = session.get('pwreset_token'), session.get('pwreset_otp_id')
    if not token or not otp_id:
        return None
    otp = PasswordResetOTP.objects.select_related('user').filter(
        pk=otp_id, verified_at__isnull=False, used_at__isnull=True, invalidated_at__isnull=True).first()
    if otp is None or not otp.user.is_active or not otp.token_hash:
        return None
    if timezone.now() - otp.verified_at > timedelta(minutes=settings.PASSWORD_RESET_SESSION_MINUTES):
        return None
    if not hmac.compare_digest(otp.token_hash, hash_token(token)):
        return None
    if normalize_email(session.get('pwreset_email')) != normalize_email(otp.email):
        return None
    return otp


def _send_password_changed_email(user, ip: str, user_agent: str) -> None:
    from core.models import StoreSetting

    ctx = {'name': user.display_name, 'changed_at': timezone.localtime(), 'ip': ip or 'không xác định',
           'device': short_user_agent(user_agent), 'store': StoreSetting.get_solo(), 'site_url': _site_url()}
    message = EmailMultiAlternatives('[iParts Store] Mật khẩu tài khoản iParts Store của bạn vừa được thay đổi',
                                     render_to_string('emails/password_changed.txt', ctx), None, [user.email])
    message.attach_alternative(render_to_string('emails/password_changed.html', ctx), 'text/html')
    message.send(fail_silently=False)


def complete_reset(user, otp: PasswordResetOTP, new_password: str, request) -> None:
    """Đổi mật khẩu (các phiên đăng nhập cũ tự mất hiệu lực), đánh dấu mã đã dùng, xóa khóa đăng nhập, gửi email báo."""
    from core.utils import client_ip

    from .services import reset_login_failures

    ip = client_ip(request)
    now = timezone.now()
    with transaction.atomic():
        user.set_password(new_password)
        user.save(update_fields=['password'])
        PasswordResetOTP.objects.filter(pk=otp.pk).update(used_at=now)
        PasswordResetOTP.objects.filter(user=user, used_at__isnull=True, invalidated_at__isnull=True).exclude(
            pk=otp.pk).update(invalidated_at=now)
    for identifier in {user.email, user.username, otp.email}:
        if identifier:
            reset_login_failures(ip, identifier)
    clear_session(request.session)
    logger.info('User id=%s đã đặt lại mật khẩu bằng OTP', user.pk)
    try:
        _send_password_changed_email(user, ip, request.META.get('HTTP_USER_AGENT', ''))
    except Exception:  # noqa: BLE001 – không để lỗi email làm hỏng việc đổi mật khẩu
        logger.exception('Không gửi được email báo đổi mật khẩu cho user id=%s', user.pk)


def purge_old(days: int = 7) -> tuple[int, int]:
    """Xóa OTP và lượt yêu cầu cũ hơn `days` ngày (lệnh don_otp_het_han)."""
    cutoff = timezone.now() - timedelta(days=days)
    otps = PasswordResetOTP.objects.filter(created_at__lt=cutoff).delete()[0]
    requests_ = PasswordResetRequest.objects.filter(created_at__lt=cutoff).delete()[0]
    return otps, requests_
