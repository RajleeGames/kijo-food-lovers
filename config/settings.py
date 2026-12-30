from pathlib import Path
import os
from django.core.management.utils import get_random_secret_key

BASE_DIR = Path(__file__).resolve().parent.parent
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "").strip()
if not SECRET_KEY:
    key = BASE_DIR / ".local-key"
    if not key.exists():
        key.write_text(get_random_secret_key())
    SECRET_KEY = key.read_text().strip()
DEBUG = True
ALLOWED_HOSTS = ["localhost", "127.0.0.1"]
ROOT_URLCONF = "config.urls"
INSTALLED_APPS = [
    "django.contrib." + x
    for x in ["auth", "contenttypes", "sessions", "messages", "staticfiles"]
] + ["core"]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
TEMPLATES = [
    dict(
        BACKEND="django.template.backends.django.DjangoTemplates",
        DIRS=[BASE_DIR / "templates"],
        APP_DIRS=True,
        OPTIONS=dict(
            context_processors=[
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "core.context_processors.shop_context",
            ]
        ),
    )
]
DATABASES = {
    "default": dict(
        ENGINE="django.db.backends.sqlite3",
        NAME=BASE_DIR / "kijo.sqlite3",
        OPTIONS={"transaction_mode": "IMMEDIATE", "timeout": 15},
    )
}
TIME_ZONE = "Africa/Dar_es_Salaam"
USE_TZ = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
WSGI_APPLICATION = "config.wsgi.application"
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"
LOGIN_URL = "/login/"
LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "/login/"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation." + x + "Validator"}
    for x in [
        "MinimumLength",
        "CommonPassword",
        "NumericPassword",
        "UserAttributeSimilarity",
    ]
]

INSTALLED_APPS.append('django.contrib.admin')
QZ_CERT_PATH=BASE_DIR/'qz'/'digital-certificate.txt'
QZ_PRIVATE_KEY_PATH=BASE_DIR/'qz'/'private-key.pem'
MIDDLEWARE.append('core.orders.StockGuard')

TEMPLATES[0]['OPTIONS']['builtins']=['core.templatetags.kijolang']
MIDDLEWARE.insert(2,'core.orders.Language')
LANGUAGE_CODE='en'
MIDDLEWARE.insert(MIDDLEWARE.index('core.orders.StockGuard'), 'core.branch_middleware.BranchMiddleware')

# Separate per-client credentials; never store them in the database or source.
KIJO_BEEM_API_KEY = os.environ.get('KIJO_BEEM_API_KEY','').strip()
KIJO_BEEM_SECRET_KEY = os.environ.get('KIJO_BEEM_SECRET_KEY','').strip()
KIJO_SMS_LIVE_ENABLED = os.environ.get('KIJO_SMS_LIVE_ENABLED','').strip().lower() in ('1','true','yes')
KIJO_SMS_AUTOMATION_ENABLED = os.environ.get('KIJO_SMS_AUTOMATION_ENABLED','').strip().lower() in ('1','true','yes')
