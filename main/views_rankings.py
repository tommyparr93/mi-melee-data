"""Power rankings on the new look: a season's list, the shortlist and the head-to-head grid."""
import datetime
from collections import defaultdict
from urllib.parse import urlencode

from django.core.cache import cache
from django.db.models import F, Q
from django.db.models.functions import Lower
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from . import elo_queries
from .event_page import ordinal
from .models import MICHIGAN_REGION_CODE, Player, PRSeason, PRSeasonResult, Set
from .player_page import percent
from .records import counts
from .site_settings import feature_enabled
from .views import _data_version, _season_graphic, _sorted_season_results
from .views_browse import _michigan_ranks

INACTIVE = ('IM', '0')      # one 2019 graphic wrote #0 for "inactive"


def season_records(player_ids, season_id):
    """{player id: {'wins', 'losses', 'percent', 'events'}} from the season's PR sets (DQs never count)."""
    ids = set(player_ids)
    out = {pid: {'wins': 0, 'losses': 0, 'events': set()} for pid in ids}
    rows = Set.objects.filter(Q(player1_id__in=ids) | Q(player2_id__in=ids), tournament__pr_season_id=season_id,
                              pr_eligible=True)
    for p1, p2, s1, s2, winner, event in rows.values_list('player1_id', 'player2_id', 'player1_score',
                                                          'player2_score', 'winner_id', 'tournament_id'):
        if not counts(s1, s2, winner, p1, p2):
            continue
        for pid in ids & {p1, p2}:
            out[pid]['wins' if pid == winner else 'losses'] += 1
            out[pid]['events'].add(event)
    for row in out.values():
        row.update(events=len(row['events']), percent=percent(row['wins'], row['losses']))
    return out


def _elo_then(player_ids, season):
    """Everyone's Elo through the season. It reads a lot of sets, so it is kept until the data changes."""
    if not season.start_date or not player_ids:
        return {}
    end = season.end_date or datetime.date.today()
    key = f'season-elo:{season.id}:{season.start_date}:{end}:{hash(tuple(sorted(player_ids)))}:{_data_version()}'
    return cache.get_or_set(key, lambda: elo_queries.players_elo_window(player_ids, season.start_date, end), 6 * 3600)


def _move(rank, before, seen_before):
    """(words, up/down/'') for how someone moved since the list before."""
    if not before:
        return ('Back on the list' if seen_before else 'New to the list'), ''
    if before == rank or (before in INACTIVE and rank in INACTIVE):
        return 'Same as before', ''
    if before in INACTIVE:
        return 'Was inactive', ''
    if before == 'HM':
        return ('Up from a mention', 'up') if rank.isdigit() else ('Was a mention', '')
    if not rank.isdigit() or rank == '0':
        return f'Was {ordinal(int(before))}', ''
    up = int(before) > int(rank)
    return f"{'Up' if up else 'Down'} from {ordinal(int(before))}", 'up' if up else 'down'


def _seasons():
    """Every Michigan season for the list on the left, newest first, with who came first."""
    seasons = list(PRSeason.objects.filter(region_code_id=MICHIGAN_REGION_CODE)
                   .order_by(F('start_date').desc(nulls_last=True), '-id'))
    first = {r.pr_season_id: r.player for r in PRSeasonResult.objects.filter(
        pr_season__in=seasons, rank='1').select_related('player__main_char')}
    for season in seasons:
        season.short = short_name(season)
        season.first = None if season.is_active else first.get(season.id)
    return seasons


def short_name(season):
    return season.name.replace(' Power Rankings', '')


