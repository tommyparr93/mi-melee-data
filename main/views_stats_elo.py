"""Elo on the new look: the Elo tab of the Stats page, and /elo/ for the end of a season or a year.
The numbers come from elo_queries.py."""
import datetime
from itertools import islice

from django.core.paginator import Paginator
from django.db.models import F, Q
from django.shortcuts import get_object_or_404, render
from django.utils.cache import patch_vary_headers

from . import elo
from . import elo_queries as eq
from .models import MICHIGAN_REGION_CODE, Player, PRSeason, PRSeasonResult, SetRating
from .site_settings import feature_required
from .stats_book import SETTLED, kept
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
    """The same rules as in Records: both had a settled Elo, and no doubles nights that were imported like singles."""
    def settled(player, date):
        rated = SetRating.objects.filter(Q(set__player1_id=player) | Q(set__player2_id=player), date__lt=date)
        return rated[:SETTLED].count() >= SETTLED
    found = (row for row in eq.biggest_upsets(limit=ROWS * 10, region=region, season_id=season, year=year)
             if 'double' not in row['tournament_name'].lower()
             and settled(row['winner_id'], row['date']) and settled(row['loser_id'], row['date']))
    return [{**row, 'score': row['score'].replace('-', '–')} for row in islice(found, ROWS)]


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


# --- Elo at the end of a season or a year: /elo/?season= and /elo/?year= ------------------

PER_PAGE = 20
ORDERS = (('rank', 'Highest Elo'), ('peak', 'Best Elo ever'), ('trend', 'Biggest rise'), ('wl', 'Best win rate'),
          ('sets', 'Most sets'), ('last', 'Played last'), ('name', 'Name'))


def elo_then(request):
    """Everybody's Elo on the last day of a season or a year. Without either, the players list is the page."""
    from .views_elo import _board_context
    context = _board_context(request)
    rows = Paginator(context['page'].paginator.object_list, PER_PAGE).get_page(request.GET.get('page'))
    players = Player.objects.select_related('main_char').in_bulk([row['player_id'] for row in rows])
    for row in rows:
        row['player'] = players.get(row['player_id'])
    board = context['board']
    season = PRSeason.objects.filter(pk=board.season_id).first() if board.season_id else None
    then = season.name if season else board.year
    adding = request.headers.get('HX-Target') == 'more'
    context.update(
        rows=rows, page=rows, orders=ORDERS, season=season, adding=adding, page_query=context['page_qs'],
        heading=f'Elo at the end of {then}' if context['data']['as_of'] else 'Elo now', part=adding,
        # The usual choice comes first: the "More filters" count takes the first one as "not used".
        min_choices=sorted({0, 10, 20, 50, 100, 200, elo.PROVISIONAL_SETS, board.min_sets}, key=lambda n: (n != elo.PROVISIONAL_SETS, n)),
        active_choices=sorted(eq.ACTIVE_CHOICES, key=lambda choice: choice[0] != eq.DEFAULT_ACTIVE_DAYS), usual_min=elo.PROVISIONAL_SETS)
    response = render(request, 'main/ui/stats_board_rows.html' if adding else 'main/ui/stats_board.html', context)
    patch_vary_headers(response, ['HX-Target'])
    return response


@feature_required('elo_page')
def elo_line(request, pk):
    """The Elo line that opens under a player on that page. ?to=<date> ends it there."""
    player, to = get_object_or_404(Player, pk=pk), request.GET.get('to') or '9999'
    points = [[event['date'], round(event['after']), event['tid'], event['name'], round(event['delta']), int(event['key'])]
              for event in eq.chart_events(player.id) if event['date'] <= to]
    return render(request, 'main/ui/stats_board_line.html', {'points': points, 'line_id': f'elo-line-{player.id}'})
