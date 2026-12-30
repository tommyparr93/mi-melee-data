"""The lists on the new look: players, events and series.

On a wide screen a list has a panel beside it. Clicking a bar shows that row in the panel
("peek"); clicking the name opens its page. On a phone there is no panel, so the whole bar
opens the page. site.js does that part.
"""
import datetime
import math
from collections import Counter
from statistics import median
from urllib.parse import urlencode

from django.core.cache import cache
from django.core.paginator import Paginator
from django.db.models import Avg, Count, Exists, F, Max, Min, OuterRef, Q
from django.db.models.functions import Lower
from django.shortcuts import get_object_or_404, render
from django.utils.cache import patch_vary_headers
from django.utils.text import slugify

from . import elo
from .elo_queries import DEFAULT_ACTIVE_DAYS, TREND_DAYS, _window_deltas, player_board_rank
from .event_page import event_results
from .models import (MICHIGAN_REGION_CODE, Character, Player, PlayerRating, PRSeason, ReplaySet, Tournament,
                     Set, TournamentResults, TournamentSeries)
from .player_page import Career
from .records import counts
from .series import sparkline_points, winners_for
from .site_settings import feature_enabled
from .views_quick_edit import choices

PER_PAGE = 20


def _number(text):
    return int(text) if (text or '').isdecimal() and len(text) < 10 else None


def _respond(request, part, page, context):
    """The list alone when a filter changed (target #list) or "Show more" was clicked (#more),
    else the whole page."""
    target = None if request.headers.get('HX-History-Restore-Request') else request.headers.get('HX-Target')
    context['adding'], context['swapped'] = target == 'more', target == 'list'
    response = render(request, part if target in ('list', 'more') else page, context)
    patch_vary_headers(response, ['HX-Target'])
    return response


# --- Players ----------------------------------------------------------------------

# When someone played. The list starts with the first; a season is 's' and its id. Old links say 365 for a year.
START = '365'
PLAYED = {START: 'Last year', '90': 'Last 90 days', '30': 'Last 30 days', 'any': 'Any time'}
PLAYER_SORTS = {'elo': 'Highest Elo', 'trend': 'Most Elo gained, 90 days', 'last': 'Played most recently',
                'sets': 'Most rated sets', 'name': 'Name'}


def _michigan_ranks():
    """{player id: Michigan Elo rank}: enough rated sets, and played in the last year."""
    since = datetime.date.today() - datetime.timedelta(days=DEFAULT_ACTIVE_DAYS)
    ids = (PlayerRating.objects.filter(player__region_code_id=MICHIGAN_REGION_CODE, last_set_date__gte=since,
                                       sets_played__gte=elo.PROVISIONAL_SETS)
           .order_by('-rating', 'player_id').values_list('player_id', flat=True))
    return {player_id: rank for rank, player_id in enumerate(ids, 1)}


def _seasons():
    """Power ranking seasons that have events here, newest first. National lists and the oldest ones have none."""
    return PRSeason.objects.filter(Exists(Tournament.objects.filter(pr_season=OuterRef('pk')))).order_by('-start_date', '-id')


def _who_played(played):
    """Ids of everyone with a finished set in a season ('s12') or in the last so many days ('90'). DQs don't count."""
    from .views import _data_version
    today = datetime.date.today()
    key = f'who-played:{_data_version()}:{today}:{played}'
    found = cache.get(key)
    if found is None:
        when = ({'tournament__pr_season_id': int(played[1:])} if played[0] == 's' else
                {'tournament__date__gte': today - datetime.timedelta(days=int(played))})
        sets = (Set.objects.filter(winner_id__isnull=False, **when).exclude(player1_score=-1).exclude(player2_score=-1)
                .values_list('player1_id', 'player2_id').distinct())
        found = {pid for pair in sets for pid in pair if pid}
        cache.set(key, found, 900)
    return found


