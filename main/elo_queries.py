"""Read-side Elo queries for public pages. Stable API (see main/FEATURES.md).

Ratings themselves are built by main/elo.py. Everything here only reads
PlayerRating and SetRating, in the same order the engine replays sets
(date, tournament id, set id), so a series ends at the player's current rating.
"""
import datetime
from collections import OrderedDict
from dataclasses import dataclass, replace

from django.core.cache import cache
from django.db import connection
from django.db.models import Case, Count, F, FloatField, Max, Q, Sum, When

from . import elo
from .models import MICHIGAN_REGION_CODE, Player, PlayerRating, PRSeason, PRSeasonResult, SetRating, Tournament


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
                'run_odds': 1.0,
            }
            t = out[item['tournament_id']]
        t['after'] = item['after']
        t['delta'] = round(t['after'] - t['before'], 1)
        t['sets'] += 1
        # Chance of this exact run: each set's pre-set odds of the result that happened.
        p = item['expected'] if item['won'] else 1 - item['expected']
        t['run_odds'] *= min(max(p, 1e-6), 1.0)
    return out


# --- Boards, movers, upsets and other aggregate reads (Elo surfaces) ---------
#
# A "board" is one filtered view of the ratings: which players (region), as of
# when (now, the end of a PR season, or the end of a year), and who is shown
# (minimum sets, recent activity, a name search). Michigan is the default
# because the site serves the Michigan PR team; other regions, seasons and
# years are the same board with different parameters, so a new board is a URL,
# not new code.

TREND_DAYS = 90
DEFAULT_ACTIVE_DAYS = 365
SNAPSHOT_CACHE_SECONDS = 60 * 60

REGION_CHOICES = (
    ('mi', 'Michigan'),
    ('10', 'Out of state'),
    ('all', 'All players'),
)
ACTIVE_CHOICES = ((90, 'Last 3 months'), (182, 'Last 6 months'), (365, 'Last 12 months'),
                  (730, 'Last 2 years'), (0, 'Any time'))


def _region_id(region):
    """'mi' -> 7, 'all' -> None, '10' or 10 -> 10. Unknown text falls back to Michigan."""
    if region in (None, '', 'mi'):
        return MICHIGAN_REGION_CODE
    if region == 'all':
        return None
    try:
        return int(region)
    except (TypeError, ValueError):
        return MICHIGAN_REGION_CODE


def _today():
    return datetime.date.today()


@dataclass(frozen=True)
class Board:
    region: str = 'mi'
    season_id: int = None
    year: int = None
    min_sets: int = elo.PROVISIONAL_SETS
    active_days: int = DEFAULT_ACTIVE_DAYS
    search: str = ''

    @classmethod
    def from_params(cls, params):
        """Build a board from request.GET, ignoring anything malformed."""
        def as_int(name, default, lo=0, hi=10_000):
            try:
                return max(lo, min(hi, int(params.get(name))))
            except (TypeError, ValueError):
                return default
        region = (params.get('region') or 'mi').strip().lower()
        if region not in ('mi', 'all') and not region.isdigit():
            region = 'mi'
        return cls(
            region=region,
            season_id=as_int('season', None, 1, 10**9),
            year=as_int('year', None, 1990, 2100),
            min_sets=as_int('min_sets', elo.PROVISIONAL_SETS),
            active_days=as_int('active', DEFAULT_ACTIVE_DAYS),
            search=(params.get('q') or '').strip()[:60],
        )

    @property
    def region_id(self):
        return _region_id(self.region)

    def as_of(self):
        """(date, label) the board is read at, or (None, None) for current ratings.
        A season wins over a year if both are given."""
        if self.season_id:
            season = PRSeason.objects.filter(pk=self.season_id).first()
            if season and season.end_date:
                if season.end_date >= _today():     # still running: today's ratings are the latest there are
                    return None, None
                return season.end_date, f'end of {season.name}'
        if self.year and self.year < _today().year:
            return datetime.date(self.year, 12, 31), f'end of {self.year}'
        return None, None

    def params(self, **overrides):
        """Querystring dict for links (only non-default values)."""
        b = replace(self, **overrides) if overrides else self
        out = {}
        if b.region != 'mi':
            out['region'] = b.region
        if b.season_id:
            out['season'] = b.season_id
        elif b.year:
            out['year'] = b.year
        if b.min_sets != elo.PROVISIONAL_SETS:
            out['min_sets'] = b.min_sets
        if b.active_days != DEFAULT_ACTIVE_DAYS:
            out['active'] = b.active_days
        if b.search:
            out['q'] = b.search
        return out


