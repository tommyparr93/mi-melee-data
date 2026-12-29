"""Compare two players: /compare/?p1=<id>&p2=<id>&season=<id>.

Takes over from the head-to-head tab of the old Stats page. That page still answers for
three players (?p3=), which this one doesn't do.
"""
from urllib.parse import urlencode

from django.shortcuts import redirect, render
from django.urls import reverse

from .elo_queries import h2h_prediction, player_board_rank
from .models import Player, PRSeason
from .player_page import Career, record
from .search import find_players
from .site_settings import feature_enabled, feature_required
from .views import AnalyticsView, _replay_set_ids

SETS_FIRST, OTHERS_FIRST, SUGGESTED = 10, 12, 12


def _number(text):
    return int(text) if (text or '').isdecimal() and len(text) < 10 else None


def _address(p1, p2, season=None):
    kept = {'p1': p1, 'p2': p2, 'season': season}
    return f"{reverse('compare')}?{urlencode({k: v for k, v in kept.items() if v})}"


def stats(request):
    """/analytics/ on the new look: the old page, except that its head-to-head tab moved here."""
    params = request.GET
    if params.get('tab') == 'h2h' and not params.get('p3'):
        return redirect(_address(_number(params.get('p1')), _number(params.get('p2')), _number(params.get('season'))))
    return AnalyticsView.as_view()(request)


@feature_required('analytics_access')
def compare(request):
    params, show_elo = request.GET, feature_enabled('elo_page', request.user)
    ids = [_number(params.get('p1')), _number(params.get('p2'))]
    season_id = _number(params.get('season'))
    found = {p.id: p for p in Player.objects.select_related('main_char', 'rating').filter(id__in=[i for i in ids if i])}
    first, second = (found.get(i) for i in ids)
    context = {'show_elo': show_elo, 'sides': [
        {'key': 'p1', 'player': first, 'other': second, 'which': 'first'},
        {'key': 'p2', 'player': second, 'other': first, 'which': 'second'}]}
    for side in context['sides']:
        rating = getattr(side['player'], 'rating', None) if show_elo and side['player'] else None
        side.update(rating=rating, rank=player_board_rank(side['player'].id, rating=rating) if rating else None)
    if not first or not second or first == second:
        one = first or second
        if one:     # who they play most, as a quick way to pick the second player
            context['suggested'] = [(row, _address(*((one.id, row['player'].id) if first else (row['player'].id, one.id))))
                                    for row in Career(one, False).opponents()[:SUGGESTED]]
        context.update(one=one, same=bool(first and first == second))
        return render(request, 'main/ui/compare.html', context)

    careers = [Career(player, show_elo) for player in (first, second)]
    both = careers[0].seasons().keys() & careers[1].seasons().keys()
    seasons = list(PRSeason.objects.filter(id__in=both).order_by('-start_date', '-id'))
    season_id = season_id if season_id in both else None

    sets = careers[0].against(second.id, season_id)
    theirs = {row['id']: row for row in careers[1].against(first.id, season_id)}
    for row in sets:
        row['their_delta'] = theirs.get(row['id'], {}).get('delta')
        row['winner'] = {'W': first, 'L': second}.get(row['result'])
        if row['result'] == 'L' and row['score'] and row['id'] in theirs:
            row['score'] = theirs[row['id']]['score']       # the winner's games first
    wins, losses = record(sets)
    counted = [row for row in sets if row['winner']]

    known = {row['player'].id: row for row in careers[1].opponents(season_id)}
    others = [{'player': row['player'], 'first': row, 'second': known[row['player'].id]}
              for row in careers[0].opponents(season_id) if row['player'].id in known]
    others.sort(key=lambda r: -min(r['first']['wins'] + r['first']['losses'], r['second']['wins'] + r['second']['losses']))

    lines = []
    for player, career in zip((first, second), careers):
        in_season = {e['event'].id for e in career.events if not season_id or e['event'].pr_season_id == season_id}
        lines.append({'name': _shown(player), 'points': [p[:2] for p in career.chart() if p[2] in in_season]} if show_elo
                     else {'name': '', 'points': []})
    context.update(
        both=True, first=first, second=second, wins=wins, losses=losses, total=wins + losses,
        leader=first if wins > losses else second if losses > wins else None, last=counted[0] if counted else None,
        sets=sets[:SETS_FIRST], more_sets=sets[SETS_FIRST:], seasons=seasons, season_id=season_id,
        season=next((s for s in seasons if s.id == season_id), None),
        chance=h2h_prediction(first.id, second.id) if show_elo else None,
        lines=lines if any(len(line['points']) > 1 for line in lines) else None,
        others=others[:OTHERS_FIRST], more_others=others[OTHERS_FIRST:], others_count=len(others),
        replay_set_ids=_replay_set_ids([row['id'] for row in sets]))
    return render(request, 'main/ui/compare.html', context)


def _shown(player):
    from .templatetags.ui import show_name
    return show_name(player)


@feature_required('analytics_access')
def compare_players(request):
    """The names under a "Change player" box. Each is a plain link to the new comparison."""
    params = request.GET
    query, key = (params.get('q') or '').strip()[:60], 'p2' if params.get('side') == 'p2' else 'p1'
    other, season = _number(params.get('other')), _number(params.get('season'))
    rows = []
    if len(query) > 1:
        for player in find_players(query, 8):
            if player.id != other:
                pair = (player.id, other) if key == 'p1' else (other, player.id)
                rows.append((player, _address(*pair, season)))
    return render(request, 'main/ui/_compare_pick.html', {'rows': rows, 'query': query, 'short': len(query) < 2})
