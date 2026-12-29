"""Which look a visitor gets: the old pages or the new ones.

Site Switches has one setting, `new_look`:
    off     nobody sees the new look
    staff   staff can turn it on for themselves (everyone else sees the old pages)
    public  everyone sees it (staff can still flip back to compare)

A staff member's own choice is kept in their session. In urls.py a page that exists
in both looks is wired as

    path('player/<int:pk>/', by_look(new=PlayerPage.as_view(), old=views.PlayerDetailView.as_view()), ...)

so the old view stays untouched, and turning the switch back is a complete undo.
"""
from functools import wraps

from django.http import Http404
from django.shortcuts import redirect
from django.utils.cache import patch_vary_headers
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from .site_settings import get_site_settings

OFF, STAFF, PUBLIC = 'off', 'staff', 'public'
SESSION_KEY = 'look'


def can_switch(request):
    """Only staff may flip looks, and only while the new look isn't off."""
    user = getattr(request, 'user', None)
    return bool(user and user.is_staff and get_site_settings().new_look != OFF)


def new_look(request):
    """True when this request should get the new pages."""
    level = get_site_settings().new_look
    if level == OFF:
        return False
    if can_switch(request):
        default = 'new' if level == PUBLIC else 'old'
        return request.session.get(SESSION_KEY, default) == 'new'
    return level == PUBLIC


def by_look(new, old):
    """One URL, two views."""
    @wraps(old)
    def view(request, *args, **kwargs):
        response = (new if new_look(request) else old)(request, *args, **kwargs)
        patch_vary_headers(response, ['Cookie'])
        return response
    return view


def new_look_only(view):
    """For pages the old look never had: Not Found until this person has the new look."""
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not new_look(request):
            raise Http404('Part of the new look.')
        response = view(request, *args, **kwargs)
        patch_vary_headers(response, ['Cookie'])
        return response
    return wrapper


@require_POST
def set_look(request):
    """Staff button: switch between the looks and return to the same page."""
    if not can_switch(request):
        raise Http404
    request.session[SESSION_KEY] = 'new' if request.POST.get('look') == 'new' else 'old'
    back = request.POST.get('next', '')
    if not url_has_allowed_host_and_scheme(back, {request.get_host()}, request.is_secure()):
        back = '/'
    return redirect(back)
