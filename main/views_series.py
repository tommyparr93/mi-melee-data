"""Tournament series pages, the staff review page, and the Tournaments-page filters.

Public pages only ever show confirmed series. Staff can preview suggested ones.
Nothing here uses cached_partial, because several parts depend on the user
(staff preview, Elo and replay switches). The heavy per-series numbers are
cached as plain data instead, keyed on the data version.
"""
import datetime
import json
from collections import Counter, defaultdict

from django import forms
from django.contrib.auth.decorators import user_passes_test
from django.core.cache import cache
from django.db import transaction
from django.db.models import Avg, Count, Exists, Max, Min, OuterRef, Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_POST

from . import series as S
from .models import (EloTier, MICHIGAN_REGION_CODE, Player, PlayerRating, ReplaySet, Set, Tournament,
                     TournamentSeries)
from .site_settings import feature_enabled

staff_required = user_passes_test(lambda u: u.is_active and u.is_staff)


def _today():
    return datetime.date.today()


def _visible_series(user):
    qs = TournamentSeries.objects.all()
    if not (user.is_authenticated and user.is_staff):
        qs = qs.filter(status='confirmed')
    return qs


# --- Public: list ------------------------------------------------------------------

def series_list(request):
    series = list(TournamentSeries.objects.filter(status='confirmed').annotate(
        event_count=Count('tournaments'), avg_entrants=Avg('tournaments__entrant_count'),
        last_date=Max('tournaments__date'), first_date=Min('tournaments__date'),
    ).order_by('-last_date', 'name'))
    counts = defaultdict(list)
    for sid, count in Tournament.objects.filter(series__in=[s.id for s in series]).order_by(
            'date', 'id').values_list('series_id', 'entrant_count'):
        counts[sid].append(count or 0)
    for s in series:
        recent = counts[s.id][-20:]
        s.spark = S.sparkline_points(recent)
        s.spark_last = recent[-1] if recent else None
        s.active_now = S.is_active_series(s.kind, s.last_date)
        s.weekday_name = S.WEEKDAYS[s.usual_weekday] if s.usual_weekday is not None else ''
    kind = request.GET.get('kind', '')
    if kind:
        series = [s for s in series if s.kind == kind]
    if request.GET.get('active') == '1':
        series = [s for s in series if s.active_now]
    return render(request, 'main/series/list.html', {
        'series_list': series, 'kinds': TournamentSeries.KINDS, 'kind': kind,
        'active_only': request.GET.get('active') == '1'})


# --- Public: detail ----------------------------------------------------------------

def _series_stats(series):
    """Everything on the detail page that doesn't depend on the user. Plain data, cacheable."""
    from .views import _data_version
    key = f'series-stats:{series.id}:{int(series.updated_at.timestamp())}:{_data_version()}'
    data = cache.get(key)
    if data is not None:
        return data
    members = list(series.tournaments.order_by('date', 'id').values(
        'id', 'name', 'date', 'entrant_count', 'slug', 'city', 'venue_name', 'lat', 'lng'))
    ids = [m['id'] for m in members]
    dates = [m['date'] for m in members if m['date']]
    cadence = S.infer_cadence(dates, [m['entrant_count'] for m in members])
    kind = series.kind if series.kind in S.STEP_DAYS else cadence.kind
    gaps = S.find_gaps(dates, kind, today=_today() if S.is_active_series(kind, dates[-1] if dates else None) else None)
    one_year_ago = _today() - datetime.timedelta(days=365)
    recent_gaps = [g for g in gaps if not g['is_break'] and g['after'] >= one_year_ago]
    breaks = [g for g in gaps if g['is_break']]
    winners = S.winners_for(ids[-15:])
    counts = [m['entrant_count'] or 0 for m in members]
    data = {
        'members': members,
        'chart': {'labels': [m['date'].isoformat() if m['date'] else '' for m in members],
                  'names': [m['name'] for m in members], 'values': counts},
        'attendance': S.attendance_leaders(ids, limit=12),
        'wins': S.win_leaders(ids, limit=10),
        'records': S.set_records(ids, min_sets=10 if len(ids) >= 10 else 3, limit=10),
        'recent': [dict(m, winners=winners.get(m['id'], [])) for m in reversed(members[-15:])],
        'cadence': {'kind': cadence.kind, 'median_gap': cadence.median_gap,
                    'weekday': S.WEEKDAYS[cadence.weekday] if cadence.weekday is not None else '',
                    'regularity': round(cadence.regularity * 100)},
        'missed': [d for g in recent_gaps for d in g['missed']],
        'breaks': [{'after': g['after'], 'before': g['before'], 'weeks': len(g['missed'])} for g in breaks],
        'event_count': len(members),
        'first_date': dates[0] if dates else None,
        'last_date': dates[-1] if dates else None,
        'avg_entrants': round(sum(counts) / len(counts), 1) if counts else 0,
        'max_entrants': max(counts) if counts else 0,
        'latest_slug': next((m['slug'] for m in reversed(members) if m['slug']), ''),
    }
    cache.set(key, data, 900)
    return data