def _data_version():
    from .views import _data_version as dv
    return dv()


def cached_snapshots(dates):
    """elo.snapshot_ratings(dates), cached per date and data version.

    A snapshot replays every rated set (about a second on the full data), so
    it is done once per data version and process, then shared by requests.
    Each value is {player_id: (rating, sets)}.
    """
    version = _data_version()
    out, missing = {}, []
    for d in set(dates):
        hit = cache.get(f'elo_snap:{d.isoformat()}:{version}')
        if hit is None:
            missing.append(d)
        else:
            out[d] = hit
    if missing:
        snaps = elo.snapshot_ratings(missing)
        for d in missing:
            out[d] = snaps.get(d, {})
            cache.set(f'elo_snap:{d.isoformat()}:{version}', out[d], SNAPSHOT_CACHE_SECONDS)
    return out


def _side_aggregates(qs):
    """Group SetRating rows by each side's player and merge both sides.

    Returns {player_id: {'sets', 'wins', 'peak', 'last'}}. Two GROUP BY
    queries (player1 side, player2 side), no per-player queries.
    """
    out = {}
    for side in ('1', '2'):
        col = f'set__player{side}_id'
        rows = (qs.order_by().values(col).annotate(
            n=Count('pk'),
            w=Sum(Case(When(set__winner_id=F(col), then=1), default=0)),
            peak=Max(f'player{side}_after'),
            last=Max('date'),
        ))
        for r in rows:
            pid = r[col]
            if pid is None:
                continue
            cur = out.setdefault(pid, {'sets': 0, 'wins': 0, 'peak': None, 'last': None})
            cur['sets'] += r['n']
            cur['wins'] += r['w'] or 0
            if r['peak'] is not None and (cur['peak'] is None or r['peak'] > cur['peak']):
                cur['peak'] = r['peak']
            if r['last'] is not None and (cur['last'] is None or r['last'] > cur['last']):
                cur['last'] = r['last']
    return out


def _window_deltas(start, end, player_ids=None):
    """{player_id: net rating change} over sets dated start < date <= end."""
    qs = SetRating.objects.filter(date__gt=start, date__lte=end)
    out = {}
    for side in ('1', '2'):
        col = f'set__player{side}_id'
        sub = qs if player_ids is None else qs.filter(**{f'{col}__in': player_ids})
        for pid, d in (sub.order_by().values(col)
                       .annotate(d=Sum(F(f'player{side}_after') - F(f'player{side}_before'),
                                       output_field=FloatField()))
                       .values_list(col, 'd')):
            if pid is not None:
                out[pid] = out.get(pid, 0.0) + (d or 0.0)
    return out


