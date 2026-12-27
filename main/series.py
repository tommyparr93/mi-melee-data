"""Tournament series: grouping weeklies and other recurring events.

How grouping works (see group_tournament_series):

1. Name stem. Each tournament name is cut down to the part that stays the same
   from week to week: "MEAT #161 - A Hint of Timer Destruction" -> "meat",
   "Victory Road Spring 2023 #7" -> "victory road". Numbering, years, season
   words, subtitles after " - " or ":", sponsor parts and punctuation go.
   Stems must match exactly, so "Galactic Moonwalkers" stays apart from
   "Moonwalkers".
2. Place. A stem used in two different areas (more than AREA_KM apart) is two
   series. Within a series, the share of events within VENUE_KM of the usual
   venue raises or lowers confidence.
3. Cadence. The usual gap between events gives the kind (weekly, biweekly,
   monthly, annual major) and the most common weekday.

Related stems at the same venue ("Fairlane Fight Night" and "Fairlane", or
"Harby Fights" and "Harbour Fights") are not merged automatically; they are
listed as possible merges for staff to decide.

Ownership rules (FEATURES.md, "Tournament series"):
- Tournaments with series_source='manual' are never changed here.
- Confirmed and hidden series are never edited here; they only gain clear new
  members (unassigned tournaments whose cluster already sits in that series).
- Only 'suggested' series are created, updated or deleted automatically.
"""
import datetime
import math
import re
import statistics
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from django.db import DatabaseError, connection, transaction
from django.utils.text import slugify

VENUE_KM = 1.0      # same venue
AREA_KM = 40.0      # same area; further apart means a different series
MIN_CLUSTER = 3     # fewer events than this is not suggested as a series
DATE_TOLERANCE = 3  # days an event can move and still count as "on schedule"

SEASON_WORDS = {'spring', 'summer', 'fall', 'autumn', 'winter'}
TRAILING_FILLER = SEASON_WORDS | {'vol', 'volume', 'edition', 'season', 'ep', 'episode', 'week', 'no', 'part'}
NUMBER_WORDS = {'vol', 'volume', 'ep', 'episode', 'week', 'wk', 'no', 'part', 'season', 'chapter'}
_ROMAN = re.compile(r'^(?:l|xl|l?x{1,3})?(?:ix|iv|v?i{0,3})$')
_NUMBERING = re.compile(r'^\$?\d[\d.,/\-]*(?:st|nd|rd|th)?[!?.,]*$', re.IGNORECASE)
_SEASON_EPISODE = re.compile(r'^s\d+(?:e\d+)?$')
# Where the constant part of a name ends: subtitles, brackets, "#12", sponsors.
_CUT = re.compile(
    r'\s[-–—|~]\s|\s[-–—]$|[:;(\[{|#]'
    r'|\s(?:feat\.?|ft\.?|featuring|presented\s+by|pres\.|sponsored\s+by|powered\s+by|hosted\s+by|w/)\s',
    re.IGNORECASE)
WEEKDAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']


# --- Names -------------------------------------------------------------------------

def _token_norm(token):
    return re.sub(r'[^\w]', '', token.lower().replace('_', ''))


def _is_roman(norm):
    return bool(norm) and bool(_ROMAN.match(norm))


def _stem_tokens(name):
    """The constant part of a name as a list of original tokens."""
    text = unicodedata.normalize('NFKC', name or '')
    text = text.replace('’', "'").replace('‘', "'").replace('`', "'").strip()
    parts = _CUT.split(text)
    head = parts[0]
    if not any(_token_norm(t) for t in head.split()):
        head = ' '.join(p for p in parts if p)  # name starts with "#1" or similar
    tokens = head.split()
    kept = []
    for index, token in enumerate(tokens):
        norm = _token_norm(token)
        numbering = bool(_NUMBERING.match(token.lstrip("'"))) or bool(_SEASON_EPISODE.match(norm))
        if norm in NUMBER_WORDS and index + 1 < len(tokens) and _NUMBERING.match(tokens[index + 1]):
            numbering = True
        if numbering:
            if any(_token_norm(t) for t in kept):
                break
            continue  # a leading number, like "2GG": drop it and keep going
        kept.append(token)

    def real(tokens_):
        return [t for t in tokens_ if _token_norm(t)]

    while len(real(kept)) > 1:
        last = _token_norm(kept[-1])
        if not last or last in TRAILING_FILLER or _is_roman(last):
            kept.pop()
        else:
            break
    if len(real(kept)) > 1 and _token_norm(kept[0]) == 'the':
        kept = kept[1:]
    return kept