def season_page(request, pk):
    season = get_object_or_404(PRSeason, pk=pk, region_code_id=MICHIGAN_REGION_CODE)     # Michigan only, as before
    show_elo = feature_enabled('elo_page', request.user)
    seasons = _seasons()
    context = {'season': season, 'name': short_name(season), 'seasons': seasons, 'show_elo': show_elo}
    results = [] if season.is_active else _sorted_season_results(season)
    if not results:
        context['latest'] = next((s for s in seasons if s.first and s.id != season.id), None)
        if season.is_active and show_elo:
            context['top'] = _top_elo()
        return render(request, 'main/ui/season.html', context)

    earlier = [s for s in seasons if s.start_date and season.start_date and s.start_date < season.start_date]
    ranks = defaultdict(dict)       # season id: {player id: rank}
    for season_id, player_id, rank in PRSeasonResult.objects.filter(pr_season__in=earlier).values_list(
            'pr_season_id', 'player_id', 'rank'):
        ranks[season_id][player_id] = (rank or '').strip().upper()
    before = next((ranks[s.id] for s in earlier if s.id in ranks), None)     # the list just before this one
    seen = {player_id for listed in ranks.values() for player_id in listed}

    ids = [r.player_id for r in results]
    records, ratings = season_records(ids, season.id), _elo_then(ids, season) if show_elo else {}
    rows = []
    for result in results:
        rank, pid = (result.rank or '').strip().upper(), result.player_id
        history = ratings.get(pid, {'start': None, 'events': []})
        words, way = _move(rank, before.get(pid), pid in seen) if before is not None else ('', '')
        rows.append({
            'rank': rank, 'player': result.player, 'record': records[pid], 'move': words, 'way': way,
            'before': (before or {}).get(pid), 'history': history,
            'elo': history['events'][-1]['after'] if history['events'] else history['start']})
    ranked = [r for r in rows if r['rank'].isdigit() and r['rank'] != '0']
    podium = ranked[:3] if [r['rank'] for r in ranked[:3]] == ['1', '2', '3'] else []

    climbed = [r for r in ranked if (r['before'] or '').isdigit() and int(r['before']) > int(r['rank'])]
    climber = max(climbed, key=lambda r: int(r['before']) - int(r['rank']), default=None)
    first = ranked[0] if ranked else None
    from .templatetags.ui import show_name
    lines = [{'name': show_name(r['player']),
              'points': [[season.start_date.isoformat(), round(r['history']['start'])]]
              + [[e['date'], round(e['after'])] for e in r['history']['events']]}
             for r in ranked if r['history']['events']] if show_elo and season.start_date else []
    context.update(
        podium=podium, ranked=ranked[len(podium):], ranked_count=len(ranked), first=first, results=True,
        first_was=ordinal(int(first['before'])) if first and (first['before'] or '').isdigit() else None,
        climber=climber if climber is not first else None,
        climbed_from=ordinal(int(climber['before'])) if climber else None,
        climbed_to=ordinal(int(climber['rank'])) if climber else None,
        fresh=sum(not r['before'] for r in ranked) if before is not None else 0,
        others=[('Honorable mentions', [r for r in rows if r['rank'] == 'HM']),
                ('Inactive', [r for r in rows if r['rank'] in INACTIVE]),
                ('Also listed', [r for r in rows if not r['rank'].isdigit() and r['rank'] not in ('HM', *INACTIVE)])],
        has_sets=any(r['record']['events'] for r in rows), has_elo=any(r['elo'] for r in rows),
        lines=lines if len(lines) > 1 else None, graphic=_season_graphic(request, season))
    return render(request, 'main/ui/season.html', context)


def _top_elo(limit=20):
    """Michigan's highest Elo today, for a season that has no ranking yet."""
    ranks = dict(list(_michigan_ranks().items())[:limit])
    players = Player.objects.select_related('main_char', 'rating').in_bulk(list(ranks))
    today = datetime.date.today()
    change = elo_queries._window_deltas(today - datetime.timedelta(days=elo_queries.TREND_DAYS), today, list(ranks))
    return [{'rank': rank, 'player': players[pid], 'elo': players[pid].rating.rating, 'change': change.get(pid)}
            for pid, rank in ranks.items()]


# --- Shortlist and grid ----------------------------------------------------------------

SHORTLIST_SORTS = {      # the keys are the ones the old page used, so its links still sort
    'name': ('Name', lambda r: r['name'].lower(), False),
    'wr': ('Best win rate', lambda r: (r['record']['percent'] or -1, r['record']['wins']), True),
    'total': ('Most events', lambda r: r['record']['events'], True),
    'mi': ('Most in Michigan', lambda r: r['michigan'], True),
    'oos': ('Most outside Michigan', lambda r: r['elsewhere'], True),
}