def leaderboard(region='mi', season_id=None, year=None, min_sets=elo.PROVISIONAL_SETS,
                active_days=DEFAULT_ACTIVE_DAYS, search='', board=None):
    """Ranked rows for one board. Michigan by default.

    Current ratings come from PlayerRating. With a season or year the board is
    read "as of" that date from a cached elo.snapshot_ratings() replay, and
    peak, W-L and last active are counted from SetRating up to that date.

    Rank is the position by rating among everyone who passes the region, sets
    and activity filters; the name search only narrows what is shown, so a
    searched player keeps their real rank. `trend` is the change over the
    TREND_DAYS before the board's date.

    Returns {'rows': [...], 'as_of': date|None, 'as_of_label': str|None,
    'board': Board, 'ranked': int}. Each row: rank, player_id, name, char_name,
    char_icon, rating, peak, wins, losses, sets, last_active, trend,
    provisional.
    """
    if board is None:
        board = Board(region=region, season_id=season_id, year=year, min_sets=min_sets or 0,
                      active_days=active_days or 0, search=search or '')
    region_id = board.region_id
    as_of, label = board.as_of()
    ref = as_of or _today()
    active_since = ref - datetime.timedelta(days=board.active_days) if board.active_days else None

    rows = []
    if as_of is None:
        qs = (PlayerRating.objects.select_related('player', 'player__main_char')
              .filter(sets_played__gte=board.min_sets))
        if region_id is not None:
            qs = qs.filter(player__region_code_id=region_id)
        if active_since:
            qs = qs.filter(last_set_date__gte=active_since)
        for pr in qs.order_by('-rating', 'player_id'):
            rows.append({
                'player': pr.player, 'rating': pr.rating, 'peak': pr.peak_rating,
                'wins': pr.wins, 'losses': pr.losses, 'sets': pr.sets_played,
                'last_active': pr.last_set_date,
            })
    else:
        snap = cached_snapshots([as_of])[as_of]
        stats = _side_aggregates(SetRating.objects.filter(date__lte=as_of))
        candidates = [pid for pid, (_, n) in snap.items()
                      if n >= board.min_sets and pid in stats
                      and (not active_since or (stats[pid]['last'] and stats[pid]['last'] >= active_since))]
        players = Player.objects.select_related('main_char').filter(id__in=candidates)
        if region_id is not None:
            players = players.filter(region_code_id=region_id)
        for p in players:
            rating = snap[p.id][0]
            st = stats[p.id]
            rows.append({
                'player': p, 'rating': rating, 'peak': max(st['peak'] or rating, rating),
                'wins': st['wins'], 'losses': st['sets'] - st['wins'], 'sets': st['sets'],
                'last_active': st['last'],
            })
        rows.sort(key=lambda r: (-r['rating'], r['player'].id))

    trends = {}
    if rows:
        trends = _window_deltas(ref - datetime.timedelta(days=TREND_DAYS), ref, [r['player'].id for r in rows])
    needle = board.search.lower()
    out = []
    for i, r in enumerate(rows, start=1):
        p = r.pop('player')
        if needle and needle not in (p.name or '').lower():
            continue
        char = p.main_char
        r.update({
            'rank': i, 'player_id': p.id, 'name': p.name or '',
            'char_name': char.name if char else '', 'char_icon': (char.icon_path or '') if char else '',
            'trend': round(trends.get(p.id, 0.0), 1),
            'provisional': r['sets'] < elo.PROVISIONAL_SETS,
            'rating': round(r['rating'], 1), 'peak': round(r['peak'], 1),
        })
        out.append(r)
    return {'rows': out, 'as_of': as_of, 'as_of_label': label, 'board': board, 'ranked': len(rows)}


def player_board_rank(player_id, region='mi', rating=None):
    """The player's rank on the default board for `region`, or None if they
    aren't on it (other region, provisional, or no set in the last year)."""
    pr = rating or PlayerRating.objects.select_related('player').filter(pk=player_id).first()
    region_id = _region_id(region)
    since = _today() - datetime.timedelta(days=DEFAULT_ACTIVE_DAYS)
    if (pr is None or pr.sets_played < elo.PROVISIONAL_SETS or not pr.last_set_date
            or pr.last_set_date < since
            or (region_id is not None and pr.player.region_code_id != region_id)):
        return None
    qs = PlayerRating.objects.filter(sets_played__gte=elo.PROVISIONAL_SETS, last_set_date__gte=since)
    if region_id is not None:
        qs = qs.filter(player__region_code_id=region_id)
    ahead = qs.filter(Q(rating__gt=pr.rating) | Q(rating=pr.rating, player_id__lt=pr.player_id)).count()
    return ahead + 1


