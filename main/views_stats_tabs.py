"""What each tab of the Stats page shows. Every function gets the request and the page's context (the season or
year and its numbers) and returns what its template needs. `own` holds the tab's filters that are in use."""
from .event_page import ordinal
from .models import Player, Tournament, TournamentSeries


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
                        'series': series.get(row.get('series'))})
        if top:
            out.append({**record, 'first': top[0], 'rest': top[1:]})
    return out


def records_tab(request, page):
    everyone = request.GET.get('region') == 'all'
    records = page['numbers']['book']['all' if everyone else 'mi']
    return {'records': with_names([r for r in records if page['show_elo'] or not r['elo']]), 'everyone': everyone,
            'own': {'region': 'all' if everyone else None}}