def series_detail(request, slug):
    series = get_object_or_404(_visible_series(request.user), slug=slug)
    data = _series_stats(series)
    regulars_elo = []
    if feature_enabled('elo_page', request.user):
        regular_ids = [row[0] for row in data['attendance']]
        ratings = {r.player_id: r for r in PlayerRating.objects.filter(player_id__in=regular_ids)}
        regulars_elo = [{'id': pid, 'name': name, 'events': n, 'rating': round(ratings[pid].rating)}
                        for pid, name, n in data['attendance'] if pid in ratings]
        regulars_elo.sort(key=lambda r: -r['rating'])
    replay_count = None
    if feature_enabled('replays_public', request.user):
        replay_count = ReplaySet.objects.filter(tournament__series=series, is_published=True).count()
    startgg = series.startgg_url or (
        f'https://www.start.gg/tournament/{data["latest_slug"]}' if data['latest_slug'] else '')
    return render(request, 'main/series/detail.html', {
        'series': series, 'data': data, 'chart_json': json.dumps(data['chart']).replace('<', '\\u003c'),
        'regulars_elo': regulars_elo, 'replay_count': replay_count, 'startgg_link': startgg,
        'active_now': S.is_active_series(series.kind, data['last_date']),
        'weekday_name': S.WEEKDAYS[series.usual_weekday] if series.usual_weekday is not None else '',
    })


# --- Player page fragment ----------------------------------------------------------

def player_series_fragment(request, player_id):
    """Most-attended series, attendance streaks and home weekly for one player."""
    player = get_object_or_404(Player, pk=player_id)
    attended = set(Set.objects.filter(Q(player1_id=player.id) | Q(player2_id=player.id),
                                      tournament__series__status='confirmed')
                   .values_list('tournament_id', flat=True).distinct())
    rows = []
    if attended:
        series_ids = set(Tournament.objects.filter(id__in=attended).values_list('series_id', flat=True))
        events = defaultdict(list)
        for sid, tid, date in Tournament.objects.filter(series_id__in=series_ids).order_by(
                'date', 'id').values_list('series_id', 'id', 'date'):
            events[sid].append((tid, date))
        year_ago = _today() - datetime.timedelta(days=365)
        for s in TournamentSeries.objects.filter(id__in=series_ids):
            best = current = 0
            went = 0
            last_date = None
            recent = 0
            for tid, date in events[s.id]:
                if tid in attended:
                    went += 1
                    current += 1
                    best = max(best, current)
                    last_date = date
                    if date and date >= year_ago:
                        recent += 1
                else:
                    current = 0
            rows.append({'series': s, 'went': went, 'total': len(events[s.id]), 'best_streak': best,
                         'current_streak': current, 'last_date': last_date, 'recent': recent,
                         'share': round(100 * went / len(events[s.id])) if events[s.id] else 0})
    rows.sort(key=lambda r: (-r['went'], r['series'].name))
    weeklies = [r for r in rows if r['series'].kind in ('weekly', 'biweekly')]
    home = max(weeklies, key=lambda r: (r['recent'], r['went']), default=None)
    return render(request, 'main/series/_player_series.html', {
        'player': player, 'rows': rows[:6], 'home': home, 'more': max(len(rows) - 6, 0)})


