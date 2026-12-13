"""Elo rating engine for PR-eligible sets.

Why Elo (and not Glicko-2): the two needs that set this site apart are
tournament importance (majors count more than weeklies) and margin of victory
(3-0 counts more than 3-2). Both slot straight into Elo as multipliers on K,
which is exactly how World Football Elo handles match importance and goal
margin. Glicko-2 is built around rating periods with many games each, and has
no standard way to weight one event above another. Glicko's other strength,
moving fast on players we know little about, is covered here by a provisional
K boost for a player's first sets and by seeding from national rankings.

Every rating is rebuilt from scratch by replaying sets in date order, so the
result never depends on the order things were imported or edited. This module
holds the pure maths and has no database access, so it can be unit-tested and
tuned without Django. `recompute_ratings` at the bottom is the database side.
"""
import datetime
import math
import re
from dataclasses import dataclass, field

# --- Tunable constants -------------------------------------------------------
# All the knobs live here. After changing one, run `manage.py recompute_elo
# --report` to see how prediction accuracy and PR agreement move.

DEFAULT_RATING = 1500.0
# Rating gap at which the stronger player is expected to win ~91% (10:1) of sets.
ELO_SCALE = 400.0
# K for an established player in a small weekly. Tournament tier and margin
# scale it.
#
# The K, provisional and margin values were picked by backtest: replay all
# ~98k sets and score how well each set's pre-set rating predicted the winner,
# on sets from 2023 on (2021-22 is warm-up). See `recompute_elo --report`.
# Results at the time (log loss, lower is better; 0.693 = coin flip):
#   plain Elo, K=32, no boost or margin   0.470 all sets / 0.408 established
#   these settings                         0.447 / 0.383
# Tier weighting cost nothing between established players (0.3785 with tiers
# vs 0.3806 without), so weighting majors up is supported by the data.
BASE_K = 40.0
# New players get extra K for their first sets so a 1500 starting guess moves
# to their real level fast: K is multiplied by (1 + PROVISIONAL_BOOST) on their
# first set, falling evenly to 1x at set PROVISIONAL_SETS. Short and steep beat
# long and gentle in the backtest.
PROVISIONAL_SETS = 10
PROVISIONAL_BOOST = 4.0
# Seeded players already have a sensible starting rating, so they skip this many
# of their provisional sets.
SEEDED_PROVISIONAL_CREDIT = 5

# Margin of victory. dominance = (winner games - loser games) / winner games, so
# a 2-1 or 3-2 scores low and a 2-0 or 3-0 scores 1. The K multiplier runs from
# MARGIN_MIN (dominance 0) to MARGIN_MIN + MARGIN_SPAN (a clean sweep).
#   3-2: 0.83   2-1: 1.00   3-1: 1.17   2-0 / 3-0: 1.50
MARGIN_MIN = 0.5
MARGIN_SPAN = 1.0

# Opponent confidence. A set against someone we barely know (a visitor with a
# handful of sets here) says little about you, because their rating is still a
# guess. So your K is scaled by how established your opponent is: their set
# count over CONFIDENCE_SETS, never below CONFIDENCE_FLOOR, capped at 1. This
# is the part of Glicko's uncertainty idea that Elo lacks. 0 turns it off.
#
# Off because the backtest (2026-12) didn't support it. Every setting tried
# (CONFIDENCE_SETS 5-40, floor 0.1-0.5) predicted sets between established
# players slightly better (log loss 0.3815 -> ~0.377) but sets against thin
# opponents worse (0.3756 -> 0.39-0.46), and PR agreement barely moved (0.792
# -> 0.795 at best). It also lowered the players it was meant to help, because
# their many wins over newcomers shrink along with the losses. Regional seeding
# (below) fixes the cause instead: the visitor's rating being wrong. To try it
# again, CONFIDENCE_SETS = 5 with CONFIDENCE_FLOOR = 0.5 was the mildest cost.
CONFIDENCE_SETS = 0
CONFIDENCE_FLOOR = 0.5

