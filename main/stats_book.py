"""The numbers on the Stats page: the record book, the leaderboard and the scene.

    numbers(season=None, year=None)   {'book': {'mi': [...], 'all': [...]}, 'scene': {...},
                                       'leaders': {'mi': {...}, 'all': {...}}}
    new_players()                     first-time players each year, and how many came back

Each reads every set once, in the order Elo is worked out in, and keeps only totals, because the
server has little memory. Results hold ids, not names, and are kept until the data changes.

Every record uses the one rule in records.py (DQs never count). A record marked `elo` needs Elo
and is left out of the page when Elo is switched off.
"""
import datetime
import heapq
from collections import Counter, defaultdict

from django.core.cache import cache
from django.db import connection
from django.db.models import Count, Q

from .models import MICHIGAN_REGION_CODE, Player, Set, SetRating, Tournament
from .records import counts

KEEP = 6 * 3600     # seconds; the data version in the key does the real work
TOP = 10            # places kept for each record
SETTLED = 20        # rated sets before a player's Elo counts for a record
LEADERS = 100       # players kept for each column of the leaderboard

FIELDS = ('tournament_id', 'tournament__date', 'player1_id', 'player2_id', 'player1_score', 'player2_score',
          'winner_id', 'location', 'rating__player1_before', 'rating__player1_after', 'rating__player2_before',
          'rating__player2_after', 'rating__player1_expected', 'id')


def kept(name, work):
    from .views import _data_version
    return cache.get_or_set(f'stats:{name}:{_data_version()}', work, KEEP)


def in_period(season=None, year=None, prefix='tournament__'):
    """A season or a year. A season wins when both are given, as on the old page."""
    if season:
        return Q(**{f'{prefix}pr_season_id': season})
    if year:
        return Q(**{f'{prefix}date__year': year})
    return Q()


def michigan_events(season=None, year=None):
    return (Tournament.objects.filter(in_period(season, year, ''), region_code_id=MICHIGAN_REGION_CODE,
                                      date__isnull=False).exclude(online=True))


def finished_sets(where=Q()):
    """Every set that counts, oldest first, as (event, date, winner, loser, (most games, fewest), round, elo, set).
    elo is None or (winner before, winner after, loser before, loser after, winner's chance)."""
    rows = (Set.objects.filter(where, tournament__date__isnull=False, player1__isnull=False, player2__isnull=False)
            .order_by('tournament__date', 'tournament_id', 'id').values_list(*FIELDS))
    for event, date, p1, p2, s1, s2, winner, name, b1, a1, b2, a2, chance, set_id in rows.iterator(chunk_size=2000):
        if not counts(s1, s2, winner, p1, p2):
            continue
        score = None if s1 is None or s2 is None else (max(s1, s2), min(s1, s2))
        if winner == p1:
            yield event, date, p1, p2, score, name or '', None if b1 is None else (b1, a1, b2, a2, chance), set_id
        else:
            yield event, date, p2, p1, score, name or '', None if b1 is None else (b2, a2, b1, a1, 1 - chance), set_id


def rated_before(season, year):
    """{player: rated sets before this stretch began}, so a year's records know who was already settled."""
    if not season and not year:
        return Counter()
    first = (Tournament.objects.filter(in_period(season, year, ''), date__isnull=False)
             .order_by('date').values_list('date', flat=True).first())
    out = Counter()
    if first:
        for side in ('set__player1_id', 'set__player2_id'):
            out.update(dict(SetRating.objects.filter(date__lt=first).order_by().values_list(side)
                            .annotate(n=Count('pk'))))
    return out


def placements(event_ids):
    """[(event, {player: place})] in the order of event_ids. No table (some tests): nothing."""
    event_ids, found = list(event_ids), defaultdict(dict)
    if event_ids and 'tournament_results' in connection.introspection.table_names():
        with connection.cursor() as cursor:
            cursor.execute('SELECT tournament_id, player_id, placement FROM tournament_results WHERE placement IS NOT'
                           f" NULL AND tournament_id IN ({','.join(['%s'] * len(event_ids))})", event_ids)
            for event, player, place in cursor:
                found[event][player] = place
    return [(event, found[event]) for event in event_ids if event in found]


ONE = {'cities': 'city'}


def unit(n, words):
    """'sets' for 2, 'set' for 1."""
    return words if n != 1 or not words.endswith('s') else ONE.get(words, words[:-1])


def count(n, words):
    return f'{n:,} {unit(n, words)}'


def month(date):
    return date.strftime('%b %Y')


