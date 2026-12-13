"""Cấu hình Django cho iParts Store. Mọi giá trị nhạy cảm / theo môi trường đọc từ file .env.

Local (Windows, runserver 8888): không cần biến mới – DEBUG mặc định True, DB là db.sqlite3 cạnh manage.py.
Server (Azure VM): .env đặt DEBUG=False, SQLITE_PATH, MEDIA_ROOT, SITE_URL... – xem docs/DEPLOY_VM.md.
"""

import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / '.env')


def env(name: str, default: str = '') -> str:
    return os.getenv(name, default).strip()


def env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in ('1', 'true', 'yes', 'on')


def env_list(name: str, default: str = '') -> list[str]:
    return [item.strip() for item in env(name, default).split(',') if item.strip()]


DEBUG = env_bool('DEBUG', True)  # server PHẢI đặt DEBUG=False (deploy.sh kiểm tra)
SECRET_KEY = env('SECRET_KEY')
if not SECRET_KEY:
    if DEBUG:
        SECRET_KEY = 'dev-only-insecure-key-change-me'
    else:
        raise ImproperlyConfigured('Thiếu SECRET_KEY trong file .env (bắt buộc khi DEBUG=False).')

ALLOWED_HOSTS = env_list('ALLOWED_HOSTS', '127.0.0.1,localhost')
# API/AJAX bị lỗi CSRF trả JSON 403 thay vì trang HTML
CSRF_FAILURE_VIEW = 'core.views.csrf_failure'
CSRF_TRUSTED_ORIGINS = env_list('CSRF_TRUSTED_ORIGINS', 'http://127.0.0.1:8888,http://localhost:8888')

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.sites',
    'django.contrib.humanize',
    'allauth',
    'allauth.account',
    'allauth.socialaccount',
    'allauth.socialaccount.providers.google',
    'core',
    'accounts',
    'products',
    'inventory',
    'promotions',
    'cart',
    'orders',
    'payments',
    'reviews',
    'chatbot',
    'dashboard',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'allauth.account.middleware.AccountMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.template.context_processors.media',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'core.context_processors.store',
            ],
            'builtins': ['core.templatetags.iparts'],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'

# SQLite: trên server file DB nằm NGOÀI thư mục code (SQLITE_PATH=/home/iparts/data/db.sqlite3).
# WAL mode được bật khi mở kết nối (core/apps.py) để đọc/ghi đồng thời tốt hơn.
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': env('SQLITE_PATH') or BASE_DIR / 'db.sqlite3',
        'OPTIONS': {'timeout': 20},
    }
}

CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
        'LOCATION': 'iparts',
    }
}

AUTH_USER_MODEL = 'accounts.User'
AUTHENTICATION_BACKENDS = [
    'accounts.backends.EmailOrUsernameBackend',
    'allauth.account.auth_backends.AuthenticationBackend',
]

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator', 'OPTIONS': {'min_length': 8}},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
    {'NAME': 'accounts.validators.LetterAndDigitValidator'},
]

LANGUAGE_CODE = 'vi'
LOCALE_PATHS = [BASE_DIR / 'locale']  # Bản dịch bổ sung cho chuỗi admin Django còn thiếu tiếng Việt
TIME_ZONE = 'Asia/Ho_Chi_Minh'
USE_I18N = True
USE_TZ = True