# Seeds for players on an SSBMRank list: rating = A - B * ln(rank). Calibrated
# against where ranked players land in an unseeded run of our own data
# (`recompute_elo --calibrate-seeds`), so a seed means the same thing as an
# earned rating. Fitted 2026-12 on 422 list entries; median earned rating was
# about 2980 for ranks 1-10, 2775 for 11-25, 2575 for 26-50, 2430 for 51-100.
# The scale runs high because full major brackets bring in thousands of
# newcomers who start at 1500 and mostly lose. Re-run the calibration now and
# then (say, yearly) as the data grows.
SEED_INTERCEPT = 3215.0
SEED_SLOPE = 193.0
# A list published after a player's first set is only used if it ended within
# this many days of that set. Otherwise a player who joined as a newcomer and
# later made the list would be seeded as if they were already that good.
SEED_LOOKAHEAD_DAYS = 365

# Seeds for out-of-state players whose tag carries a regional PR rank, e.g.
# "Raymond (#6, Chicagoland 2025 Act 3)" or "Jada (Pittsburgh #2)". Same shape
# as the national seed, fitted separately (`--calibrate-seeds`). One curve for
# every region: a Chicagoland #6 and a Utah #6 get the same seed, because there
# are too few players per region to fit each one. Michigan ranks are never used
# (see build_seeds). An honorable mention counts as REGIONAL_HM_RANK.
REGIONAL_SEED_INTERCEPT = 2218.0
REGIONAL_SEED_SLOPE = 92.0
REGIONAL_HM_RANK = 15
# A dated annotation ("... 2025") is only used if the player's first set here
# was no more than this many years before that year, for the same reason as
# SEED_LOOKAHEAD_DAYS.
REGIONAL_LOOKBACK_YEARS = 3

# Postgres advisory lock keys (any fixed 64-bit numbers). RECOMPUTE_LOCK_ID is
# held while a rebuild runs; RECOMPUTE_QUEUE_LOCK_ID marks "a rebuild is
# waiting to start" so a burst of edits queues one rebuild, not one per edit.
RECOMPUTE_LOCK_ID = 7_356_001
RECOMPUTE_QUEUE_LOCK_ID = 7_356_002

# A player counts as established after this many rated sets (for reports and
# the admin filter; it does not change the maths).
ESTABLISHED_SETS = 20


# --- Pure maths --------------------------------------------------------------

def expected_score(rating_a, rating_b):
    """Chance that A beats B."""
    return 1.0 / (1.0 + 10.0 ** ((rating_b - rating_a) / ELO_SCALE))


def margin_multiplier(winner_games, loser_games):
    """K multiplier for how decisive the set was. Neutral (1.0) on odd scores."""
    if winner_games is None or loser_games is None:
        return 1.0
    # Best-of-1s and corrupt scores (loser >= winner, negatives) carry no margin.
    if winner_games < 2 or loser_games < 0 or loser_games >= winner_games:
        return 1.0
    dominance = (winner_games - loser_games) / winner_games
    return MARGIN_MIN + MARGIN_SPAN * dominance


def provisional_multiplier(sets_counted):
    """K multiplier for a player who has `sets_counted` sets behind them."""
    remaining = max(0, PROVISIONAL_SETS - sets_counted)
    return 1.0 + PROVISIONAL_BOOST * remaining / PROVISIONAL_SETS


def opponent_confidence(own_sets_counted, opp_sets_counted):
    """How much a result against this opponent should move your rating (0-1).

    Only damps a player who is more established than their opponent. A
    newcomer keeps full K even against another newcomer, otherwise new players
    meeting each other in major pools would take much longer to find their level.
    """
    if CONFIDENCE_SETS <= 0 or own_sets_counted <= opp_sets_counted:
        return 1.0
    return min(1.0, max(CONFIDENCE_FLOOR, opp_sets_counted / CONFIDENCE_SETS))


