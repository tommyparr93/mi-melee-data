"""The lists on the new look: players, events and series.

On a wide screen a list has a panel beside it. Clicking a bar shows that row in the panel
("peek"); clicking the name opens its page. On a phone there is no panel, so the whole bar
opens the page. site.js does that part.
"""
import datetime
from urllib.parse import urlencode

from django.core.paginator import Paginator
from django.db.models import Avg, Count, F, Max, Min, Q
from django.db.models.functions import Lower
from django.shortcuts import get_object_or_404, render
from django.utils.cache import patch_vary_headers

from . import elo
from .elo_queries import DEFAULT_ACTIVE_DAYS, TREND_DAYS, _window_deltas, player_board_rank
from .event_page import event_results, ordinal
from .models import (MICHIGAN_REGION_CODE, Character, Player, PlayerRating, PRSeason, ReplaySet, Tournament,
                     TournamentResults, TournamentSeries)
from .player_page import Career
from .series import winners_for
from .site_settings import feature_enabled

PER_PAGE = 20


def _number(text):
    return int(text) if (text or '').isdecimal() and len(text) < 10 else None


def _respond(request, part, page, context):
    """The list alone when a filter changed (target #list) or "Show more" was clicked (#more),
    else the whole page."""
    target = None if request.headers.get('HX-History-Restore-Request') else request.headers.get('HX-Target')
    context['adding'] = target == 'more'
    response = render(request, part if target in ('list', 'more') else page, context)
    patch_vary_headers(response, ['HX-Target'])
    return response


# --- Players ----------------------------------------------------------------------

PLAYED = {'30': 'Last 30 days', '90': 'Last 90 days', '365': 'Last year'}
PLAYER_SORTS = {'elo': 'Highest Elo', 'trend': 'Most Elo gained, 90 days', 'last': 'Played most recently',
                'sets': 'Most rated sets', 'name': 'Name'}


def _michigan_ranks():
    """{player id: Michigan Elo rank}: enough rated sets, and played in the last year."""
    since = datetime.date.today() - datetime.timedelta(days=DEFAULT_ACTIVE_DAYS)
    ids = (PlayerRating.objects.filter(player__region_code_id=MICHIGAN_REGION_CODE, last_set_date__gte=since,
                                       sets_played__gte=elo.PROVISIONAL_SETS)
           .order_by('-rating', 'player_id').values_list('player_id', flat=True))
    return {player_id: rank for rank, player_id in enumerate(ids, 1)}


def players(request):
    params = request.GET
    show_elo = feature_enabled('elo_page', request.user)
    today = datetime.date.today()
    query = (params.get('q') or '').strip()[:60]
    everyone = params.get('region') == 'all'
    char_id, played = _number(params.get('char')), params.get('played')
    played = played if played in PLAYED else ''
    ranked = bool(params.get('ranked'))
    sorts = PLAYER_SORTS if show_elo else {'last': PLAYER_SORTS['last'], 'name': PLAYER_SORTS['name']}
    sort = params.get('sort') if params.get('sort') in sorts else next(iter(sorts))

    people = Player.objects.select_related('main_char', 'region_code', 'rating').exclude(name=None)
    if not everyone:
        people = people.filter(region_code_id=MICHIGAN_REGION_CODE)
    if query:
        people = people.filter(Q(name__icontains=query))
    if char_id:
        people = people.filter(Q(main_char_id=char_id) | Q(secondary_char_id=char_id))
    if played:
        people = people.filter(rating__last_set_date__gte=today - datetime.timedelta(days=int(played)))
    if ranked:
        from .templatetags.pr_badges import build_badge_map
        people = people.filter(id__in=[pid for pid, badge in build_badge_map().items() if badge['current']])

    since = today - datetime.timedelta(days=TREND_DAYS)
    if sort == 'trend':
        change = _window_deltas(since, today)
        known = set(people.filter(id__in=list(change)).values_list('id', flat=True))
        ordered = sorted(known, key=lambda pid: -change[pid])
        page = Paginator(ordered, PER_PAGE).get_page(params.get('page'))
        found = {p.id: p for p in people.filter(id__in=list(page.object_list))}
        rows = [found[pid] for pid in page.object_list]
    else:
        by_name = Lower('name')
        order = {'elo': [F('rating__rating').desc(nulls_last=True), by_name],
                 'last': [F('rating__last_set_date').desc(nulls_last=True), by_name],
                 'sets': [F('rating__sets_played').desc(nulls_last=True), by_name], 'name': [by_name]}[sort]
        page = Paginator(people.order_by(*order, 'id'), PER_PAGE).get_page(params.get('page'))
        rows = list(page.object_list)
        change = _window_deltas(since, today, [p.id for p in rows]) if show_elo and rows else {}
    ranks = _michigan_ranks() if show_elo else {}
    for player in rows:
        player.rank, player.change = ranks.get(player.id), change.get(player.id)
        player.elo = getattr(player, 'rating', None)

    kept = {'q': query, 'region': 'all' if everyone else '', 'char': char_id, 'played': played,
            'ranked': 1 if ranked else '', 'sort': sort if sort != next(iter(sorts)) else ''}
    return _respond(request, 'main/ui/_players_list.html', 'main/ui/players.html', {
        'rows': rows, 'page': page,
        'total': page.paginator.count, 'show_elo': show_elo, 'query': query, 'everyone': everyone,
        'char_id': char_id, 'played': played, 'ranked': ranked, 'sort': sort, 'sorts': sorts.items(),
        'played_options': PLAYED.items(), 'filtered': any(kept.values()),
        'characters': Character.objects.filter(icon_path__isnull=False).order_by('name'),
        'page_query': urlencode({k: v for k, v in kept.items() if v}),
    })


