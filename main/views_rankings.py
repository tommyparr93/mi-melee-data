"""Power rankings on the new look: a season's list, the nominations and the head-to-head grid."""
import datetime
import os
from collections import defaultdict
from urllib.parse import urlencode

from django.core.cache import cache
from django.core.files.images import get_image_dimensions
from django.db.models import F, Q
from django.db.models.functions import Lower
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.cache import patch_vary_headers

from . import elo_queries
from .event_page import ordinal
from .models import MICHIGAN_REGION_CODE, Player, PRSeason, PRSeasonResult, Set
from .player_page import percent
from .records import counts
from .site_settings import feature_enabled
from .views import _data_version, _rank_sort_key, _season_graphic, _sorted_season_results
from .views_compare import _number
from .views_event import side_of

INACTIVE = ('IM', '0')      # one 2019 graphic wrote #0 for "inactive"
STILLS = 'season_videos/posters/'      # one still for each video, with the video's own name
SHORT = {'Same as before': '–', 'New to the list': 'New', 'Back on the list': 'Back', 'Was inactive': 'Back',
         'Was a mention': 'Was HM', 'Up from a mention': '▲'}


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
    """Every Michigan season, newest first, with the first three on its list. No list is shown while it is still played."""
    seasons = list(PRSeason.objects.filter(region_code_id=MICHIGAN_REGION_CODE)
                   .order_by(F('start_date').desc(nulls_last=True), '-id'))
    top = defaultdict(list)
    for result in PRSeasonResult.objects.filter(pr_season__in=seasons).select_related('player__main_char'):
        top[result.pr_season_id].append(result)
    for season in seasons:
        season.short = short_name(season)
        season.top = [] if season.is_active else sorted(top[season.id], key=_rank_sort_key)[:3]
    return seasons


def short_name(season):
    return season.name.replace(' Power Rankings', '')


def _picture(request, season):
    """What to show for a season: {'kind': 'image', 'video' or 'none', 'url', 'ratio', ...}. A video's url is its still."""
    graphic = _season_graphic(request, season)
    if not graphic:
        return {'kind': 'none', 'ratio': .8}
    if not graphic['video_url']:
        return {**graphic, 'kind': 'image', 'ratio': round(graphic['width'] / graphic['height'], 4)}
    picture = {'kind': 'video', 'url': graphic['url'], 'video': graphic['video_url'], 'type': graphic['video_type'],
               'absolute_url': graphic['absolute_url'], 'ratio': 1.3333}
    storage = season.graphic_video.storage
    still = STILLS + os.path.splitext(os.path.basename(season.graphic_video.name))[0] + '.jpg'
    try:
        with storage.open(still) as file:
            width, height = get_image_dimensions(file)
    except (OSError, ValueError):       # no still: the video shows its own first frame
        return picture
    if width and height:
        url = storage.url(still)
        picture.update(url=url, absolute_url=request.build_absolute_uri(url), ratio=round(width / height, 4))
    return picture


def _change(rank, before, seen_before):
    """(short text, up/down/'', the same in words) for how someone moved since the list before."""
    words, way = _move(rank, before, seen_before)
    if way and before.isdigit():
        return f"{'▲' if way == 'up' else '▼'} {abs(int(before) - int(rank))}", way, words
    return SHORT.get(words, words), way, words