def seed_from_rank(rank):
    """Starting rating for a player at this SSBMRank position."""
    return SEED_INTERCEPT - SEED_SLOPE * math.log(max(1, rank))


def seed_from_regional_rank(rank):
    """Starting rating for a player at this regional PR position."""
    return REGIONAL_SEED_INTERCEPT - REGIONAL_SEED_SLOPE * math.log(max(1, rank))


# Trailing regional notes in a tag. Three hand-typed shapes appear:
#   "(#9, Indiana Jan-Apr 2025)"   "(#6 Cincinnati, Summer 2024)"   "(Chicago #5)"
# A stray extra ")" and a second rank inside the note ("New England / #6 Conn")
# are tolerated; the first rank is used.
_REGIONAL_NOTES = (
    re.compile(r'\(\s*#\s*(?P<rank>\d+|HM)\s*,?\s*(?P<region>[^()]+?)\s*\)+\s*$', re.I),
    re.compile(r'\(\s*(?P<region>[^()#]+?)\s+#\s*(?P<rank>\d+|HM)\s*\)+\s*$', re.I),
)
# National lists have their own seed; Michigan ranks are deliberately unused.
_NOT_REGIONAL = re.compile(r'ssbm|michigan|\bMI\b', re.I)
_YEAR = re.compile(r'\b(20\d\d)\b')


def parse_regional_note(tag):
    """'Raymond (#6, Chicagoland 2025 Act 3)' -> (6, 'Chicagoland 2025 Act 3', 2025).

    Returns None for tags without a regional rank, and for national and
    Michigan notes. An honorable mention comes back as REGIONAL_HM_RANK.
    """
    for pattern in _REGIONAL_NOTES:
        m = pattern.search(tag or '')
        if m:
            region = m.group('region').strip(' ,/')
            if not region or _NOT_REGIONAL.search(region):
                return None
            rank = m.group('rank')
            rank = REGIONAL_HM_RANK if rank.upper() == 'HM' else int(rank)
            year = _YEAR.search(region)
            return rank, region, int(year.group(1)) if year else None
    return None


def regional_note_applies(first_set_date, year):
    """Use a dated note only if the player hadn't been around long before it."""
    return year is None or first_set_date.year >= year - REGIONAL_LOOKBACK_YEARS


_LEADING_INT = re.compile(r'^\s*=?\s*(\d+)')


def parse_rank(rank):
    """'12' or '=12' -> 12. 'HM', 'IM' and blanks -> None."""
    m = _LEADING_INT.match(str(rank or ''))
    return int(m.group(1)) if m else None


def auto_tier(entrant_count, tiers):
    """The tier with the highest min_entrants that this event reaches.

    `tiers` is any iterable of objects with `min_entrants`. Tiers whose
    min_entrants is None are assigned by hand only and never picked here.
    Returns None if no automatic tier fits.
    """
    count = entrant_count or 0
    best = None
    for tier in tiers:
        if tier.min_entrants is None:
            continue
        if tier.min_entrants <= count and (best is None or tier.min_entrants > best.min_entrants):
            best = tier
    return best


def tournament_k_multiplier(entrant_count, assigned_tier, k_override, tiers):
    """Precedence: the tournament's own multiplier, then its assigned tier,
    then the tier its entrant count falls into, then 1.0."""
    if k_override is not None:
        return float(k_override)
    tier = assigned_tier or auto_tier(entrant_count, tiers)
    return float(tier.k_multiplier) if tier else 1.0


@dataclass
class Seed:
    rating: float
    source: str
    provisional_credit: int = SEEDED_PROVISIONAL_CREDIT


@dataclass
class PlayerState:
    rating: float
    seed: Seed = None
    sets: int = 0
    wins: int = 0
    losses: int = 0
    peak: float = None
    first_date: datetime.date = None
    last_date: datetime.date = None

    def k_sets(self):
        """Set count used for the provisional boost (seeds skip some sets)."""
        credit = self.seed.provisional_credit if self.seed else 0
        return self.sets + credit