def _table_facts(ids):
    """{player id: {'wins', 'losses', 'last', 'spark'}} for the wide columns: their record, the day they last
    played, and their Elo after each of the last 14 events. The same rules as player_page.Career."""
    from .views import _data_version
    prefix = f'table-facts:{_data_version()}:'
    found = {pid: facts for pid in ids if (facts := cache.get(f'{prefix}{pid}'))}
    missing = set(ids) - set(found)
    if not missing:
        return found
    raw = {pid: {'wins': 0, 'losses': 0, 'last': None, 'elo': {}} for pid in missing}
    for p1, p2, score1, score2, winner, event, date, after1, after2 in (
            Set.objects.filter(Q(player1_id__in=missing) | Q(player2_id__in=missing), tournament__isnull=False)
            .order_by('tournament__date', 'tournament_id', 'id')
            .values_list('player1_id', 'player2_id', 'player1_score', 'player2_score', 'winner_id', 'tournament_id',
                         'tournament__date', 'rating__player1_after', 'rating__player2_after')):
        for pid, after in ((p1, after1), (p2, after2)):
            if pid not in raw:
                continue
            mine = raw[pid]
            if counts(score1, score2, winner, p1, p2):
                mine['wins' if winner == pid else 'losses'] += 1
                mine['last'] = date or mine['last']
            if after is not None:
                mine['elo'][event] = after
    for pid, mine in raw.items():
        elos = list(mine['elo'].values())[-14:]
        found[pid] = {'wins': mine['wins'], 'losses': mine['losses'], 'last': mine['last'],
                      'spark': sparkline_points(elos, 90, 26) if len(elos) > 1 else ''}
        cache.set(f'{prefix}{pid}', found[pid], 900)
    return found


def players(request):
    params = request.GET
    show_elo = feature_enabled('elo_page', request.user)
    today = datetime.date.today()
    query = (params.get('q') or '').strip()[:60]
    everyone = params.get('region') == 'all'
    char_id, played = _number(params.get('char')), params.get('played')
    seasons = list(_seasons())
    whens = [*PLAYED.items(), *((f's{s.id}', s.name) for s in seasons)]
    played = played if played in dict(whens) else START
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
    if played != 'any':
        people = people.filter(id__in=_who_played(played))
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
    facts = _table_facts([p.id for p in rows])
    for player in rows:
        player.rank, player.change = ranks.get(player.id), change.get(player.id)
        player.elo, player.facts = getattr(player, 'rating', None), facts[player.id]

    kept = {'q': query, 'region': 'all' if everyone else '', 'char': char_id, 'played': played if played != START else '',
            'ranked': 1 if ranked else '', 'sort': sort if sort != next(iter(sorts)) else ''}
    # Nobody by that name here: say how many there are without the other filters.
    elsewhere = Player.objects.filter(name__icontains=query).count() if query and not rows else 0
    return _respond(request, 'main/ui/_players_list.html', 'main/ui/players.html', {
        'rows': rows, 'page': page, 'thing': 'player', 'elsewhere': elsewhere,
        'everyone_query': urlencode({'q': query, 'region': 'all', 'played': 'any'}),
        'total': page.paginator.count, 'show_elo': show_elo, 'query': query, 'everyone': everyone,
        'char_id': char_id, 'played': played, 'ranked': ranked, 'sort': sort, 'sorts': sorts.items(),
        'whens': whens[:len(PLAYED)], 'seasons': whens[len(PLAYED):], 'start': START, 'filtered': any(kept.values()),
        'characters': Character.objects.filter(icon_path__isnull=False).order_by('name'),
        'page_query': urlencode({k: v for k, v in kept.items() if v}),
    })


def player_peek(request, pk, saved=None):
    """The panel beside the players list."""
    player = get_object_or_404(Player.objects.select_related('main_char', 'secondary_char', 'region_code'), pk=pk)
    show_elo = feature_enabled('elo_page', request.user)
    career = Career(player, show_elo)
    rating = PlayerRating.objects.select_related('player').filter(pk=pk).first() if show_elo else None
    return render(request, 'main/ui/_peek_player.html', {
        'player': player, 'quick': choices(player, request.user, saved), 'facts': career.facts(), 'runs': career.events[:6], 'show_elo': show_elo, 'rating': rating,
        'rank': player_board_rank(pk, rating=rating) if rating else None, 'chart': career.chart() if show_elo else []})


# --- Events by date -------------------------------------------------------------------

SIZES = {'16': '16 or more players', '32': '32 or more', '64': '64 or more', '128': '128 or more'}
# Filters old links may carry that have no box on this page. They keep working and "Clear" drops them.
OLD_FILTERS = ('tier', 'date_from', 'date_to', 'place', 'max_entrants', 'online', 'pr_season')


def _groups(rows, heading, before=''):
    """Rows as cards under headings: [{'title', 'rows', 'joined'}]. `before` is the heading "Show more"
    was clicked under; a card that carries on under it is `joined` to the one already on the page."""
    groups = []
    for row in rows:
        title = heading(row)
        if not groups or groups[-1]['title'] != title:
            groups.append({'title': title, 'rows': [], 'joined': not groups and title == before})
        groups[-1]['rows'].append(row)
    return groups


