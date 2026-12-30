"""The player page on the new look. The old one is PlayerDetailView in views.py.

One URL, several tabs: /player/<id>/?tab=results. A tab link is an ordinary link that HTMX
turns into a swap of #pmain, so it works without JavaScript and can be shared.

To add a tab: write a function that returns its context, a template, a line in TABS, and in
_open_tabs() when it shows.

"PR view" is the switch beside the tabs: only sets against PR notable players, in the current season.
Flipping it (?prview=on or off) is remembered in a cookie, so every player page opens that way until
it is switched off. A link with ?pr=1 shows PR view on that page only.
"""
from types import SimpleNamespace
from urllib.parse import urlencode

from django.conf import settings
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.cache import patch_vary_headers

from . import elo, game_stats, views_replays_new
from .elo_queries import player_board_rank
from .models import MICHIGAN_REGION_CODE, Player, PlayerRating, PRSeason
from .player_page import FIRST, NO_SERIES, SORTS, Career
from .pr_notable import active_season
from .site_settings import feature_enabled
from .views import _completed_pr_results, _pr_rank_label, _replay_set_ids
from .views_quick_edit import choices

# Tab names used by older pages, so shared links still open the right thing.
OLD_TABS = {'elo': 'overview', 'tournaments': 'results', 'series': 'results', 'stages': 'characters'}
YEAR_CHARACTERS = 6     # characters listed for each year
PR_COOKIE = 'pr_view'   # site.js reads it too
PR_TABS = ('overview', 'results', 'h2h', 'wins', 'characters')      # the tabs PR view changes
HOLD = ('by', 'series', 'find', 'sort')     # what stays the same when PR view is flipped


def _number(text):
    return int(text) if (text or '').isdecimal() and len(text) < 10 else None


def _pr_history(player):
    """Finished lists they were on, newest first."""
    return [{'season': r.pr_season, 'label': _pr_rank_label(r.rank),
             'is_michigan': r.pr_season.region_code_id == MICHIGAN_REGION_CODE}
            for r in _completed_pr_results().filter(player=player)][::-1]