@dataclass
class SetInput:
    set_id: int
    date: datetime.date
    player1: int
    player2: int
    winner: int
    score1: int
    score2: int
    tournament_k: float = 1.0


@dataclass
class SetOutcome:
    set_id: int
    p1_before: float
    p2_before: float
    p1_after: float
    p2_after: float
    p1_expected: float
    tournament_k: float
    margin_k: float


@dataclass
class Engine:
    """Replays sets one at a time. Feed sets in chronological order."""
    seeds: dict = field(default_factory=dict)
    players: dict = field(default_factory=dict)

    def state(self, player_id):
        st = self.players.get(player_id)
        if st is None:
            seed = self.seeds.get(player_id)
            st = PlayerState(rating=seed.rating if seed else DEFAULT_RATING, seed=seed)
            self.players[player_id] = st
        return st

    def play(self, s):
        """Apply one set. Returns a SetOutcome, or None if the set can't be rated.

        A tournament multiplier of 0 means staff excluded the event, so its sets
        are skipped entirely (they don't count toward sets played either).
        """
        if s.player1 is None or s.player2 is None or s.player1 == s.player2:
            return None
        if s.tournament_k <= 0:
            return None
        if s.winner == s.player1:
            p1_won, w_games, l_games = True, s.score1, s.score2
        elif s.winner == s.player2:
            p1_won, w_games, l_games = False, s.score2, s.score1
        else:
            return None

        a, b = self.state(s.player1), self.state(s.player2)
        e1 = expected_score(a.rating, b.rating)
        margin = margin_multiplier(w_games, l_games)
        k_a = (BASE_K * s.tournament_k * margin * provisional_multiplier(a.k_sets())
               * opponent_confidence(a.k_sets(), b.k_sets()))
        k_b = (BASE_K * s.tournament_k * margin * provisional_multiplier(b.k_sets())
               * opponent_confidence(b.k_sets(), a.k_sets()))
        result1 = 1.0 if p1_won else 0.0
        a_before, b_before = a.rating, b.rating
        a.rating += k_a * (result1 - e1)
        b.rating += k_b * ((1.0 - result1) - (1.0 - e1))

        for st, won in ((a, p1_won), (b, not p1_won)):
            st.sets += 1
            if won:
                st.wins += 1
            else:
                st.losses += 1
            # Peak counts ratings reached after a set, not the starting seed.
            st.peak = st.rating if st.peak is None else max(st.peak, st.rating)
            st.first_date = st.first_date or s.date
            st.last_date = s.date

        return SetOutcome(s.set_id, a_before, b_before, a.rating, b.rating, e1, s.tournament_k, margin)


def choose_seed_rank(first_set_date, list_entries):
    """Pick which national list position seeds a player.

    `list_entries` is [(list_end_date, rank_int, list_name)]. Uses the newest
    list that ended on or before the player's first set. If there is none, falls
    back to the earliest later list that ended within SEED_LOOKAHEAD_DAYS.
    Returns (rank, list_name) or None.
    """
    dated = sorted((e for e in list_entries if e[0] and e[1]), key=lambda e: e[0])
    if not dated:
        return None
    before = [e for e in dated if e[0] <= first_set_date]
    if before:
        end, rank, name = before[-1]
        return rank, name
    end, rank, name = dated[0]
    if (end - first_set_date).days <= SEED_LOOKAHEAD_DAYS:
        return rank, name
    return None


# --- Database side ------------------------------------------------------------

def rated_sets_queryset():
    """The sets the rating uses: PR-eligible, two distinct players, a dated tournament.

    Ordered by tournament date, then tournament, then set id. start.gg set ids
    within an event roughly follow bracket order, which is the best ordering the
    data offers (no per-set timestamps are stored).
    """
    from main.models import Set
    return (Set.objects
            .filter(pr_eligible=True, player1__isnull=False, player2__isnull=False,
                    tournament__isnull=False, tournament__date__isnull=False)
            .order_by('tournament__date', 'tournament_id', 'id'))