def _with_winners(rows):
    """Event rows with `won_by`, or None for the few events that have several firsts."""
    winners = winners_for([e.id for e in rows])
    people = Player.objects.select_related('main_char').in_bulk([w[0][0] for w in winners.values() if len(w) == 1])
    for event in rows:
        won = winners.get(event.id, [])
        event.won_by = people.get(won[0][0]) if len(won) == 1 else None
    return rows


def _month(event):
    return event.date.strftime('%B %Y') if event.date else 'No date'


def _cities():
    """Michigan cities that held events, by name."""
    return (Tournament.objects.filter(region_code_id=MICHIGAN_REGION_CODE).exclude(online=True).exclude(city=None)
            .exclude(city='').order_by('city').values_list('city').annotate(n=Count('id')))


def events(request):
    from .models import EloTier
    from .views_series import filter_tournaments
    params = request.GET
    query = (params.get('q') or '').strip()[:100]
    found = filter_tournaments(request, Tournament.objects.select_related('series'), list(EloTier.objects.all()))
    if query:
        found = found.filter(Q(name__icontains=query) | Q(city__icontains=query))
    if params.get('city'):
        found = found.filter(city__iexact=params['city'][:100])
    season_id = _number(params.get('pr_season'))
    if season_id:
        found = found.filter(pr_season_id=season_id)
    biggest = params.get('sort') in ('biggest', '-entrants')
    newest = [F('date').desc(nulls_last=True), '-id']
    found = found.order_by(*([F('entrant_count').desc(nulls_last=True)] if biggest else []), *newest)

    page = Paginator(found, PER_PAGE).get_page(params.get('page'))
    rows = _with_winners(list(page.object_list))
    heading = (lambda event: 'Biggest first') if biggest else _month
    names = ('q', 'series', 'city', 'year', 'region', 'min_entrants', 'replays', *OLD_FILTERS)
    kept = {name: params.get(name) for name in names if params.get(name)}
    if biggest:
        kept['sort'] = 'biggest'
    return _respond(request, 'main/ui/_events_list.html', 'main/ui/events.html', {
        'groups': _groups(rows, heading, params.get('after', '')), 'rows': rows, 'page': page, 'view': 'date',
        'total': page.paginator.count, 'thing': 'event', 'query': query, 'biggest': biggest,
        'series_options': TournamentSeries.objects.filter(status='confirmed').order_by(Lower('name')).only('name', 'slug'),
        'series_slug': params.get('series', ''), 'cities': _cities(), 'city': params.get('city', ''),
        'years': range(datetime.date.today().year, 2013, -1), 'year': _number(params.get('year')),
        'region': params.get('region', ''), 'sizes': SIZES.items(), 'size': params.get('min_entrants', ''),
        'has_replays': params.get('replays') == '1', 'show_replays': feature_enabled('replays_public', request.user),
        'season': PRSeason.objects.filter(pk=season_id).first() if season_id else None,
        'old_filters': [(name, params[name]) for name in OLD_FILTERS if params.get(name)],
        'filtered': bool(kept), 'page_query': urlencode(kept),
        'next_after': heading(rows[-1]) if rows else '',
    })


def event_peek(request, pk):
    """The panel beside the events list: the top eight and the biggest upset."""
    event = get_object_or_404(Tournament.objects.select_related('series', 'pr_season'), pk=pk)
    places = dict(TournamentResults.objects.filter(tournament_id=pk).values_list('player_id', 'placement'))
    results = event_results(pk, places, feature_enabled('elo_page', request.user))
    top = [row for row in results['rows'] if row['placement'] and row['placement'] <= 8]
    if len(top) > 10 or len({row['placement'] for row in top}) == 1 < len(top):
        top = []        # sixteen people in "1st" says nothing
    return render(request, 'main/ui/_peek_event.html', {
        'event': event, 'top': top,
        'count': event.entrant_count or len(results['rows']), 'upset': next(iter(results['upsets']), None)})


# --- Events by series -------------------------------------------------------------------

RECENT_DAYS = 60
BARS = 260      # more than this and the bars get too thin to see


def _usual_city(cities):
    """Where a series is held: the city most of its last events were in."""
    cities = [city for city in cities if city][-10:]
    return max(sorted(set(cities)), key=cities.count) if cities else ''


