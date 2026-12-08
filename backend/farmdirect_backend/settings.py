"""
Django settings for farmdirect_backend project.
Using Django 5.2 (Latest LTS) with Supabase (PostgreSQL) Database Integration.
"""

import os
import secrets
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

# Load environment variables from .env (development convenience; Render uses Dashboard env vars)
load_dotenv(BASE_DIR / '.env')

# Default DEBUG to False unless explicitly set to True
DEBUG = os.getenv('DJANGO_DEBUG', 'False').lower() in ('true', '1', 'yes')


def _validate_and_load_production_secrets():
    """
    Validates mandatory production environment variables cleanly with clear guidance.
    In DEBUG=True local development mode, generates ephemeral in-memory secrets so no
    secrets are ever hardcoded in source control.
    """
    secret_key = (os.getenv('DJANGO_SECRET_KEY') or '').strip()
    otp_secret = (os.getenv('OTP_HMAC_SECRET') or '').strip()
    allowed_hosts_raw = (os.getenv('DJANGO_ALLOWED_HOSTS') or '').strip()

    if DEBUG:
        if not secret_key:
            secret_key = secrets.token_urlsafe(50)
        if not otp_secret:
            otp_secret = secrets.token_hex(32)
        if not allowed_hosts_raw:
            allowed_hosts_raw = 'localhost,127.0.0.1,.onrender.com'
        return secret_key, otp_secret.encode('utf-8'), allowed_hosts_raw

    missing = []
    if not secret_key:
        missing.append('DJANGO_SECRET_KEY')
    if not otp_secret:
        missing.append('OTP_HMAC_SECRET')
    if not allowed_hosts_raw:
        missing.append('DJANGO_ALLOWED_HOSTS')

    if missing:
        raise ValueError(
            f"CRITICAL: Missing required production environment variable(s): {', '.join(missing)}. "
            "Configure them in your Render Web Service -> Environment Variables. "
            "Generate OTP_HMAC_SECRET with: python -c \"import secrets; print(secrets.token_hex(32))\""
        )

    return secret_key, otp_secret.encode('utf-8'), allowed_hosts_raw


SECRET_KEY, OTP_HMAC_SECRET, _raw_allowed_hosts = _validate_and_load_production_secrets()
ALLOWED_HOSTS = [h.strip() for h in _raw_allowed_hosts.split(',') if h.strip()]

# Explicit CORS & CSRF Configuration (normalize trailing slashes, never allow '*' in production)
_raw_cors = os.getenv('DJANGO_CORS_ALLOWED_ORIGINS') or os.getenv('CORS_ALLOWED_ORIGINS') or (
    'http://localhost:5173,http://127.0.0.1:5173' if DEBUG else ''
)
CORS_ALLOWED_ORIGINS = [
    origin.strip().rstrip('/') for origin in _raw_cors.split(',') if origin.strip()
]
if not DEBUG and '*' in CORS_ALLOWED_ORIGINS:
    raise ValueError("CRITICAL: Wildcard '*' is forbidden in DJANGO_CORS_ALLOWED_ORIGINS in production.")

_raw_csrf = os.getenv('DJANGO_CSRF_TRUSTED_ORIGINS') or os.getenv('CSRF_TRUSTED_ORIGINS') or (
    'http://localhost:5173,http://127.0.0.1:5173' if DEBUG else ''
)
CSRF_TRUSTED_ORIGINS = [
    origin.strip().rstrip('/') for origin in _raw_csrf.split(',') if origin.strip()
]

# Application definition
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'api.apps.ApiConfig',
]

try:
    import whitenoise
    _HAS_WHITENOISE = True
except ImportError:
    _HAS_WHITENOISE = False

MIDDLEWARE = [
    'api.middleware.CORSMiddleware',
    'django.middleware.security.SecurityMiddleware',
]

if _HAS_WHITENOISE:
    MIDDLEWARE.append('whitenoise.middleware.WhiteNoiseMiddleware')

MIDDLEWARE.extend([
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
])

ROOT_URLCONF = 'farmdirect_backend.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'farmdirect_backend.wsgi.application'

DATABASE_URL = os.getenv('DATABASE_URL')
if DATABASE_URL:
    try:
        import dj_database_url
        DATABASES = {
            'default': dj_database_url.config(
                default=DATABASE_URL,
                conn_max_age=600,
                conn_health_checks=True
            )
        }
    except ImportError:
        DATABASES = {
            'default': {
                'ENGINE': 'django.db.backends.sqlite3',
                'NAME': BASE_DIR / 'db.sqlite3',
            }
        }
else:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': BASE_DIR / 'db.sqlite3',
        }
    }

CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
        'LOCATION': 'farmdirect-default-cache',
    }
}

# Production Security Headers & SSL Settings
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
X_FRAME_OPTIONS = 'DENY'
SECURE_CONTENT_TYPE_NOSNIFF = True

if not DEBUG:
    SECURE_SSL_REDIRECT = os.getenv('DJANGO_SECURE_SSL_REDIRECT', 'True').lower() in ('true', '1', 'yes')
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = int(os.getenv('DJANGO_SECURE_HSTS_SECONDS', '31536000'))
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True

# Supabase Cloud Configuration (No hardcoded secrets)
SUPABASE_URL = os.getenv('SUPABASE_URL', 'https://dqvuxqcpvkjmnslxnvrp.supabase.co').rstrip('/')
SUPABASE_KEY = os.getenv('SUPABASE_KEY', '')
SUPABASE_SERVICE_ROLE_KEY = os.getenv('SUPABASE_SERVICE_ROLE_KEY', '')

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'Asia/Kolkata'
USE_I18N = True
USE_TZ = True

STATIC_URL = 'static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'

if _HAS_WHITENOISE:
    STORAGES = {
        'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
        'staticfiles': {'BACKEND': 'whitenoise.storage.CompressedManifestStaticFilesStorage'},
    }

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'