def name_stem(name):
    """Normalised series key for a tournament name.

    >>> name_stem('Victory Road Spring 2023 #7')
    'victory road'
    >>> name_stem('Galactic Moonwalkers #1: Beta Test')
    'galactic moonwalkers'
    """
    stem = ' '.join(n for n in (_token_norm(t) for t in _stem_tokens(name)) if n)
    if not stem:
        stem = ' '.join(n for n in (_token_norm(t) for t in (name or '').split()) if n)
    return stem


def display_stem(name):
    """Like name_stem but keeping the original capitalisation, for series names."""
    text = ' '.join(_stem_tokens(name)).strip(" -:,.!'")
    return text or (name or '').strip()


# --- Places and dates --------------------------------------------------------------

def distance_km(a, b):
    """Great-circle distance between two (lat, lng) points."""
    lat1, lng1 = map(math.radians, a)
    lat2, lng2 = map(math.radians, b)
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
    return 6371.0 * 2 * math.asin(min(1.0, math.sqrt(h)))


def _point(t):
    if t.lat is None or t.lng is None:
        return None
    return (t.lat, t.lng)


def _split_by_area(members):
    """Split one stem's tournaments into groups that are within AREA_KM of each other."""
    groups = []  # each: {'points': [...], 'members': [...], 'cities': Counter}
    unplaced = []
    for t in sorted(members, key=lambda t: (t.date or datetime.date.min, t.id)):
        point = _point(t)
        if point is None:
            unplaced.append(t)
            continue
        for group in groups:
            if distance_km(point, group['centre']) <= AREA_KM:
                group['members'].append(t)
                group['cities'][(t.city or '').lower()] += 1
                break
        else:
            groups.append({'centre': point, 'members': [t], 'cities': Counter([(t.city or '').lower()])})
    for t in unplaced:
        city = (t.city or '').lower()
        match = [g for g in groups if city and g['cities'][city]]
        target = max(match or groups, key=lambda g: len(g['members']), default=None)
        if target is None:
            target = {'centre': None, 'members': [], 'cities': Counter()}
            groups.append(target)
        target['members'].append(t)
        target['cities'][city] += 1
    return [g['members'] for g in groups]


def usual_venue(members):
    """(venue_name, city, point, share of events within VENUE_KM of that point)."""
    points = [p for p in (_point(t) for t in members) if p]
    best, best_near = None, -1
    for candidate in set(points):
        near = sum(1 for p in points if distance_km(candidate, p) <= VENUE_KM)
        if near > best_near:
            best, best_near = candidate, near
    venue_names = Counter(t.venue_name for t in members if t.venue_name)
    cities = Counter(t.city for t in members if t.city)
    share = (best_near / len(points)) if points else None
    return (venue_names.most_common(1)[0][0] if venue_names else '',
            cities.most_common(1)[0][0] if cities else '',
            best, share)


@dataclass
class Cadence:
    kind: str
    weekday: int = None        # 0 = Monday
    weekday_share: float = 0.0
    median_gap: float = None
    regularity: float = 0.0    # share of gaps close to the median gap


def infer_cadence(dates, entrant_counts=()):
    dates = sorted(set(d for d in dates if d))
    if not dates:
        return Cadence('other')
    # The usual weekday is taken from recent events, since weeklies move nights.
    recent = dates[-12:]
    weekdays = Counter(d.weekday() for d in recent)
    weekday, count = weekdays.most_common(1)[0]
    share = count / len(recent)
    if len(dates) < 3:
        return Cadence('other', weekday if share >= 0.6 else None, share)
    gaps = [(b - a).days for a, b in zip(dates, dates[1:])]
    median = statistics.median(gaps)
    regular = sum(1 for g in gaps if abs(g - median) <= max(DATE_TOLERANCE, median * 0.3)) / len(gaps)
    counts = [c for c in entrant_counts if c]
    average = (sum(counts) / len(counts)) if counts else 0
    if median <= 9:
        kind = 'weekly'
    elif median <= 20:
        kind = 'biweekly'
    elif median <= 45:
        kind = 'monthly'
    elif median >= 250 and average >= 40:
        kind = 'major'
    elif median <= 200:
        kind = 'circuit'
    else:
        kind = 'other'
    return Cadence(kind, weekday if share >= 0.6 else None, share, median, regular)


