"""What each tab of the Stats page shows. Every function gets the request and the page's context (the season or
year and its numbers) and returns what its template needs. `own` holds the tab's filters that are in use."""
import calendar
import math
from urllib.parse import urlencode

from . import stats_book
from .event_page import ordinal
from .models import Character, Player, Tournament, TournamentSeries
from .views_browse import _places

TOWNS = 8       # in the list beside the map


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
            'whose': True, 'on_board': [key for key, *_ in COLUMNS], 'own': {'region': 'all' if everyone else None}}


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


COLUMNS = (     # key, heading, needs Elo, always in the table
    ('titles', 'Events won', False, True), ('rate', 'Win rate', False, True), ('streak', 'Sets won in a row', False, True),
    ('clutch', 'Last games', False, True), ('dog', 'Underdog wins', True, True), ('peak', 'Best Elo', True, True),
    ('events', 'Events', False, True), ('sets', 'Sets', False, True),
    ('titles-row', 'Events won in a row', False, False), ('cities', 'Cities', False, False))
PERCENT = ('rate', 'clutch')
SHORT, LONG = 20, stats_book.LEADERS


def leaders_tab(request, page):
    """The best players by any column. A row opens to that player's place in every column."""
    params, everyone = request.GET, request.GET.get('region') == 'all'
    board = page['numbers']['leaders']['all' if everyone else 'mi']
    columns = {key: (label, table) for key, label, needs_elo, table in COLUMNS if page['show_elo'] or not needs_elo}
    by = params.get('by') if params.get('by') in columns else 'titles'
    order = board['order'][by]
    shown = order if params.get('top') == str(LONG) else order[:SHORT]
    people = Player.objects.select_related('main_char').in_bulk(shown)
    places = {}     # column: {player: place}. The same value is the same place.
    for key in columns:
        places[key], last = {}, None
        for number, player in enumerate(board['order'][key], start=1):
            value = board['rows'][player][key][0]
            if value != last:
                place, last = number, value
            places[key][player] = place
    in_table = [key for key, (_, table) in columns.items() if table or key == by]
    rows = []
    for player in shown:
        if player not in people:
            continue        # deleted or merged since the numbers were made
        marks = {key: {'key': key, 'label': columns[key][0], 'value': mark[0], 'detail': mark[1], 'percent': key in PERCENT,
                       'place': ordinal(places[key][player]) if player in places[key] else ''}
                 for key, mark in board['rows'][player].items() if key in columns}
        rows.append({'player': people[player], 'place': places[by][player], 'cells': [marks.get(key, {'key': key}) for key in in_table],
                     'marks': [marks[key] for key in columns if key in marks]})
    own = {'region': 'all' if everyone else None, 'by': by if by != 'titles' else None, 'top': LONG if len(shown) > SHORT else None}
    return {'rows': rows, 'by': by, 'everyone': everyone, 'whose': True, 'own': own,
            'columns': [{'key': key, 'label': label, 'need': board['need'].get(key)} for key, (label, _) in columns.items()],
            'heads': [{'key': key, 'label': columns[key][0], 'need': board['need'].get(key)} for key in in_table],
            'more': min(len(order), LONG) if len(order) > len(shown) else 0, 'long': LONG,
            'kept': urlencode({key: value for key, value in own.items() if value and key != 'by'})}
