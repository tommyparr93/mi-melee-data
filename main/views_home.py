"""The home page on the new look: what happened lately and what runs every week."""
import datetime

from django.core.cache import cache
from django.db.models import F, Max
from django.shortcuts import render

from .elo_queries import biggest_upsets, top_movers
from .event_page import event_results, has_podium, ordinal
from .models import (MICHIGAN_REGION_CODE, Player, PRSeason, PRSeasonResult, Set, Tournament, TournamentResults,
                     TournamentSeries)
from .series import WEEKDAYS, winners_for
from .site_settings import feature_enabled
from .views import _data_version, _rank_sort_key

BIG_DAYS, MOVER_DAYS = 14, 30
LATEST, MOVERS, UPSETS, PR_TOP = 12, 5, 4, 5


def home(request):
    show_elo = feature_enabled('elo_page', request.user)
    today = datetime.date.today()
    key = f'home:{int(show_elo)}:{today}:{_data_version()}'
    context = dict(cache.get_or_set(key, lambda: _news(today, show_elo), 900))
    context.update(_regular_events(today), show_elo=show_elo, mover_days=MOVER_DAYS)
    return render(request, 'main/ui/home.html', context)


def _news(today, show_elo):
    """Everything that only changes when results come in."""
    events = (Tournament.objects.filter(region_code_id=MICHIGAN_REGION_CODE, date__lte=today).exclude(online=True)
              .select_related('series'))
    big = (events.filter(date__gt=today - datetime.timedelta(days=BIG_DAYS))
           .order_by(F('entrant_count').desc(nulls_last=True), '-date', '-id').first())
    recent = big is not None
    big = big or events.order_by('-date', '-id').first()
    top = []
    if big:
        places = dict(TournamentResults.objects.filter(tournament_id=big.id).values_list('player_id', 'placement'))
        rows = event_results(big.id, places, show_elo)['rows']
        top = rows[:3] if has_podium(rows) else []

    latest = list(events.exclude(pk=big.pk if big else None).order_by('-date', '-id')[:LATEST])
    winners = winners_for([e.id for e in latest])
    people = Player.objects.select_related('main_char').in_bulk([w[0][0] for w in winners.values() if len(w) == 1])
    next_two = {}
    for event_id, place, name in (
            TournamentResults.objects.filter(tournament_id__in=[e.id for e in latest], placement__in=(2, 3))
            .order_by('placement', 'player_id__name').values_list('tournament_id', 'placement', 'player_id__name')):
        next_two.setdefault(event_id, []).append((ordinal(place), name))
    for event in latest:
        event.next_two = next_two.get(event.id, [])[:2]
        won = winners.get(event.id, [])
        event.won_by = people.get(won[0][0]) if len(won) == 1 else None     # some events have no single winner

    seasons = PRSeason.objects.filter(region_code_id=MICHIGAN_REGION_CODE)
    ranking = seasons.filter(is_active=False, prseasonresult__isnull=False).order_by(
        F('start_date').desc(nulls_last=True), '-id').first()
    listed = PRSeasonResult.objects.filter(pr_season=ranking).select_related('player__main_char') if ranking else []
    listed = sorted((r for r in listed if r.rank.isdigit() and r.rank != '0'), key=_rank_sort_key)
    news = {'event_count': Tournament.objects.count(), 'set_count': Set.objects.count(), 'headline': big, 'recent': recent,
            'top': top, 'latest': latest, 'ranking': ranking, 'listed': listed[:PR_TOP]}
    if show_elo:
        news.update(movers=_movers(), upsets=_upsets(seasons.filter(is_active=True).first()))
    return news


def _movers():
    found = top_movers(days=MOVER_DAYS, limit=MOVERS)
    people = Player.objects.select_related('main_char').in_bulk([m['player_id'] for m in found['up'] + found['down']])
    return [(title, [dict(m, player=people[m['player_id']]) for m in found[way]])
            for title, way in (('Going up', 'up'), ('Going down', 'down')) if found[way]]


def _upsets(season):
    """The least likely wins of the running season, one for each pair of players."""
    if not season:
        return []
    out, seen = [], set()
    for upset in biggest_upsets(limit=40, season_id=season.id):
        pair = frozenset((upset['winner_id'], upset['loser_id']))
        if pair in seen or len(out) == UPSETS:
            continue
        seen.add(pair)
        out.append(dict(upset, percent=round(100 * upset['winner_expected']), score=upset['score'].replace('-', '–')))
    events = Tournament.objects.select_related('series').in_bulk([u['tournament_id'] for u in out])
    return [dict(u, event=events[u['tournament_id']]) for u in out]


def _regular_events(today):
    """The week's schedule, only from details an organizer confirmed. Until somebody has confirmed
    any, the series that are running, with when they were last held. Never a guessed day or time."""
    from .views_series import series_is_active
    found = [s for s in TournamentSeries.objects.filter(status='confirmed').annotate(
        last_date=Max('tournaments__date')).order_by(F('last_date').desc(nulls_last=True), 'name')
        if series_is_active(s, s.last_date, today)]
    week = {}
    for series in found:
        if series.details_confirmed and series.schedule_day is not None:
            week.setdefault(series.schedule_day, []).append(series)
    days = [{'name': WEEKDAYS[day], 'today': day == today.weekday(),
             'series': sorted(week[day], key=lambda s: (s.start_time is None, s.start_time or 0, s.name))}
            for day in sorted(week)]
    if days:
        return {'days': days, 'running': []}
    newest = {}
    for event in Tournament.objects.filter(series__in=found).order_by('date', 'id').only(
            'id', 'series_id', 'city', 'entrant_count'):
        newest[event.series_id] = event
    for series in found:
        series.newest = newest.get(series.id)
    return {'days': [], 'running': found[:8]}