STEP_DAYS = {'weekly': 7, 'biweekly': 14}


def find_gaps(dates, kind, today=None, tolerance=DATE_TOLERANCE, break_after=4):
    """Expected dates with no event, for weekly and biweekly series.

    Returns a list of {'after', 'before', 'missed': [dates], 'is_break'}. A run
    of more than `break_after` missed dates is a break (summer, winter) rather
    than a skipped week. With `today`, a missed date after the last event counts
    too (then 'before' is None).
    """
    step = STEP_DAYS.get(kind)
    dates = sorted(set(d for d in dates if d))
    if not step or not dates:
        return []
    gaps = []

    def missed_between(start, end):
        out, k = [], 1
        while start + datetime.timedelta(days=step * k) < end - datetime.timedelta(days=tolerance):
            out.append(start + datetime.timedelta(days=step * k))
            k += 1
        return out

    for a, b in zip(dates, dates[1:]):
        if (b - a).days > step + tolerance:
            missed = missed_between(a, b)
            if missed:
                gaps.append({'after': a, 'before': b, 'missed': missed, 'is_break': len(missed) > break_after})
    if today and (today - dates[-1]).days > step + tolerance:
        missed = missed_between(dates[-1], today + datetime.timedelta(days=tolerance + 1))
        missed = [d for d in missed if d <= today - datetime.timedelta(days=tolerance)]
        if missed:
            gaps.append({'after': dates[-1], 'before': None, 'missed': missed, 'is_break': len(missed) > break_after})
    return gaps


def activity_window(kind):
    """Days without an event after which a series counts as dormant."""
    return {'weekly': 45, 'biweekly': 60, 'monthly': 120}.get(kind, 400)


def is_active_series(kind, last_date, today=None):
    if not last_date:
        return False
    today = today or datetime.date.today()
    return (today - last_date).days <= activity_window(kind)


# --- Clusters ----------------------------------------------------------------------

@dataclass
class Cluster:
    stem: str
    members: list
    name: str = ''
    cadence: Cadence = None
    venue_name: str = ''
    city: str = ''
    point: tuple = None
    venue_share: float = None
    confidence: float = 0.0
    notes: list = field(default_factory=list)

    @property
    def label(self):
        return confidence_label(self.confidence)


def confidence_label(score):
    if score >= 0.75:
        return 'high'
    if score >= 0.5:
        return 'medium'
    return 'low'


def score_cluster(members, cadence, venue_share):
    """0..1 from size, venue consistency, schedule regularity and numbering."""
    size = min(1.0, len(members) / 12)
    venue = 0.5 if venue_share is None else venue_share
    regular = cadence.regularity if cadence.kind in ('weekly', 'biweekly', 'monthly') else cadence.regularity * 0.8
    if cadence.weekday is not None:
        regular = max(regular, cadence.weekday_share)
    numbered = sum(1 for t in members if re.search(r'#\s*\d|\b\d+\b|\b[ivxl]+\b', t.name or '', re.I)) / len(members)
    return round(0.25 * size + 0.25 * venue + 0.25 * regular + 0.25 * numbered, 2)


def describe_members(members):
    """Cluster-like summary (cadence, venue, confidence) for any list of tournaments."""
    cadence = infer_cadence([t.date for t in members], [t.entrant_count for t in members])
    venue_name, city, point, share = usual_venue(members)
    cluster = Cluster(stem='', members=members, cadence=cadence, venue_name=venue_name, city=city,
                      point=point, venue_share=share)
    cluster.confidence = score_cluster(members, cadence, share) if members else 0.0
    return cluster


