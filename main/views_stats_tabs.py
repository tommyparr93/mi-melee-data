"""What each tab of the Stats page shows. Every function gets the request and the page's context (the season or
year and its numbers) and returns what its template needs. `own` holds the tab's filters that are in use."""
import calendar
import datetime
import math
from collections import defaultdict

from django.db.models.functions import Lower

from . import elo, stats_book
from .event_page import ordinal
from .models import MICHIGAN_REGION_CODE, Character, Player, PRSeason, PRSeasonResult, Tournament, TournamentSeries
from .records import counts
from .templatetags.ui import show_name
from .views_browse import _places
from .views_rankings import _grid_sets, short_name

TOWNS = 8       # in the list beside the map
TOP_N, MIN_SETS = (10, 15, 20, 30), (5, 10, 20, 50)     # choices on the Power ranking tab, as on the old page


def with_names(records):
    """The record book with players, events and series in place of their ids."""
    rows = [row for record in records for row in record['top']]
    players = Player.objects.select_related('main_char').in_bulk(
        {row[key] for row in rows for key in ('who', 'vs') if row.get(key)})
    events = Tournament.objects.in_bulk({row['event'] for row in rows if row['event']})
    series = TournamentSeries.objects.in_bulk({row['series'] for row in rows if row.get('series')})
    out = []
    for record in records:
        top = []
        for number, row in enumerate(record['top'], start=1):
            event, who, vs = events.get(row['event']), players.get(row['who']), players.get(row.get('vs'))
            if (row['who'] and not who) or (row.get('vs') and not vs) or not (who or event):
                continue        # deleted or merged since the numbers were made
            sub = row['sub']
            if row.get('place'):
                sub = f"{ordinal(row['place'])}" + (f' of {event.entrant_count:,} players' if event and event.entrant_count else ' place')
            top.append({**row, 'number': ordinal(number), 'who': who, 'vs': vs, 'event': event, 'sub': sub,
                        'unit': stats_book.unit(row['value'], record['unit']),
                        'series': series.get(row.get('series'))})
        if top:
            out.append({**record, 'first': top[0], 'rest': top[1:]})
    return out


def records_tab(request, page):
    everyone = request.GET.get('region') == 'all'
    records = page['numbers']['book']['all' if everyone else 'mi']
    return {'records': with_names([r for r in records if page['show_elo'] or not r['elo']]), 'everyone': everyone,
            'own': {'region': 'all' if everyone else None}}


def share(part, whole):
    return round(100 * part / whole, 1) if whole else 0


def scene_tab(request, page):
    """When and where Michigan plays, how sets end, who is new."""
    scene, season, year = page['scene'], page['season'], page['year']
    most = max([n for _, _, n in page['by_month']], default=0) or 1

    def chosen(y, month):
        if season:
            return bool(season.start_date) and (season.start_date.year, season.start_date.month) <= (y, month) and (
                not season.end_date or (y, month) <= (season.end_date.year, season.end_date.month))
        return not year or y == year
    months, seen = [], None
    for y, month, n in page['by_month']:
        months.append({'name': f'{calendar.month_name[month]} {y}', 'n': n, 'height': share(n, most), 'on': chosen(y, month),
                       'year': y if y != seen else None})
        seen = y
    busiest = max([day['events'] for day in scene['week']], default=0)
    week = [{**day, 'name': calendar.day_name[i], 'width': share(day['events'], busiest)} for i, day in enumerate(scene['week'])]

    held, spots = {city: n for city, n, _ in scene['towns']}, []
    key_of = {}
    for place in _places():
        key_of.update(dict.fromkeys(place['cities'], place['key']))
        n = sum(held.get(city, 0) for city in place['cities'])
        if n:
            spots.append({**place, 'count': n, 'size': round(6 + math.sqrt(n) * 1.3, 1)})
    most_held = scene['towns'][0][1] if scene['towns'] else 0
    towns = [{'name': city, 'n': n, 'width': share(n, most_held), 'key': key_of.get(city)} for city, n, _ in scene['towns']]

    fresh = stats_book.new_players()
    most_new = max([n for _, n, _ in fresh], default=0)
    chars, active = stats_book.mains()
    named = Character.objects.in_bulk([char for char, _ in chars])
    return {
        'months': months, 'most': most, 'week': week, 'spots': spots, 'towns': towns[:TOWNS], 'more_towns': towns[TOWNS:],
        'fresh': [{'year': y, 'n': n, 'width': share(n, most_new), 'back': round(share(back, n)), 'dim': bool(year) and y != year}
                  for y, n, back in fresh],
        'mains': [(named[char], n) for char, n in chars if char in named], 'known': sum(n for _, n in chars), 'active': active}