def top_movers(days=TREND_DAYS, region='mi', limit=5, min_sets=elo.PROVISIONAL_SETS, end=None):
    """Net rating change over the `days` ending `end` (default today).

    Returns {'up': [...], 'down': [...]}, biggest first; each item
    {player_id, name, char_icon, delta, rating}. Only players with at least
    `min_sets` rated sets in total qualify, so a newcomer's first jumps from
    1500 don't crowd the list.
    """
    end = end or _today()
    deltas = _window_deltas(end - datetime.timedelta(days=days), end)
    if not deltas:
        return {'up': [], 'down': []}
    qs = (PlayerRating.objects.select_related('player', 'player__main_char')
          .filter(player_id__in=list(deltas), sets_played__gte=min_sets))
    region_id = _region_id(region)
    if region_id is not None:
        qs = qs.filter(player__region_code_id=region_id)
    items = []
    for pr in qs:
        d = round(deltas[pr.player_id], 1)
        if d == 0:
            continue
        char = pr.player.main_char
        items.append({'player_id': pr.player_id, 'name': pr.player.name or '',
                      'char_icon': (char.icon_path or '') if char else '',
                      'delta': d, 'rating': round(pr.rating, 1)})
    up = sorted((i for i in items if i['delta'] > 0), key=lambda i: -i['delta'])[:limit]
    down = sorted((i for i in items if i['delta'] < 0), key=lambda i: i['delta'])[:limit]
    return {'up': up, 'down': down}


def _scope_sets(qs, region='mi', season_id=None, year=None):
    """Filter SetRating rows: at least one player from the region, in the PR
    season, or in the calendar year."""
    region_id = _region_id(region)
    if region_id is not None:
        qs = qs.filter(Q(set__player1__region_code_id=region_id) | Q(set__player2__region_code_id=region_id))
    if season_id:
        qs = qs.filter(set__tournament__pr_season_id=season_id)
    if year:
        qs = qs.filter(date__gte=datetime.date(year, 1, 1), date__lte=datetime.date(year, 12, 31))
    return qs


def biggest_upsets(limit=10, region='mi', season_id=None, year=None):
    """Sets won by the player with the lowest pre-set chance of winning.

    With a region, at least one of the two players is from it. Each item:
    {set_id, date, tournament_id, tournament_name, round, winner_id,
    winner_name, loser_id, loser_name, winner_before, loser_before,
    winner_expected, winner_delta, score}.
    """
    qs = SetRating.objects.filter(Q(set__winner_id=F('set__player1_id')) | Q(set__winner_id=F('set__player2_id')))
    qs = _scope_sets(qs, region, season_id, year)
    qs = (qs.annotate(winner_expected=Case(
              When(set__winner_id=F('set__player1_id'), then=F('player1_expected')),
              default=1.0 - F('player1_expected'), output_field=FloatField()))
          .select_related('set', 'set__tournament', 'set__player1', 'set__player2')
          .order_by('winner_expected', '-date', 'set_id')[:limit])
    out = []
    for r in qs:
        s = r.set
        p1_won = s.winner_id == s.player1_id
        w, l = (s.player1, s.player2) if p1_won else (s.player2, s.player1)
        wb, wa = (r.player1_before, r.player1_after) if p1_won else (r.player2_before, r.player2_after)
        lb = r.player2_before if p1_won else r.player1_before
        ws, ls = (s.player1_score, s.player2_score) if p1_won else (s.player2_score, s.player1_score)
        out.append({
            'set_id': s.id, 'date': r.date, 'tournament_id': s.tournament_id,
            'tournament_name': s.tournament.name if s.tournament else '', 'round': s.location or '',
            'winner_id': w.id, 'winner_name': w.name or '', 'loser_id': l.id, 'loser_name': l.name or '',
            'winner_before': round(wb, 1), 'loser_before': round(lb, 1),
            'winner_expected': round(r.winner_expected, 3), 'winner_delta': round(wa - wb, 1),
            'score': f'{ws}-{ls}' if ws is not None and ls is not None and ws >= 0 and ls >= 0 else '',
        })
    return out


