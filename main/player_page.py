"""Everything the new player page shows, worked out from one load of the player's sets.

    career = Career(player, show_elo=True)
    career.events            their events, newest first, with place, record and Elo
    career.opponents(...)    head to head
    career.best_wins(...)    wins with the longest odds
    career.series_rows()     which series they go to, and how it went there
    career.chart()           the points for the Elo chart

Every record uses the one rule in records.py (DQs never count).
"""
import datetime
import math
from collections import Counter, defaultdict

from django.db.models import Count, Q

from .elo_queries import TREND_DAYS, key_win_ids, player_placements
from .event_page import ordinal
from .models import MICHIGAN_REGION_CODE, PlayerRating, Set, Tournament
from .pr_notable import against_notable
from .views_event import side_of

FIRST = 20      # rows before "Show all"
BEST_WINS = 20
NO_SERIES = 'none'      # in ?series= and ?at=, like on the events list
LINE_PLACES = 20        # places in the small line of a series row
MIN_LINE = 3            # fewer places than this don't make a line
SORTS = {       # key: (label, value of a row, biggest first)
    'sets': ('Most sets', lambda r: r['wins'] + r['losses'], True),
    'name': ('Name', lambda r: (r['player'].name or '').lower(), False),
    'won': ('Best win rate', lambda r: (r['wins'] / (r['wins'] + r['losses']) if r['wins'] + r['losses'] else -1,
                                        r['wins']), True),
    'last': ('Last met', lambda r: (r['last_date'] or datetime.date.min, r['last_id']), True),
    'elo': ('Their Elo', lambda r: r['elo'] or 0, True),
    'net': ('Net Elo', lambda r: r['net'] or 0, True),
}


def record(rows):
    return sum(r['result'] == 'W' for r in rows), sum(r['result'] == 'L' for r in rows)


def percent(wins, losses):
    return round(100 * wins / (wins + losses)) if wins + losses else None


def small_line(places):
    """The small line of places in a series row: SVG points, and where the wins are. 1st is at the
    top, and like in a bracket the step from 1st to 2nd is as big as from 9th to 17th."""
    if len(places) < MIN_LINE:
        return None
    deepest = math.log2(max(*places, 4))
    dots = [(round(4 + i / (len(places) - 1) * 122, 1), round(5 + math.log2(place) / deepest * 20, 1))
            for i, place in enumerate(places)]
    return {'points': ' '.join(f'{x},{y}' for x, y in dots), 'wins': [dot for dot, place in zip(dots, places) if place == 1]}