def shortlist(request):
    """Players the PR team is looking at this season, with their season so far."""
    from .templatetags.ui import show_name
    season = PRSeason.objects.filter(is_active=True).first()
    query = (request.GET.get('q') or '').strip()[:60]
    sort = request.GET.get('ordering') if request.GET.get('ordering') in SHORTLIST_SORTS else 'name'
    players = Player.objects.filter(pr_eligible=True).select_related('main_char')
    if query:
        players = players.filter(name__icontains=query)
    players = list(players)
    ids = [p.id for p in players]
    records = season_records(ids, season.id) if season else {}
    michigan = defaultdict(set)
    if season:
        at_home = Set.objects.filter(Q(player1_id__in=ids) | Q(player2_id__in=ids), tournament__pr_season=season,
                                     tournament__region_code_id=MICHIGAN_REGION_CODE, pr_eligible=True)
        for p1, p2, s1, s2, winner, event in at_home.values_list(
                'player1_id', 'player2_id', 'player1_score', 'player2_score', 'winner_id', 'tournament_id'):
            if counts(s1, s2, winner, p1, p2):
                michigan[p1].add(event)
                michigan[p2].add(event)
    none = {'wins': 0, 'losses': 0, 'events': 0, 'percent': None}
    rows = [{'player': p, 'name': show_name(p), 'record': records.get(p.id, none), 'michigan': len(michigan[p.id])}
            for p in players]
    for row in rows:
        row['elsewhere'] = row['record']['events'] - row['michigan']
    rows.sort(key=lambda r: r['name'].lower())
    _, value, biggest_first = SHORTLIST_SORTS[sort]
    rows.sort(key=value, reverse=biggest_first)
    return render(request, 'main/ui/shortlist.html', {
        'rows': rows, 'season': season, 'name': short_name(season) if season else '', 'query': query, 'sort': sort,
        'sorts': [(key, value[0]) for key, value in SHORTLIST_SORTS.items()]})


def grid(request):
    """Everyone on the shortlist against everyone else, this season's PR sets."""
    season = PRSeason.objects.filter(is_active=True).first()
    players = list(Player.objects.filter(pr_eligible=True).select_related('main_char').order_by(Lower('name')))
    ids = {p.id for p in players}
    won = defaultdict(int)
    if season:
        rows = Set.objects.filter(pr_eligible=True, tournament__pr_season=season, player1_id__in=ids, player2_id__in=ids)
        for p1, p2, s1, s2, winner in rows.values_list('player1_id', 'player2_id', 'player1_score', 'player2_score',
                                                       'winner_id'):
            if counts(s1, s2, winner, p1, p2):
                won[winner, p2 if winner == p1 else p1] += 1
    table = []
    for row in players:
        cells = []
        for column in players:
            wins, losses = won[row.id, column.id], won[column.id, row.id]
            cells.append({'other': column, 'same': row == column, 'wins': wins, 'losses': losses, 'met': wins + losses,
                          'way': 'up' if wins > losses else 'down' if losses > wins else ''})
        table.append({'player': row, 'cells': cells})
    return render(request, 'main/ui/grid.html', {'players': players if season else [], 'table': table,
                                                 'name': short_name(season) if season else ''})


def elo_list(request):
    """/elo/ on the new look. The players list is the Elo list now; a link to one season's or
    year's Elo keeps the old page, which is the only one that can show it."""
    from .views_elo import elo_leaderboard
    params = request.GET
    if params.get('season') or params.get('year') or request.headers.get('HX-Request') \
            or not feature_enabled('elo_page', request.user):       # the old page also does "log in first"
        return elo_leaderboard(request)
    kept = {'q': params.get('q'), 'region': 'all' if params.get('region') == 'all' else None}
    query = urlencode({key: value for key, value in kept.items() if value})
    return redirect(reverse('players') + (f'?{query}' if query else ''))