def tournament_multipliers():
    """{tournament_id: effective K multiplier} for every tournament."""
    from main.models import EloTier, Tournament
    tiers = list(EloTier.objects.all())
    by_pk = {t.pk: t for t in tiers}
    out = {}
    for tid, entrants, tier_id, k_override in Tournament.objects.values_list(
            'id', 'entrant_count', 'elo_tier_id', 'elo_k_multiplier').iterator():
        out[tid] = tournament_k_multiplier(entrants, by_pk.get(tier_id), k_override, tiers)
    return out


def regional_seed_candidates(first_set_dates):
    """{player_id: (rank, region)} for players whose tag carries a usable regional rank."""
    from main.models import Player

    out = {}
    for pid, name in Player.objects.filter(name__contains='#').values_list('id', 'name'):
        first = first_set_dates.get(pid)
        note = parse_regional_note(name)
        if first is None or note is None:
            continue
        rank, region, year = note
        if regional_note_applies(first, year):
            out[pid] = (rank, region)
    return out


def build_seeds(first_set_dates):
    """{player_id: Seed}. Later sources win: regional tag, SSBMRank list, manual.

    Michigan PR history is deliberately not used as a seed: we have dense data
    on Michigan players, and seeding from the panel's ranking would bake their
    opinion into a rating meant to be evidence for them. It is used to check the
    rating instead (see `pr_agreement`).
    """
    from main.models import EloSeedOverride, NATIONAL_REGION_CODE, RankingListEntry

    seeds = {}
    for pid, (rank, region) in regional_seed_candidates(first_set_dates).items():
        seeds[pid] = Seed(seed_from_regional_rank(rank), f'Regional: {region} #{rank}')

    lists_by_player = {}
    rows = (RankingListEntry.objects
            .filter(pr_season__region_code=NATIONAL_REGION_CODE, player__isnull=False)
            .values_list('player_id', 'rank', 'pr_season__end_date', 'pr_season__name'))
    for player_id, rank, end, name in rows:
        r = parse_rank(rank)
        if r:
            lists_by_player.setdefault(player_id, []).append((end, r, name))
    for player_id, entries in lists_by_player.items():
        first = first_set_dates.get(player_id)
        if first is None:
            continue
        chosen = choose_seed_rank(first, entries)
        if chosen:
            rank, name = chosen
            seeds[player_id] = Seed(seed_from_rank(rank), f'{name} #{rank}')

    for player_id, rating, note in EloSeedOverride.objects.values_list('player_id', 'rating', 'note'):
        seeds[player_id] = Seed(float(rating), f'Manual: {note}' if note else 'Manual')
    return seeds


def _set_inputs(multipliers):
    for sid, date, p1, p2, w, s1, s2, tid in rated_sets_queryset().values_list(
            'id', 'tournament__date', 'player1_id', 'player2_id', 'winner_id',
            'player1_score', 'player2_score', 'tournament_id').iterator(chunk_size=5000):
        yield SetInput(sid, date, p1, p2, w, s1, s2, multipliers.get(tid, 1.0))


def first_set_dates():
    """{player_id: date of their first rated set}."""
    from django.db.models import Min
    out = {}
    qs = rated_sets_queryset().order_by()
    for col in ('player1_id', 'player2_id'):
        for pid, d in qs.values(col).annotate(d=Min('tournament__date')).values_list(col, 'd'):
            if pid is not None and (pid not in out or d < out[pid]):
                out[pid] = d
    return out


def run_engine(seeds=None, on_outcome=None):
    """Replay every rated set. Returns (engine, stats).

    `on_outcome(set_input, outcome, engine)` is called after each rated set, for
    writing history or collecting backtest numbers.
    """
    if seeds is None:
        seeds = build_seeds(first_set_dates())
    engine = Engine(seeds=seeds)
    multipliers = tournament_multipliers()
    stats = {'rated': 0, 'skipped': 0}
    for s in _set_inputs(multipliers):
        outcome = engine.play(s)
        if outcome is None:
            stats['skipped'] += 1
            continue
        stats['rated'] += 1
        if on_outcome:
            on_outcome(s, outcome, engine)
    return engine, stats