def build_clusters(tournaments, min_size=MIN_CLUSTER):
    """Group tournaments into candidate series. Pure: no database writes."""
    by_stem = defaultdict(list)
    for t in tournaments:
        by_stem[name_stem(t.name)].append(t)
    clusters = []
    for stem, members in by_stem.items():
        groups = sorted(_split_by_area(members), key=len, reverse=True)
        big = [g for g in groups if len(g) >= min_size]
        if len(big) <= 1 and groups:
            # One real place: stray events elsewhere (a one-off at another venue) stay in it.
            big = [[t for g in groups for t in g]]
        for group in big:
            if len(group) < min_size:
                continue
            cluster = describe_members(group)
            cluster.stem = stem
            names = Counter(display_stem(t.name) for t in group)
            # Prefer a capitalised spelling when spellings differ only by case.
            name = max(names.items(), key=lambda kv: (kv[1], kv[0] != kv[0].lower()))[0]
            if len(big) > 1 and cluster.city:
                name = f'{name} ({cluster.city})'
                cluster.notes.append('same name is used in another area')
            elif len(groups) > 1:
                cluster.notes.append(f'{len(group) - len(groups[0])} event(s) more than {AREA_KM:g} km away')
            cluster.name = name
            if cluster.venue_share is not None and cluster.venue_share < 0.6:
                cluster.notes.append(f'only {cluster.venue_share:.0%} at the usual venue')
            if cluster.cadence.kind == 'other':
                cluster.notes.append('no clear schedule')
            clusters.append(cluster)
    clusters.sort(key=lambda c: (-len(c.members), c.name.lower()))
    return clusters


def possible_merges(clusters):
    """Pairs of clusters that may be one series: related stems at the same venue.

    Related = one stem starts with the other ("fairlane fight night"/"fairlane")
    or the stems are near-identical spellings ("harby fights"/"harbour fights").
    """
    import difflib
    pairs = []
    for i, a in enumerate(clusters):
        for b in clusters[i + 1:]:
            if a.stem == b.stem:
                continue
            short, long_ = sorted((a.stem, b.stem), key=len)
            related = long_.startswith(short + ' ') or long_.endswith(' ' + short)
            similar = difflib.SequenceMatcher(None, a.stem, b.stem).ratio() >= 0.8
            if not (related or similar):
                continue
            near = (a.point and b.point and distance_km(a.point, b.point) <= 5) or \
                   (not (a.point and b.point) and a.city and a.city == b.city)
            if near:
                pairs.append((a, b, 'similar names' if similar and not related else 'one name contains the other'))
    return pairs


# --- Writing to the database -------------------------------------------------------

def unique_slug(name, exclude_id=None):
    from .models import TournamentSeries
    base = slugify(name)[:150] or 'series'
    slug, n = base, 2
    qs = TournamentSeries.objects.all()
    if exclude_id:
        qs = qs.exclude(id=exclude_id)
    while qs.filter(slug=slug).exists():
        slug = f'{base}-{n}'
        n += 1
    return slug


def scoped_tournaments(region=7):
    from .models import Tournament
    qs = Tournament.objects.exclude(online=True).exclude(date=None)
    if region:
        qs = qs.filter(region_code_id=region)
    return list(qs.select_related('series').only(
        'id', 'name', 'date', 'city', 'lat', 'lng', 'venue_name', 'entrant_count',
        'series', 'series_source', 'region_code_id', 'slug',
        'series__id', 'series__status', 'series__name', 'series__details_confirmed'))


def _can_move(t):
    """May the grouping command put this tournament in a different series?"""
    if t.series_source == 'manual':
        return False
    return t.series_id is None or t.series.status == 'suggested'


@dataclass
class ApplyReport:
    created: list = field(default_factory=list)
    updated: list = field(default_factory=list)
    extended: list = field(default_factory=list)   # confirmed/hidden series that gained members
    deleted: list = field(default_factory=list)
    assigned: int = 0
    cleared: int = 0


