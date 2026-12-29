"""Everything the event page shows about results: standings, Elo changes, upsets and gains.

One query reads the event's sets with their ratings; the rest is worked out in Python.
"""
from collections import Counter, defaultdict

from django.db.models import Count, Q

from . import elo
from .models import MICHIGAN_REGION_CODE, Player, SetRating, Set, Tournament
from .records import counts

LIST_SIZE = 40        # events in the left-hand list
NEWER_IN_LIST = 12    # how many of them may be newer than the open one
TOP = 5               # upsets and gains shown


def event_results(tournament_id, placements, show_elo):
    """{'rows', 'upsets', 'gains'}.

    `placements` is {player_id: place}. Rows are placed players first, then anyone who
    only has sets. Elo keys are None when Elo is hidden or none of their sets were rated.
    """
    people = defaultdict(lambda: {'wins': 0, 'losses': 0, 'has_sets': False, 'before': None, 'after': None,
                                  'beat': [], 'lost_to': Counter()})
    upsets = []
    sets = Set.objects.filter(tournament_id=tournament_id).order_by('id').values_list(
        'id', 'player1_id', 'player2_id', 'player1_score', 'player2_score', 'winner_id',
        'rating__player1_before', 'rating__player1_after', 'rating__player2_before', 'rating__player2_after',
        'rating__player1_expected')
    for set_id, p1, p2, score1, score2, winner, b1, a1, b2, a2, expected in sets:
        counted = counts(score1, score2, winner, p1, p2)
        rated = show_elo and b1 is not None
        for me, other, before, after, other_before in ((p1, p2, b1, a1, b2), (p2, p1, b2, a2, b1)):
            if me is None:
                continue
            person = people[me]
            person['has_sets'] = True
            if rated:
                if person['before'] is None:
                    person['before'] = before
                person['after'] = after
            if not counted:
                continue
            if winner == me:
                person['wins'] += 1
                if other:
                    person['beat'].append((other_before if rated else None, other))
            else:
                person['losses'] += 1
                if other:
                    person['lost_to'][other] += 1
        if rated and counted and p1 and p2:
            p1_won = winner == p1
            chance = expected if p1_won else 1 - expected
            if chance < .5:
                upsets.append({
                    'set_id': set_id, 'winner_id': winner, 'loser_id': p2 if p1_won else p1, 'chance': chance,
                    'delta': a1 - b1 if p1_won else a2 - b2,
                    'score': None if score1 is None or score2 is None else
                             (f'{score1}–{score2}' if p1_won else f'{score2}–{score1}')})

    players = {p.id: p for p in Player.objects.filter(
        id__in=set(people) | set(placements)).select_related('main_char')}
    last = 10 ** 6

    def best_win(person):
        """The strongest player they beat: by Elo, or by place when there is no Elo."""
        beaten = [(elo_before or 0, -(placements.get(other) or last), other) for elo_before, other in person['beat']]
        return players.get(max(beaten)[2]) if beaten else None

    rows = []
    for player_id, player in players.items():
        person, place = people[player_id], placements.get(player_id)
        before, after = person['before'], person['after']
        rows.append({
            'player': player, 'placement': place, 'place_label': ordinal(place) if place else None,
            'wins': person['wins'], 'losses': person['losses'], 'has_sets': person['has_sets'],
            'is_michigan': player.region_code_id == MICHIGAN_REGION_CODE,
            'before': before, 'after': after, 'delta': None if before is None else after - before,
            'best_win': best_win(person),
            'lost_to': [{'player': players[other], 'times': times}
                        for other, times in person['lost_to'].items() if other in players],
        })
    rows.sort(key=lambda r: (r['placement'] is None, r['placement'] or 0, (r['player'].name or '').lower()))

    upsets = sorted(upsets, key=lambda u: (u['chance'], u['set_id']))[:TOP]
    for upset in upsets:
        upset['winner'], upset['loser'] = players[upset['winner_id']], players[upset['loser_id']]
        upset['percent'] = round(100 * upset['chance'])
    return {'rows': rows, 'upsets': upsets, 'gains': _gains(rows, tournament_id)}


def _gains(rows, tournament_id):
    """Most Elo gained. Players still in their first few rated sets are left out: their Elo
    jumps around, so they would fill the list."""
    top = sorted((r for r in rows if r['delta'] is not None and r['delta'] >= 1), key=lambda r: -r['delta'])[:20]
    date = Tournament.objects.values_list('date', flat=True).get(pk=tournament_id) if top else None
    if not date:
        return []
    ids = [r['player'].id for r in top]
    earlier = SetRating.objects.filter(Q(date__lt=date) | Q(date=date, set__tournament_id__lt=tournament_id))
    played = Counter()
    for side in ('set__player1_id', 'set__player2_id'):
        played.update(dict(earlier.filter(**{side + '__in': ids}).values_list(side).annotate(n=Count('pk'))))
    return [r for r in top if played[r['player'].id] >= elo.PROVISIONAL_SETS][:TOP]


def has_podium(rows):
    """True when 1st, 2nd and 3rd are one player each, so three big cards make sense."""
    return len(rows) > 3 and [r['placement'] for r in rows[:3]] == [1, 2, 3] and rows[3]['placement'] != 3


def nearby_events(tournament, series=None):
    """Events to list beside the open one, newest first: its series, or Michigan events around its date."""
    if not tournament.date:
        return []
    events = Tournament.objects.select_related('series')
    if series:
        events = events.filter(series=series)
    else:
        events = events.exclude(online=True)
        if tournament.region_code_id == MICHIGAN_REGION_CODE:
            events = events.filter(region_code_id=MICHIGAN_REGION_CODE)
    day, pk = tournament.date, tournament.pk
    newer = list(events.filter(Q(date__gt=day) | Q(date=day, id__gt=pk)).order_by('date', 'id')[:NEWER_IN_LIST])
    older = list(events.filter(Q(date__lt=day) | Q(date=day, id__lt=pk))
                 .order_by('-date', '-id')[:LIST_SIZE - 1 - len(newer)])
    return newer[::-1] + [tournament] + older


def ordinal(number):
    if 10 <= number % 100 <= 20:
        return f'{number}th'
    return f"{number}{ {1: 'st', 2: 'nd', 3: 'rd'}.get(number % 10, 'th') }"