def stretch(first, last):
    return month(first) if month(first) == month(last) else f'{month(first)} to {month(last)}'


class Tally:
    """One pass over the finished sets of a stretch of time."""

    def __init__(self, season=None, year=None):
        self.rated = rated_before(season, year)
        self.streak, self.best_streak = {}, {}          # player: (sets, first day, last day)
        self.sets, self.won, self.events = Counter(), Counter(), Counter()
        self.months, self.regulars = Counter(), Counter()   # (player, year, month), (player, series)
        self.cities = defaultdict(set)
        self.last_game = defaultdict(lambda: [0, 0])    # sets that went to the final game: won, lost
        self.underdog = defaultdict(lambda: [0, 0])     # wins and tries with less than an even chance
        self.pairs = {}                                 # (lower id, higher id): [wins, wins, last day]
        self.upsets, self.gains, self.loser_runs = [], [], []
        self.peaks, self.fields = {}, []                # player: (Elo, event); (best eight's average, event)
        self.ends, self.odds = Counter(), defaultdict(lambda: [0, 0, 0.0])
        self.people, self.home_sets, self.settled_sets, self.upset_sets = set(), 0, 0, 0
        self.places = {}
        events = Tournament.objects.filter(in_period(season, year, ''), date__isnull=False)
        self.info = {t[0]: t for t in events.values_list('id', 'name', 'date', 'city', 'state', 'series_id')}
        self.home = list(michigan_events(season, year).order_by('date', 'id').values_list('id', flat=True))
        self.is_home = set(self.home)
        event, here = None, {}
        for row in finished_sets(in_period(season, year)):
            if row[0] != event:
                self.close(event, here)
                event, here = row[0], {}
            self.add(row, here)
        self.close(event, here)

    def add(self, row, here):
        event, date, winner, loser, score, name, elo, set_id = row
        for player in (winner, loser):
            self.sets[player] += 1
            if player not in here:      # wins, losses, wins in losers, Elo before, Elo after, rated sets before today
                here[player] = [0, 0, 0, None, None, self.rated[player]]
        self.won[winner] += 1
        here[winner][0] += 1
        here[loser][1] += 1
        if name.startswith('Losers'):
            here[winner][2] += 1
        run = self.streak.get(winner)
        run = self.streak[winner] = (run[0] + 1, run[1], date) if run else (1, date, date)
        if run[0] > self.best_streak.get(winner, (0,))[0]:
            self.best_streak[winner] = run
        self.streak.pop(loser, None)
        if score in ((2, 1), (3, 2)):
            self.last_game[winner][0] += 1
            self.last_game[loser][1] += 1
        if score in ((2, 0), (2, 1), (3, 0), (3, 1), (3, 2)):
            self.ends[score] += 1
        pair = self.pairs.setdefault((min(winner, loser), max(winner, loser)), [0, 0, date])
        pair[winner > loser] += 1
        pair[2] = date
        if event in self.is_home:
            self.home_sets += 1
            self.people.update((winner, loser))
        if elo:
            self.add_elo(event, winner, loser, score, elo, here, set_id)

    def add_elo(self, event, winner, loser, score, elo, here, set_id):
        won_before, won_after, lost_before, lost_after, chance = elo
        settled = self.rated[winner] >= SETTLED and self.rated[loser] >= SETTLED
        for player, before, after in ((winner, won_before, won_after), (loser, lost_before, lost_after)):
            if here[player][3] is None:
                here[player][3] = before
            here[player][4] = after
            if self.rated[player] >= SETTLED and after > self.peaks.get(player, (0,))[0]:
                self.peaks[player] = (after, event)
            self.rated[player] += 1
        if chance < .5:
            self.underdog[winner][0] += 1
        self.underdog[winner if chance < .5 else loser][1] += 1
        if settled:
            self.settled_sets += 1
            self.upset_sets += chance < .5
            favorite = self.odds[min(9, int(max(chance, 1 - chance) * 10))]
            favorite[0] += 1
            favorite[1] += chance >= .5
            favorite[2] += max(chance, 1 - chance)
            # A doubles night that was imported like singles has no real upsets.
            if chance < .5 and 'double' not in (self.info[event][1] or '').lower():
                self.upsets.append((chance, winner, loser, event, score, won_before, lost_before, set_id))

    def close(self, event, here):
        """The end of one event: what each player did there."""
        if event is None:
            return
        _, _, date, city, state, series = self.info[event]
        for player, (won, lost, in_losers, before, after, settled) in here.items():
            self.events[player] += 1
            self.months[player, date.year, date.month] += 1
            if city:
                self.cities[player].add((city, state))
            if series:
                self.regulars[player, series] += 1
            if in_losers > 1:
                self.loser_runs.append((in_losers, player, event))
            if before is not None and settled >= SETTLED and after > before:
                self.gains.append((after - before, player, event, won, lost))
        if event in self.is_home:
            best = heapq.nlargest(8, (row[3] for row in here.values() if row[3] is not None))
            if len(best) == 8:
                self.fields.append((sum(best) / 8, event))