STATIC_URL = '/static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'
MEDIA_URL = '/media/'
MEDIA_ROOT = Path(env('MEDIA_ROOT')) if env('MEDIA_ROOT') else BASE_DIR / 'media'
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Gốc URL công khai (vd https://iparts.example.com) – dùng cho URL tuyệt đối khi không có request
# (return/IPN URL của VNPay/MoMo, link trong email gửi từ lệnh nền). Local để trống.
SITE_URL = env('SITE_URL').rstrip('/')
_BASE_URL = SITE_URL or 'http://127.0.0.1:8888'

# Giới hạn upload 5 MB
MAX_UPLOAD_SIZE = 5 * 1024 * 1024
DATA_UPLOAD_MAX_MEMORY_SIZE = MAX_UPLOAD_SIZE + 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = MAX_UPLOAD_SIZE

SITE_ID = 1
LOGIN_URL = '/dang-nhap/'
LOGIN_REDIRECT_URL = '/'
LOGOUT_REDIRECT_URL = '/'

# ---- Email ----
EMAIL_BACKEND = env('EMAIL_BACKEND', 'django.core.mail.backends.console.EmailBackend')
EMAIL_HOST = env('EMAIL_HOST', 'smtp.gmail.com')
EMAIL_PORT = int(env('EMAIL_PORT', '587') or 587)
EMAIL_HOST_USER = env('EMAIL_HOST_USER')
EMAIL_HOST_PASSWORD = env('EMAIL_HOST_PASSWORD')
EMAIL_USE_TLS = env_bool('EMAIL_USE_TLS', True)
EMAIL_TIMEOUT = int(env('EMAIL_TIMEOUT', '15') or 15)  # SMTP treo không làm treo worker Gunicorn
# Gmail từ chối / đổi người gửi nếu khác tài khoản đăng nhập SMTP -> mặc định gửi bằng chính EMAIL_HOST_USER
DEFAULT_FROM_EMAIL = env('DEFAULT_FROM_EMAIL') or (
    f'iParts Store <{EMAIL_HOST_USER}>' if EMAIL_HOST_USER else 'iParts Store <no-reply@iparts.local>')
SMTP_CONFIGURED = bool(EMAIL_HOST_USER and EMAIL_HOST_PASSWORD)
PASSWORD_RESET_TIMEOUT = 3600

# ---- Quên mật khẩu bằng mã OTP qua email (accounts/password_reset.py) – mọi giới hạn đếm trong CSDL ----
PASSWORD_RESET_OTP_TTL_MINUTES = int(env('PASSWORD_RESET_OTP_TTL_MINUTES', '10') or 10)  # hạn mã
PASSWORD_RESET_OTP_MAX_ATTEMPTS = 5          # số lần nhập sai tối đa cho 1 mã
PASSWORD_RESET_RESEND_COOLDOWN_SECONDS = 60  # chờ giữa 2 lần gửi
PASSWORD_RESET_MAX_PER_HOUR_EMAIL = 5        # tối đa mã / email / giờ
PASSWORD_RESET_MAX_PER_HOUR_IP = 20          # tối đa yêu cầu / IP / giờ
PASSWORD_RESET_SESSION_MINUTES = 10          # thời gian được phép ở bước 3 sau khi xác minh

# ---- allauth / Google OAuth ----
ACCOUNT_LOGIN_METHODS = {'email', 'username'}
ACCOUNT_SIGNUP_FIELDS = ['email*', 'username*', 'password1*', 'password2*']
ACCOUNT_EMAIL_VERIFICATION = 'none'
ACCOUNT_ADAPTER = 'accounts.adapters.AccountAdapter'
SOCIALACCOUNT_ADAPTER = 'accounts.adapters.SocialAccountAdapter'
SOCIALACCOUNT_LOGIN_ON_GET = True
SOCIALACCOUNT_AUTO_SIGNUP = True
SOCIALACCOUNT_EMAIL_AUTHENTICATION = True
SOCIALACCOUNT_EMAIL_AUTHENTICATION_AUTO_CONNECT = True
GOOGLE_CLIENT_ID = env('GOOGLE_CLIENT_ID')
GOOGLE_CLIENT_SECRET = env('GOOGLE_CLIENT_SECRET')
GOOGLE_OAUTH_CONFIGURED = bool(GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET)
SOCIALACCOUNT_PROVIDERS = {
    'google': {
        'SCOPE': ['profile', 'email'],
        'AUTH_PARAMS': {'prompt': 'select_account'},
        'APP': {'client_id': GOOGLE_CLIENT_ID, 'secret': GOOGLE_CLIENT_SECRET, 'key': ''},
    },
}
if not GOOGLE_OAUTH_CONFIGURED:
    SOCIALACCOUNT_PROVIDERS['google'].pop('APP')

# ---- Gemini ----
GEMINI_API_KEY = env('GEMINI_API_KEY')
GEMINI_MODEL = env('GEMINI_MODEL', 'gemini-3.8-flash')
GEMINI_TIMEOUT_SECONDS = int(env('GEMINI_TIMEOUT_SECONDS', '20') or 20)
# Tăng tốc chatbot (gói free): thử lần lượt các model miễn phí, mỗi model có hạn mức riêng.
# Model bị 429 (hết lượt/phút) hoặc không tồn tại sẽ tạm bỏ qua rồi chuyển sang model kế tiếp ngay.
GEMINI_MODELS = env_list('GEMINI_MODELS', 'gemini-3.1-flash-lite,gemini-3.5-flash,gemini-2.5-flash-lite,gemini-2.5-flash')
GEMINI_THINKING_LEVEL = env('GEMINI_THINKING_LEVEL', 'minimal')  # Model Gemini 3: suy nghĩ tối thiểu -> nhanh
GEMINI_CALL_TIMEOUT_SECONDS = int(env('GEMINI_CALL_TIMEOUT_SECONDS', '12') or 12)  # Mỗi lần gọi
GEMINI_TOTAL_BUDGET_SECONDS = int(env('GEMINI_TOTAL_BUDGET_SECONDS', '25') or 25)  # Cả câu trả lời
GEMINI_MAX_OUTPUT_TOKENS = int(env('GEMINI_MAX_OUTPUT_TOKENS', '1024') or 1024)

# ---- Thanh toán ----
VNPAY_TMN_CODE = env('VNPAY_TMN_CODE')
VNPAY_HASH_SECRET = env('VNPAY_HASH_SECRET')
# Dòng để trống trong .env vẫn dùng URL sandbox mặc định (os.getenv trả '' chứ không trả default)
VNPAY_PAYMENT_URL = env('VNPAY_PAYMENT_URL') or 'https://sandbox.vnpaytest.vn/paymentv2/vpcpay.html'
# Return/IPN URL: đặt riêng trong .env nếu cần, không thì tự ghép từ SITE_URL (local: http://127.0.0.1:8888)
VNPAY_RETURN_URL = env('VNPAY_RETURN_URL') or f'{_BASE_URL}/thanh-toan/vnpay/return/'
MOMO_PARTNER_CODE = env('MOMO_PARTNER_CODE')
MOMO_ACCESS_KEY = env('MOMO_ACCESS_KEY')
MOMO_SECRET_KEY = env('MOMO_SECRET_KEY')
MOMO_ENDPOINT = env('MOMO_ENDPOINT', 'https://test-payment.momo.vn/v2/gateway/api/create')
MOMO_REDIRECT_URL = env('MOMO_REDIRECT_URL') or f'{_BASE_URL}/thanh-toan/momo/return/'
MOMO_IPN_URL = env('MOMO_IPN_URL') or f'{_BASE_URL}/thanh-toan/momo/ipn/'
MOMO_REQUEST_TYPE = env('MOMO_REQUEST_TYPE', 'captureWallet')  # captureWallet | payWithATM | payWithMethod
PAYMENT_TIMEOUT_MINUTES = 15

# ===== Chuyển khoản ngân hàng VietQR + xác nhận tự động qua webhook SePay =====
BANK_TRANSFER_ENABLED = env_bool('BANK_TRANSFER_ENABLED', False)
BANK_BIN_CODE = env('BANK_BIN_CODE', 'MB')            # mã ngân hàng VietQR: MB, VCB, TCB... (có thể ghi đè trong Cài đặt)
BANK_ACCOUNT_NO = env('BANK_ACCOUNT_NO')
BANK_ACCOUNT_NAME = env('BANK_ACCOUNT_NAME')          # IN HOA, không dấu
PAYMENT_CODE_PREFIX = (env('PAYMENT_CODE_PREFIX', 'IPS') or 'IPS').upper()  # phải trùng cấu hình bên SePay
BANK_TRANSFER_EXPIRE_MINUTES = int(env('BANK_TRANSFER_EXPIRE_MINUTES', '15') or 15)

# Đơn đã duyệt tự chuyển bước (Đã xác nhận -> Chuẩn bị -> Đang giao -> Giao thành công; Giao không thành công ->
# Đang hoàn về -> Đã hoàn về) sau mỗi N giây kể từ lần đổi trạng thái gần nhất. 0 = tắt (admin bấm tay từng bước).
ORDER_AUTO_PROGRESS_SECONDS = max(0, int(env('ORDER_AUTO_PROGRESS_SECONDS', '15') or 0))
SEPAY_WEBHOOK_API_KEY = env('SEPAY_WEBHOOK_API_KEY')  # CHỈ để trong .env – không lưu DB, không hiện lên giao diện

# ---- Bảo mật ----
SESSION_COOKIE_HTTPONLY = True
X_FRAME_OPTIONS = 'DENY'
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = 'same-origin'
if not DEBUG:
    # Chạy sau Nginx (HTTPS Let's Encrypt): tin header X-Forwarded-Proto / X-Forwarded-Host do Nginx đặt
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
    USE_X_FORWARDED_HOST = True
    SESSION_COOKIE_SECURE = env_bool('SESSION_COOKIE_SECURE', True)
    CSRF_COOKIE_SECURE = env_bool('CSRF_COOKIE_SECURE', True)
    SECURE_SSL_REDIRECT = env_bool('SECURE_SSL_REDIRECT', False)  # Nginx đã redirect http -> https
    SECURE_HSTS_SECONDS = int(env('SECURE_HSTS_SECONDS', '0') or 0)
    SECURE_HSTS_INCLUDE_SUBDOMAINS = env_bool('SECURE_HSTS_INCLUDE_SUBDOMAINS', False)
    ACCOUNT_DEFAULT_HTTP_PROTOCOL = 'https'  # allauth: link callback Google dùng https

# ---- Logging ----
# Console (stdout) để `journalctl -u iparts` xem được; file logs/app.log chỉ dùng ở local (LOG_TO_FILE=False để tắt).
LOG_DIR = BASE_DIR / 'logs'
LOG_TO_FILE = env_bool('LOG_TO_FILE', DEBUG)
if LOG_TO_FILE:
    LOG_DIR.mkdir(exist_ok=True)
_HANDLERS = ['file', 'console'] if LOG_TO_FILE else ['console']
_LOG_HANDLERS = {'console': {'class': 'logging.StreamHandler', 'formatter': 'verbose'}}
if LOG_TO_FILE:
    _LOG_HANDLERS['file'] = {
        'class': 'logging.handlers.RotatingFileHandler', 'filename': LOG_DIR / 'app.log',
        'maxBytes': 2 * 1024 * 1024, 'backupCount': 3, 'formatter': 'verbose', 'encoding': 'utf-8',
    }
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {'verbose': {'format': '{asctime} {levelname} {name}: {message}', 'style': '{'}},
    'handlers': _LOG_HANDLERS,
    'loggers': {
        'django': {'handlers': _HANDLERS, 'level': 'WARNING', 'propagate': False},
        'iparts': {'handlers': _HANDLERS, 'level': env('LOG_LEVEL', 'INFO') or 'INFO', 'propagate': False},
    },
    'root': {'handlers': ['console'], 'level': 'WARNING'},
}
