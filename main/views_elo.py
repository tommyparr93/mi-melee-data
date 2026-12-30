"""Views for the Elo feature. Every view is gated with feature_required.

Data comes from main/elo_queries.py; this module only shapes it for templates.
Fragments whose output is the same for every visitor allowed to see them are
wrapped in cached_partial, inside feature_required so the access check always
runs first (the cache key includes _data_version(), which covers Elo rebuilds
and switch changes). The /elo/ page and the header tile are not cached: the
page's nav and the tile's leaderboard link depend on the user.
"""
import datetime
import json

from django.core.paginator import Paginator
from django.http import QueryDict
from django.db.models import F
from django.shortcuts import get_object_or_404, render

from . import elo
from . import elo_queries as eq
from .models import MICHIGAN_REGION_CODE, EloTier, Player, PRSeason, PRSeasonResult, SetRating
from .site_settings import feature_required
from .views import cached_partial

PAGE_SIZE = 50

SORTS = {
    # key: (row field, descending by default)
    'rank': ('rank', False),
    'name': ('name', False),
    'rating': ('rating', True),
    'peak': ('peak', True),
    'wl': ('win_pct', True),
    'sets': ('sets', True),
    'trend': ('trend', True),
    'last': ('last_active', True),
}


def _json(data):
    """JSON safe to put inside <script type="application/json">."""
    return json.dumps(data).replace('</', '<\\/')


# --- Player page -------------------------------------------------------------

def _spark_points(values, width=90, height=24):
    """SVG polyline points for a tiny sparkline, or '' with fewer than 2 values."""
    if len(values) < 2:
        return ''
    lo, hi = min(values), max(values)
    span = (hi - lo) or 1.0
    step = width / (len(values) - 1)
    return ' '.join(f'{i * step:.1f},{height - 2 - (v - lo) / span * (height - 4):.1f}'
                    for i, v in enumerate(values))


@feature_required('elo_player_tile')
def player_elo_tile(request, pk):
    """HTMX fragment for the player header (loaded into #player-elo-tile).

    Not cached: the leaderboard link depends on whether this user may see /elo/."""
    player = get_object_or_404(Player, pk=pk)
    summary = eq.player_summary(player.id)
    if summary:
        summary['spark_points'] = _spark_points(summary['spark'])
    return render(request, 'main/elo/player_tile.html', {
        'player': player, 'elo': summary, 'provisional_sets': elo.PROVISIONAL_SETS,
        'trend_days': eq.TREND_DAYS,
    })


@feature_required('elo_player_tab')
@cached_partial(timeout=900)
def player_elo_tab(request, pk):
    """HTMX fragment for the Elo tab (loaded into #table-content)."""
    player = get_object_or_404(Player, pk=pk)
    series = eq.player_elo_series(player.id)
    summary = eq.player_summary(player.id, series) if series else None
    by_event = {}
    for s in series:
        s['expected_pct'] = round(s['expected'] * 100)
        by_event.setdefault(s['tournament_id'], []).append(s)
    events = []
    if series:
        for tid, t in eq.player_elo_by_tournament(player.id, series).items():
            ev_sets = by_event.get(tid, [])
            wins = sum(1 for s in ev_sets if s['won'])
            events.append(dict(t, tournament_id=tid, set_rows=ev_sets, wins=wins, losses=len(ev_sets) - wins))
    return render(request, 'main/elo/player_tab.html', {
        'player': player, 'elo': summary,
        'events': list(reversed(events)), 'n_sets': len(series),
        'chart_json': _json(eq.chart_events(player.id, series)) if series else '[]',
        'provisional_sets': elo.PROVISIONAL_SETS,
    })


# --- /elo/ leaderboard -------------------------------------------------------

def _querystring(params, **extra):
    q = QueryDict(mutable=True)
    for k, v in {**params, **extra}.items():
        if v not in (None, ''):
            q[k] = v
    return q.urlencode()