def player_page(request, pk):
    player = get_object_or_404(
        Player.objects.select_related('main_char', 'secondary_char', 'region_code', 'main_account'), pk=pk)
    params, user = request.GET, request.user
    show_elo = feature_enabled('elo_page', user)
    career = Career(player, show_elo)

    # The old page called these pr_season and pr_view.
    asked = params.get('season') or params.get('pr_season')
    season_id, pr_asked = _number(asked), bool(params.get('pr') or params.get('pr_view'))
    old_filter = bool(season_id or pr_asked)
    flip = params.get('prview') if params.get('prview') in ('on', 'off') else None
    sticky = flip == 'on' if flip else request.COOKIES.get(PR_COOKIE) == '1'
    pr_only = sticky or (pr_asked and not flip)
    current = active_season() if pr_only else None
    if flip or (pr_only and not asked):
        season_id = current.id if current else None
    history = _pr_history(player)
    tabs = [(key, TABS[key][0]) for key in _open_tabs(show_elo, history, user, player)]
    tab = OLD_TABS.get(params.get('tab'), params.get('tab'))
    if tab == 'replays' and tab not in dict(tabs):
        tab = 'results'
    if tab not in dict(tabs):
        # An old link with only a season or PR filter meant the head-to-head list.
        tab = 'h2h' if old_filter and not params.get('tab') else 'overview'

    seasons = career.seasons()
    if current:
        seasons.setdefault(current.id, 0)
    season_list = [{'season': s, 'events': seasons[s.id]} for s in
                   PRSeason.objects.filter(id__in=list(seasons)).order_by('-start_date', '-id')]
    if season_id not in seasons:
        season_id = None
    kept = {k: v for k, v in {'season': season_id or ('all' if current else None), 'pr': 1 if pr_only else None}.items() if v}
    hold = [('tab', tab)] + [(key, params[key]) for key in HOLD if params.get(key)]
    context = {
        'player': player, 'show_elo': show_elo, 'tab': tab, 'tabs': tabs, 'kept': urlencode(kept),
        'season_id': season_id, 'season_list': season_list, 'pr_only': pr_only,
        'pr_sticky': sticky, 'pr_switch': tab in PR_TABS, 'hold': hold,
        'season': next((s['season'] for s in season_list if s['season'].id == season_id), None),
    }
    swap = request.headers.get('HX-Request') and not request.headers.get('HX-History-Restore-Request')
    clean = f'{request.path}?{urlencode(hold + list(kept.items()))}'      # the address without the flip
    if flip and not swap:
        return _remember(redirect(clean), sticky)

    opponent_id = _number(params.get('vs'))
    if swap and opponent_id:        # a head-to-head row was opened
        rows = career.against(opponent_id, season_id, pr_only)
        context.update(rows=rows, opponent=get_object_or_404(Player, pk=opponent_id),
                       replay_set_ids=_replay_set_ids([r['id'] for r in rows]))
        return _vary(render(request, 'main/ui/_h2h_sets.html', context))
    if swap and params.get('at'):   # a series row was opened
        row = next((r for r in career.series_rows(season_id, others=True, pr_only=pr_only) if r['key'] == params['at']), None)
        events = row['events'] if row else []
        context.update(row=row, runs=events[:FIRST], more_runs=events[FIRST:],
                       points=career.place_points(events) if row and row['series'] else [])
        return _vary(render(request, 'main/ui/_series_events.html', context))

    _, context['tab_template'], fill = TABS[tab]
    context.update(fill(career, SimpleNamespace(
        params=params, season_id=season_id, pr_only=pr_only, show_all=bool(params.get('all')), history=history, user=user)))
    if swap:
        response = _vary(render(request, 'main/ui/_player_main.html', context))
        if flip:
            response['HX-Replace-Url'] = clean
            _remember(response, sticky)
        return response

    rating = PlayerRating.objects.select_related('player').filter(pk=player.id).first() if show_elo else None
    context.update(
        facts=career.facts(), rating=rating, quick=choices(player, user),
        is_new=bool(rating and rating.sets_played < elo.PROVISIONAL_SETS), new_sets=elo.PROVISIONAL_SETS,
        rank=player_board_rank(player.id, rating=rating) if rating else None)
    return _vary(render(request, 'main/ui/player.html', context))


# --- the tabs: each function gives its template what it needs ----------------------------

def _overview(career, ask):
    season_id = ask.season_id if ask.pr_only else None
    events = career.events_in(season_id, ask.pr_only)
    return {'chart': career.chart() if career.show_elo else [], 'runs': events[:5], 'total': len(events),
            'wins': career.best_wins(5, season_id, ask.pr_only) if career.show_elo else []}


def _series_key(run):
    series = run['event'].series
    return series.slug if series and series.status == 'confirmed' else NO_SERIES


def _results(career, ask):
    """The same events in two ways: one by one, or by series (?by=series)."""
    params, season_id, series = ask.params, ask.season_id, career.series_rows()
    by_series = bool(series) and (params.get('by') == 'series' or params.get('tab') == 'series')
    context = {'by_series': by_series, 'series': series}
    if by_series:
        rows = career.series_rows(season_id, others=True, pr_only=ask.pr_only)
        runs = [e for row in rows for e in row['events']]
        context.update(groups=rows if ask.show_all else rows[:FIRST], group_total=len(rows), total=len(runs))
    else:
        chosen = params.get('series') or ''
        runs = [e for e in career.events_in(season_id, ask.pr_only) if not chosen or _series_key(e) == chosen]
        context.update(runs=runs if ask.show_all else runs[:FIRST], total=len(runs), chosen=chosen,
                       loose=sum(_series_key(e) == NO_SERIES for e in career.events))
    if season_id or ask.pr_only or context.get('chosen'):
        deltas = [e['delta'] for e in runs if e['delta'] is not None]
        context['summary'] = {'wins': sum(e['wins'] for e in runs), 'losses': sum(e['losses'] for e in runs),
                              'net': sum(deltas) if deltas else None}
    return context


