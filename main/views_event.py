"""The event page on the new look. The old one is TournamentDetailView in views.py."""
from urllib.parse import urlencode

from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, render
from django.utils.cache import patch_vary_headers
from django.views.generic.detail import DetailView

from .event_page import event_results, has_podium, nearby_events
from .models import Player, ReplaySet, Set, Tournament, TournamentResults
from .pr_notable import against_notable
from .records import counts, is_dq
from .series import winners_for
from .site_settings import feature_enabled
from .views import _replay_set_ids, _round_sort_key


class EventPage(DetailView):
    queryset = Tournament.objects.select_related('pr_season', 'series')
    context_object_name = 'event'
    per_page = 128
    rows_first = 17     # rows under the podium before "Show all" (20 players with the podium)

    def _standings_only(self):
        """True when the find box or the Michigan tick asks for just the standings."""
        headers = self.request.headers
        return headers.get('HX-Target') == 'standings' and not headers.get('HX-History-Restore-Request')

    def get_template_names(self):
        return ['main/ui/_standings.html' if self._standings_only() else 'main/ui/event.html']

    def render_to_response(self, context, **kwargs):
        response = super().render_to_response(context, **kwargs)
        patch_vary_headers(response, ['HX-Target'])
        return response

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        event, user, params = self.object, self.request.user, self.request.GET
        placements = dict(TournamentResults.objects.filter(
            tournament_id=event.id).values_list('player_id', 'placement'))
        results = event_results(event.id, placements, feature_enabled('elo_page', user))
        standings = results['rows']
        michigan = [row for row in standings if row['is_michigan']]
        michigan_only = bool(params.get('michigan_view'))     # same name as the old page, so old links work
        find = (params.get('find') or '').strip()[:60]
        shown = michigan if michigan_only else standings
        if find:
            shown = [row for row in shown if find.lower() in (row['player'].name or '').lower()]

        page = Paginator(shown, self.per_page).get_page(params.get('page'))
        rows = list(page)
        plain = page.number == 1 and not (michigan_only or find)
        podium = rows[:3] if plain and has_podium(rows) else []
        kept = {'michigan_view': 'on' if michigan_only else '', 'find': find}
        places = {row['placement'] for row in standings}
        first = self.rows_first if plain else len(rows)
        rest = rows[len(podium):]
        context.update({
            'page_obj': page, 'page_query': urlencode({key: value for key, value in kept.items() if value}),
            'podium': podium, 'rows': rest[:first], 'more_rows': rest[first:],
            'michigan_only': michigan_only, 'find': find,
            'standings_count': len(standings), 'michigan_count': len(michigan),
            # Some events come with the same place for everyone; then a place says nothing.
            'has_places': len(places - {None}) > 1 or (len(standings) == 1 and places != {None}),
            'unplaced_count': sum(row['placement'] is None for row in standings),
            'show_elo': any(row['delta'] is not None for row in standings),
        })
        if self._standings_only():
            return context

        series = event.series if event.series_id and event.series.status == 'confirmed' else None
        in_series = bool(series) and params.get('list') == 'series'
        nearby = nearby_events(event, series if in_series else None)
        winners = winners_for([other.id for other in nearby])
        for other in nearby:
            other.month = other.date.strftime('%B %Y')
            won = winners.get(other.id, [])
            other.won_by = won[0][1] if len(won) == 1 else None   # some events have no single winner
        context.update({
            'series': series, 'in_series': in_series, 'nearby': nearby,
            'upsets': results['upsets'], 'gains': results['gains'],
            'replay_set_ids': _replay_set_ids([upset['set_id'] for upset in results['upsets']]),
        })
        if series and event.date:
            siblings = Tournament.objects.filter(series=series).only('id', 'name', 'date')
            context['previous'] = siblings.filter(
                Q(date__lt=event.date) | Q(date=event.date, id__lt=event.id)).order_by('-date', '-id').first()
            context['next'] = siblings.filter(
                Q(date__gt=event.date) | Q(date=event.date, id__gt=event.id)).order_by('date', 'id').first()
        if feature_enabled('replays_public', user):
            context['replay_count'] = ReplaySet.objects.filter(tournament=event, is_published=True).count()
        return context


def side_of(played_set, player_id, show_elo=True):
    """One set seen from one player's side: a dict the _set.html row draws.

    Shared with the player page. Needs the opponent and `rating` loaded (select_related).
    """
    s = played_set
    first = s.player1_id == player_id
    mine, theirs = (s.player1_score, s.player2_score) if first else (s.player2_score, s.player1_score)
    if is_dq(mine, theirs):
        result = 'DQ'
    elif counts(s.player1_score, s.player2_score, s.winner_id, s.player1_id, s.player2_id):
        result = 'W' if s.winner_id == player_id else 'L'
    else:
        result = None       # no winner recorded
    row = {
        'id': s.id, 'round': s.location or '', 'opponent': s.player2 if first else s.player1, 'result': result,
        'score': None if result == 'DQ' or mine is None or theirs is None else f'{mine}–{theirs}',
        'before': None, 'after': None, 'delta': None, 'odds': None, 'odds_exact': None, 'opponent_elo': None,
        'pr_eligible': bool(s.pr_eligible),
    }
    rating = getattr(s, 'rating', None) if show_elo else None   # DQs and some events aren't rated
    if rating:
        before, after = ((rating.player1_before, rating.player1_after) if first else
                         (rating.player2_before, rating.player2_after))
        chance = rating.player1_expected if first else 1 - rating.player1_expected
        row.update(before=before, after=after, delta=after - before, odds=round(100 * chance), odds_exact=chance,
                   opponent_elo=rating.player2_before if first else rating.player1_before)
    return row


def player_sets(request, pk, player_id):
    """HTMX fragment: one player's sets at one event, in bracket order. ?pr=1: only what PR view counts."""
    event = get_object_or_404(Tournament.objects.only('id'), pk=pk)
    player = get_object_or_404(Player, pk=player_id)
    show_elo = feature_enabled('elo_page', request.user)
    sets = (Set.objects.filter(tournament=event).filter(Q(player1_id=player_id) | Q(player2_id=player_id))
            .select_related('player1__main_char', 'player2__main_char', 'rating'))
    rows = [side_of(s, player_id, show_elo) for s in sets]
    if request.GET.get('pr'):
        rows = against_notable(rows)
    rows.sort(key=lambda row: (_round_sort_key(row['round']), row['id']))
    return render(request, 'main/ui/_player_sets.html', {
        'rows': rows, 'player': player, 'show_elo': show_elo,
        'event': event, 'on_player_page': bool(request.GET.get('player_page')),
        'replay_set_ids': _replay_set_ids([row['id'] for row in rows])})