def apply_clusters(clusters, dry_run=False, region=7):
    """Make the database match the clusters, within the ownership rules. Idempotent."""
    from .models import Tournament, TournamentSeries
    report = ApplyReport()
    wanted = {}  # tournament id -> series id (only for tournaments we may move)
    touched_suggested = set()

    with transaction.atomic():
        for cluster in clusters:
            movable = [t for t in cluster.members if t.series_source != 'manual']
            if not movable:
                continue
            holders = Counter(t.series_id for t in movable if t.series_id)
            target = None
            if holders:
                series_id = holders.most_common(1)[0][0]
                target = next(t.series for t in movable if t.series_id == series_id)
            if target is None or target.id in touched_suggested:
                if dry_run:
                    report.created.append((cluster, None))
                    report.assigned += sum(1 for t in movable if _can_move(t))
                    continue
                target = TournamentSeries.objects.create(
                    name=cluster.name[:150], slug=unique_slug(cluster.name), status='suggested',
                    kind=cluster.cadence.kind, usual_weekday=cluster.cadence.weekday,
                    venue_name=(cluster.venue_name or '')[:255], city=(cluster.city or '')[:100],
                    region_code_id=region or None,
                    is_active=is_active_series(cluster.cadence.kind, max(t.date for t in cluster.members)))
                report.created.append((cluster, target))
                touched_suggested.add(target.id)
                for t in movable:
                    if _can_move(t):
                        wanted[t.id] = target.id
                continue

            if target.status == 'suggested':
                touched_suggested.add(target.id)
                changes = dict(kind=cluster.cadence.kind, usual_weekday=cluster.cadence.weekday,
                               venue_name=(cluster.venue_name or '')[:255], city=(cluster.city or '')[:100],
                               is_active=is_active_series(cluster.cadence.kind, max(t.date for t in cluster.members)))
                if target.details_confirmed:
                    changes = {}  # a person saved the real details; never replace them with guesses
                if any(getattr(target, k) != v for k, v in changes.items()):
                    if not dry_run:
                        TournamentSeries.objects.filter(id=target.id).update(**changes)
                    report.updated.append((cluster, target))
                for t in movable:
                    if _can_move(t):
                        wanted[t.id] = target.id
            else:
                # Confirmed or hidden: only add unassigned tournaments, never edit the series.
                added = [t for t in movable if t.series_id is None]
                for t in added:
                    wanted[t.id] = target.id
                if added:
                    report.extended.append((cluster, target, len(added)))

        if dry_run:
            report.assigned += sum(1 for c in clusters for t in c.members
                                  if t.id in wanted and t.series_id != wanted[t.id])
            return report

        # Assign, and clear suggested-series members that no longer belong anywhere.
        by_target = defaultdict(list)
        for tid, sid in wanted.items():
            by_target[sid].append(tid)
        for sid, ids in by_target.items():
            report.assigned += Tournament.objects.filter(id__in=ids).exclude(series_id=sid).exclude(
                series_source='manual').update(series_id=sid, series_source='auto')
        stale = Tournament.objects.filter(series__status='suggested', series_source='auto').exclude(id__in=wanted)
        if region:
            stale = stale.filter(region_code_id=region)
        report.cleared = stale.update(series=None, series_source='')
        empty = TournamentSeries.objects.filter(status='suggested', tournaments__isnull=True)
        report.deleted = list(empty.values_list('name', flat=True))
        empty.delete()
    return report


def rebuild_suggestions():
    """Drop every suggested series (their auto members become unassigned)."""
    from .models import Tournament, TournamentSeries
    with transaction.atomic():
        Tournament.objects.filter(series__status='suggested').exclude(series_source='manual').update(
            series=None, series_source='')
        return TournamentSeries.objects.filter(status='suggested').delete()[0]


# --- New imports -------------------------------------------------------------------

def match_series(tournament):
    """The confirmed series a new tournament clearly belongs to, or None.

    1. A series whose match_pattern (regex, case-insensitive) matches the name.
    2. Otherwise a series with a member of the same name stem at the same venue
       (within VENUE_KM), or in the same city when coordinates are missing.
    Ambiguous matches (more than one series) return None.
    """
    from .models import Tournament, TournamentSeries
    name = tournament.name or ''
    by_pattern = []
    for series in TournamentSeries.objects.filter(status='confirmed').exclude(match_pattern=''):
        try:
            if re.search(series.match_pattern, name, re.IGNORECASE):
                by_pattern.append(series)
        except re.error:
            continue
    if len(by_pattern) == 1:
        return by_pattern[0]
    if len(by_pattern) > 1:
        return None

    stem = name_stem(name)
    point = _point(tournament)
    city = (tournament.city or '').lower()
    candidates = set()
    rows = Tournament.objects.filter(series__status='confirmed').exclude(id=tournament.id).values_list(
        'series_id', 'name', 'lat', 'lng', 'city')
    for series_id, member_name, lat, lng, member_city in rows:
        if series_id in candidates or name_stem(member_name) != stem:
            continue
        if point and lat is not None and lng is not None:
            if distance_km(point, (lat, lng)) <= VENUE_KM:
                candidates.add(series_id)
        elif city and (member_city or '').lower() == city:
            candidates.add(series_id)
    if len(candidates) == 1:
        return TournamentSeries.objects.get(id=candidates.pop())
    return None


