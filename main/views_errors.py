"""The pages for 404, 403, a failed form check (CSRF) and 500 on the new look.

melee/urls.py names the first three as handlers; CSRF_FAILURE_VIEW in settings names csrf_failure.
Django only uses them with DEBUG off. People on the old look keep Django's own short pages, and so
does everything that isn't a browser opening a page: a missing picture shouldn't cost a whole page.
"""
from django.http import HttpResponseServerError
from django.shortcuts import render
from django.template.loader import render_to_string
from django.utils.cache import patch_vary_headers
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import csrf, defaults

from .look import new_look


def _opens_a_page(request):
    return 'text/html' in request.headers.get('Accept', '') and not request.headers.get('HX-Request')


def _page(request, status, title, text, **more):
    response = render(request, 'main/ui/errors_page.html', {'title': title, 'text': text, **more}, status=status)
    patch_vary_headers(response, ['Cookie'])
    return response


def not_found(request, exception):
    if not (_opens_a_page(request) and new_look(request)):
        return defaults.page_not_found(request, exception)
    return _page(request, 404, 'Page not found', 'This page doesn’t exist, or it has moved.')


def no_access(request, exception):
    if not (_opens_a_page(request) and new_look(request)):
        return defaults.permission_denied(request, exception)
    return _page(request, 403, 'You can’t open this page',
                 'Your account doesn’t have access to it.' if request.user.is_authenticated else 'Try logging in first.')


def csrf_failure(request, reason=''):
    """The form was open too long, someone logged in or out in another tab, or cookies are off."""
    if not (_opens_a_page(request) and new_look(request)):
        return csrf.csrf_failure(request, reason)
    back = request.META.get('HTTP_REFERER', '')
    if not url_has_allowed_host_and_scheme(back, {request.get_host()}, request.is_secure()):
        back = ''
    return _page(request, 403, 'That didn’t go through',
                 'The page was open for too long, or cookies are off. Go back and try once more.', back=back)


def server_error(request):
    """Must work when nothing else does, so its template asks the database nothing. When the switch
    can't be read either, people get the friendly page: it says nothing about which look is on."""
    if _opens_a_page(request):
        try:
            friendly = new_look(request)
        except Exception:
            friendly = True
        if friendly:
            try:
                return HttpResponseServerError(render_to_string('main/ui/errors_500.html'))
            except Exception:
                pass
    return defaults.server_error(request)