def _board_context(request):
    board = eq.Board.from_params(request.GET)
    data = eq.leaderboard(board=board)
    rows = data['rows']
    for r in rows:
        total = r['wins'] + r['losses']
        r['win_pct'] = round(r['wins'] / total * 100) if total else 0

    sort = request.GET.get('sort', 'rank')
    if sort not in SORTS:
        sort = 'rank'
    field, desc = SORTS[sort]
    order = request.GET.get('dir')
    if order not in ('asc', 'desc'):
        order = 'desc' if desc else 'asc'
    if sort != 'rank' or order != 'asc':
        def key(r):
            v = r[field]
            if field == 'name':
                return v.lower()
            return v if v is not None else datetime.date.min
        rows = sorted(rows, key=key, reverse=(order == 'desc'))

    page = Paginator(rows, PAGE_SIZE).get_page(request.GET.get('page'))
    base = board.params()
    columns = []
    for k, label in (('rank', '#'), ('name', 'Player'), ('rating', 'Elo'), ('peak', 'Peak'),
                     ('wl', 'W-L'), ('trend', f'{eq.TREND_DAYS}d'), ('last', 'Last set')):
        d = SORTS[k][1]
        next_dir = ('asc' if order == 'desc' else 'desc') if k == sort else ('desc' if d else 'asc')
        columns.append({'key': k, 'label': label, 'active': k == sort, 'dir': order,
                        'qs': _querystring(base, sort=k, dir=next_dir)})

    seasons = list(PRSeason.objects.filter(region_code_id=MICHIGAN_REGION_CODE, end_date__isnull=False)
                   .order_by('-end_date').values('id', 'name'))
    first = SetRating.objects.order_by('date').values_list('date', flat=True).first()
    years = list(range(datetime.date.today().year - 1, first.year - 1, -1)) if first else []
    sort_params = {'sort': sort, 'dir': order} if (sort != 'rank' or order != 'asc') else {}
    return {
        'movers': eq.top_movers(region=board.region, end=data['as_of']),
        'trend_days': eq.TREND_DAYS, 'sort': sort, 'dir': order, 'default_active': eq.DEFAULT_ACTIVE_DAYS,
        'board': board, 'data': data, 'page': page, 'columns': columns,
        'region_choices': eq.REGION_CHOICES, 'active_choices': eq.ACTIVE_CHOICES,
        'seasons': seasons, 'years': years,
        'page_qs': _querystring({**base, **sort_params}),
        'provisional_sets': elo.PROVISIONAL_SETS,
        'is_default_region': board.region == 'mi',
    }


@feature_required('elo_page')
def elo_leaderboard(request):
    """The /elo/ page. HTMX requests aimed at the board get just the board."""
    ctx = _board_context(request)
    if request.headers.get('HX-Request') and request.headers.get('HX-Target') == 'elo-board':
        ctx['oob'] = True  # the movers panel is swapped out-of-band alongside the table
        return render(request, 'main/elo/_board.html', ctx)
    ctx['base_k'] = elo.BASE_K
    ctx['default_rating'] = int(elo.DEFAULT_RATING)
    ctx['established_sets'] = elo.ESTABLISHED_SETS
    ctx['tiers'] = list(EloTier.objects.order_by('-k_multiplier'))
    return render(request, 'main/elo/leaderboard.html', ctx)


@feature_required('elo_page')
@cached_partial(timeout=900)
def elo_player_chart(request, pk):
    """Small rating chart for an expanded leaderboard row."""
    player = get_object_or_404(Player, pk=pk)
    events = eq.chart_events(player.id)
    return render(request, 'main/elo/_row_chart.html', {
        'player': player, 'chart_json': _json(events), 'n_events': len(events),
    })


# --- Analytics tab -----------------------------------------------------------

@feature_required('analytics_access', 'elo_analytics')
@cached_partial(timeout=900)
def analytics_elo(request):
    """Analytics "Elo" tab (HTMX partial loaded into #analytics-content)."""
    board = eq.Board.from_params(request.GET)
    season_id = board.season_id
    seasons = list(PRSeason.objects.filter(region_code_id=MICHIGAN_REGION_CODE)
                   .order_by('-start_date').values('id', 'name'))
    dist = eq.rating_distribution(region=board.region)
    comparison = eq.elo_vs_pr()
    scatter = []
    if comparison:
        scatter = [{'x': r['elo_rank'], 'y': elo.parse_rank(r['pr_rank']), 'name': r['name'],
                    'rating': r['rating']}
                   for r in comparison['rows'] if r['elo_rank']]
    upsets = eq.biggest_upsets(limit=15, region=board.region, season_id=season_id)
    for u in upsets:
        u['pct'] = round(u['winner_expected'] * 100, 1)
    return render(request, 'main/partials/analytics_elo.html', {
        'board': board, 'seasons': seasons, 'selected_season': season_id,
        'region_choices': eq.REGION_CHOICES,
        'dist_json': _json(dist), 'dist_total': sum(b['count'] for b in dist),
        'comparison': comparison, 'scatter_json': _json(scatter),
        'upsets': upsets,
        'gains': eq.biggest_event_gains(limit=15, region=board.region, season_id=season_id),
        'provisional_sets': elo.PROVISIONAL_SETS,
        # Elo across a season: the season picked above, else the PR comparison season.
        'season_chart_id': season_id or _current_season_id() or (comparison['season'].id if comparison else None),
    })


