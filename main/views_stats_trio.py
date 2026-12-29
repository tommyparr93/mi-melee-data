"""Three players side by side: /analytics/?tab=h2h&p1=&p2=&p3=, the old head-to-head address.
Two players have their own page at /compare/. ?extra=<ids> pins opponents to the top of the list they share."""
from collections import defaultdict
from urllib.parse import urlencode

from django.shortcuts import redirect, render
from django.urls import reverse

from .elo import parse_rank
from .elo_queries import h2h_prediction, player_board_rank
from .models import MICHIGAN_REGION_CODE, Player, PRSeason, PRSeasonResult
from .player_page import Career, percent, record
from .search import find_players
from .site_settings import feature_enabled
from .views_compare import _address, _number

FIRST = 15      # shared opponents before "Show all", as on the old page
PINS = 20


def trio_address(ids, season=None, extra=()):
    kept = {'tab': 'h2h', **{f'p{n}': pid for n, pid in enumerate(ids, start=1)}, 'season': season,
            'extra': ','.join(str(pid) for pid in extra)}
    return f"{reverse('analytics')}?{urlencode({key: value for key, value in kept.items() if value})}"


def pinned(params, ids):
    out = []
    for text in (params.get('extra') or '').split(',')[:PINS]:
        pid = _number(text.strip())
        if pid and pid not in ids and pid not in out:
            out.append(pid)
    return out


def names(request, ids, season, extra):
    """The names under a search box: a new player for one of the three, or one more pinned opponent."""
    query, side = (request.GET.get('q') or '').strip()[:60], request.GET.get('pick')
    rows = []
    for player in find_players(query, 10) if len(query) > 1 else []:
        if player.id in ids or (side == 'extra' and player.id in extra):
            continue
        if side == 'extra':
            rows.append((player, trio_address(ids, season, [*extra, player.id])))
        else:
            swapped = [player.id if f'p{n}' == side else pid for n, pid in enumerate(ids, start=1)]
            rows.append((player, trio_address(swapped, season, [pid for pid in extra if pid != player.id])))
    return render(request, 'main/ui/_compare_pick.html', {'rows': rows[:8], 'query': query, 'short': len(query) < 2})


def by_time(careers, season):
    """Each player's win rate in every month of a season, or in every year."""
    found = defaultdict(lambda: [[], [], []])
    for n, career in enumerate(careers):
        for row in career.filtered(season):
            date = row['event'].date
            if date:
                found[(date.year, date.month if season else 0)][n].append(row)
    rows = []
    for (year, month), sides in sorted(found.items(), reverse=True):
        cells = [(*record(side), percent(*record(side))) for side in sides]
        if any(cell[2] is not None for cell in cells):
            date = next(row['event'].date for side in sides for row in side)
            rows.append({'name': date.strftime('%B %Y') if season else year, 'cells': cells})
    return rows


def leader(cells):
    """Which of the three has the best win rate, or None when it is shared."""
    best = max((cell[2] for cell in cells if cell[2] is not None), default=None)
    ahead = [n for n, cell in enumerate(cells) if cell[2] == best]
    return ahead[0] if best is not None and len(ahead) == 1 else None


def trio(request):
    params = request.GET
    wanted = [_number(params.get(key)) for key in ('p1', 'p2', 'p3')]
    people = Player.objects.select_related('main_char', 'rating').in_bulk([pid for pid in wanted if pid])
    ids = [pid for pid in dict.fromkeys(wanted) if pid in people]
    season = _number(params.get('season'))
    if len(ids) < 3:        # someone is missing or named twice: two players, or one, are on Compare
        return redirect(_address(*(ids + [None, None])[:2], season))
    extra = pinned(params, ids)
    if params.get('pick'):
        return names(request, ids, season, extra)

    show_elo = feature_enabled('elo_analytics', request.user)
    players = [people[pid] for pid in ids]
    careers = [Career(player, show_elo) for player in players]
    entered = {found for career in careers for found in career.seasons()}
    seasons = list(PRSeason.objects.filter(region_code=MICHIGAN_REGION_CODE, id__in=entered).order_by('-start_date', '-id'))
    chosen = next((s for s in seasons if s.id == season), None)
    season = chosen.id if chosen else None

    ranks = defaultdict(list)
    for result in (PRSeasonResult.objects.filter(player__in=ids, pr_season__region_code=MICHIGAN_REGION_CODE)
                   .select_related('pr_season').order_by('-pr_season__start_date')):
        if parse_rank(result.rank):
            ranks[result.player_id].append((parse_rank(result.rank), result.pr_season))
    sides = []
    for n, (player, career) in enumerate(zip(players, careers), start=1):
        rows, rating = career.filtered(season), getattr(player, 'rating', None) if show_elo else None
        wins, losses = record(rows)
        listed = ranks[player.id]
        sides.append({
            'key': f'p{n}', 'player': player, 'wins': wins, 'losses': losses, 'percent': percent(wins, losses),
            'events': len({row['event'].id for row in rows if row['result'] in ('W', 'L')}),
            'best': min(listed, key=lambda found: found[0]) if listed else None, 'latest': listed[0] if listed else None,
            'rating': rating, 'rank': player_board_rank(player.id, rating=rating) if rating else None,
            'without': _address(*[pid for pid in ids if pid != player.id], season),
            'pick': trio_address(ids, season, extra)})
    pairs = []
    for a, b in ((0, 1), (0, 2), (1, 2)):
        sets = careers[a].against(ids[b], season)
        wins, losses = record(sets)
        met = next((row for row in sets if row['result'] in ('W', 'L')), None)
        pairs.append({'first': players[a], 'second': players[b], 'wins': wins, 'losses': losses, 'last': met,
                      'chance': h2h_prediction(ids[a], ids[b]) if show_elo else None, 'url': _address(ids[a], ids[b], season)})

    known = [{row['player'].id: row for row in career.opponents(season)} for career in careers]
    shared = set.intersection(*(set(found) for found in known)) - set(ids)
    others = Player.objects.select_related('main_char').in_bulk(shared | set(extra))
    rows = []
    for pid in list(extra) + [pid for pid in shared if pid not in extra]:
        if pid in others:
            cells = [(found[pid]['wins'], found[pid]['losses'], found[pid]['percent']) if pid in found else (0, 0, None) for found in known]
            rows.append({'player': others[pid], 'cells': cells, 'lead': leader(cells), 'sets': sum(cell[0] + cell[1] for cell in cells),
                         'unpin': trio_address(ids, season, [e for e in extra if e != pid]) if pid in extra else None})
    rows.sort(key=lambda row: (row['unpin'] is None, -row['sets'], (row['player'].name or '').lower()))
    first = FIRST + sum(row['unpin'] is not None for row in rows)
    return render(request, 'main/ui/stats_trio.html', {
        'sides': sides, 'players': players, 'pairs': pairs, 'seasons': seasons, 'season': chosen, 'show_elo': show_elo,
        'times': by_time(careers, season), 'others': rows[:first], 'more_others': rows[first:], 'others_count': len(rows), 'shared': len(shared),
        'extra': ','.join(str(pid) for pid in extra), 'pick': trio_address(ids, season, extra)})
