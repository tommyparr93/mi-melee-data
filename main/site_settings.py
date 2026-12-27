"""Feature switches edited in Django admin (SiteSettings, one row).

Read with get_site_settings() or feature_enabled('elo_page'). The row is cached
for CACHE_SECONDS per process, so a change in admin reaches every gunicorn
worker within that time. Saving the row clears this process's copy at once.

Views: decorate with @feature_required('elo_page'), which returns 404 when the
switch is off. Templates: every page gets `features` from the context processor
(main.context_processors.site_features), e.g. {% if features.elo_page %}.
"""
from functools import wraps

from django.core.cache import cache
from django.http import Http404

CACHE_KEY = 'site_settings:v1'
CACHE_SECONDS = 30


def get_site_settings():
    from main.models import SiteSettings
    obj = cache.get(CACHE_KEY)
    if obj is None:
        obj, _ = SiteSettings.objects.get_or_create(pk=1)
        cache.set(CACHE_KEY, obj, CACHE_SECONDS)
    return obj


def clear_site_settings_cache():
    cache.delete(CACHE_KEY)


def feature_enabled(name):
    return bool(getattr(get_site_settings(), name))


def feature_required(*names):
    """404 unless every named switch is on. Use method_decorator for class views."""
    def decorator(view_func):
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            if not all(feature_enabled(n) for n in names):
                raise Http404('This feature is turned off.')
            return view_func(request, *args, **kwargs)
        return wrapper
    return decorator


def can_upload_replays(user):
    """Staff, or anyone given main.upload_replays (the Tournament Organizers group)."""
    return bool(user and user.is_authenticated and (user.is_staff or user.has_perm('main.upload_replays')))