# --- Home page strip ---------------------------------------------------------------

def this_week_strip(today=None):
    """Michigan tournaments in the last 7 days, grouped by confirmed series. Two queries."""
    today = today or _today()
    start = today - datetime.timedelta(days=6)
    tournaments = list(Tournament.objects.filter(
        region_code_id=MICHIGAN_REGION_CODE, date__gte=start, date__lte=today).exclude(online=True)
        .select_related('series').order_by('-date', '-entrant_count'))
    winners = S.winners_for([t.id for t in tournaments]) if tournaments else {}
    groups = {}
    for t in tournaments:
        series = t.series if t.series_id and t.series.status == 'confirmed' else None
        key = series.id if series else f't{t.id}'
        group = groups.setdefault(key, {'series': series, 'tournaments': []})
        t.winner_list = winners.get(t.id, [])
        group['tournaments'].append(t)
    return {
        'groups': list(groups.values()),
        'count': len(tournaments),
        'start': start, 'end': today,
        'link': reverse('tournaments') + f'?region=mi&date_from={start.isoformat()}&date_to={today.isoformat()}',
    }


# --- Tournaments page filters ------------------------------------------------------

# Query parameters the Tournaments page understands, in URL order. The first
# three keep their old positions so existing links and tests stay the same.
TOURNAMENT_FILTER_PARAMS = ('q', 'pr_season', 'sort', 'series', 'kind', 'tier', 'year', 'date_from', 'date_to',
                            'place', 'min_entrants', 'max_entrants', 'region', 'online', 'replays', 'view')
NON_FILTER_PARAMS = {'sort', 'view'}


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def tier_filter(tier, tiers):
    """Q for tournaments whose effective Elo tier is `tier` (assigned, else by entrant count)."""
    q = Q(elo_tier_id=tier.id)
    if tier.min_entrants is not None:
        autos = sorted(t.min_entrants for t in tiers if t.min_entrants is not None)
        higher = [m for m in autos if m > tier.min_entrants]
        auto = Q(entrant_count__gte=tier.min_entrants)
        if higher:
            auto &= Q(entrant_count__lt=higher[0])
        if tier.min_entrants <= 0:
            auto |= Q(entrant_count__isnull=True)
        q |= Q(elo_tier__isnull=True) & auto
    return q


def filter_tournaments(request, queryset, tiers):
    """Apply the Tournaments-page filters. Returns the queryset; bad values are ignored."""
    get = request.GET
    slug = get.get('series', '')
    if slug == 'none':
        queryset = queryset.filter(Q(series__isnull=True) | ~Q(series__status='confirmed'))
    elif slug:
        queryset = queryset.filter(series__slug=slug, series__status='confirmed')
    kind = get.get('kind', '')
    if kind in dict(TournamentSeries.KINDS):
        queryset = queryset.filter(series__kind=kind, series__status='confirmed')
    tier_id = _int(get.get('tier'))
    tier = next((t for t in tiers if t.id == tier_id), None)
    if tier:
        queryset = queryset.filter(tier_filter(tier, tiers))
    year = _int(get.get('year'))
    if year:
        queryset = queryset.filter(date__year=year)
    for name, lookup in (('date_from', 'date__gte'), ('date_to', 'date__lte')):
        try:
            value = parse_date(get.get(name, '') or '')
        except ValueError:
            value = None
        if value:
            queryset = queryset.filter(**{lookup: value})
    place = get.get('place', '').strip()
    if place:
        queryset = queryset.filter(Q(city__icontains=place) | Q(venue_name__icontains=place)
                                   | Q(venue_address__icontains=place) | Q(state__iexact=place))
    low, high = _int(get.get('min_entrants')), _int(get.get('max_entrants'))
    if low is not None:
        queryset = queryset.filter(entrant_count__gte=low)
    if high is not None:
        queryset = queryset.filter(entrant_count__lte=high)
    region = get.get('region', '')
    if region == 'mi':
        queryset = queryset.filter(region_code_id=MICHIGAN_REGION_CODE)
    elif region == 'out':
        queryset = queryset.filter(~Q(region_code_id=MICHIGAN_REGION_CODE) | Q(region_code__isnull=True))
    if get.get('online') != '1':
        queryset = queryset.exclude(online=True)
    if get.get('replays') == '1' and feature_enabled('replays_public', request.user):
        queryset = queryset.filter(Exists(ReplaySet.objects.filter(tournament=OuterRef('pk'), is_published=True)))
    return queryset


