"""Stats on the new look: /analytics/. The head-to-head tab moved to /compare/."""
from django.shortcuts import redirect

from .views import AnalyticsView
from .views_compare import _address, _number


def stats(request):
    params = request.GET
    if params.get('tab') == 'h2h' and not params.get('p3'):
        return redirect(_address(_number(params.get('p1')), _number(params.get('p2')), _number(params.get('season'))))
    return AnalyticsView.as_view()(request)