class Career:
    def __init__(self, player, show_elo):
        self.player, self.show_elo = player, show_elo
        sets = (Set.objects.filter(Q(player1_id=player.id) | Q(player2_id=player.id), tournament__isnull=False)
                .select_related('tournament__series', 'player1__main_char', 'player2__main_char', 'rating')
                .order_by('tournament__date', 'tournament_id', 'id'))    # the order Elo is worked out in
        self.sets = []
        for played in sets:
            row = side_of(played, player.id, show_elo)
            row['event'] = played.tournament
            self.sets.append(row)
        self.places = player_placements(player.id)
        self.events = self._events(self.sets)

    # --- events -------------------------------------------------------------------

    def _events(self, sets):
        by_event = defaultdict(list)
        for row in sets:
            by_event[row['event'].id].append(row)
        events = []
        for event_id, rows in by_event.items():
            rated = [r for r in rows if r['before'] is not None]
            wins, losses = record(rows)
            odds = 1.0      # chance of this exact run, for the "hardest event wins" marks
            for r in rated:
                chance = r['odds_exact'] if r['result'] == 'W' else 1 - r['odds_exact']
                odds *= min(max(chance, 1e-6), 1.0)
            place = self.places.get(event_id)
            before, after = (rated[0]['before'], rated[-1]['after']) if rated else (None, None)
            events.append({
                'event': rows[0]['event'], 'place': place, 'place_label': ordinal(place) if place else None,
                'wins': wins, 'losses': losses, 'only_dqs': all(r['result'] == 'DQ' for r in rows),
                'before': before, 'after': after, 'delta': None if before is None else after - before,
                'run_odds': odds, 'rated': len(rated),
            })
        events.reverse()
        return events

    def events_in(self, season=None, pr_only=False):
        """Their events in a season. With pr_only, only events where they met PR notable players, and
        the record and Elo change are from those sets."""
        if not pr_only:
            return [e for e in self.events if not season or e['event'].pr_season_id == season]
        rows = self.filtered(season, True)
        change = Counter()
        for r in rows:
            change[r['event'].id] += r['delta'] or 0
        events = [e for e in self._events(rows) if not e['only_dqs']]
        for e in events:
            if e['delta'] is not None:
                e['delta'] = change[e['event'].id]
        return events

    def seasons(self):
        """{season id: number of events}, for the filter."""
        out = defaultdict(int)
        for e in self.events:
            if e['event'].pr_season_id:
                out[e['event'].pr_season_id] += 1
        return out

    # --- totals for the left side ----------------------------------------------------

    def facts(self, today=None):
        today = today or datetime.date.today()
        wins, losses = record(self.sets)
        since = today - datetime.timedelta(days=TREND_DAYS)
        recent = [r['delta'] for r in self.sets
                  if r['delta'] is not None and r['event'].date and r['event'].date > since]
        played = [e for e in self.events if not e['only_dqs']]
        return {'wins': wins, 'losses': losses, 'percent': percent(wins, losses), 'events': len(played),
                'away': sum(e['event'].region_code_id not in (None, MICHIGAN_REGION_CODE) for e in played),
                'trend': sum(recent) if recent else None, 'last_played': played[0]['event'].date if played else None}

    # --- filters ---------------------------------------------------------------------

    def filtered(self, season=None, pr_only=False):
        """This player's sets in a season and, with pr_only, only sets that count for the
        power ranking against players who matter to it (same rule as the old "PR view")."""
        rows = self.sets
        if season:
            rows = [r for r in rows if r['event'].pr_season_id == season]
        return against_notable(rows) if pr_only else rows

    # --- head to head ------------------------------------------------------------------

    def opponents(self, season=None, pr_only=False, find='', sort='sets'):
        by_opponent = defaultdict(list)
        for r in self.filtered(season, pr_only):
            if r['opponent']:
                by_opponent[r['opponent'].id].append(r)
        if find:
            by_opponent = {k: v for k, v in by_opponent.items() if find.lower() in (v[0]['opponent'].name or '').lower()}
        ratings = {}
        if self.show_elo:
            ids = list(by_opponent)
            ratings = dict(PlayerRating.objects.filter(player_id__in=ids).values_list('player_id', 'rating'))
        out = []
        for opponent_id, rows in by_opponent.items():
            wins, losses = record(rows)
            counted = [r for r in rows if r['result'] in ('W', 'L')]
            if not counted:     # they only "met" through DQs
                continue
            deltas = [r['delta'] for r in rows if r['delta'] is not None]
            out.append({
                'player': rows[0]['opponent'], 'wins': wins, 'losses': losses, 'percent': percent(wins, losses),
                'last_date': counted[-1]['event'].date, 'last_id': counted[-1]['id'], 'last_won': counted[-1]['result'] == 'W',
                'elo': ratings.get(opponent_id), 'net': sum(deltas) if deltas else None,
            })
        out.sort(key=lambda r: (r['player'].name or '').lower())
        _, value, biggest_first = SORTS.get(sort, SORTS['sets'])
        out.sort(key=value, reverse=biggest_first)
        return out

    def against(self, opponent_id, season=None, pr_only=False):
        """Their sets against one player, newest first."""
        return [r for r in self.filtered(season, pr_only) if r['opponent'] and r['opponent'].id == opponent_id][::-1]

    # --- best wins ---------------------------------------------------------------------

    def best_wins(self, limit=BEST_WINS, season=None, pr_only=False):
        rows = [r for r in self.filtered(season, pr_only) if r['result'] == 'W' and r['odds_exact'] is not None and r['opponent']
                and r['odds_exact'] < .5]
        return sorted(rows, key=lambda r: r['odds_exact'])[:limit]

    # --- series -------------------------------------------------------------------------

    def series_rows(self, season=None, others=False, pr_only=False):
        """Confirmed series they've been to, most visited first. With others=True a last row
        holds the events that belong to no series, so the rows add up to all their events."""
        by_series, loose = defaultdict(list), []
        for e in self.events_in(season, pr_only):
            if e['only_dqs']:
                continue
            series = e['event'].series
            if series and series.status == 'confirmed':
                by_series[series.id].append(e)
            else:
                loose.append(e)
        held = Tournament.objects.filter(series_id__in=list(by_series))
        if season:
            held = held.filter(pr_season_id=season)
        totals = dict(held.order_by().values_list('series_id').annotate(n=Count('id')))
        out = [self._visits(events, events[0]['event'].series, totals.get(series_id, len(events)))
               for series_id, events in by_series.items()]
        out.sort(key=lambda r: (-r['went'], r['series'].name))
        if others and loose:
            out.append(self._visits(loose, None, None))
        return out

    @staticmethod
    def _visits(events, series, total):
        """One row of the list by series. `events` are newest first."""
        places = [e['place'] for e in events if e['place']]
        deltas = [e['delta'] for e in events if e['delta'] is not None]
        return {'series': series, 'key': series.slug if series else NO_SERIES, 'events': events,
                'went': len(events), 'total': total, 'last': events[0]['event'].date,
                'wins': sum(e['wins'] for e in events), 'losses': sum(e['losses'] for e in events),
                'won': places.count(1), 'best': ordinal(min(places)) if places else None,
                'best_place': min(places) if places else None, 'net': sum(deltas) if deltas else None,
                'line': small_line(places[:LINE_PLACES][::-1]) if series else None}

    @staticmethod
    def place_points(events):
        """[[date, place, event id, event name, players], ...] oldest first, for the chart of places."""
        points = [[e['event'].date.isoformat(), e['place'], e['event'].id, e['event'].name, e['event'].entrant_count]
                  for e in reversed(events) if e['place'] and e['event'].date]
        return points if len(points) >= MIN_LINE else []

    # --- chart ---------------------------------------------------------------------------

    def chart(self):
        """[[date, elo after, event id, event name, change, hardest win?], ...] oldest first."""
        rated = {e['event'].id: e for e in reversed(self.events) if e['rated'] and e['event'].date}
        keys = key_win_ids(rated, self.places)
        return [[e['event'].date.isoformat(), round(e['after']), event_id, e['event'].name, round(e['delta']),
                 int(event_id in keys)] for event_id, e in rated.items()]