def event_wins(tally):
    """First places at Michigan events: (wins, events entered, best run of wins as (length, first day, last day))."""
    wins, entered, run, best = Counter(), Counter(), {}, {}
    for event, places in placements(tally.home):
        date, champions = tally.info[event][2], [player for player, place in places.items() if place == 1]
        entered.update(places.keys())
        if len(champions) != 1:     # a tie or a wrong import: nobody won it, and nobody's run ends
            continue
        champion = champions[0]
        wins[champion] += 1
        for player in places:
            if player != champion:
                run.pop(player, None)
        length, first, _ = run.get(champion, (0, date, date))
        run[champion] = (length + 1, first, date)
        if length + 1 > best.get(champion, (0,))[0]:
            best[champion] = run[champion]
    return wins, entered, best


def top(rows, key=lambda row: row[0]):
    return heapq.nlargest(TOP, rows, key=key)


def book(tally, titles, people, full):
    """The record book for the players in `people` (None: everyone). Every record keeps its best ten."""
    wins, entered, runs = titles
    mine = (lambda player: True) if people is None else people.__contains__
    info, out = tally.info, []

    def add(group, key, title, unit, rows, elo=False):
        if rows:
            out.append({'group': group, 'key': key, 'title': title, 'unit': unit, 'elo': elo, 'top': rows})

    def one(player, value, sub='', event=None, **more):
        return {'who': player, 'value': value, 'sub': sub, 'event': event, **more}

    def most(counter, least=1):
        return top([(value, player) for player, value in counter.items() if value >= least and mine(player)],
                   key=lambda row: (row[0], -row[1]))

    upsets = heapq.nsmallest(TOP, (u for u in tally.upsets if mine(u[1])), key=lambda u: u[0])
    add('Big nights', 'upset', 'Biggest upset', 'chance',
        [one(winner, max(1, round(100 * chance)), f'{score[0]}–{score[1]}, ' * bool(score) + f'{round(b1)} Elo beat {round(b2)}',
             event, vs=loser, set=set_id) for chance, winner, loser, event, score, b1, b2, set_id in upsets], elo=True)
    add('Big nights', 'gain', 'Best single event', 'Elo',
        [one(player, round(gain), f'{won}–{lost} on the day', event)
         for gain, player, event, won, lost in top(g for g in tally.gains if mine(g[1]))], elo=True)
    runs_below = top((r for r in tally.loser_runs if mine(r[1])), key=lambda r: (r[0], info[r[2]][2]))
    finish = dict(placements({event for _, _, event in runs_below}))
    add('Big nights', 'losers', 'Longest losers run', 'wins',
        [one(player, n, event=event, place=finish.get(event, {}).get(player)) for n, player, event in runs_below])

    add('Streaks', 'streak', 'Most sets won in a row', 'sets',
        [one(player, n, stretch(*tally.best_streak[player][1:]))
         for n, player in most({p: run[0] for p, run in tally.best_streak.items()}, 2)])
    add('Streaks', 'titles-row', 'Most events won in a row', 'events',
        [one(player, n, stretch(*runs[player][1:])) for n, player in most({p: run[0] for p, run in runs.items()}, 2)])
    add('Streaks', 'titles', 'Most events won', 'wins',
        [one(player, n, f'of {entered[player]} entered') for n, player in most(wins)])

    need = 40 if full else 12
    close = top([(won / (won + lost), won, lost, player) for player, (won, lost) in tally.last_game.items()
                 if won + lost >= need and mine(player)], key=lambda row: row[:2])
    add('Under pressure', 'clutch', f'Best in last-game sets ({need}+)', 'won',
        [one(player, round(100 * share), f'{won}–{lost}') for share, won, lost, player in close])
    add('Under pressure', 'dog', 'Most wins as the underdog', 'wins',
        [one(player, n, f'of {tally.underdog[player][1]:,} ' + ('try' if tally.underdog[player][1] == 1 else 'tries'))
         for n, player in most({p: row[0] for p, row in tally.underdog.items()})], elo=True)

    pairs = [(a, b, *row) for (a, b), row in tally.pairs.items() if mine(a) and mine(b)]

    def duo(row):
        a, b, won, lost, last = row
        if lost > won:
            a, b, won, lost = b, a, lost, won
        return one(a, f'{won}–{lost}', f"{count(won + lost, 'sets')}, last met {month(last)}", vs=b)
    met = lambda row: (row[2] + row[3], row[4])     # noqa: E731
    add('Rivalries', 'rivals', 'Most played rivalry', '', [duo(r) for r in top(pairs, met)])
    add('Rivalries', 'close', 'Closest rivalry', '',
        [duo(r) for r in top([r for r in pairs if abs(r[2] - r[3]) <= 1 and r[2] + r[3] > 2], met)])
    add('Rivalries', 'nemesis', 'Most one-sided', '',
        [duo(r) for r in top([r for r in pairs if not min(r[2], r[3]) and r[2] + r[3] > 2], met)])

    cities = {player: len(found) for player, found in tally.cities.items()}
    add('On the road', 'cities', 'Most cities played in', 'cities',
        [one(player, n, count(tally.events[player], 'events')) for n, player in most(cities, 2)])
    add('On the road', 'events', 'Most events entered', 'events',
        [one(player, n, count(cities.get(player, 0), 'cities')) for n, player in most(tally.events)])
    add('On the road', 'sets', 'Most sets played', 'sets',
        [one(player, n, count(tally.events[player], 'events')) for n, player in most(tally.sets)])
    busy = top([(n, year, mon, player) for (player, year, mon), n in tally.months.items() if mine(player)], lambda r: r[:3])
    add('On the road', 'month', 'Busiest month', 'events',
        [one(player, n, datetime.date(year, mon, 1).strftime('%B %Y')) for n, year, mon, player in busy])
    loyal = top([(n, player, series) for (player, series), n in tally.regulars.items() if mine(player)])
    add('On the road', 'loyal', 'Most loyal regular', 'visits', [one(player, n, series=series) for n, player, series in loyal])

    peaks = top([(peak, player, event) for player, (peak, event) in tally.peaks.items() if mine(player)])
    add('Elo', 'peak', 'Highest Elo', 'Elo', [one(player, round(peak), event=event) for peak, player, event in peaks], elo=True)
    size = dict(michigan_events().filter(id__in=tally.home).values_list('id', 'entrant_count'))
    add('Events', 'big', 'Biggest event', 'players',
        [one(None, n, info[event][3] or '', event) for n, event in top([(n, event) for event, n in size.items() if n])])
    add('Events', 'field', 'Strongest field', 'top-eight average',
        [one(None, round(average), count(size.get(event) or 0, 'players'), event) for average, event in top(tally.fields)], elo=True)
    return out