def _all_series():
    """Confirmed series, newest event first, with counts and the city they are usually in."""
    found = list(TournamentSeries.objects.filter(status='confirmed').annotate(
        event_count=Count('tournaments'), usual=Avg('tournaments__entrant_count', filter=Q(tournaments__entrant_count__gt=0)),
        last_date=Max('tournaments__date'), first_date=Min('tournaments__date'))
        .order_by(F('last_date').desc(nulls_last=True), Lower('name')))
    held_in = {}
    for series_id, city in Tournament.objects.filter(series__in=found).order_by('date', 'id').values_list('series_id', 'city'):
        held_in.setdefault(series_id, []).append(city)
    since = datetime.date.today() - datetime.timedelta(days=RECENT_DAYS)
    for series in found:
        series.held_in = series.city if series.details_confirmed and series.city else _usual_city(held_in.get(series.id, []))
        series.recent = bool(series.last_date and series.last_date >= since)
    return found


def series_list(request):
    params = request.GET
    query, city = (params.get('q') or '').strip()[:100], (params.get('city') or '')[:100]
    everything = _all_series()
    found = [s for s in everything if query.lower() in s.name.lower() and (not city or s.held_in == city)]
    found = [s for s in found if s.recent] + ([] if params.get('active') == '1' else [s for s in found if not s.recent])
    page = Paginator(found, PER_PAGE).get_page(params.get('page'))
    rows = list(page.object_list)
    kept = {k: v for k, v in {'q': query, 'city': city, 'active': '1' if params.get('active') == '1' else ''}.items() if v}

    def heading(series):
        return f'Held in the last {RECENT_DAYS} days' if series.recent else 'Earlier series'
    return _respond(request, 'main/ui/_series_list.html', 'main/ui/events.html', {
        'groups': _groups(rows, heading, params.get('after', '')), 'rows': rows, 'page': page, 'view': 'series',
        'total': len(found), 'thing': 'series', 'query': query, 'city': city, 'filtered': bool(kept),
        'cities': sorted(Counter(s.held_in for s in everything if s.held_in).items()),
        'page_query': urlencode(kept), 'next_after': heading(rows[-1]) if rows else ''})


def _bars(members):
    """The attendance chart: one bar for each event with a known number of players."""
    known = [m for m in members if m['entrant_count']][-BARS:]
    most = max((m['entrant_count'] for m in known), default=1)
    bars = [{'event': m, 'count': m['entrant_count'], 'height': max(2, round(100 * m['entrant_count'] / most))} for m in known]
    average = sum(m['entrant_count'] for m in members if m['entrant_count']) / max(1, sum(1 for m in members if m['entrant_count']))
    return {'bars': bars, 'few': len(bars) < 14, 'many': len(bars) > 90, 'average': math.floor(average + .5), 'line': round(100 * average / most),
            'busiest': next((b for b in bars if b['count'] == most), None)}


def series_peek(request, slug):
    """The panel beside the series list."""
    from .views_series import _series_stats, _visible_series, schedule_line
    series = get_object_or_404(_visible_series(request.user), slug=slug)
    data = _series_stats(series)
    people = Player.objects.select_related('main_char').in_bulk([row[0] for row in data['wins'][:3]])
    return render(request, 'main/ui/_peek_series.html', {
        'series': series, 'data': data, 'chart': _bars(data['members']), 'schedule': schedule_line(series),
        'city': _usual_city([m['city'] for m in data['members']]),
        'wins': [(people.get(row[0]), row[-1]) for row in data['wins'][:3]]})


# --- Events on a map -----------------------------------------------------------------------

SAME_PLACE_KM = 7       # cities closer than this share a dot, or the dots would cover each other