def biggest_event_gains(limit=10, region='mi', season_id=None, year=None, established_only=True):
    """Largest net rating gain by one player at one event.

    With `established_only` (the default) only sets played after a player's
    first elo.PROVISIONAL_SETS count: newcomers start at 1500 with a boosted
    K, so their first weeks would otherwise fill the list.

    One SQL query over both sides of every rated set (the ORM can't group a
    UNION or number rows per player), then two small lookups. With a region,
    only that region's players are listed. Each item: {player_id, name,
    tournament_id, tournament_name, date, gain, before, after, sets, wins,
    losses}.
    """
    region_id = _region_id(region)
    where, params = [], []
    if established_only:
        where.append('x.rn > %s')
        params.append(elo.PROVISIONAL_SETS)
    if region_id is not None:
        where.append('p.region_code = %s')
        params.append(region_id)
    if season_id:
        where.append('t.pr_season_id = %s')
        params.append(season_id)
    if year:
        where.append('x.dt >= %s AND x.dt <= %s')
        params += [datetime.date(year, 1, 1), datetime.date(year, 12, 31)]
    sql = f'''
        SELECT x.pid, x.tid, SUM(x.d) AS gain, COUNT(*) AS n, SUM(x.w) AS wins
        FROM (
            SELECT u.*, ROW_NUMBER() OVER (PARTITION BY u.pid ORDER BY u.dt, u.tid, u.sid) AS rn
            FROM (
                SELECT s.player1 AS pid, s.tournament_id AS tid, s.id AS sid, r.date AS dt,
                       r.player1_after - r.player1_before AS d,
                       CASE WHEN s.winner_id = s.player1 THEN 1 ELSE 0 END AS w
                FROM set_rating r JOIN "set" s ON s.id = r.set_id
                UNION ALL
                SELECT s.player2, s.tournament_id, s.id, r.date,
                       r.player2_after - r.player2_before,
                       CASE WHEN s.winner_id = s.player2 THEN 1 ELSE 0 END
                FROM set_rating r JOIN "set" s ON s.id = r.set_id
            ) u
        ) x
        JOIN player p ON p.id = x.pid
        JOIN tournament t ON t.id = x.tid
        {('WHERE ' + ' AND '.join(where)) if where else ''}
        GROUP BY x.pid, x.tid
        ORDER BY gain DESC, x.pid, x.tid
        LIMIT %s
    '''
    with connection.cursor() as cur:
        cur.execute(sql, params + [limit])
        rows = cur.fetchall()
    if not rows:
        return []
    names = dict(Player.objects.filter(id__in={r[0] for r in rows}).values_list('id', 'name'))
    tourns = {t.id: t for t in Tournament.objects.filter(id__in={r[1] for r in rows}).only('id', 'name', 'date')}
    # Each player's rating leaving the event: their last rated set there.
    lasts = {}
    for tid, p1, p2, a1, a2 in (SetRating.objects.filter(set__tournament_id__in=list(tourns))
                                .order_by('set_id')
                                .values_list('set__tournament_id', 'set__player1_id', 'set__player2_id',
                                             'player1_after', 'player2_after')):
        lasts[(p1, tid)] = a1
        lasts[(p2, tid)] = a2
    out = []
    for pid, tid, gain, n, wins in rows:
        t = tourns.get(tid)
        after = lasts.get((pid, tid))
        out.append({
            'player_id': pid, 'name': names.get(pid) or '', 'tournament_id': tid,
            'tournament_name': t.name if t else '', 'date': t.date if t else None,
            'gain': round(gain, 1), 'sets': n, 'wins': wins or 0, 'losses': n - (wins or 0),
            'before': round(after - gain, 1) if after is not None else None,
            'after': round(after, 1) if after is not None else None,
        })
    return out