def leaders(tally, titles, people, full):
    """The leaderboard for the players in `people` (None: everyone):
    {'order': {column: [the best players, best first]}, 'rows': {player: {column: (value, detail)}}, 'need': {column: fewest sets}}."""
    wins, entered, runs = titles
    need = {'rate': 50 if full else 20, 'clutch': 40 if full else 12}
    found = {
        'titles': wins, 'events': tally.events, 'sets': tally.sets,
        'rate': {p: round(100 * tally.won[p] / n, 1) for p, n in tally.sets.items() if n >= need['rate']},
        'streak': {p: run[0] for p, run in tally.best_streak.items()}, 'titles-row': {p: run[0] for p, run in runs.items()},
        'clutch': {p: round(100 * won / (won + lost)) for p, (won, lost) in tally.last_game.items() if won + lost >= need['clutch']},
        'dog': {p: row[0] for p, row in tally.underdog.items()}, 'peak': {p: round(row[0]) for p, row in tally.peaks.items()},
        'cities': {p: len(places) for p, places in tally.cities.items()}}
    order = {column: heapq.nlargest(LEADERS, (p for p, value in values.items() if value and (people is None or p in people)),
                                    key=lambda p: (values[p], tally.sets[p], -p)) for column, values in found.items()}
    detail = {
        'titles': lambda p: f'of {entered[p]:,} entered', 'sets': lambda p: f'{tally.won[p]:,} won',
        'rate': lambda p: f'{tally.won[p]:,}–{tally.sets[p] - tally.won[p]:,}', 'streak': lambda p: stretch(*tally.best_streak[p][1:]),
        'titles-row': lambda p: stretch(*runs[p][1:]), 'clutch': lambda p: '{}–{}'.format(*tally.last_game[p]),
        'dog': lambda p: f'of {tally.underdog[p][1]:,}', 'peak': lambda p: month(tally.info[tally.peaks[p][1]][2])}
    rows = {p: {column: (values[p], detail[column](p) if column in detail else '') for column, values in found.items() if values.get(p)}
            for p in {p for best in order.values() for p in best}}
    return {'order': order, 'rows': rows, 'need': need}