def _places():
    """Michigan cities that held events, as dots on the map, most events first."""
    from .views import _data_version
    key = f'event-places:{_data_version()}'
    found = cache.get(key)
    if found is not None:
        return found
    cities = {}
    for city, lat, lng, date, event_id, series_id, status, name in (
            Tournament.objects.filter(region_code_id=MICHIGAN_REGION_CODE).exclude(online=True).exclude(city=None)
            .exclude(city='').order_by(F('date').desc(nulls_last=True), '-id')
            .values_list('city', 'lat', 'lng', 'date', 'id', 'series_id', 'series__status', 'series__name')):
        spot = cities.setdefault(city, {'at': [], 'events': [], 'series': Counter()})
        if lat is not None and lng is not None:
            spot['at'].append((float(lat), float(lng)))
        spot['events'].append((date, event_id))
        if series_id and status == 'confirmed':
            spot['series'][name] += 1
    places = []
    for city, spot in sorted(cities.items(), key=lambda item: (-len(item[1]['events']), item[0])):
        if not spot['at']:
            continue
        # The middle one, not the average: a single event typed in at the wrong spot can't move the dot.
        lat, lng = (median(values) for values in zip(*spot['at']))
        near = next((p for p in places if math.hypot((p['lat'] - lat) * 111, (p['lng'] - lng) * 81) < SAME_PLACE_KM), None)
        if near:
            near['cities'].append(city)
            near['events'] += spot['events']
            near['series'] += spot['series']
        else:
            places.append({'key': slugify(city), 'cities': [city], 'lat': lat, 'lng': lng, 'events': list(spot['events']),
                           'series': spot['series']})
    places.sort(key=lambda p: -len(p['events']))
    for place in places:
        newest = max(place['events'], key=lambda e: (e[0] or datetime.date.min, e[1]))
        series = [name for name, _ in place['series'].most_common()]
        place.update(
            name=' and '.join(place['cities'][:2]), count=len(place['events']), last=newest[0], newest=newest[1],
            shown=series[:3], others=max(0, len(series) - 3), all_series=series,
            # The same flat drawing as the outline in _michigan.html.
            x=round((place['lng'] + 90.5) * 71.325, 1), y=round((48.4 - place['lat']) * 100, 1),
            size=round(4 + math.sqrt(len(place['events'])) * .9, 1), north=place['lat'] >= 45.7)
        del place['events'], place['series']
    cache.set(key, places, 3600)
    return places


def event_map(request):
    params = request.GET
    query = (params.get('q') or '').strip()[:100]
    places = _places()
    place = next((p for p in places if p['key'] == params.get('place')), None)
    context = {'view': 'map', 'places': places, 'place': place, 'query': query, 'thing': 'place'}
    if place:
        found = (Tournament.objects.filter(city__in=place['cities'], region_code_id=MICHIGAN_REGION_CODE)
                 .exclude(online=True).select_related('series').order_by(F('date').desc(nulls_last=True), '-id'))
        page = Paginator(found, PER_PAGE).get_page(params.get('page'))
        rows = _with_winners(list(page.object_list))
        context.update(rows=rows, groups=_groups(rows, _month, params.get('after', '')), page=page, thing='event',
                       page_query=urlencode({'place': place['key']}), total=page.paginator.count,
                       next_after=_month(rows[-1]) if rows else '')
    else:
        low = query.lower()
        shown = [dict(p) for p in places if low in ' '.join(p['cities'] + p['all_series']).lower()]
        newest = Tournament.objects.select_related('series').in_bulk([p['newest'] for p in shown])
        for p in shown:
            p['event'] = newest.get(p['newest'])
        page = Paginator(shown, PER_PAGE).get_page(params.get('page'))
        context.update(rows=list(page.object_list), page=page, total=len(shown), filtered=bool(query),
                       page_query=urlencode({'q': query}) if query else '')
    return _respond(request, 'main/ui/_places_list.html', 'main/ui/events.html', context)


# --- One series ---------------------------------------------------------------------------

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
        event.month = event.date.strftime('%B %Y') if event.date else 'No date'
        past.append(event)
    replays = 0
    if feature_enabled('replays_public', request.user):
        replays = ReplaySet.objects.filter(tournament__series=series, is_published=True).count()
    confirmed = series.details_confirmed
    startgg = (series.startgg_url if confirmed else '') or (
        f'https://www.start.gg/tournament/{data["latest_slug"]}' if data['latest_slug'] else '')
    return render(request, 'main/ui/series.html', {
        'series': series, 'data': data, 'past': past, 'chart': _bars(members), 'replay_count': replays, 'startgg': startgg,
        'schedule': schedule_line(series), 'confirmed': confirmed, 'can_edit': series.can_edit(request.user),
        'city': series.city if confirmed and series.city else _usual_city([m['city'] for m in members]),
        'about': confirmed and (series.description or series.schedule_notes or series.venue_address),
        'wins': [(people.get(row[0]), row[-1]) for row in data['wins'][:8]],
        'regulars': [(people.get(row[0]), row[-1]) for row in data['attendance'][:8]],
        'records': [dict(row, player=people.get(row['id'])) for row in data['records'][:8]],
    })
