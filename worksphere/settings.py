"""
WorkSphere HR - Django Settings (Final Clean Version)
Uses os.environ only - avoids all URL parsing bugs
"""
import os
import sys
from pathlib import Path
from datetime import timedelta

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent

DEBUG = os.environ.get('DEBUG', 'False') == 'True'
_RUNNING_CHECKS = len(sys.argv) > 1 and sys.argv[1] in ('test', 'check')

# Secrets must come from the environment (.env). Only DEBUG/test runs get a
# throwaway fallback so a missing variable can never ship a known key.
SECRET_KEY = os.environ.get('SECRET_KEY', '')
if not SECRET_KEY:
    if DEBUG or _RUNNING_CHECKS:
        SECRET_KEY = 'django-insecure-local-development-only-key-do-not-use-in-production'
    else:
        raise ImproperlyConfigured('SECRET_KEY environment variable is required when DEBUG is False.')
ALLOWED_HOSTS = os.environ.get(
    'ALLOWED_HOSTS',
    'localhost,127.0.0.1,0.0.0.0,testserver,django,nginx,worksphere_django'
).split(',')

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.humanize',
    # Third party
    'rest_framework',
    'rest_framework_simplejwt',
    'rest_framework_simplejwt.token_blacklist',
    'corsheaders',
    'django_filters',
    'django_celery_beat',
    'django_celery_results',
    'drf_spectacular',
    # Local - authentication MUST be before any app referencing auth_users
    'apps.authentication',
    'apps.employees',
    'apps.shifts',
    'apps.attendance',
    'apps.leave_management',
    'apps.workflow',
    'apps.payroll',
    'apps.notifications',
    'apps.audit',
    'apps.dashboard',
    'apps.hr_admin',
    'apps.reports',
    'apps.api',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'apps.audit.middleware.AuditMiddleware',
]

ROOT_URLCONF = 'worksphere.urls'

TEMPLATES = [{
    'BACKEND': 'django.template.backends.django.DjangoTemplates',
    'DIRS': [BASE_DIR / 'templates'],
    'APP_DIRS': True,
    'OPTIONS': {
        'context_processors': [
            'django.template.context_processors.debug',
            'django.template.context_processors.request',
            'django.contrib.auth.context_processors.auth',
            'django.contrib.messages.context_processors.messages',
            'apps.dashboard.context_processors.worksphere_settings',
            'apps.dashboard.context_processors.records_nav',
            'apps.employees.self_service.employee_menus',
            'apps.employees.approvals_web.approvals_count',
        ],
    },
}]

WSGI_APPLICATION = 'worksphere.wsgi.application'

DATABASES = {
    'default': {
        'ENGINE':   'django.db.backends.postgresql',
        'NAME':     os.environ.get('DB_NAME',     'worksphere_hr'),
        'USER':     os.environ.get('DB_USER',     'worksphere'),
        'PASSWORD': os.environ.get('DB_PASSWORD', ''),
        'HOST':     os.environ.get('DB_HOST',     'postgres'),
        'PORT':     os.environ.get('DB_PORT',     '5432'),
        'CONN_MAX_AGE': 60,
        'OPTIONS': {'connect_timeout': 10},
    }
}

REDIS_URL = os.environ.get('REDIS_URL', 'redis://redis:6379/0')

CACHES = {
    'default': {
        'BACKEND': 'django_redis.cache.RedisCache',
        'LOCATION': REDIS_URL,
        'OPTIONS': {
            'CLIENT_CLASS': 'django_redis.client.DefaultClient',
            'SOCKET_CONNECT_TIMEOUT': 5,
            'SOCKET_TIMEOUT': 5,
            'RETRY_ON_TIMEOUT': True,
        }
    }
}

SESSION_ENGINE = 'django.contrib.sessions.backends.db'

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
     'OPTIONS': {'min_length': 8}},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

AUTH_USER_MODEL = 'authentication.User'

AUTHENTICATION_BACKENDS = [
    'apps.authentication.backends.EmailAuthBackend',
    'django.contrib.auth.backends.ModelBackend',
]

LANGUAGE_CODE = 'en-us'
TIME_ZONE     = os.environ.get('TIME_ZONE', 'Asia/Kolkata')
USE_I18N      = True
USE_TZ        = True

STATIC_URL  = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
STATICFILES_DIRS = [BASE_DIR / 'static']
MEDIA_URL   = '/media/'
MEDIA_ROOT  = BASE_DIR / 'media'

DEFAULT_AUTO_FIELD  = 'django.db.models.BigAutoField'
LOGIN_URL           = '/auth/login/'
LOGIN_REDIRECT_URL  = '/'
LOGOUT_REDIRECT_URL = '/auth/login/'

REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'rest_framework_simplejwt.authentication.JWTAuthentication',
        'rest_framework.authentication.SessionAuthentication',
    ],
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticated',
    ],
    'DEFAULT_FILTER_BACKENDS': [
        'django_filters.rest_framework.DjangoFilterBackend',
        'rest_framework.filters.SearchFilter',
        'rest_framework.filters.OrderingFilter',
    ],
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': 25,
    'DEFAULT_SCHEMA_CLASS': 'drf_spectacular.openapi.AutoSchema',
    'EXCEPTION_HANDLER': 'apps.api.utils.custom_exception_handler',
    'DEFAULT_THROTTLE_CLASSES': [
        'rest_framework.throttling.AnonRateThrottle',
        'rest_framework.throttling.UserRateThrottle',
        'rest_framework.throttling.ScopedRateThrottle',
    ],
    'DEFAULT_THROTTLE_RATES': {
        'anon': os.environ.get('THROTTLE_ANON', '60/minute'),
        'user': os.environ.get('THROTTLE_USER', '600/minute'),
        'login': os.environ.get('THROTTLE_LOGIN', '10/minute'),
    },
}

SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME':    timedelta(hours=8),
    'REFRESH_TOKEN_LIFETIME':   timedelta(days=7),
    'ROTATE_REFRESH_TOKENS':    True,
    'BLACKLIST_AFTER_ROTATION': True,
    'UPDATE_LAST_LOGIN':        True,
    'ALGORITHM':                'HS256',
    'AUTH_HEADER_TYPES':        ('Bearer',),
}

# Only listed origins may call the API from a browser. The web UI is
# same-origin and the native mobile app does not use CORS.
CORS_ALLOW_ALL_ORIGINS  = False
CORS_ALLOWED_ORIGINS    = [x.strip() for x in os.environ.get('CORS_ALLOWED_ORIGINS', '').split(',') if x.strip()]
CORS_ALLOW_CREDENTIALS  = True

_csrf = os.environ.get(
    'CSRF_TRUSTED_ORIGINS',
    'http://localhost,http://localhost:8000,http://127.0.0.1:8000'
)
CSRF_TRUSTED_ORIGINS = [x.strip() for x in _csrf.split(',') if x.strip()]

CELERY_BROKER_URL      = os.environ.get('CELERY_BROKER_URL',    'redis://redis:6379/1')
CELERY_RESULT_BACKEND  = os.environ.get('CELERY_RESULT_BACKEND','redis://redis:6379/2')
CELERY_ACCEPT_CONTENT   = ['json']
CELERY_TASK_SERIALIZER  = 'json'
CELERY_RESULT_SERIALIZER= 'json'
CELERY_TIMEZONE         = TIME_ZONE
CELERY_BEAT_SCHEDULER   = 'django_celery_beat.schedulers:DatabaseScheduler'
CELERY_TASK_TRACK_STARTED = True

EMAIL_BACKEND       = os.environ.get('EMAIL_BACKEND', 'django.core.mail.backends.console.EmailBackend')
EMAIL_HOST          = os.environ.get('EMAIL_HOST', '')
EMAIL_PORT          = int(os.environ.get('EMAIL_PORT', '587'))
EMAIL_HOST_USER     = os.environ.get('EMAIL_HOST_USER', '')
EMAIL_HOST_PASSWORD = os.environ.get('EMAIL_HOST_PASSWORD', '')
EMAIL_USE_TLS       = True
DEFAULT_FROM_EMAIL  = 'noreply@worksphere.hr'

SPECTACULAR_SETTINGS = {
    'TITLE':       'WorkSphere HR API',
    'DESCRIPTION': 'Enterprise HRMS Platform',
    'VERSION':     '1.0.0',
    'SERVE_INCLUDE_SCHEMA': False,
    'SERVE_PERMISSIONS': ['rest_framework.permissions.IsAuthenticated'],
}

# nginx terminates TLS and always sets X-Forwarded-Proto ($scheme).
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

# Set USE_TLS=True in production once nginx serves HTTPS (docker-compose.tls.yml).
USE_TLS = os.environ.get('USE_TLS', 'False') == 'True'
SECURE_SSL_REDIRECT   = USE_TLS
SECURE_REDIRECT_EXEMPT = [r'^health/$']
SESSION_COOKIE_SECURE = USE_TLS
CSRF_COOKIE_SECURE    = USE_TLS
SECURE_HSTS_SECONDS   = int(os.environ.get('HSTS_SECONDS', '31536000')) if USE_TLS else 0
SECURE_HSTS_INCLUDE_SUBDOMAINS = False
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = 'same-origin'
SESSION_COOKIE_HTTPONLY = True
X_FRAME_OPTIONS       = 'SAMEORIGIN'

# Uploaded files are served only after a permission check (apps.api.media_views).
# In production nginx streams the file via X-Accel-Redirect; with DEBUG (runserver)
# Django streams it itself.
MEDIA_X_ACCEL = os.environ.get('MEDIA_X_ACCEL', 'False' if DEBUG else 'True') == 'True'

# Approval routing (see apps/workflow/approval_policy.py).
APPROVALS_MANAGER_ONLY = os.environ.get('APPROVALS_MANAGER_ONLY', 'False') == 'True'
LEAVE_APPROVAL_LEVELS = int(os.environ.get('LEAVE_APPROVAL_LEVELS', '2'))

WORKSPHERE = {
    'COMPANY_NAME':    os.environ.get('COMPANY_NAME', 'WorkSphere HR'),
    'COMPANY_WEBSITE': os.environ.get('COMPANY_WEBSITE', 'http://localhost'),
    'SUPPORT_EMAIL':   'support@worksphere.hr',
    'CURRENCY_SYMBOL': '₹',
    'WORKING_HOURS_PER_DAY':   8,
    'WORKING_DAYS_PER_WEEK':   5,
    'ATTENDANCE_GRACE_PERIOD': 15,
    'GEO_FENCE_RADIUS':        300,
    'FINANCIAL_YEAR_START_MONTH': 4,
    'MAX_FILE_UPLOAD_SIZE': 10 * 1024 * 1024,
    'ALLOWED_FILE_TYPES': ['pdf', 'jpg', 'jpeg', 'png', 'doc', 'docx', 'xls', 'xlsx'],
}

# Statutory payroll rates (PF, ESI, PT, LWF, income tax) are stored in the
# database: see apps.payroll StatutorySetting and related models.

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {'console': {'class': 'logging.StreamHandler'}},
    'root': {'handlers': ['console'], 'level': 'INFO'},
    'loggers': {
        'django':    {'handlers': ['console'], 'level': 'INFO',    'propagate': False},
        'django.db': {'handlers': ['console'], 'level': 'WARNING', 'propagate': False},
    },
}