def scene(tally, season, year):
    """Michigan events in this stretch: when, where, how sets went."""
    week, towns = defaultdict(list), defaultdict(list)
    for date, city, lat, lng, players in michigan_events(season, year).values_list(
            'date', 'city', 'lat', 'lng', 'entrant_count'):
        week[date.weekday()].append(players)
        if city:
            towns[city.strip()].append((lat, lng))
    days = []
    for day in range(7):
        known = [n for n in week[day] if n]
        days.append({'events': len(week[day]), 'players': round(sum(known) / len(known)) if known else 0})
    ends = []
    for best_of, scores in ((3, ((2, 0), (2, 1))), (5, ((3, 0), (3, 1), (3, 2)))):
        total = sum(tally.ends[score] for score in scores)
        if total:
            ends.append({'best_of': best_of, 'rows': [(f'{a}–{b}', round(100 * tally.ends[a, b] / total)) for a, b in scores]})
    return {
        'events': len(tally.home), 'players': len(tally.people), 'sets': tally.home_sets, 'week': days, 'ends': ends,
        'towns': sorted(((city, len(found), next(((a, b) for a, b in found if a is not None), None))
                         for city, found in towns.items()), key=lambda town: (-town[1], town[0])),
        'upsets': round(100 * tally.upset_sets / tally.settled_sets) if tally.settled_sets else None,
        'odds': [(round(100 * said / n), round(100 * won / n)) for _, (n, won, said) in sorted(tally.odds.items())]}


def numbers(season=None, year=None):
    def work():
        tally = Tally(season, year)
        titles = event_wins(tally)
        people = set(Player.objects.filter(region_code=MICHIGAN_REGION_CODE).values_list('id', flat=True))
        full = not season and not year
        return {'book': {'mi': book(tally, titles, people, full), 'all': book(tally, titles, None, full)},
                'scene': scene(tally, season, year),
                'leaders': {'mi': leaders(tally, titles, people, full), 'all': leaders(tally, titles, None, full)}}
    return kept(f'numbers:{season or ""}:{"" if season else year or ""}', work)


def months():
    """[(year, month, events)] for every month since the first Michigan event, and {year: events}."""
    def work():
        by_month = Counter((d.year, d.month) for d in michigan_events().values_list('date', flat=True))
        if not by_month:
            return [], {}
        (year, mon), last, out = min(by_month), max(by_month), []
        while (year, mon) <= last:
            out.append((year, mon, by_month[year, mon]))
            year, mon = (year + 1, 1) if mon == 12 else (year, mon + 1)
        by_year = Counter()
        for year, _, n in out:
            by_year[year] += n
        return out, dict(by_year)
    return kept('months', work)


def new_players():
    """[(year, players at their first Michigan event, how many came to a second one)], newest first. The first year
    is left out: everybody looks new when the records begin."""
    def work():
        first, seen, returned = {}, {}, set()
        for event, date, winner, loser, *_ in finished_sets(Q(tournament__region_code_id=MICHIGAN_REGION_CODE)):
            for player in (winner, loser):
                if player not in first:
                    first[player], seen[player] = date.year, event
                elif seen[player] != event:
                    returned.add(player)
        fresh, back = Counter(first.values()), Counter(first[player] for player in returned)
        return [(year, fresh[year], back[year]) for year in sorted(fresh, reverse=True)][:-1]
    return kept('new', work)


def mains():
    """(Counter of main characters, active players): Michigan players with a set there in the last year."""
    def work():
        since = datetime.date.today() - datetime.timedelta(days=365)
        ids = set()
        for side in ('player1_id', 'player2_id'):
            ids.update(Set.objects.filter(tournament__date__gte=since, tournament__region_code_id=MICHIGAN_REGION_CODE,
                                          **{side[:-3] + '__region_code_id': MICHIGAN_REGION_CODE}).exclude(player1_score=-1)
                       .exclude(player2_score=-1).order_by().values_list(side, flat=True).distinct())
        chars = Counter(Player.objects.filter(id__in=ids, main_char__isnull=False).values_list('main_char_id', flat=True))
        return chars.most_common(), len(ids)
    return kept(f'mains:{datetime.date.today()}', work)