def recompute_log_path():
    import os
    import tempfile
    return os.path.join(tempfile.gettempdir(), 'recompute_elo.log')


def start_background_recompute():
    """Run `recompute_elo --queued` as its own process and return at once.

    A rebuild takes several seconds, too close to gunicorn's request timeout to
    run inside a request. --queued makes overlapping starts collapse: at most
    one rebuild runs and at most one waits, and the waiting one picks up every
    change committed before it starts.
    """
    import os
    import subprocess
    import sys
    from django.conf import settings

    if os.name == 'nt':
        kwargs = {'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP}
    else:
        kwargs = {'start_new_session': True}
    with open(recompute_log_path(), 'a') as log:
        subprocess.Popen([sys.executable, os.path.join(settings.BASE_DIR, 'manage.py'), 'recompute_elo', '--queued'],
                         cwd=settings.BASE_DIR, stdout=log, stderr=subprocess.STDOUT,
                         stdin=subprocess.DEVNULL, **kwargs)


def request_recompute():
    """Ask for a rebuild once the current transaction commits.

    Call this after any change that affects ratings: a merge, a set or
    tournament made PR-eligible or not, a tier or seed edit. Several calls in
    one transaction (say, a page of list edits in admin) start one rebuild.
    Off when settings.ELO_AUTO_RECOMPUTE is False (the test settings).
    """
    from django.conf import settings
    from django.db import transaction

    if not getattr(settings, 'ELO_AUTO_RECOMPUTE', True):
        return
    conn = transaction.get_connection()
    # Already queued in this transaction? Django drops the queue on rollback,
    # so a rolled-back request can't block later ones.
    if any(getattr(entry[1], 'elo_recompute', False) for entry in conn.run_on_commit):
        return

    def fire():
        start_background_recompute()
    fire.elo_recompute = True

    transaction.on_commit(fire)


def recompute_ratings(batch_size=2000):
    """Rebuild PlayerRating and SetRating from scratch in one transaction.

    History rows are written in batches as the replay goes, so memory stays flat
    no matter how many sets there are. Readers see the old ratings until commit.
    """
    from django.db import connection, transaction
    from django.utils import timezone
    from main.models import PlayerRating, SetRating

    with transaction.atomic():
        if connection.vendor == 'postgresql':
            # Two overlapping rebuilds (cron plus the admin button) would fight
            # over the same rows. This lock makes the second wait for the first,
            # and is released at commit.
            with connection.cursor() as cur:
                cur.execute('SELECT pg_advisory_xact_lock(%s)', [RECOMPUTE_LOCK_ID])
        SetRating.objects.all().delete()
        PlayerRating.objects.all().delete()
        batch = []

        def collect(s, o, _engine):
            batch.append(SetRating(
                set_id=o.set_id, date=s.date,
                player1_before=o.p1_before, player1_after=o.p1_after,
                player2_before=o.p2_before, player2_after=o.p2_after,
                player1_expected=o.p1_expected,
                tournament_k=o.tournament_k, margin_k=o.margin_k))
            if len(batch) >= batch_size:
                SetRating.objects.bulk_create(batch)
                batch.clear()

        engine, stats = run_engine(on_outcome=collect)
        if batch:
            SetRating.objects.bulk_create(batch)

        now = timezone.now()
        rows = []
        for pid, st in engine.players.items():
            if not st.sets:
                continue
            rows.append(PlayerRating(
                player_id=pid, rating=st.rating, peak_rating=st.peak,
                sets_played=st.sets, wins=st.wins, losses=st.losses,
                seed_rating=st.seed.rating if st.seed else None,
                seed_source=st.seed.source if st.seed else '',
                first_set_date=st.first_date, last_set_date=st.last_date,
                updated_at=now))
        PlayerRating.objects.bulk_create(rows, batch_size=batch_size)
    stats['players'] = len(engine.players)
    stats['seeded'] = sum(1 for st in engine.players.values() if st.seed)
    return stats


# --- Evaluation ---------------------------------------------------------------

class Backtest:
    """Scores each set's pre-set prediction. Pass `.observe` as on_outcome.

    Log loss is the main number (lower is better; always guessing 50% scores
    0.693). Accuracy is the share of sets the higher-rated player won. "Both
    established" restricts to sets where each player already had
    ESTABLISHED_SETS rated sets, which is the fairest test of the system.
    """

    def __init__(self, since=None):
        self.since = since
        self.buckets = {'all': [0, 0.0, 0], 'established': [0, 0.0, 0]}

    def observe(self, s, o, engine):
        if self.since and s.date < self.since:
            return
        p1_won = s.winner == s.player1
        p = min(max(o.p1_expected, 1e-6), 1 - 1e-6)
        loss = -math.log(p if p1_won else 1 - p)
        correct = (p > 0.5) == p1_won if p != 0.5 else False
        names = ['all']
        # engine state is already post-set, so "had N sets before" means > N now.
        if (engine.players[s.player1].sets > ESTABLISHED_SETS
                and engine.players[s.player2].sets > ESTABLISHED_SETS):
            names.append('established')
        for name in names:
            b = self.buckets[name]
            b[0] += 1
            b[1] += loss
            b[2] += int(correct)

    def summary(self):
        out = {}
        for name, (n, loss, correct) in self.buckets.items():
            if n:
                out[name] = {'sets': n, 'log_loss': loss / n, 'accuracy': correct / n}
        return out


def spearman(xs, ys):
    """Spearman rank correlation (average ranks for ties). None if under 3 pairs."""
    n = len(xs)
    if n < 3:
        return None

    def ranks(vals):
        order = sorted(range(n), key=lambda i: vals[i])
        r = [0.0] * n
        i = 0
        while i < n:
            j = i
            while j + 1 < n and vals[order[j + 1]] == vals[order[i]]:
                j += 1
            avg = (i + j) / 2.0
            for k in range(i, j + 1):
                r[order[k]] = avg
            i = j + 1
        return r

    rx, ry = ranks(xs), ranks(ys)
    mx, my = sum(rx) / n, sum(ry) / n
    cov = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    vx = sum((a - mx) ** 2 for a in rx)
    vy = sum((b - my) ** 2 for b in ry)
    if vx == 0 or vy == 0:
        return None
    return cov / math.sqrt(vx * vy)


def snapshot_ratings(dates, seeds=None):
    """{date: {player_id: (rating, sets_played)}} as of the end of each date.

    Replays the sets once (well under a second), so it works before anything is
    written and doesn't depend on the SetRating table being current.
    """
    pending = sorted(set(d for d in dates if d))
    snaps = {}

    def take(upto, engine):
        while pending and pending[0] < upto:
            snaps[pending.pop(0)] = {pid: (st.rating, st.sets) for pid, st in engine.players.items()}

    engine = Engine(seeds=build_seeds(first_set_dates()) if seeds is None else seeds)
    multipliers = tournament_multipliers()
    for s in _set_inputs(multipliers):
        # Snapshot every date before this set's date. A set played on the
        # snapshot date itself counts toward that snapshot.
        take(s.date, engine)
        engine.play(s)
    # Everything still pending (including date.max, meaning "now") gets the
    # final ratings.
    final = {pid: (st.rating, st.sets) for pid, st in engine.players.items()}
    for d in pending:
        snaps[d] = final
    return snaps


def calibrate_seeds(min_sets=ESTABLISHED_SETS):
    """Fit rating = A - B * ln(rank) from an unseeded run.

    For every SSBMRank entry, look at where that player's earned rating stood
    when the list ended, keeping only players with at least `min_sets` rated
    sets by then. A least-squares fit over those pairs gives seed values that
    mean the same thing as ratings earned in our data. Returns
    (A, B, pairs, buckets) where buckets summarises median rating by rank band.
    """
    from main.models import NATIONAL_REGION_CODE, RankingListEntry

    entries = []
    for pid, rank, end in (RankingListEntry.objects
                           .filter(pr_season__region_code=NATIONAL_REGION_CODE, player__isnull=False)
                           .values_list('player_id', 'rank', 'pr_season__end_date')):
        r = parse_rank(rank)
        if r and end:
            entries.append((pid, r, end))
    snaps = snapshot_ratings([e[2] for e in entries], seeds={})
    pairs = []
    for pid, r, end in entries:
        rating, sets = snaps.get(end, {}).get(pid, (None, 0))
        if rating is not None and sets >= min_sets:
            pairs.append((r, rating))
    return _fit_log_rank(pairs, (('1-10', 1, 10), ('11-25', 11, 25), ('26-50', 26, 50), ('51-100', 51, 100)))


def _fit_log_rank(pairs, bands):
    """Least-squares fit of rating = A - B * ln(rank). Returns (A, B, pairs, buckets)."""
    if len(pairs) < 3 or len({r for r, _ in pairs}) < 2:
        return None, None, pairs, {}
    xs = [math.log(r) for r, _ in pairs]
    ys = [y for _, y in pairs]
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sum((x - mx) ** 2 for x in xs)
    intercept = my - slope * mx
    buckets = {}
    for label, lo, hi in bands:
        vals = sorted(y for r, y in pairs if lo <= r <= hi)
        if vals:
            buckets[label] = (len(vals), vals[len(vals) // 2])
    return intercept, -slope, pairs, buckets


def calibrate_regional_seeds(min_sets=ESTABLISHED_SETS):
    """Fit the regional seed curve the same way as the national one.

    For each player with a regional rank in their tag, take their earned rating
    (unseeded run) at the end of the annotated year, or now if the note has no
    year, keeping players with at least `min_sets` rated sets by then.
    """
    from main.models import Player

    entries = []
    for pid, name in Player.objects.filter(name__contains='#').values_list('id', 'name'):
        note = parse_regional_note(name)
        if note:
            rank, _region, year = note
            entries.append((pid, rank, datetime.date(year, 12, 31) if year else datetime.date.max))
    snaps = snapshot_ratings([e[2] for e in entries], seeds={})
    pairs = []
    for pid, rank, when in entries:
        rating, sets = snaps.get(when, {}).get(pid, (None, 0))
        if rating is not None and sets >= min_sets:
            pairs.append((rank, rating))
    return _fit_log_rank(pairs, (('1-3', 1, 3), ('4-6', 4, 6), ('7-10', 7, 10), ('11+', 11, 99)))


def pr_agreement(seeds=None):
    """How well Elo order matches each Michigan PR, at the end of its season.

    Returns [(season_name, players_compared, spearman)], where spearman is
    flipped so 1.0 means the Elo order matches the PR order exactly. Only
    numbered ranks are compared (HM and IM have no order).
    """
    from main.models import MICHIGAN_REGION_CODE, PRSeason, PRSeasonResult

    seasons = list(PRSeason.objects.filter(region_code=MICHIGAN_REGION_CODE, end_date__isnull=False)
                   .order_by('end_date'))
    snaps = snapshot_ratings([s.end_date for s in seasons], seeds=seeds)
    out = []
    for season in seasons:
        snap = snaps.get(season.end_date, {})
        ranks, ratings = [], []
        for pid, rank in PRSeasonResult.objects.filter(pr_season=season).values_list('player_id', 'rank'):
            r = parse_rank(rank)
            if r and pid in snap:
                ranks.append(r)
                ratings.append(snap[pid][0])
        rho = spearman(ranks, ratings)
        out.append((season.name, len(ranks), -rho if rho is not None else None))
    return out
