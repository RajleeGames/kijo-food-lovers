"""Production settings, intentionally separate from local runserver settings."""
import os
from pathlib import Path
from django.core.exceptions import ImproperlyConfigured

_secret = os.environ.get('DJANGO_SECRET_KEY', '').strip()
if len(_secret) < 50 or len(set(_secret)) < 5:
    raise ImproperlyConfigured('Set a strong DJANGO_SECRET_KEY in the server environment.')
from .settings import *

SECRET_KEY = _secret
DEBUG = False
ALLOWED_HOSTS = ['kijofoodlovers.store', 'www.kijofoodlovers.store']
CSRF_TRUSTED_ORIGINS = ['https://kijofoodlovers.store', 'https://www.kijofoodlovers.store']
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': Path(os.environ.get('KIJO_DB_PATH', '/var/lib/kijo-food-lovers/db/kijo.sqlite3')),
        'OPTIONS': {'transaction_mode': 'IMMEDIATE', 'timeout': 30},
    }
}
MEDIA_ROOT = Path(os.environ.get('KIJO_MEDIA_ROOT', '/var/lib/kijo-food-lovers/media'))
STATIC_ROOT = BASE_DIR / 'staticfiles'
QZ_CERT_PATH = Path(os.environ.get('KIJO_QZ_CERT_PATH','/etc/kijo-food-lovers/qz/digital-certificate.txt'))
QZ_PRIVATE_KEY_PATH = Path(os.environ.get('KIJO_QZ_PRIVATE_KEY_PATH','/etc/kijo-food-lovers/qz/private-key.pem'))
KIJO_DEMO = False

# Gunicorn must only listen on loopback; Nginx sets this trusted header.
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
SECURE_SSL_REDIRECT = True
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_SAMESITE = 'Lax'
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = 'same-origin'
X_FRAME_OPTIONS = 'DENY'
# Short initial HSTS so a brand-new deployment can be corrected without a long lockout.
SECURE_HSTS_SECONDS = 3600
SECURE_HSTS_INCLUDE_SUBDOMAINS = False
SECURE_HSTS_PRELOAD = False
FILE_UPLOAD_PERMISSIONS = 0o640
FILE_UPLOAD_DIRECTORY_PERMISSIONS = 0o2750
