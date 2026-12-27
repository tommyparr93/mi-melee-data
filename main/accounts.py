"""Viewer accounts: helpers shared by views and other workstreams.

    get_profile(user)        -> UserProfile, created on first need (None if anonymous)
    usage_today(user)        -> today's counters and limits for the account page
    login_url_with_next(request, next_url=None) -> '/accounts/login/?next=...'
"""
from urllib.parse import urlsplit

from django.conf import settings
from django.utils import timezone
from django.utils.http import urlencode


def get_profile(user):
    """The user's UserProfile, made the first time it is needed."""
    from main.models import UserProfile
    if user is None or not user.is_authenticated:
        return None
    profile, _ = UserProfile.objects.get_or_create(user=user)
    return profile


def usage_today(user):
    """Rows for the account page: what was used today against SiteSettings' limits.

    A limit of 0 means unlimited; staff are not limited at all (see use_quota).
    """
    from main.models import DailyUsage
    from main.site_settings import QUOTAS, get_site_settings
    labels = {'replay_games': 'Replay games watched', 'replay_downloads': 'Replay downloads'}
    row = DailyUsage.objects.filter(user=user, day=timezone.localdate()).first()
    site = get_site_settings()
    rows = []
    for counter, limit_field in QUOTAS.items():
        used = getattr(row, counter) if row else 0
        limit = None if user.is_staff else (getattr(site, limit_field) or None)
        rows.append({
            'key': counter,
            'label': labels.get(counter, counter.replace('_', ' ').capitalize()),
            'used': used,
            'limit': limit,
            'remaining': max(limit - used, 0) if limit else None,
            'percent': min(100, round(100 * used / limit)) if limit else 0,
        })
    return rows


def current_path(request):
    """The page the visitor is looking at. For an HTMX fragment that is the
    page in the address bar (HX-Current-URL), not the fragment's own URL."""
    hx_url = request.headers.get('HX-Current-URL') if request.headers.get('HX-Request') else None
    if hx_url:
        parts = urlsplit(hx_url)
        return parts.path + (f'?{parts.query}' if parts.query else '')
    return request.get_full_path()


def login_url_with_next(request, next_url=None, base=None):
    next_url = next_url or (current_path(request) if request is not None else '')
    base = base or settings.LOGIN_URL
    return f'{base}?{urlencode({"next": next_url})}' if next_url else base