def _head_to_head(career, ask):
    find, sort = (ask.params.get('find') or '').strip()[:60], ask.params.get('sort')
    sort = sort if sort in SORTS and (career.show_elo or sort not in ('elo', 'net')) else 'sets'
    rows = career.opponents(ask.season_id, ask.pr_only, find, sort)
    return {'opponents': rows if ask.show_all or find else rows[:FIRST], 'total': len(rows), 'find': find, 'sort': sort,
            'wins': sum(r['wins'] for r in rows), 'losses': sum(r['losses'] for r in rows),
            'sorts': [(key, value[0]) for key, value in SORTS.items() if career.show_elo or key not in ('elo', 'net')]}


def _best_wins(career, ask):
    wins = career.best_wins(season=ask.season_id, pr_only=ask.pr_only)
    return {'wins': wins, 'replay_set_ids': _replay_set_ids([r['id'] for r in wins])}


def _rankings(career, ask):
    return {'history': ask.history}


def _characters(career, ask):
    player_id = career.player.id
    scope = game_stats.make_scope(season=ask.season_id, region='all',
                                  sets=[r['id'] for r in career.filtered(ask.season_id, True)] if ask.pr_only else None)
    usage = game_stats.player_character_usage(player_id, scope)

    def record(rows):
        return [dict(r, percent=r['win_pct'], end=f"{r['wins']}–{r['losses']}") for r in rows]
    stages = record(game_stats.player_stage_records(player_id, scope))
    for row in stages:
        row['label'] = row['stage'].name if row['stage'] else row['label']
    lists = [('Plays as', [dict(r, percent=r['pct'], end=r['games']) for r in usage['overall']]),
             ('Against', record(game_stats.player_vs_characters(player_id, scope))), ('Stages', stages)]

    years = []
    for year in sorted(usage['years'], reverse=True):
        games = [(r['character'], usage['by_year'].get(r['id'], {}).get(year, 0)) for r in usage['overall']]
        total = sum(n for _, n in games)
        most = sorted((pair for pair in games if pair[0] and pair[1]), key=lambda pair: -pair[1])[:YEAR_CHARACTERS]
        years.append({'year': year, 'total': total, 'characters': [(c, 100 * n / total) for c, n in most]})
    return {'lists': [{'title': title, 'rows': rows} for title, rows in lists if rows],
            'years': years if len(years) > 1 else [], 'coverage': game_stats.coverage(scope, player_id=player_id)}


def _replays(career, ask):
    return views_replays_new.player_replays(career.player, ask.user, ask.params)


TABS = {    # key: (label, template, what fills it)
    'overview': ('Overview', 'main/ui/_tab_overview.html', _overview),
    'results': ('Results', 'main/ui/_tab_results.html', _results),
    'h2h': ('Head to head', 'main/ui/_tab_h2h.html', _head_to_head),
    'wins': ('Best wins', 'main/ui/_tab_wins.html', _best_wins),
    'rankings': ('Power rankings', 'main/ui/_tab_rankings.html', _rankings),
    'replays': ('Replays', 'main/ui/replays_player_tab.html', _replays),
    'characters': ('Characters and stages', 'main/ui/_tab_characters.html', _characters),
}


def _open_tabs(show_elo, history, user, player):
    """The tabs this visitor gets for this player, in the order of TABS."""
    shown = {'wins': show_elo, 'rankings': bool(history),
             'replays': views_replays_new.has_replays(player, user), 'characters': feature_enabled('stage_analytics', user)}
    return [key for key in TABS if shown.get(key, True)]


def _remember(response, pr_view):
    if pr_view:
        response.set_cookie(PR_COOKIE, '1', max_age=365 * 24 * 3600, samesite='Lax', secure=settings.SESSION_COOKIE_SECURE)
    else:
        response.delete_cookie(PR_COOKIE, samesite='Lax')
    return response


def _vary(response):
    patch_vary_headers(response, ['HX-Request'])
    return response