def _board(season, seasons, show_elo):
    """The season's leaderboard: the podium, the rest in two halves, and who else was listed."""
    earlier = [s for s in seasons if s.start_date and season.start_date and s.start_date < season.start_date]
    ranks = defaultdict(dict)       # season id: {player id: rank}
    for season_id, player_id, rank in PRSeasonResult.objects.filter(pr_season__in=earlier).values_list(
            'pr_season_id', 'player_id', 'rank'):
        ranks[season_id][player_id] = (rank or '').strip().upper()
    before = next((ranks[s.id] for s in earlier if s.id in ranks), None)     # the list just before this one
    seen = {player_id for listed in ranks.values() for player_id in listed}

    results = _sorted_season_results(season)
    ids = [r.player_id for r in results]
    records, ratings = season_records(ids, season.id), _elo_then(ids, season) if show_elo else {}
    rows = []
    for result in results:
        rank, pid = (result.rank or '').strip().upper(), result.player_id
        history = ratings.get(pid, {'start': None, 'events': []})
        change, way, words = _change(rank, before.get(pid), pid in seen) if before is not None else ('', '', '')
        rows.append({'rank': rank, 'player': result.player, 'record': records[pid], 'change': change, 'way': way,
                     'words': words, 'elo': history['events'][-1]['after'] if history['events'] else history['start']})
    ranked = [r for r in rows if r['rank'].isdigit() and r['rank'] != '0']
    podium = ranked[:3] if [r['rank'] for r in ranked[:3]] == ['1', '2', '3'] else []
    rest = ranked[len(podium):]
    half = (len(rest) + 1) // 2
    others = (('Honorable mentions', [r for r in rows if r['rank'] == 'HM']),
              ('Inactive', [r for r in rows if r['rank'] in INACTIVE]),
              ('Also listed', [r for r in rows if not r['rank'].isdigit() and r['rank'] not in ('HM', *INACTIVE)]))
    return {'podium': podium, 'ranked': ranked, 'halves': [part for part in (rest[:half], rest[half:]) if part],
            'others': [(title, found) for title, found in others if found],
            'has_sets': any(r['record']['events'] for r in rows), 'has_elo': any(r['elo'] for r in rows)}


def season_page(request, pk):
    """Every season's graphic side by side, with this one in the middle, or its leaderboard (?view=list).

    Only this season's leaderboard is worked out. season.js asks for another one (HX-Request) when it is opened.
    """
    season = get_object_or_404(PRSeason, pk=pk, region_code_id=MICHIGAN_REGION_CODE)     # Michigan only, as before
    seasons = _seasons()
    season = next(s for s in seasons if s.id == season.id)
    board = _board(season, seasons, feature_enabled('elo_page', request.user)) if season.top else None
    context = {'season': season, 'board': board, 'view': 'list' if request.GET.get('view') == 'list' else ''}
    if request.headers.get('HX-Request'):
        response = render(request, 'main/ui/_season_board.html', context)
    else:
        for each in seasons:
            each.picture = _picture(request, each)
        at = seasons.index(season)
        context.update(seasons=seasons, newer=seasons[at - 1] if at else None, older=next(iter(seasons[at + 1:]), None))
        response = render(request, 'main/ui/season.html', context)
    patch_vary_headers(response, ['HX-Request'])
    return response


# --- Nominations and grid --------------------------------------------------------------

FIRST_ROWS = 20     # the rest wait behind "Show more"
NOMINATION_SORTS = {      # one for each column, in order. The keys the old page had are the same, so its links still sort
    # key: (column, (name in the Order box, and turned round), value, biggest first, classes)
    'name': ('Player', ('Name', 'Name, Z to A'), lambda r: r['name'].lower(), False, ''),
    'sets': ('PR sets', ('Most sets won', 'Fewest sets won'), lambda r: (r['record']['wins'], -r['record']['losses']), True, 'r'),
    'wr': ('Won', ('Best win rate', 'Lowest win rate'), lambda r: (r['record']['percent'] or 0, r['record']['wins']), True, 'r'),
    'mi': ('In Michigan', ('Most in Michigan', 'Fewest in Michigan'), lambda r: r['michigan'], True, 'r hide-s'),
    'oos': ('Elsewhere', ('Most outside Michigan', 'Fewest outside Michigan'), lambda r: r['elsewhere'], True, 'r hide-s'),
    'total': ('Events', ('Most events', 'Fewest events'), lambda r: r['record']['events'], True, 'r'),
}


