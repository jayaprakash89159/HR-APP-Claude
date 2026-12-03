"""Settings for running the test suite in CI (GitHub Actions) and locally.

python manage.py test --settings=worksphere.settings_ci

SQLite, local-memory cache, no HTTPS redirects. Tables are created straight
from the models (migrations are skipped) because the historical migrations
do not rebuild the current schema on an empty database.
"""
from .settings_check import *  # noqa: F401,F403

DEBUG = False
SECURE_SSL_REDIRECT = False
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
SECURE_HSTS_SECONDS = 0
CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
MEDIA_X_ACCEL = True
PASSWORD_HASHERS = ['django.contrib.auth.hashers.MD5PasswordHasher']  # faster tests
CELERY_TASK_ALWAYS_EAGER = True


class _NoMigrations(dict):
    def __contains__(self, item):
        return True

    def __getitem__(self, item):
        return None


MIGRATION_MODULES = _NoMigrations()