def player_peek(request, pk):
    """The panel beside the players list."""
    player = get_object_or_404(Player.objects.select_related('main_char', 'secondary_char', 'region_code'), pk=pk)
    show_elo = feature_enabled('elo_page', request.user)
    career = Career(player, show_elo)
    rating = PlayerRating.objects.select_related('player').filter(pk=pk).first() if show_elo else None
    return render(request, 'main/ui/_peek_player.html', {
        'player': player, 'facts': career.facts(), 'runs': career.events[:6], 'show_elo': show_elo, 'rating': rating,
        'rank': player_board_rank(pk, rating=rating) if rating else None, 'chart': career.chart() if show_elo else []})


# --- Events ------------------------------------------------------------------------

SIZES = {'16': '16 or more players', '32': '32 or more', '64': '64 or more', '128': '128 or more'}
# Filters old links may carry that have no box on this page. They keep working and "Clear" drops them.
OLD_FILTERS = ('tier', 'date_from', 'date_to', 'place', 'max_entrants', 'online', 'pr_season')


def events(request):
    from .models import EloTier
    from .views_series import filter_tournaments
    params = request.GET
    query = (params.get('q') or '').strip()[:100]
    found = filter_tournaments(request, Tournament.objects.select_related('series'), list(EloTier.objects.all()))
    if query:
        found = found.filter(Q(name__icontains=query) | Q(city__icontains=query))
    season_id = _number(params.get('pr_season'))
    if season_id:
        found = found.filter(pr_season_id=season_id)
    biggest = params.get('sort') in ('biggest', '-entrants')
    newest = [F('date').desc(nulls_last=True), '-id']
    found = found.order_by(*([F('entrant_count').desc(nulls_last=True)] if biggest else []), *newest)

    page = Paginator(found, PER_PAGE).get_page(params.get('page'))
    rows = list(page.object_list)
    winners = winners_for([e.id for e in rows])
    chars = {p.id: p for p in Player.objects.select_related('main_char').filter(
        id__in=[w[0][0] for w in winners.values() if len(w) == 1])}
    for event in rows:
        event.month = '' if biggest else event.date.strftime('%B %Y') if event.date else 'No date'
        won = winners.get(event.id, [])
        event.won_by = chars.get(won[0][0]) if len(won) == 1 else None    # some events have several firsts
    # "Show more" carries on under the month that is already on the page.
    last_month = params.get('after') if page.number > 1 else ''

    names = ('q', 'series', 'year', 'region', 'min_entrants', 'replays', *OLD_FILTERS)
    kept = {name: params.get(name) for name in names if params.get(name)}
    if biggest:
        kept['sort'] = 'biggest'
    this_year = datetime.date.today().year
    return _respond(request, 'main/ui/_events_list.html', 'main/ui/events.html', {
        'rows': rows, 'page': page,
        'total': page.paginator.count, 'last_month': last_month, 'query': query, 'biggest': biggest,
        'series_options': TournamentSeries.objects.filter(status='confirmed').order_by(Lower('name')).only('name', 'slug'),
        'series_slug': params.get('series', ''), 'years': range(this_year, 2013, -1), 'year': _number(params.get('year')),
        'region': params.get('region', ''), 'sizes': SIZES.items(), 'size': params.get('min_entrants', ''),
        'has_replays': params.get('replays') == '1', 'show_replays': feature_enabled('replays_public', request.user),
        'season': PRSeason.objects.filter(pk=season_id).first() if season_id else None,
        'old_filters': [(name, params[name]) for name in OLD_FILTERS if params.get(name)],
        'filtered': bool(kept), 'page_query': urlencode(kept),
        'next_after': rows[-1].month if rows else '',
    })


