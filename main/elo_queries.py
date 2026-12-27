"""Read-side Elo queries for public pages. Stable API (see main/FEATURES.md).

Ratings themselves are built by main/elo.py. Everything here only reads
PlayerRating and SetRating, in the same order the engine replays sets
(date, tournament id, set id), so a series ends at the player's current rating.
"""
from collections import OrderedDict

from django.db.models import Q

from .models import SetRating


def player_elo_series(player_id):
    """Every rated set for one player, oldest first.

    Each item: {set_id, date (ISO), tournament_id, tournament_name, round,
    opponent_id, opponent_name, won, before, after, delta, expected}
    where before/after/delta are this player's rating and `expected` is this
    player's pre-set chance of winning (0..1).
    """
    rows = (SetRating.objects
            .filter(Q(set__player1_id=player_id) | Q(set__player2_id=player_id))
            .select_related('set', 'set__tournament', 'set__player1', 'set__player2')
            .order_by('date', 'set__tournament_id', 'set_id'))
    out = []
    for r in rows:
        s = r.set
        is_p1 = s.player1_id == player_id
        before = r.player1_before if is_p1 else r.player2_before
        after = r.player1_after if is_p1 else r.player2_after
        opp = s.player2 if is_p1 else s.player1
        out.append({
            'set_id': s.id,
            'date': r.date.isoformat(),
            'tournament_id': s.tournament_id,
            'tournament_name': s.tournament.name if s.tournament else '',
            'round': s.location or '',
            'opponent_id': opp.id if opp else None,
            'opponent_name': opp.name if opp else '',
            'won': s.winner_id == player_id,
            'before': round(before, 1),
            'after': round(after, 1),
            'delta': round(after - before, 1),
            'expected': round(r.player1_expected if is_p1 else 1 - r.player1_expected, 3),
        })
    return out


def player_elo_by_tournament(player_id, series=None):
    """The series rolled up per tournament, oldest first, as an OrderedDict
    keyed by tournament id: {date, tournament_name, before, after, delta, sets}.
    Pass `series` if you already have player_elo_series() to avoid a second query.
    """
    series = player_elo_series(player_id) if series is None else series
    out = OrderedDict()
    for item in series:
        t = out.get(item['tournament_id'])
        if t is None:
            out[item['tournament_id']] = {
                'date': item['date'], 'tournament_name': item['tournament_name'],
                'before': item['before'], 'after': item['after'], 'delta': 0.0, 'sets': 0,
            }
            t = out[item['tournament_id']]
        t['after'] = item['after']
        t['delta'] = round(t['after'] - t['before'], 1)
        t['sets'] += 1
    return out
