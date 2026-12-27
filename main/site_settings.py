"""Feature switches edited in Django admin (SiteSettings, one row).

Most switches are an access level: 'off', 'login' (logged-in users only) or
'public'. A few are plain settings (journey_v2, journey_default_layout,
replay_upload, the daily limits).

Python:
    feature_enabled('elo_page')                # is it on at all (not 'off')?
    feature_enabled('elo_page', request.user)  # can this user see it?
    @feature_required('elo_page')              # 404 when off; login page when
                                               # it needs login and nobody is
    can_upload_replays(user)
    use_quota(user, 'replay_games')            # daily limits, see below

Templates (context processor main.context_processors.site_features):
    {% if features.elo_page %}          true when *this user* may see it
    {% if feature_locks.replays_public %}  true when it exists but needs login
                                          (show a "log in to watch" teaser)

The row is cached for CACHE_SECONDS per process, so a change in admin reaches
every gunicorn worker within that time. Saving clears this process's copy.
"""
from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.core.cache import cache
from django.http import Http404, HttpResponse

CACHE_KEY = 'site_settings:v2'
CACHE_SECONDS = 30

OFF, LOGIN, PUBLIC = 'off', 'login', 'public'
ACCESS_FIELDS = (
    'elo_player_tile', 'elo_player_tab', 'elo_page', 'elo_journey', 'elo_analytics',
    'stage_analytics', 'replays_public', 'replay_downloads', 'journey_access', 'analytics_access',
)


def get_site_settings():
    from main.models import SiteSettings
    obj = cache.get(CACHE_KEY)
    if obj is None:
        obj, _ = SiteSettings.objects.get_or_create(pk=1)
        cache.set(CACHE_KEY, obj, CACHE_SECONDS)
    return obj


def clear_site_settings_cache():
    cache.delete(CACHE_KEY)


def access_level(name):
    return getattr(get_site_settings(), name)


def _allowed(level, user):
    if level == PUBLIC:
        return True
    if level == LOGIN:
        return bool(user is not None and user.is_authenticated)
    return False


def feature_enabled(name, user=None):
    """Without a user: is the feature on at all. With a user: may they see it.

    Non-access settings (e.g. journey_v2, replay_upload) are returned as booleans.
    """
    value = access_level(name)
    if name not in ACCESS_FIELDS:
        return bool(value)
    if user is None:
        return value != OFF
    return _allowed(value, user)


def feature_required(*names):
    """404 unless every named feature is on; send anonymous users to log in when
    a feature is for logged-in users. HTMX requests get an HX-Redirect instead of
    a redirect, so the whole page moves to the login form.
    Use method_decorator(..., name='dispatch') for class views."""
    def decorator(view_func):
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            needs_login = False
            for n in names:
                level = access_level(n)
                if n in ACCESS_FIELDS:
                    if level == OFF:
                        raise Http404('This feature is turned off.')
                    if level == LOGIN and not request.user.is_authenticated:
                        needs_login = True
                elif not level:
                    raise Http404('This feature is turned off.')
            if needs_login:
                if request.headers.get('HX-Request'):
                    from django.conf import settings
                    from django.utils.http import urlencode
                    response = HttpResponse(status=204)
                    page = request.headers.get('HX-Current-URL') or request.get_full_path()
                    response['HX-Redirect'] = f"{settings.LOGIN_URL}?{urlencode({'next': page})}"
                    return response
                return redirect_to_login(request.get_full_path())
            return view_func(request, *args, **kwargs)
        return wrapper
    return decorator


class FeatureView:
    """What templates see as `features`: access fields become yes/no for this user."""

    def __init__(self, site_settings, user):
        self._s = site_settings
        self._user = user

    def __getattr__(self, name):
        value = getattr(self._s, name)
        if name in ACCESS_FIELDS:
            return _allowed(value, self._user)
        return value


def feature_locks(user):
    """{name: True} for features that exist but need this (anonymous) user to log in."""
    s = get_site_settings()
    if user is not None and user.is_authenticated:
        return {}
    return {n: True for n in ACCESS_FIELDS if getattr(s, n) == LOGIN}


def can_upload_replays(user):
    """Staff, or anyone given main.upload_replays (the Tournament Organizers group)."""
    return bool(user and user.is_authenticated and (user.is_staff or user.has_perm('main.upload_replays')))


# --- Daily limits --------------------------------------------------------------

QUOTAS = {
    # DailyUsage counter -> SiteSettings limit field
    'replay_games': 'replay_daily_game_limit',
    'replay_downloads': 'replay_daily_download_limit',
}


def use_quota(user, counter, amount=1):
    """Count `amount` uses of a daily-limited thing. Returns (allowed, remaining).

    Staff are never limited and not counted. Anonymous users get (False, 0);
    gate the view with feature_required first so they are sent to log in.
    A limit of 0 means unlimited (remaining is None).
    """
    from django.db import transaction
    from django.db.models import F
    from django.utils import timezone
    from main.models import DailyUsage

    if user is None or not user.is_authenticated:
        return False, 0
    if user.is_staff:
        return True, None
    limit = getattr(get_site_settings(), QUOTAS[counter])
    today = timezone.localdate()
    with transaction.atomic():
        row, _ = DailyUsage.objects.select_for_update().get_or_create(user=user, day=today)
        used = getattr(row, counter)
        if limit and used + amount > limit:
            return False, max(limit - used, 0)
        DailyUsage.objects.filter(pk=row.pk).update(**{counter: F(counter) + amount})
    return True, (limit - used - amount) if limit else None