def assign_series_for_tournament(tournament):
    """Put a newly imported tournament in its confirmed series. Returns the series or None."""
    from .models import Tournament
    if tournament.series_id or tournament.series_source == 'manual' or tournament.online:
        return None
    series = match_series(tournament)
    if series:
        Tournament.objects.filter(id=tournament.id, series=None).exclude(series_source='manual').update(
            series=series, series_source='auto')
        tournament.series, tournament.series_source = series, 'auto'
    return series


# --- Reads for pages ---------------------------------------------------------------

def _raw_rows(sql, params):
    """Read-only raw SQL on tournament_results. Returns [] if the table is missing (tests)."""
    try:
        with transaction.atomic(), connection.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()
    except DatabaseError:
        return []


def _in_clause(ids):
    return ','.join(['%s'] * len(ids))


def winners_for(tournament_ids):
    """{tournament_id: [(player_id, name), ...]} from placement 1."""
    ids = list(tournament_ids)
    if not ids:
        return {}
    rows = _raw_rows(
        'SELECT r.tournament_id, r.player_id, p.name FROM tournament_results r '
        'JOIN player p ON p.id = r.player_id '
        f'WHERE r.placement = 1 AND r.tournament_id IN ({_in_clause(ids)}) ORDER BY p.name', ids)
    out = defaultdict(list)
    for tid, pid, name in rows:
        out[tid].append((pid, name))
    return out


def attendance_leaders(tournament_ids, limit=10):
    ids = list(tournament_ids)
    if not ids:
        return []
    return _raw_rows(
        'SELECT r.player_id, p.name, COUNT(DISTINCT r.tournament_id) AS n FROM tournament_results r '
        'JOIN player p ON p.id = r.player_id '
        f'WHERE r.tournament_id IN ({_in_clause(ids)}) GROUP BY r.player_id, p.name '
        'ORDER BY n DESC, p.name LIMIT %s', ids + [limit])


def win_leaders(tournament_ids, limit=10):
    ids = list(tournament_ids)
    if not ids:
        return []
    return _raw_rows(
        'SELECT r.player_id, p.name, COUNT(DISTINCT r.tournament_id) AS n FROM tournament_results r '
        'JOIN player p ON p.id = r.player_id '
        f'WHERE r.placement = 1 AND r.tournament_id IN ({_in_clause(ids)}) GROUP BY r.player_id, p.name '
        'ORDER BY n DESC, p.name LIMIT %s', ids + [limit])


def set_records(tournament_ids, min_sets=10, limit=10):
    """Best set win rates across the series, DQs excluded."""
    from .models import Player, Set
    wins, losses = Counter(), Counter()
    rows = Set.objects.filter(tournament_id__in=list(tournament_ids)).values_list(
        'player1_id', 'player2_id', 'player1_score', 'player2_score', 'winner_id')
    for p1, p2, s1, s2, winner in rows.iterator(chunk_size=5000):
        if winner is None or s1 == -1 or s2 == -1 or p1 is None or p2 is None:
            continue
        loser = p2 if winner == p1 else p1
        wins[winner] += 1
        losses[loser] += 1
    qualified = [(pid, wins[pid], losses[pid]) for pid in set(wins) | set(losses)
                 if wins[pid] + losses[pid] >= min_sets]
    qualified.sort(key=lambda r: (-(r[1] / (r[1] + r[2])), -(r[1] + r[2])))
    top = qualified[:limit]
    names = dict(Player.objects.filter(id__in=[r[0] for r in top]).values_list('id', 'name'))
    return [{'id': pid, 'name': names.get(pid, ''), 'wins': w, 'losses': l,
             'rate': round(100 * w / (w + l))} for pid, w, l in top]


def sparkline_points(values, width=120, height=28, pad=2):
    """SVG polyline points for a small trend line (None values are skipped)."""
    values = [v or 0 for v in values]
    if len(values) < 2:
        return ''
    lo, hi = min(values), max(values)
    span = (hi - lo) or 1
    step = (width - 2 * pad) / (len(values) - 1)
    return ' '.join(f'{pad + i * step:.1f},{height - pad - (v - lo) / span * (height - 2 * pad):.1f}'
                    for i, v in enumerate(values))