def nominations(request):
    """Players nominated for this season's ranking, with their season so far.

    ?ordering=wr sorts by a column, and ?ordering=-wr turns it the other way round.
    """
    from .templatetags.ui import show_name
    season = PRSeason.objects.filter(is_active=True).first()
    query = (request.GET.get('q') or '').strip()[:60]
    asked = request.GET.get('ordering') or ''
    sort, turned = asked.removeprefix('-'), asked.startswith('-')
    if sort not in NOMINATION_SORTS:
        sort, turned = 'name', False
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
    _, _, value, biggest_first, _ = NOMINATION_SORTS[sort]
    down = biggest_first != turned
    rows.sort(key=value, reverse=down)
    if sort != 'name':      # players without a set have nothing to sort by, so they stay last both ways
        rows.sort(key=lambda r: r['record']['percent'] is None)
    columns = [{'key': key, 'title': title, 'classes': classes, 'on': key == sort, 'down': down if key == sort else first,
                'url': '?' + urlencode({**({'q': query} if query else {}), 'ordering': f'-{key}' if key == sort and not turned else key})}
               for key, (title, _, _, first, classes) in NOMINATION_SORTS.items()]
    return render(request, 'main/ui/shortlist.html', {
        'parts': [part for part in (rows[:FIRST_ROWS], rows[FIRST_ROWS:]) if part], 'rows': rows, 'season': season, 'name': short_name(season) if season else '', 'query': query, 'sort': sort,
        'columns': columns, 'sorts': [(f'-{key}', key, value[1][1]) if key == sort and turned else (key, key, value[1][0]) for key, value in NOMINATION_SORTS.items()]})


def _grid_sets(season, ids):
    """The sets the grid counts, and so the ones a click on a score lists. Leave DQs out with counts()."""
    return Set.objects.filter(pr_eligible=True, tournament__pr_season=season, player1_id__in=ids, player2_id__in=ids)


def _pair(season, players, one, two):
    """Two nominated players' sets this season, newest first, for the pop-up behind a score."""
    first, second = (next((p for p in players if p.id == pid), None) for pid in (one, two))
    if not season or not first or not second or first == second:
        raise Http404('Not two nominated players.')
    sets = []
    for played in (_grid_sets(season, {one, two}).select_related('tournament', 'player1', 'player2')
                   .order_by(F('tournament__date').desc(nulls_last=True), '-tournament_id', '-id')):
        if counts(played.player1_score, played.player2_score, played.winner_id, played.player1_id, played.player2_id):
            winner = first if played.winner_id == one else second
            row = side_of(played, winner.id, show_elo=False)        # the winner's games first
            sets.append({'event': played.tournament, 'round': row['round'], 'score': row['score'], 'winner': winner})
    wins = sum(row['winner'] is first for row in sets)
    return {'first': first, 'second': second, 'wins': wins, 'losses': len(sets) - wins, 'sets': sets}


def grid(request):
    """Every nominated player against every other, this season's PR sets.

    ?p1=<id>&p2=<id> are the sets behind one score: the pop-up asks for just those, and the
    same address opened as a page shows them above the grid."""
    season = PRSeason.objects.filter(is_active=True).first()
    players = list(Player.objects.filter(pr_eligible=True).select_related('main_char').order_by(Lower('name')))
    ids = {p.id for p in players}
    context = {'players': players if season else [], 'season': season, 'name': short_name(season) if season else ''}
    if 'p1' in request.GET or 'p2' in request.GET:
        context['pair'] = _pair(season, players, _number(request.GET.get('p1')), _number(request.GET.get('p2')))
        if request.headers.get('HX-Request'):
            response = render(request, 'main/ui/_grid_sets.html', context)
            patch_vary_headers(response, ['HX-Request'])
            return response
    won = defaultdict(int)
    if season:
        rows = _grid_sets(season, ids)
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
    response = render(request, 'main/ui/grid.html', {**context, 'table': table})
    patch_vary_headers(response, ['HX-Request'])
    return response


def elo_list(request):
    """/elo/ on the new look. The players list is the Elo list now; a link to one season's or
    year's Elo has a page of its own."""
    from .views_elo import elo_leaderboard
    from .views_stats_elo import elo_then
    params = request.GET
    if not feature_enabled('elo_page', request.user):       # the old page also does "log in first"
        return elo_leaderboard(request)
    if params.get('season') or params.get('year'):
        return elo_then(request)
    kept = {'q': params.get('q'), 'region': 'all' if params.get('region') == 'all' else None}
    query = urlencode({key: value for key, value in kept.items() if value})
    address = reverse('players') + (f'?{query}' if query else '')
    if request.headers.get('HX-Request'):      # "Now" was picked on that page: leave it, don't swap the list into it
        return HttpResponse(headers={'HX-Redirect': address})
    return redirect(address)