def event_peek(request, pk):
    """The panel beside the events list: the top three and the biggest upset."""
    event = get_object_or_404(Tournament.objects.select_related('series', 'pr_season'), pk=pk)
    places = dict(TournamentResults.objects.filter(tournament_id=pk).values_list('player_id', 'placement'))
    results = event_results(pk, places, feature_enabled('elo_page', request.user))
    top = [row for row in results['rows'] if row['placement'] and row['placement'] <= 3]
    return render(request, 'main/ui/_peek_event.html', {
        'event': event, 'top': top if 0 < len(top) <= 4 else [],     # everyone in "1st" says nothing
        'count': event.entrant_count or len(results['rows']), 'upset': next(iter(results['upsets']), None),
        'series': event.series if event.series_id and event.series.status == 'confirmed' else None})


# --- Series ------------------------------------------------------------------------

def series_list(request):
    from .views_series import schedule_line, series_is_active
    found = list(TournamentSeries.objects.filter(status='confirmed').annotate(
        event_count=Count('tournaments'), usual=Avg('tournaments__entrant_count'),
        last_date=Max('tournaments__date'), first_date=Min('tournaments__date')).order_by('-last_date', Lower('name')))
    for series in found:
        series.schedule = schedule_line(series)
    running = [s for s in found if series_is_active(s, s.last_date)]
    return render(request, 'main/ui/series_list.html', {
        'any_series': bool(found), 'groups': [('Running now', running), ('Not running now', [s for s in found if s not in running])]})


def series_page(request, slug):
    from .views_series import _series_stats, _visible_series, schedule_line
    series = get_object_or_404(_visible_series(request.user), slug=slug)
    data = _series_stats(series)
    members = data['members']
    ids = [m['id'] for m in members]
    winners = winners_for(ids)
    people = {p.id: p for p in Player.objects.select_related('main_char').filter(
        id__in={w[0][0] for w in winners.values() if len(w) == 1} | {row[0] for row in data['attendance']}
        | {row[0] for row in data['wins']} | {row['id'] for row in data['records']})}
    past = []
    for event in Tournament.objects.select_related('series').filter(id__in=ids).order_by('-date', '-id'):
        won = winners.get(event.id, [])
        event.won_by = people.get(won[0][0]) if len(won) == 1 else None
        event.year = event.date.year if event.date else 'No date'
        past.append(event)
    most = data['max_entrants'] or 1
    bars = [{'event': m, 'count': m['entrant_count'], 'height': round(100 * (m['entrant_count'] or 0) / most)}
            for m in members if m['entrant_count']][-52:]
    replays = 0
    if feature_enabled('replays_public', request.user):
        replays = ReplaySet.objects.filter(tournament__series=series, is_published=True).count()
    confirmed = series.details_confirmed
    startgg = (series.startgg_url if confirmed else '') or (
        f'https://www.start.gg/tournament/{data["latest_slug"]}' if data['latest_slug'] else '')
    cities = [e.city for e in past[:5] if e.city]
    return render(request, 'main/ui/series.html', {
        'series': series, 'data': data, 'past': past, 'bars': bars, 'replay_count': replays, 'startgg': startgg,
        'schedule': schedule_line(series), 'confirmed': confirmed, 'can_edit': series.can_edit(request.user),
        'city': (series.city if confirmed and series.city else max(set(cities), key=cities.count) if cities else ''),
        'wins': [(people.get(row[0]), row[-1]) for row in data['wins'][:8]],
        'regulars': [(people.get(row[0]), row[-1]) for row in data['attendance'][:8]],
        'records': [dict(row, player=people.get(row['id'])) for row in data['records'][:8]],
    })
