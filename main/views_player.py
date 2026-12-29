"""The player page on the new look. The old one is PlayerDetailView in views.py.

One URL, several tabs: /player/<id>/?tab=results. A tab link is an ordinary link that HTMX
turns into a swap of #pmain, so it works without JavaScript and can be shared.
"""
from urllib.parse import urlencode

from django.shortcuts import get_object_or_404, render
from django.utils.cache import patch_vary_headers

from . import elo
from .elo_queries import player_board_rank
from .models import MICHIGAN_REGION_CODE, Player, PlayerRating, PRSeason
from .player_page import FIRST, SORTS, Career
from .records import RULE_TEXT
from .site_settings import feature_enabled
from .views import _completed_pr_results, _pr_rank_label, _replay_set_ids

ON_OVERVIEW = 8     # results and opponents on the first tab

# Tab names used by the old page, so shared links still open the right thing.
OLD_TABS = {'wins': 'elo', 'tournaments': 'results', 'replays': 'results', 'stages': 'characters'}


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
    season_id = _number(params.get('season') or params.get('pr_season'))
    pr_only = bool(params.get('pr') or params.get('pr_view'))
    history = _pr_history(player)
    series = career.series_rows()

    tabs = [('overview', 'Overview'), ('results', 'Results'), ('h2h', 'Head to head')]
    if history:
        tabs.append(('rankings', 'Power rankings'))
    if series:
        tabs.append(('series', 'Plays at'))
    if show_elo:    # one tab among the others: Elo isn't what the page is about
        tabs.append(('elo', 'Elo'))
    if feature_enabled('stage_analytics', user):
        tabs.append(('characters', 'Characters and stages'))
    tab = OLD_TABS.get(params.get('tab'), params.get('tab'))
    if tab not in [key for key, _ in tabs]:
        # An old link with only a season or PR filter meant the head-to-head list.
        tab = 'h2h' if (season_id or pr_only) and not params.get('tab') else 'overview'

    seasons = career.seasons()
    season_list = [{'season': s, 'events': seasons[s.id]} for s in
                   PRSeason.objects.filter(id__in=list(seasons)).order_by('-start_date', '-id')]
    if season_id not in seasons:
        season_id = None
    kept = {k: v for k, v in {'season': season_id, 'pr': 1 if pr_only else None}.items() if v}
    context = {
        'player': player, 'show_elo': show_elo, 'tab': tab, 'tabs': tabs, 'kept': urlencode(kept),
        'season_id': season_id, 'season_list': season_list, 'pr_only': pr_only, 'rule': RULE_TEXT,
    }
    swap = request.headers.get('HX-Request') and not request.headers.get('HX-History-Restore-Request')

    opponent_id = _number(params.get('vs'))
    if swap and opponent_id:        # a head-to-head row was opened
        rows = career.against(opponent_id, season_id, pr_only)
        context.update(rows=rows, opponent=get_object_or_404(Player, pk=opponent_id),
                       replay_set_ids=_replay_set_ids([r['id'] for r in rows]))
        return _vary(render(request, 'main/ui/_h2h_sets.html', context))

    show_all = bool(params.get('all'))
    if tab == 'overview':
        opponents = career.opponents()
        context.update(runs=career.events[:ON_OVERVIEW], total=len(career.events),
                       opponents=opponents[:ON_OVERVIEW], opponent_total=len(opponents))
    elif tab == 'results':
        chosen = params.get('series') or ''
        runs = [e for e in career.events if (not season_id or e['event'].pr_season_id == season_id)
                and (not chosen or (e['event'].series and e['event'].series.slug == chosen))]
        deltas = [e['delta'] for e in runs if e['delta'] is not None]
        context.update(
            runs=runs if show_all else runs[:FIRST], total=len(runs), chosen=chosen, series=series,
            summary={'wins': sum(e['wins'] for e in runs), 'losses': sum(e['losses'] for e in runs),
                     'net': sum(deltas) if deltas else None} if season_id or chosen else None)
    elif tab == 'h2h':
        find, sort = (params.get('find') or '').strip()[:60], params.get('sort')
        sort = sort if sort in SORTS and (show_elo or sort not in ('elo', 'net')) else 'sets'
        rows = career.opponents(season_id, pr_only, find, sort)
        context.update(
            opponents=rows if show_all or find else rows[:FIRST], total=len(rows), find=find, sort=sort,
            wins=sum(r['wins'] for r in rows), losses=sum(r['losses'] for r in rows),
            sorts=[(key, value[0]) for key, value in SORTS.items() if show_elo or key not in ('elo', 'net')])
    elif tab == 'elo':
        wins = career.best_wins(season=season_id)
        context.update(chart=career.chart(), wins=wins, facts=career.facts(), replay_set_ids=_replay_set_ids([r['id'] for r in wins]))
    elif tab == 'series':
        context['series'] = series
    elif tab == 'rankings':
        context['history'] = history
    elif tab == 'characters':
        context['trio'] = _characters_and_stages(player.id)
    if show_elo and (tab == 'elo' or not swap):
        rating = PlayerRating.objects.select_related('player').filter(pk=player.id).first()
        context.update(rating=rating, new_sets=elo.PROVISIONAL_SETS,
                       is_new=bool(rating and rating.sets_played < elo.PROVISIONAL_SETS))
        if rating and tab == 'elo':
            context['rank'] = player_board_rank(player.id, rating=rating)
    if swap:
        return _vary(render(request, 'main/ui/_player_main.html', context))
    context.update(facts=career.facts(), home=series[0]['series'] if series else None)
    return _vary(render(request, 'main/ui/player.html', context))


def _characters_and_stages(player_id):
    from .game_stats import player_character_usage, player_stage_records, player_vs_characters
    usage = player_character_usage(player_id)
    return {
        'as': [{'character': r['character'], 'games': r['games'], 'percent': r['pct']} for r in usage['overall'][:8]],
        'against': player_vs_characters(player_id)[:8],
        'stages': [dict(r, label=r['stage'].name if r['stage'] else r['label']) for r in player_stage_records(player_id)[:8]],
    }


def _vary(response):
    patch_vary_headers(response, ['HX-Request'])
    return response