def rating_distribution(region='mi', min_sets=elo.PROVISIONAL_SETS, active_days=DEFAULT_ACTIVE_DAYS, bin_size=100):
    """Histogram of current ratings on a board: [{lo, hi, count}], lowest
    first, with empty bins kept so the axis is continuous."""
    qs = PlayerRating.objects.filter(sets_played__gte=min_sets)
    region_id = _region_id(region)
    if region_id is not None:
        qs = qs.filter(player__region_code_id=region_id)
    if active_days:
        qs = qs.filter(last_set_date__gte=_today() - datetime.timedelta(days=active_days))
    ratings = list(qs.values_list('rating', flat=True))
    if not ratings:
        return []
    lo = int(min(ratings) // bin_size) * bin_size
    hi = int(max(ratings) // bin_size) * bin_size
    counts = dict.fromkeys(range(lo, hi + bin_size, bin_size), 0)
    for r in ratings:
        counts[int(r // bin_size) * bin_size] += 1
    return [{'lo': b, 'hi': b + bin_size, 'count': c} for b, c in sorted(counts.items())]


def pr_comparison_season():
    """The Michigan season to compare Elo with: the active one if it already
    has results, else the most recently ended season that has results."""
    return (PRSeason.objects.filter(region_code_id=MICHIGAN_REGION_CODE, end_date__isnull=False,
                                    prseasonresult__isnull=False)
            .distinct().order_by('-is_active', '-end_date').first())


def elo_vs_pr(season=None):
    """Elo order vs the published PR for one Michigan season.

    Ratings are read as of the season's end (or today, if it hasn't ended).
    Returns None without a season, else {'season', 'as_of', 'rows',
    'spearman', 'compared'}. Rows are in PR order (views._rank_sort_key):
    {player_id, name, pr_rank, elo_rank, rating, diff}. elo_rank is the place
    among this season's numbered players; HM and IM rows have no elo_rank and
    are left out of the correlation. spearman is 1.0 when the orders agree.
    """
    from .views import _rank_sort_key
    season = season or pr_comparison_season()
    if season is None:
        return None
    as_of = min(season.end_date, _today()) if season.end_date else _today()
    snap = cached_snapshots([as_of])[as_of]
    results = sorted(PRSeasonResult.objects.filter(pr_season=season).select_related('player'),
                     key=_rank_sort_key)
    numbered = [r for r in results if elo.parse_rank(r.rank) and r.player_id in snap]
    by_rating = sorted(numbered, key=lambda r: (-snap[r.player_id][0], r.player_id))
    elo_rank = {r.player_id: i for i, r in enumerate(by_rating, start=1)}
    rows = []
    for r in results:
        rating = snap.get(r.player_id, (None, 0))[0]
        er = elo_rank.get(r.player_id)
        pr = elo.parse_rank(r.rank)
        rows.append({
            'player_id': r.player_id, 'name': r.player.name or '', 'pr_rank': r.rank,
            'elo_rank': er, 'rating': round(rating, 1) if rating is not None else None,
            'diff': (pr - er) if (er and pr) else None,
        })
    pairs = [(elo.parse_rank(r.rank), elo_rank[r.player_id]) for r in numbered]
    rho = elo.spearman([a for a, _ in pairs], [b for _, b in pairs])
    return {'season': season, 'as_of': as_of, 'rows': rows, 'compared': len(pairs),
            'spearman': round(rho, 3) if rho is not None else None}


def h2h_prediction(p1_id, p2_id):
    """Both players' current ratings and each one's chance of winning a set
    against the other, or None if either player has no rating."""
    ratings = dict(PlayerRating.objects.filter(player_id__in=[p1_id, p2_id]).values_list('player_id', 'rating'))
    if p1_id not in ratings or p2_id not in ratings:
        return None
    p1_pct = round(elo.expected_score(ratings[p1_id], ratings[p2_id]) * 100)
    return {'p1_rating': round(ratings[p1_id]), 'p2_rating': round(ratings[p2_id]),
            'p1_pct': p1_pct, 'p2_pct': 100 - p1_pct}


def player_summary(player_id, series=None):
    """Header-tile numbers for one player, or None without a rating.
    Pass `series` (player_elo_series) if you already have it."""
    pr = PlayerRating.objects.select_related('player').filter(pk=player_id).first()
    if pr is None:
        return None
    series = player_elo_series(player_id) if series is None else series
    since = (_today() - datetime.timedelta(days=TREND_DAYS)).isoformat()
    events = list(player_elo_by_tournament(player_id, series).values())
    return {
        'rating': round(pr.rating), 'peak': round(pr.peak_rating), 'sets': pr.sets_played,
        'wins': pr.wins, 'losses': pr.losses, 'provisional': pr.sets_played < elo.PROVISIONAL_SETS,
        'trend': round(sum(x['delta'] for x in series if x['date'] > since), 1),
        'rank': player_board_rank(player_id, rating=pr),
        'spark': [e['after'] for e in events[-30:]],
        'last_set_date': pr.last_set_date, 'seed_source': pr.seed_source,
    }


# --- Event wins worth marking on charts ------------------------------------------

KEY_WINS = 10


def player_placements(player_id):
    """{tournament_id: placement} from tournament_results. The table is unmanaged
    (raw SQL only) and missing from the test database, so this returns {} there."""
    from django.db import connection
    try:
        with connection.cursor() as cur:
            cur.execute('SELECT tournament_id, placement FROM tournament_results WHERE player_id = %s', [player_id])
            return {t: p for t, p in cur.fetchall()}
    except Exception:
        return {}


def key_win_ids(by_tournament, placements, n=KEY_WINS):
    """The n event wins that were hardest to get: lowest chance of the run
    (every set's pre-set odds of the result that happened, multiplied).
    A long bracket through strong players scores lowest; a short local highest."""
    wins = [(t['run_odds'], tid) for tid, t in by_tournament.items() if placements.get(tid) == 1]
    wins.sort()
    return {tid for _, tid in wins[:n]}


def chart_events(player_id, series=None):
    """A player's per-event Elo history in the shape the Elo charts draw:
    [{tid, name, date, before, after, delta, sets, place, won, key, odds}], oldest first.
    `key` marks the KEY_WINS hardest event wins (see key_win_ids)."""
    series = player_elo_series(player_id) if series is None else series
    by_t = player_elo_by_tournament(player_id, series)
    places = player_placements(player_id)
    keys = key_win_ids(by_t, places)
    return [{'tid': tid, 'name': t['tournament_name'], 'date': t['date'], 'before': t['before'],
             'after': t['after'], 'delta': t['delta'], 'sets': t['sets'], 'place': places.get(tid),
             'won': places.get(tid) == 1, 'key': tid in keys, 'odds': round(t['run_odds'], 4)}
            for tid, t in by_t.items()]


def players_elo_window(player_ids, start, end):
    """Elo of several players across a date window (a PR season), per event.

    Returns {player_id: {'start': rating going in, 'events': [{date, name, after, delta}]}}.
    'start' is the rating after their last set before the window (or before their
    first set in it). Players with no rated sets in the window get events=[]."""
    from .models import SetRating
    ids = set(player_ids)
    out = {pid: {'start': None, 'events': []} for pid in ids}
    rows = (SetRating.objects
            .filter(Q(set__player1_id__in=ids) | Q(set__player2_id__in=ids), date__lte=end)
            .select_related('set', 'set__tournament')
            .order_by('date', 'set__tournament_id', 'set_id'))
    for r in rows.iterator():
        s = r.set
        for pid, before, after in ((s.player1_id, r.player1_before, r.player1_after),
                                   (s.player2_id, r.player2_before, r.player2_after)):
            if pid not in ids:
                continue
            o = out[pid]
            if r.date < start:
                o['start'] = after
                continue
            if o['start'] is None:
                o['start'] = before
            ev = o['events'][-1] if o['events'] else None
            if ev is None or ev['tid'] != s.tournament_id:
                ev = {'tid': s.tournament_id, 'name': s.tournament.name if s.tournament else '',
                      'date': r.date.isoformat(), 'before': round(before, 1), 'after': round(after, 1), 'delta': 0.0}
                o['events'].append(ev)
            ev['after'] = round(after, 1)
            ev['delta'] = round(ev['after'] - ev['before'], 1)
    for o in out.values():
        if o['start'] is not None:
            o['start'] = round(o['start'], 1)
    return out