def has_active_filters(request):
    return any(request.GET.get(name) for name in TOURNAMENT_FILTER_PARAMS if name not in NON_FILTER_PARAMS)


def effective_tier_name(tournament, tiers_by_id, tiers):
    from .elo import auto_tier
    tier = tiers_by_id.get(tournament.elo_tier_id) if tournament.elo_tier_id else auto_tier(
        tournament.entrant_count, tiers)
    return tier.name if tier else ''


# --- Staff review ------------------------------------------------------------------

class SeriesEditForm(forms.ModelForm):
    class Meta:
        model = TournamentSeries
        fields = ('name', 'slug', 'kind', 'organizer', 'venue_name', 'city', 'usual_weekday', 'is_active',
                  'startgg_url', 'match_pattern', 'logo', 'description')
        widgets = {
            'usual_weekday': forms.Select(choices=[('', '-')] + list(enumerate(S.WEEKDAYS))),
            'description': forms.Textarea(attrs={'rows': 2}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            if name != 'is_active':
                field.widget.attrs.setdefault('class', 'form-control form-control-sm')

    def clean_match_pattern(self):
        import re
        pattern = self.cleaned_data.get('match_pattern', '')
        if pattern:
            try:
                re.compile(pattern)
            except re.error as exc:
                raise forms.ValidationError(f'Not a valid regular expression: {exc}')
        return pattern


_MEMBER_FIELDS = ('id', 'name', 'date', 'city', 'venue_name', 'lat', 'lng', 'entrant_count', 'series_source', 'series_id')


def _review_card_context(series, all_series=None, form=None, members=None):
    if members is None:
        members = list(series.tournaments.order_by('-date', '-id').only(*_MEMBER_FIELDS))
    summary = S.describe_members(members)
    summary.stem, summary.name = S.name_stem(series.name), series.name
    gaps = S.find_gaps([t.date for t in members], summary.cadence.kind)
    return {
        'series': series, 'members': members, 'summary': summary,
        'confidence': summary.confidence, 'confidence_label': S.confidence_label(summary.confidence),
        'weekday_name': S.WEEKDAYS[summary.cadence.weekday] if summary.cadence.weekday is not None else '',
        'missed_count': sum(len(g['missed']) for g in gaps if not g['is_break']),
        'form': form or SeriesEditForm(instance=series, auto_id=f'id_s{series.id}_%s'),
        'merge_choices': all_series if all_series is not None else list(
            TournamentSeries.objects.exclude(id=series.id).exclude(status='hidden').order_by('name')
            .values_list('id', 'name', 'status')),
        'kinds': TournamentSeries.KINDS,
    }


@staff_required
def series_review(request):
    status = request.GET.get('status', 'suggested')
    if status not in dict(TournamentSeries.STATUS):
        status = 'suggested'
    q = request.GET.get('q', '').strip()
    all_series = list(TournamentSeries.objects.annotate(n=Count('tournaments')).order_by('-n', 'name'))
    # Every member of every series in one query, grouped here.
    members = defaultdict(list)
    for t in Tournament.objects.filter(series__isnull=False).order_by('-date', '-id').only(*_MEMBER_FIELDS):
        members[t.series_id].append(t)
    choices = [(s.id, s.name, s.status) for s in sorted(all_series, key=lambda s: s.name.lower())
               if s.status != 'hidden']
    cards, summaries = [], []
    for s in all_series:
        if s.status == 'hidden' and status != 'hidden':
            continue
        context = _review_card_context(s, [c for c in choices if c[0] != s.id], members=members[s.id])
        if s.status != 'hidden':
            summaries.append(context['summary'])
        if s.status == status and (not q or q.lower() in s.name.lower()):
            cards.append(context)
    totals = Counter(s.status for s in all_series)
    merges = S.possible_merges(summaries) if status != 'hidden' else []
    return render(request, 'main/series/review.html', {
        'cards': cards, 'status': status, 'q': q,
        'status_tabs': [(value, label, totals.get(value, 0)) for value, label in TournamentSeries.STATUS],
        'merges': [(a.name, b.name, why) for a, b, why in merges],
    })


def _card_response(request, series, extra_html='', form=None):
    if not request.headers.get('HX-Request'):
        return redirect(reverse('series_review') + f'?status={series.status}')
    html = render(request, 'main/series/_review_card.html', _review_card_context(series, form=form)).content.decode()
    return HttpResponse(html + extra_html)


def _gone_html(series_id, message):
    return (f'<div id="series-card-{series_id}" hx-swap-oob="outerHTML" class="alert alert-secondary py-2">'
            f'{message}</div>')


@staff_required
@require_POST
def series_action(request, pk, action):
    series = get_object_or_404(TournamentSeries, pk=pk)
    post = request.POST
    if action == 'confirm':
        series.status = 'confirmed'
        series.save(update_fields=['status', 'updated_at'])
    elif action == 'hide':
        series.status = 'hidden'
        series.save(update_fields=['status', 'updated_at'])
    elif action == 'suggest':
        series.status = 'suggested'
        series.save(update_fields=['status', 'updated_at'])
    elif action == 'edit':
        form = SeriesEditForm(post, request.FILES, instance=series, auto_id=f'id_s{series.id}_%s')
        if not form.is_valid():
            return _card_response(request, series, form=form)
        form.save()
    elif action == 'rename':
        name = post.get('name', '').strip()
        if name:
            series.name = name[:150]
            if series.status != 'confirmed':
                series.slug = S.unique_slug(name, exclude_id=series.id)
            series.save()
    elif action == 'merge':
        other = get_object_or_404(TournamentSeries, pk=_int(post.get('other')))
        if other.id == series.id:
            return _card_response(request, series)
        with transaction.atomic():
            # Staff decided this, so the grouping command must not pull them apart again.
            Tournament.objects.filter(series=other).update(series=series, series_source='manual')
            other_id, other_name = other.id, other.name
            other.delete()
            series.save()  # bump updated_at
        return _card_response(request, series, _gone_html(other_id, f'{other_name} was merged into {series.name}.'))
    elif action == 'split':
        ids = [i for i in (_int(v) for v in post.getlist('tournament_ids')) if i]
        moving = Tournament.objects.filter(series=series, id__in=ids)
        if moving.exists():
            name = post.get('new_name', '').strip() or f'{series.name} (split)'
            with transaction.atomic():
                new = TournamentSeries.objects.create(
                    name=name[:150], slug=S.unique_slug(name), status='suggested', kind=series.kind,
                    venue_name=series.venue_name, city=series.city, region_code_id=series.region_code_id)
                moving.update(series=new, series_source='manual')
                series.save()
            new_card = render(request, 'main/series/_review_card.html', _review_card_context(new)).content.decode()
            extra = f'<div id="series-new-cards" hx-swap-oob="afterbegin">{new_card}</div>'
            return _card_response(request, series, extra)
    elif action == 'remove':
        tid = _int(post.get('tournament'))
        Tournament.objects.filter(id=tid, series=series).update(series=None, series_source='manual')
        series.save()
    elif action == 'delete':
        if series.status == 'suggested':
            Tournament.objects.filter(series=series).exclude(series_source='manual').update(series_source='')
            series_id, name = series.id, series.name
            series.delete()
            if request.headers.get('HX-Request'):
                return HttpResponse(_gone_html(series_id, f'{name} was deleted.').replace(' hx-swap-oob="outerHTML"', ''))
            return redirect('series_review')
    else:
        raise Http404('Unknown action')
    series.refresh_from_db()
    return _card_response(request, series)
