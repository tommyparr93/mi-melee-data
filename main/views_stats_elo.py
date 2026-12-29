"""Elo on the new look: the Elo tab of the Stats page. The numbers come from elo_queries.py."""
import datetime

from django.db.models import F

from . import elo
from . import elo_queries as eq
from .models import MICHIGAN_REGION_CODE, Player, PRSeason, PRSeasonResult
from .stats_book import kept
from .templatetags.ui import show_name

ROWS = 15       # upsets and gains, as on the old page
BAND = 200      # Elo points per bar, so a count fits over every bar on a phone


def season_lines(season):
    """The ranked players' Elo through one season. Without a list yet, the players up for it, by Elo now."""
    from .views import _rank_sort_key
    results = sorted(PRSeasonResult.objects.filter(pr_season=season).select_related('player'), key=_rank_sort_key)
    people = [(result.player, result.rank) for result in results if elo.parse_rank(result.rank)]
    if season.is_active or not people:
        people = [(player, '') for player in Player.objects.filter(pr_eligible=True)
                  .order_by(F('rating__rating').desc(nulls_last=True), 'name')]
    today = datetime.date.today()
    end = min(season.end_date or today, today)
    found = eq.players_elo_window([player.id for player, _ in people], season.start_date, end) if people and season.start_date else {}
    rows = []
    for player, rank in people:
        window = found.get(player.id)
        if not window or window['start'] is None:
            continue
        events = window['events']
        last = events[-1]['after'] if events else window['start']
        points = [[season.start_date.isoformat(), round(window['start'])]] + [[e['date'], round(e['after'])] for e in events]
        rows.append({'id': player.id, 'name': show_name(player), 'rank': rank, 'start': round(window['start']), 'end': round(last),
                     'change': last - window['start'], 'events': len(events), 'points': points})
    return rows


def upsets(region, season, year):
    # A doubles night that was imported like singles has no real upsets.
    found = eq.biggest_upsets(limit=ROWS * 4, region=region, season_id=season, year=year)
    return [{**row, 'score': row['score'].replace('-', '–')} for row in found
            if 'double' not in row['tournament_name'].lower()][:ROWS]


def elo_tab(request, page):
    season, year = page['season'], page['year']
    region = eq.Board.from_params(request.GET).region
    region = region if region in dict(eq.REGION_CHOICES) else 'mi'
    compared = eq.elo_vs_pr()
    shown = season or PRSeason.objects.filter(is_active=True, region_code_id=MICHIGAN_REGION_CODE).order_by('-start_date').first() \
        or (compared['season'] if compared else None)
    lines = kept(f'season-elo:{shown.id}:{datetime.date.today()}', lambda: season_lines(shown)) if shown else []
    spread = eq.rating_distribution(region=region, bin_size=BAND)
    most = max([band['count'] for band in spread], default=1)
    for band in spread:
        band['height'] = round(100 * band['count'] / most, 1)
    key = f"{region}:{season.id if season else ''}:{year or ''}"
    orders = [{'name': show_name(row['name']), 'pr': elo.parse_rank(row['pr_rank']), 'elo': row['elo_rank']}
              for row in (compared or {'rows': []})['rows'] if row['elo_rank']]
    return {
        'region': region, 'regions': eq.REGION_CHOICES, 'lines_season': shown, 'lines': lines,
        'spread': spread, 'spread_total': sum(band['count'] for band in spread), 'compared': compared, 'orders': orders,
        'upsets': kept(f'upsets:{key}', lambda: upsets(region, season.id if season else None, year)),
        'gains': kept(f'gains:{key}', lambda: eq.biggest_event_gains(limit=ROWS, region=region, year=year,
                                                                     season_id=season.id if season else None)),
        'own': {'region': region if region != 'mi' else None}}
