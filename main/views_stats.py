"""Stats on the new look: /analytics/ with its tabs.

The left side picks a stretch of time (a year or a season) and the tabs follow it. The numbers come from
stats_book.py, elo_queries.py and game_stats.py; views_stats_tabs.py shapes them for each tab.
Two-player head to head lives at /compare/, three players in views_stats_trio.py.
"""
from urllib.parse import urlencode

from django.shortcuts import redirect, render
from django.utils.cache import patch_vary_headers

from . import stats_book, views_stats_elo, views_stats_stages, views_stats_tabs
from .models import MICHIGAN_REGION_CODE, PRSeason
from .site_settings import feature_enabled, feature_required
from .views_compare import _address, _number
from .views_stats_trio import trio

TABS = (    # key, label, the switch it needs, what it shows
    ('records', 'Records', None, views_stats_tabs.records_tab),
    ('leaders', 'Leaderboard', None, views_stats_tabs.leaders_tab),
    ('scene', 'The scene', None, views_stats_tabs.scene_tab),
    ('elo', 'Elo', 'elo_analytics', views_stats_elo.elo_tab),
    ('stages', 'Characters and stages', 'stage_analytics', views_stats_stages.stages_tab),
)
OLD_TABS = {'pr': 'leaders', 'one': 'leaders'}      # shared links to tabs that are gone


def michigan_seasons():
    return list(PRSeason.objects.filter(region_code_id=MICHIGAN_REGION_CODE).order_by('-start_date', '-id'))


def swapped(request, target):
    """True when HTMX asks for the part inside #target, not the whole page."""
    return request.headers.get('HX-Target') == target and not request.headers.get('HX-History-Restore-Request')


@feature_required('analytics_access')
def stats(request):
    params = request.GET
    if params.get('tab') == 'h2h':
        if params.get('p3'):
            return trio(request)
        return redirect(_address(_number(params.get('p1')), _number(params.get('p2')), _number(params.get('season'))))
    tabs = {key: (label, show) for key, label, switch, show in TABS if not switch or feature_enabled(switch, request.user)}
    tab = OLD_TABS.get(params.get('tab'), params.get('tab'))
    tab = tab if tab in tabs else 'records'      # also the old ?tab=general

    seasons = michigan_seasons()
    by_month, by_year = stats_book.months()
    season = next((s for s in seasons if s.id == _number(params.get('season'))), None)
    year = _number(params.get('year'))
    year = year if year in by_year and not season else None     # a season wins, as on the old page
    numbers = stats_book.numbers(season.id if season else None, year)
    context = {
        'tab': tab, 'tabs': [(key, label) for key, (label, _) in tabs.items()], 'seasons': seasons, 'season': season,
        'year': year, 'numbers': numbers, 'scene': numbers['scene'], 'by_month': by_month,
        'show_elo': feature_enabled('elo_analytics', request.user),
        'years': [(y, by_year[y]) for y in sorted(by_year, reverse=True) if by_year[y]], 'all_events': sum(by_year.values()),
        'when': urlencode({'season': season.id} if season else {'year': year} if year else {}),
        'period': season.name if season else year or 'All time', 'body': f'main/ui/stats_{tab}.html',
    }
    context.update(tabs[tab][1](request, context))
    own = {key: value for key, value in context.get('own', {}).items() if value}    # this tab's filters that are in use
    context.update(own=urlencode(own), own_list=list(own.items()), part=swapped(request, 'stats'))
    response = render(request, 'main/ui/stats_main.html' if context['part'] else 'main/ui/stats_page.html', context)
    patch_vary_headers(response, ['HX-Target'])
    return response