# --- Chart style comparison (design preview, staff only) -------------------------

def _placements(player_id):
    """{tournament_id: placement} from tournament_results (raw SQL; the table is unmanaged)."""
    from django.db import connection
    try:
        with connection.cursor() as cur:
            cur.execute('SELECT tournament_id, placement FROM tournament_results WHERE player_id = %s', [player_id])
            return {t: p for t, p in cur.fetchall()}
    except Exception:  # no table in the test database
        return {}


def elo_chart_styles(request):
    """Same player's Elo history drawn in several chart styles, side by side, so
    Tom can pick one for the player tab, tile and leaderboard rows."""
    from django.contrib.auth.views import redirect_to_login
    from django.http import HttpResponseForbidden
    from django.shortcuts import get_object_or_404
    from .elo_queries import player_elo_by_tournament, player_elo_series
    from .models import Player, PlayerRating

    if not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path())
    if not request.user.is_staff:
        return HttpResponseForbidden('Staff only.')

    pid = request.GET.get('player')
    if pid and pid.isdigit():
        player = get_object_or_404(Player, pk=int(pid))
    else:
        top = (PlayerRating.objects.filter(player__region_code_id=7, sets_played__gte=40)
               .order_by('-rating').select_related('player').first())
        player = top.player if top else None
    events = []
    if player:
        series = player_elo_series(player.id)
        places = _placements(player.id)
        for tid, t in player_elo_by_tournament(player.id, series).items():
            events.append({'tid': tid, 'name': t['tournament_name'], 'date': t['date'], 'before': t['before'],
                           'after': t['after'], 'delta': t['delta'], 'sets': t['sets'], 'place': places.get(tid)})
    choices = (PlayerRating.objects.filter(player__region_code_id=7, sets_played__gte=10)
               .order_by('-rating').select_related('player')[:60])
    return render(request, 'main/elo/chart_styles.html', {
        'player': player, 'events': events, 'event_count': len(events),
        'choices': [(r.player_id, r.player.name, round(r.rating)) for r in choices],
        'player_in_choices': bool(player) and any(r.player_id == player.id for r in choices),
    })


# --- Elo across a PR season (analytics Elo tab, PR season page) -------------------

def _current_season_id():
    """The Michigan PR season in progress, if any."""
    return (PRSeason.objects.filter(is_active=True, region_code_id=MICHIGAN_REGION_CODE)
            .order_by('-start_date').values_list('id', flat=True).first())


@feature_required('elo_analytics')
@cached_partial(timeout=900)
def elo_season_chart(request, season_id):
    """HTMX fragment: the ranked players' Elo across one PR season.

    Defaults to real dates (time away matters for PR work); the switch offers
    one step per event. Numbered ranks only, in PR order."""
    from .views import _rank_sort_key
    season = get_object_or_404(PRSeason, pk=season_id)
    results = sorted(PRSeasonResult.objects.filter(pr_season=season).select_related('player'), key=_rank_sort_key)
    # (player, rank label) in display order. A season still in progress has no
    # PR yet, so it shows the players nominated for it (pr_eligible), by current Elo.
    nominated = season.is_active or not any(elo.parse_rank(r.rank) for r in results)
    if nominated:
        people = [(p, '') for p in Player.objects.filter(pr_eligible=True)
                  .select_related('rating').order_by(F('rating__rating').desc(nulls_last=True), 'name')]
    else:
        people = [(r.player, r.rank) for r in results if elo.parse_rank(r.rank)]
    start = season.start_date
    end = min(season.end_date, datetime.date.today()) if season.end_date else datetime.date.today()
    window = eq.players_elo_window([p.id for p, _ in people], start, end) if people and start else {}
    players = []
    for p, rank in people:
        w = window.get(p.id)
        if not w or (w['start'] is None and not w['events']):
            continue
        name = p.name or ''
        players.append({'id': p.id, 'name': name, 'rank': rank,
                        'label': f'#{rank} {name}' if rank else name, 'start': w['start'], 'events': w['events']})
    return render(request, 'main/elo/_season_chart.html', {
        'season': season, 'players': players, 'players_json': _json(players), 'nominated': nominated,
        'start': start.isoformat() if start else '', 'end': end.isoformat(),
    })