def one_tab(request, page):
    """Who had the highest Elo in Michigan: every stretch as one band, then the holders."""
    season, year = page['season'], page['year']
    first, last = datetime.date.min, datetime.date.max
    if season:
        first, last = season.start_date or first, season.end_date or last
    elif year:
        first, last = datetime.date(year, 1, 1), datetime.date(year, 12, 31)
    reigns, newest = [], None
    for reign in stats_book.reigns():
        newest = reign['to']
        start, end = max(reign['from'], first), min(reign['to'], last)
        if start <= end:        # the part of it inside the chosen time
            cut = (start, end) != (reign['from'], reign['to'])
            reigns.append({**reign, 'from': start, 'to': end, 'days': (end - start).days + 1 if cut else reign['days']})
    people = Player.objects.select_related('main_char').in_bulk({reign['player'] for reign in reigns})
    reigns = [{**reign, 'player': people[reign['player']]} for reign in reigns if reign['player'] in people]
    total, holders = sum(reign['days'] for reign in reigns), {}
    for reign in reigns:
        holder = holders.setdefault(reign['player'].id, {'player': reign['player'], 'days': 0, 'times': 0, 'elo': 0,
                                                         'shade': len(holders) % 4})
        holder.update(days=holder['days'] + reign['days'], times=holder['times'] + 1, elo=max(holder['elo'], reign['elo']),
                      to=reign['to'], now=reign['to'] == newest)
        reign.update(shade=holder['shade'], wide=reign['days'] > total * .09, now=reign['to'] == newest)
    return {'reigns': reigns, 'holders': sorted(holders.values(), key=lambda holder: -holder['days'])}


def picked(request, name, choices, usual):
    """One of the choices from the address, or the usual one."""
    value = request.GET.get(name) or ''
    return int(value) if value.isdigit() and int(value) in choices else usual


def rank_history():
    """Every numbered Michigan ranking, oldest season first, for players ranked at least twice."""
    seasons, ranks = {}, defaultdict(dict)
    for result in (PRSeasonResult.objects.filter(pr_season__region_code=MICHIGAN_REGION_CODE)
                   .select_related('player', 'pr_season').order_by('pr_season__start_date', 'pr_season_id')):
        rank = elo.parse_rank(result.rank)
        if rank:
            seasons[result.pr_season_id] = short_name(result.pr_season)
            ranks[result.player][result.pr_season_id] = rank
    lines = [{'name': show_name(player), 'ranks': [found.get(season) for season in seasons]}
             for player, found in ranks.items() if len(found) > 1]
    lines.sort(key=lambda line: (line['ranks'][-1] or 999, min(r for r in line['ranks'] if r)))
    return {'seasons': list(seasons.values()), 'lines': lines}


def pr_grid(season):
    """Every player up for the ranking against every other, this season's PR sets."""
    players = list(Player.objects.filter(pr_eligible=True).order_by(Lower('name'))) if season else []
    won = defaultdict(int)
    if players:
        for p1, p2, s1, s2, winner in _grid_sets(season, {p.id for p in players}).values_list(
                'player1_id', 'player2_id', 'player1_score', 'player2_score', 'winner_id'):
            if counts(s1, s2, winner, p1, p2):
                won[winner, p2 if winner == p1 else p1] += 1
    table = []
    for row in players:
        cells = [{'other': other, 'same': row == other, 'wins': won[row.id, other.id], 'losses': won[other.id, row.id]}
                 for other in players]
        table.append({'player': row, 'cells': cells, 'wins': sum(cell['wins'] for cell in cells)})
    return players, table


def pr_tab(request, page):
    """The numbers behind the power ranking."""
    top_n, min_sets = picked(request, 'top_n', TOP_N, 15), picked(request, 'min_sets', MIN_SETS, 10)
    totals = page['numbers']['totals']
    best = sorted(((round(100 * won / n, 1), n, player) for player, (won, n, _) in totals.items() if n >= min_sets),
                  reverse=True)[:top_n]
    busy = sorted(((events, n, player) for player, (_, n, events) in totals.items()), reverse=True)[:top_n]
    people = Player.objects.select_related('main_char').in_bulk({row[2] for row in best + busy})
    most = busy[0][0] if busy else 0
    grid_season = page['season'] or PRSeason.objects.filter(is_active=True).first()
    players, table = pr_grid(grid_season)
    return {
        'best': [{'player': people[player], 'value': rate, 'width': rate, 'n': n} for rate, n, player in best if player in people],
        'busy': [{'player': people[player], 'value': n, 'width': share(n, most)} for n, _, player in busy if player in people],
        'top_n': top_n, 'min_sets': min_sets, 'top_choices': TOP_N, 'set_choices': MIN_SETS, 'ranks': rank_history(),
        'grid_season': grid_season, 'grid_players': players, 'grid': table,
        'own': {'top_n': top_n if top_n != 15 else None, 'min_sets': min_sets if min_sets != 10 else None}}
