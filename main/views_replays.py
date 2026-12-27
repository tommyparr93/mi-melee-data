"""Public replay pages: the embedded viewer, watch pages, the replay browser and
the player page's Replays tab.

Every view here is behind the `replays_public` switch (404 when it is off).
Unpublished replay sets are visible to staff only.

How the pieces fit:
- /replays/viewer/ serves the Slippi Lab build (static/vendor/slippilab/) as an
  iframe page. It is a view, not a plain static file, so it can send
  X-Frame-Options SAMEORIGIN (Django's default is DENY), follow the switch, and
  tell the viewer where the animation zips live.
- The viewer downloads /replays/file/<game>.slp (a gzipped .slp sent with
  Content-Encoding: gzip, so the browser inflates it) and the character
  animations from /replay-assets/zips/<name>.zip.
- The watch page talks to the iframe through postMessage; see
  static/js/replays/watch.js and frontend/slippilab/src/embed/bridge.ts.
"""
import gzip
import json
import logging
import os
import re
import zipfile
from collections import Counter, defaultdict
from urllib.parse import quote

from django.conf import settings
from django.contrib.staticfiles import finders
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import (
    FileResponse, Http404, HttpResponse, HttpResponseNotModified, StreamingHttpResponse,
)
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_GET

from .models import Character, Player, ReplayGame, ReplayPlayerGame, ReplaySet, Tournament
from .replays.constants import (
    CHARACTERS, FIRST_FRAME, LEGAL_STAGES, SHORT_CHARACTER_NAMES, STAGE_SHORT, character_name, stage_name,
)
from .site_settings import feature_enabled, feature_required, use_quota

log = logging.getLogger(__name__)

MICHIGAN_REGION_CODE = 7
BROWSER_PAGE_SIZE = 20
PLAYER_TAB_PAGE_SIZE = 20

# Animation zips the viewer may ask for (one per character, Slippi Lab's names).
ZIP_NAMES = frozenset((
    'captainFalcon', 'donkeyKong', 'fox', 'mrGameAndWatch', 'kirby', 'bowser', 'link', 'luigi', 'mario',
    'marth', 'mewtwo', 'ness', 'peach', 'pikachu', 'iceClimbers', 'jigglypuff', 'samus', 'yoshi', 'zelda',
    'sheik', 'falco', 'youngLink', 'doctorMario', 'roy', 'pichu', 'ganondorf',
))

ROUND_WORDS = {'W': 'Winners', 'L': 'Losers'}


# --- small helpers -------------------------------------------------------------

def visible_replay_sets(user):
    """ReplaySets this user may see: published ones, or all of them for staff."""
    qs = ReplaySet.objects.all()
    if not (user and user.is_authenticated and user.is_staff):
        qs = qs.filter(is_published=True)
    return qs


# slippi-js: playableFrameCount = lastFrame + 39, so lastFrame = count - 39.
PLAYABLE_FRAME_OFFSET = -39


def clock(frame):
    """Game time m:ss for a slippi-js frame number (the timer starts at frame 0)."""
    try:
        seconds = max(int(frame), 0) // 60
    except (TypeError, ValueError):
        return ''
    return f'{seconds // 60}:{seconds % 60:02d}'


def round_label(code):
    """'WSF' -> 'Winners Semi-Final', 'LR4' -> 'Losers Round 4', 'GF' -> 'Grand Final'."""
    code = (code or '').upper()
    if code in ('GF', 'GFR'):
        return 'Grand Final' + (' Reset' if code == 'GFR' else '')
    m = re.fullmatch(r'([WL])(QF|SF|F|R(\d+))', code)
    if not m:
        return code
    side = ROUND_WORDS[m[1]]
    if m[3]:
        return f'{side} Round {m[3]}'
    return f"{side} {({'QF': 'Quarter-Final', 'SF': 'Semi-Final', 'F': 'Final'})[m[2]]}"


def character_icons():
    """External character id -> icon path, in one query."""
    by_name = dict(Character.objects.exclude(icon_path__isnull=True).exclude(icon_path='')
                   .values_list('name', 'icon_path'))
    return {cid: by_name.get(name, '') for cid, name in CHARACTERS.items()}


def _char(cid, icons):
    return {'id': cid, 'name': character_name(cid), 'icon': icons.get(cid, '')}


def _chars_from_text(text):
    """'Fox, Marth' (from the replay file name) -> external ids."""
    ids = []
    for part in re.split(r'[,/&+]', text or ''):
        cid = SHORT_CHARACTER_NAMES.get(part.strip())
        if cid is not None and cid not in ids:
            ids.append(cid)
    return ids


def _num(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _norm_tag(tag):
    return re.sub(r'[\W_]', '', (tag or '').split('|')[-1]).casefold()


# --- stats ---------------------------------------------------------------------

# (key, label, format). Ratios are recomputed from totals for the "all games" column.
STAT_ROWS = (
    ('kills', 'Kills', 'int'),
    ('damage_dealt', 'Damage dealt', 'int'),
    ('openings_per_kill', 'Openings / kill', 'float'),
    ('damage_per_opening', 'Damage / opening', 'float'),
    ('neutral_wins', 'Neutral wins', 'int'),
    ('counter_hits', 'Counter hits', 'int'),
    ('trades', 'Trades', 'int'),
    ('conversions', 'Conversions', 'int'),
    ('l_cancel_pct', 'L-cancel %', 'pct'),
    ('inputs_per_minute', 'Inputs / min', 'int'),
    ('avg_kill_percent', 'Avg kill %', 'int'),
    ('stocks_remaining', 'Stocks left', 'int'),
)


def _pg_values(pg):
    """One ReplayPlayerGame as a dict of the STAT_ROWS values (None when unknown)."""
    if pg is None:
        return {}
    ok, bad = _num(pg.l_cancel_success), _num(pg.l_cancel_fail)
    values = {key: _num(getattr(pg, key, None)) for key, _, _ in STAT_ROWS if key != 'l_cancel_pct'}
    values['l_cancel_pct'] = 100.0 * ok / (ok + bad) if ok is not None and bad is not None and ok + bad else None
    return values


def _aggregate(pgs, durations):
    """Set totals for one side. pgs and durations are parallel lists (pg may be None)."""
    rows = [(pg, d) for pg, d in zip(pgs, durations) if pg is not None]
    if not rows:
        return {}

    def total(attr):
        vals = [_num(getattr(pg, attr)) for pg, _ in rows]
        vals = [v for v in vals if v is not None]
        return sum(vals) if vals else None

    def mean(attr, weight=None):
        pairs = [(_num(getattr(pg, attr)), w) for pg, w in ((pg, weight(pg, d) if weight else 1) for pg, d in rows)]
        pairs = [(v, w or 0) for v, w in pairs if v is not None]
        wsum = sum(w for _, w in pairs)
        if not pairs:
            return None
        if not wsum:
            return sum(v for v, _ in pairs) / len(pairs)
        return sum(v * w for v, w in pairs) / wsum

    out = {key: total(key) for key in ('kills', 'damage_dealt', 'neutral_wins', 'counter_hits', 'trades',
                                        'conversions')}
    kills, conversions, damage = out['kills'], out['conversions'], out['damage_dealt']
    # slippi-js: openings per kill = conversions / kills; damage per opening = damage / conversions.
    out['openings_per_kill'] = (conversions / kills if conversions is not None and kills
                                else mean('openings_per_kill'))
    out['damage_per_opening'] = (damage / conversions if damage is not None and conversions
                                 else mean('damage_per_opening'))
    ok, bad = total('l_cancel_success'), total('l_cancel_fail')
    out['l_cancel_pct'] = 100.0 * ok / (ok + bad) if ok is not None and bad is not None and ok + bad else None
    out['inputs_per_minute'] = mean('inputs_per_minute', lambda pg, d: d or 1)
    out['avg_kill_percent'] = mean('avg_kill_percent', lambda pg, d: pg.kills or 0)
    out['stocks_remaining'] = None
    return out


def _fmt(value, kind):
    if value is None:
        return '—'
    if kind == 'pct':
        return f'{value:.0f}%'
    if kind == 'float':
        return f'{value:.1f}'
    return f'{value:.0f}'


def _stat_table(left, right):
    rows = []
    for key, label, kind in STAT_ROWS:
        a, b = left.get(key), right.get(key)
        if a is None and b is None:
            continue
        # Lower is better for openings per kill; higher for everything else.
        better = None
        if a is not None and b is not None and a != b and key != 'stocks_remaining':
            better = ('left' if a < b else 'right') if key == 'openings_per_kill' else ('left' if a > b else 'right')
        rows.append({'label': label, 'left': _fmt(a, kind), 'right': _fmt(b, kind), 'better': better})
    return rows


# --- building the watch page -------------------------------------------------------

def _sides_for_game(rs, pgs):
    """(left, right) ReplayPlayerGame for one game; left is ReplaySet.player1's side."""
    pgs = sorted(pgs, key=lambda pg: pg.port)
    left = right = None
    for pg in pgs:
        if rs.player1_id and pg.player_id == rs.player1_id and left is None:
            left = pg
        elif rs.player2_id and pg.player_id == rs.player2_id and right is None:
            right = pg
    rest = [pg for pg in pgs if pg is not left and pg is not right]
    if left is None and rest:
        p1 = _norm_tag(rs.p1_tag)
        match = next((pg for pg in rest if p1 and _norm_tag(pg.tag) and p1.startswith(_norm_tag(pg.tag))), None)
        left = match or rest[0]
        rest.remove(left)
    if right is None and rest:
        right = rest[0]
    return left, right


def _highlights(raw, port_side):
    """Clean the stored highlight list; tolerate missing or odd keys."""
    out = []
    for h in raw if isinstance(raw, list) else []:
        if not isinstance(h, dict):
            continue
        try:
            start = int(h.get('start_frame'))
        except (TypeError, ValueError):
            continue
        try:
            end = int(h.get('end_frame'))
        except (TypeError, ValueError):
            end = start
        kind = str(h.get('type') or 'highlight')[:20]
        damage = _num(h.get('damage'))
        out.append({
            'type': kind,
            'label': str(h.get('label') or kind.title())[:80],
            'port': h.get('port'),
            'side': port_side.get(h.get('port'), ''),
            'start': start,
            'end': max(end, start),
            # Start a little before the action, like Slippi Lab does.
            'seek': max(start - 30, FIRST_FRAME),
            'time': clock(start),
            'damage': round(damage) if damage is not None else None,
            'kill': bool(h.get('kill')) or kind == 'kill',
        })
    out.sort(key=lambda h: h['start'])
    return out


def _side_player(player, tag):
    return {'player': player, 'name': player.name if player else (tag or 'Unknown')}


def _watch_context(request, rs):
    icons = character_icons()
    games = list(rs.games.all().order_by('game_number').prefetch_related('players'))
    linked = rs.set

    left_chars, right_chars, game_rows = [], [], []
    left_pgs, right_pgs, durations = [], [], []
    wins = [0, 0]
    for g in games:
        left, right = _sides_for_game(rs, list(g.players.all()))
        port_side = {}
        if left is not None:
            port_side[left.port] = 'left'
            if left.character_id is not None and left.character_id not in left_chars:
                left_chars.append(left.character_id)
        if right is not None:
            port_side[right.port] = 'right'
            if right.character_id is not None and right.character_id not in right_chars:
                right_chars.append(right.character_id)
        winner = None
        if left is not None and left.won:
            winner = 'left'
        elif right is not None and right.won:
            winner = 'right'
        elif g.winner_port is not None:
            winner = port_side.get(g.winner_port)
        if winner:
            wins[0 if winner == 'left' else 1] += 1
        stats = g.stats if isinstance(g.stats, dict) else {}
        # The backend stores slippi-js last_frame in stats, and duration_frames is
        # slippi-js playableFrameCount = last_frame + 39 (counted from frame -39).
        last_frame = _num(stats.get('last_frame'))
        if last_frame is None:
            last_frame = _num(stats.get('lastFrame'))
        if last_frame is None and g.duration_frames:
            last_frame = g.duration_frames + PLAYABLE_FRAME_OFFSET
        last_frame = int(last_frame) if last_frame is not None else None
        game_rows.append({
            'number': g.game_number,
            'id': g.id,
            'stage': stage_name(g.stage_id) if g.stage_id is not None else 'Unknown stage',
            'stage_short': STAGE_SHORT.get(g.stage_id) or (stage_name(g.stage_id) if g.stage_id is not None else '?'),
            'stage_drawn': g.stage_id in LEGAL_STAGES,
            'duration': clock(last_frame) if last_frame is not None else '',
            'winner': winner,
            'left': {'char': _char(left.character_id, icons) if left and left.character_id is not None else None},
            'right': {'char': _char(right.character_id, icons) if right and right.character_id is not None else None},
            'stats': _stat_table(_pg_values(left), _pg_values(right)),
            'highlights': _highlights(g.highlights, port_side),
            'url': reverse('replay_file', args=[g.id]),
            'download_url': reverse('replay_download_game', args=[g.id]),
            'last_frame': last_frame,
        })
        left_pgs.append(left)
        right_pgs.append(right)
        durations.append(g.duration_frames)

    if not left_chars:
        left_chars = _chars_from_text(rs.p1_chars)
    if not right_chars:
        right_chars = _chars_from_text(rs.p2_chars)

    # Score: what the ingest stored, else the Set's (oriented to our sides), else counted wins.
    score = None
    if rs.p1_score is not None and rs.p2_score is not None:
        score = (rs.p1_score, rs.p2_score)
    elif linked and linked.player1_score is not None and linked.player2_score is not None:
        score = (linked.player1_score, linked.player2_score)
        if rs.player1_id and linked.player2_id == rs.player1_id:
            score = score[::-1]
    elif games:
        score = tuple(wins)

    total_table = _stat_table(_aggregate(left_pgs, durations), _aggregate(right_pgs, durations)) if games else []

    try:
        start_game = int(request.GET.get('g', 1))
    except ValueError:
        start_game = 1
    numbers = [g['number'] for g in game_rows]
    if start_game not in numbers:
        start_game = numbers[0] if numbers else 1

    tournament = rs.tournament
    round_text = (linked.location if linked and linked.location else '') or round_label(rs.round_code)
    viewer_url = reverse('replay_viewer') + '?embed=1&controls=0'
    can_download = rs.is_published and feature_enabled('replay_downloads', request.user)
    client = {
        'startGame': start_game,
        'games': [{
            'number': g['number'], 'url': g['url'], 'stage': g['stage'], 'stageDrawn': g['stage_drawn'],
            'lastFrame': g['last_frame'], 'downloadUrl': g['download_url'] if can_download else '',
            'highlights': [{k: h[k] for k in ('seek', 'start', 'end', 'type', 'label', 'time', 'side')}
                           for h in g['highlights']],
        } for g in game_rows],
    }
    return {
        'rs': rs,
        'linked_set': linked,
        'tournament': tournament,
        'left': {**_side_player(rs.player1, rs.p1_tag), 'chars': [_char(c, icons) for c in left_chars]},
        'right': {**_side_player(rs.player2, rs.p2_tag), 'chars': [_char(c, icons) for c in right_chars]},
        'score': score,
        'round_text': round_text,
        'bracket': rs.bracket,
        'is_side_bracket': rs.set_id is None,
        'startgg_url': f'https://www.start.gg/tournament/{tournament.slug}' if tournament and tournament.slug else '',
        'games': game_rows,
        'total_stats': total_table,
        'start_game': start_game,
        'viewer_url': viewer_url,
        'client': client,
        'download_set_url': reverse('replay_download_set', args=[rs.id]) if rs.is_published else '',
    }


def _render_watch(request, rs):
    context = _watch_context(request, rs)
    return render(request, 'main/replays/watch.html', context)


def _watch_queryset(request):
    return visible_replay_sets(request.user).select_related('tournament', 'set', 'player1', 'player2')


@require_GET
@feature_required('replays_public')
def replay_set_watch(request, set_id):
    """Watch page for a bracket Set that has a replay."""
    rs = get_object_or_404(_watch_queryset(request), set_id=set_id)
    return _render_watch(request, rs)


@require_GET
@feature_required('replays_public')
def replay_rs_watch(request, pk):
    """Watch page by ReplaySet id, for side-bracket or unmatched sets."""
    rs = get_object_or_404(_watch_queryset(request), pk=pk)
    if rs.set_id:
        url = reverse('replay_set_watch', args=[rs.set_id])
        query = request.GET.urlencode()
        return redirect(f'{url}?{query}' if query else url)
    return _render_watch(request, rs)


def watch_url(rs):
    if rs.set_id:
        return reverse('replay_set_watch', args=[rs.set_id])
    return reverse('replay_rs_watch', args=[rs.pk])


# --- files -----------------------------------------------------------------------

def _safe_join(root, relative):
    """Absolute path of relative inside root, or None if it would leave root."""
    if not relative or os.path.isabs(relative) or '\x00' in relative:
        return None
    root_real = os.path.realpath(root)
    full = os.path.realpath(os.path.join(root, relative))
    if not full.startswith(root_real + os.sep):
        return None
    return full


@require_GET
@feature_required('replays_public')
def replay_file(request, game_id):
    """One game's .slp, sent as stored (gzipped) with Content-Encoding: gzip.

    Published sets only, unless the user is staff. The browser inflates the body
    itself, so the viewer sees a plain .slp.

    Production option: set REPLAY_X_ACCEL_PREFIX (e.g. '/_protected_replays/') to
    hand the bytes to nginx after the permission check:

        location /_protected_replays/ {
            internal;
            alias /path/to/REPLAY_ROOT/;
            gzip off;                          # already gzipped
            types { } default_type application/octet-stream;
            add_header Content-Encoding gzip;  # nginx drops the upstream one
            add_header Cache-Control "public, max-age=86400";
        }
    """
    game = get_object_or_404(ReplayGame.objects.select_related('replay_set'), pk=game_id)
    is_staff = request.user.is_authenticated and request.user.is_staff
    if not game.replay_set.is_published and not is_staff:
        raise Http404
    root = getattr(settings, 'REPLAY_ROOT', os.path.join(settings.BASE_DIR, 'media', 'replays'))
    full = _safe_join(root, game.file_path)
    if full is None or not os.path.isfile(full):
        raise Http404

    etag = f'"{game.sha256}"' if game.sha256 else None
    # private: watching may need a login, so shared caches must not keep a copy.
    cache_control = 'private, max-age=86400' if game.replay_set.is_published else 'private, no-store'
    if etag and request.headers.get('If-None-Match') == etag:
        response = HttpResponseNotModified()
        response['ETag'] = etag
        response['Cache-Control'] = cache_control
        return response

    # Daily limit: one use per game file served. Anonymous visitors only get here
    # when watching is public, and are not counted. Staff are exempt.
    if request.user.is_authenticated:
        allowed, _ = use_quota(request.user, 'replay_games')
        if not allowed:
            return _quota_response('watch')

    accel = getattr(settings, 'REPLAY_X_ACCEL_PREFIX', '')
    if accel:
        response = HttpResponse(content_type='application/octet-stream')
        response['X-Accel-Redirect'] = accel.rstrip('/') + '/' + game.file_path.lstrip('/')
    else:
        response = FileResponse(open(full, 'rb'), content_type='application/octet-stream')
        response['Content-Length'] = str(os.path.getsize(full))
    response['Content-Encoding'] = 'gzip'
    response['Content-Disposition'] = f'inline; filename="game-{game.id}.slp"'
    response['Cache-Control'] = cache_control
    if etag:
        response['ETag'] = etag
    return response


def _quota_response(kind):
    """429 with a plain-text message (the watch page shows it as is)."""
    if kind == 'watch':
        text = ("You've reached today's limit for watching replays. "
                "It resets tomorrow; thanks for understanding.")
    else:
        text = ("You've reached today's download limit. "
                "It resets tomorrow; thanks for understanding.")
    response = HttpResponse(text, status=429, content_type='text/plain; charset=utf-8')
    response['Cache-Control'] = 'no-store'
    return response


# --- downloads -------------------------------------------------------------------
# Real .slp files (the stored .gz is inflated on the fly). Zips are streamed:
# zipfile writes into a small non-seekable sink that the response drains after
# every chunk, so memory stays at about one chunk whatever the archive size.

_UNSAFE_NAME = re.compile(r'[\x00-\x1f\x7f<>:"/\\|?*]+')
DOWNLOAD_CHUNK = 64 * 1024


def _clean_name(text, fallback):
    text = _UNSAFE_NAME.sub(' ', text or '').strip(' .')
    text = re.sub(r'\s+', ' ', text)
    return text[:120].strip(' .') or fallback


def _set_folder_name(rs):
    """Readable set name; the uploader's own file name when we have it."""
    if rs.source_name:
        return _clean_name(rs.source_name, f'Set {rs.id}')
    left = rs.player1.name if rs.player1 else rs.p1_tag
    right = rs.player2.name if rs.player2 else rs.p2_tag
    left += f' ({rs.p1_chars})' if rs.p1_chars else ''
    right += f' ({rs.p2_chars})' if rs.p2_chars else ''
    title = f'{rs.bracket} {rs.round_code} - {left} vs {right}'.strip()
    return _clean_name(title, f'Set {rs.id}')


def _game_file_name(game):
    stage = stage_name(game.stage_id) if game.stage_id is not None else 'Unknown stage'
    return _clean_name(f'Game {game.game_number} - {stage}', f'Game {game.game_number}') + '.slp'


def _attachment(filename):
    ascii_name = filename.encode('ascii', 'ignore').decode().replace('"', '') or 'replay'
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"


def _game_path(game):
    root = getattr(settings, 'REPLAY_ROOT', os.path.join(settings.BASE_DIR, 'media', 'replays'))
    full = _safe_join(root, game.file_path)
    return full if full and os.path.isfile(full) else None


class _ZipSink:
    """Write-only, non-seekable buffer for zipfile (it then uses data descriptors)."""

    def __init__(self):
        self._chunks = []
        self._pos = 0

    def write(self, data):
        self._chunks.append(bytes(data))
        self._pos += len(data)
        return len(data)

    def tell(self):
        return self._pos

    def flush(self):
        pass

    def drain(self):
        data = b''.join(self._chunks)
        self._chunks = []
        return data


def stream_zip(entries):
    """Yield a zip of (arcname, gzipped source path) entries, inflating each .gz."""
    sink = _ZipSink()
    with zipfile.ZipFile(sink, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for arcname, path in entries:
            info = zipfile.ZipInfo(arcname, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            try:
                with gzip.open(path, 'rb') as src, archive.open(info, 'w', force_zip64=True) as dst:
                    while True:
                        chunk = src.read(DOWNLOAD_CHUNK)
                        if not chunk:
                            break
                        dst.write(chunk)
                        data = sink.drain()
                        if data:
                            yield data
            except (OSError, EOFError) as exc:
                # Headers are already sent, so a bad file can only be logged and skipped.
                log.warning('replay download: skipped %s: %s', path, exc)
            data = sink.drain()
            if data:
                yield data
    yield sink.drain()


def _zip_entries(replay_sets, with_tournament_folder):
    """(arcname, path) for every stored game of these published sets, names unique."""
    entries, used = [], set()
    games = (ReplayGame.objects.filter(replay_set__in=replay_sets, replay_set__is_published=True)
             .select_related('replay_set', 'replay_set__tournament', 'replay_set__player1', 'replay_set__player2')
             .order_by('replay_set__bracket', 'replay_set_id', 'game_number'))
    folders = {}
    for game in games:
        path = _game_path(game)
        if path is None:
            continue
        rs = game.replay_set
        if rs.id not in folders:
            folder = _set_folder_name(rs)
            base, n = folder, 2
            while folder in folders.values():
                folder = f'{base} ({n})'
                n += 1
            folders[rs.id] = folder
        parts = [folders[rs.id], _game_file_name(game)]
        if with_tournament_folder:
            parts.insert(0, _clean_name(rs.tournament.name if rs.tournament else '', 'Tournament'))
        arcname = '/'.join(parts)
        if arcname in used:
            arcname = arcname[:-4] + f' ({game.id}).slp'
        used.add(arcname)
        entries.append((arcname, path))
    return entries


def _download_allowed(request):
    """Count one download. Returns None if allowed, else the 429 response.

    Anonymous users only reach this when downloads are public; they aren't counted.
    """
    if not request.user.is_authenticated:
        return None
    allowed, _ = use_quota(request.user, 'replay_downloads')
    return None if allowed else _quota_response('download')


def _zip_response(entries, filename):
    response = StreamingHttpResponse(stream_zip(entries), content_type='application/zip')
    response['Content-Disposition'] = _attachment(filename)
    response['Cache-Control'] = 'private, no-store'
    response['X-Accel-Buffering'] = 'no'  # let nginx pass chunks straight through
    return response


@require_GET
@feature_required('replay_downloads')
def download_game(request, game_id):
    """One game as a plain .slp file. Published sets only."""
    game = get_object_or_404(ReplayGame.objects.select_related('replay_set', 'replay_set__tournament',
                                                               'replay_set__player1', 'replay_set__player2'),
                             pk=game_id, replay_set__is_published=True)
    path = _game_path(game)
    if path is None:
        raise Http404
    blocked = _download_allowed(request)
    if blocked:
        return blocked
    response = FileResponse(gzip.open(path, 'rb'), content_type='application/octet-stream')
    if game.raw_size:
        response['Content-Length'] = str(game.raw_size)
    name = f'{_set_folder_name(game.replay_set)} - {_game_file_name(game)}'
    response['Content-Disposition'] = _attachment(name)
    response['Cache-Control'] = 'private, no-store'
    return response


@require_GET
@feature_required('replay_downloads')
def download_set(request, pk):
    """A whole set as a zip: <set name>/Game N - Stage.slp."""
    rs = get_object_or_404(ReplaySet.objects.select_related('tournament', 'player1', 'player2'),
                           pk=pk, is_published=True)
    entries = _zip_entries(ReplaySet.objects.filter(pk=rs.pk), with_tournament_folder=False)
    if not entries:
        raise Http404
    blocked = _download_allowed(request)
    if blocked:
        return blocked
    return _zip_response(entries, _set_folder_name(rs) + '.zip')


@require_GET
@feature_required('replay_downloads')
def download_tournament(request, pk):
    """Every published set of a tournament: <tournament>/<set name>/Game N - Stage.slp."""
    tournament = get_object_or_404(Tournament, pk=pk)
    entries = _zip_entries(ReplaySet.objects.filter(tournament=tournament, is_published=True),
                           with_tournament_folder=True)
    if not entries:
        raise Http404
    blocked = _download_allowed(request)
    if blocked:
        return blocked
    return _zip_response(entries, _clean_name(tournament.name, 'Tournament') + ' replays.zip')


@require_GET
@feature_required('replays_public')
def replay_zip(request, name):
    """Slippi Lab character animations from SLIPPILAB_ZIPS_ROOT (names whitelisted).

    These are large and never change; nginx can serve this path directly with
    `location /replay-assets/zips/ { alias <SLIPPILAB_ZIPS_ROOT>/; expires 30d; }`.
    """
    if name not in ZIP_NAMES:
        raise Http404
    root = getattr(settings, 'SLIPPILAB_ZIPS_ROOT', os.path.join(settings.BASE_DIR, 'media', 'slippilab-zips'))
    full = os.path.join(root, name + '.zip')
    if not os.path.isfile(full):
        raise Http404
    response = FileResponse(open(full, 'rb'), content_type='application/zip')
    response['Cache-Control'] = 'public, max-age=2592000'
    return response


@require_GET
def replay_login(request):
    """'Log in to watch' teasers link here, so templates needn't know LOGIN_URL.
    Sends the visitor to settings.LOGIN_URL with ?next= (a local path only)."""
    from django.contrib.auth.views import redirect_to_login
    from django.utils.http import url_has_allowed_host_and_scheme
    target = request.GET.get('next') or reverse('replay_browser')
    if not url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}, require_https=False):
        target = reverse('replay_browser')
    return redirect_to_login(target)


def replay_zip_root(request):
    """Only exists so reverse('replay_zips_root') gives the folder URL."""
    raise Http404


_viewer_html = None


def _viewer_index():
    """The built viewer's index.html (cached per process unless DEBUG)."""
    global _viewer_html
    if _viewer_html is None or settings.DEBUG:
        path = finders.find('vendor/slippilab/index.html')
        if not path and getattr(settings, 'STATIC_ROOT', None):
            candidate = os.path.join(settings.STATIC_ROOT, 'vendor', 'slippilab', 'index.html')
            path = candidate if os.path.isfile(candidate) else None
        if not path:
            return None
        with open(path, encoding='utf-8') as f:
            html = f.read()
        zips_url = getattr(settings, 'SLIPPILAB_ZIPS_URL', '') or reverse('replay_zips_root')
        inject = f'<script>window.SLIPPILAB_ZIPS_URL = {json.dumps(zips_url)};</script>'
        _viewer_html = html.replace('</head>', inject + '\n</head>', 1)
    return _viewer_html


@require_GET
@xframe_options_sameorigin
@feature_required('replays_public')
def replay_viewer(request):
    """The Slippi Lab viewer page, framable by this site only.

    A view rather than the static index.html: Django sends X-Frame-Options DENY by
    default, the static handler doesn't follow the feature switch, and this way the
    animation URL (SLIPPILAB_ZIPS_URL) comes from settings.
    """
    html = _viewer_index()
    if html is None:
        raise Http404('The replay viewer has not been built.')
    response = HttpResponse(html, content_type='text/html; charset=utf-8')
    response['Content-Security-Policy'] = "frame-ancestors 'self'"
    response['Cache-Control'] = 'no-cache'
    return response


# --- browser ---------------------------------------------------------------------

def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _sets_with_min_damage(ids, minimum):
    """ReplaySet ids (from ids) with a highlight dealing at least `minimum` damage.

    Highlights are a JSON list, so this is checked in Python over the candidate
    games only, streaming rows to keep memory flat.
    """
    keep = set()
    rows = ReplayGame.objects.filter(replay_set_id__in=ids).values_list('replay_set_id', 'highlights')
    for set_id, highlights in rows.iterator(chunk_size=500):
        if set_id in keep or not isinstance(highlights, list):
            continue
        for h in highlights:
            dmg = _num(h.get('damage')) if isinstance(h, dict) else None
            if dmg is not None and dmg >= minimum:
                keep.add(set_id)
                break
    return keep


def _set_cards(sets, icons):
    """Display rows for a page of ReplaySets (three queries for the whole page)."""
    ids = [rs.id for rs in sets]
    stages, chars = defaultdict(list), defaultdict(lambda: {'left': [], 'right': []})
    for set_id, stage in ReplayGame.objects.filter(replay_set_id__in=ids).order_by('game_number').values_list(
            'replay_set_id', 'stage_id'):
        stages[set_id].append(stage)
    by_set = {rs.id: rs for rs in sets}
    pgs = ReplayPlayerGame.objects.filter(game__replay_set_id__in=ids).select_related('game').order_by(
        'game__game_number', 'port')
    per_game = defaultdict(list)
    for pg in pgs:
        per_game[pg.game_id].append(pg)
    for game_pgs in per_game.values():
        rs = by_set[game_pgs[0].game.replay_set_id]
        left, right = _sides_for_game(rs, game_pgs)
        for side, pg in (('left', left), ('right', right)):
            if pg is not None and pg.character_id is not None and pg.character_id not in chars[rs.id][side]:
                chars[rs.id][side].append(pg.character_id)
    cards = []
    for rs in sets:
        left_ids = chars[rs.id]['left'] or _chars_from_text(rs.p1_chars)
        right_ids = chars[rs.id]['right'] or _chars_from_text(rs.p2_chars)
        linked = rs.set
        cards.append({
            'rs': rs,
            'url': watch_url(rs),
            'left': {**_side_player(rs.player1, rs.p1_tag), 'chars': [_char(c, icons) for c in left_ids]},
            'right': {**_side_player(rs.player2, rs.p2_tag), 'chars': [_char(c, icons) for c in right_ids]},
            'score': (rs.p1_score, rs.p2_score) if rs.p1_score is not None and rs.p2_score is not None else None,
            'round_text': (linked.location if linked and linked.location else '') or round_label(rs.round_code),
            'games': getattr(rs, 'game_count', None) or len(stages[rs.id]),
            'stages': [STAGE_SHORT.get(s) or stage_name(s) for s in stages[rs.id] if s is not None],
            'side_bracket': rs.set_id is None,
        })
    return cards


SORTS = {
    'recent': ('-tournament__date', '-tournament_id', 'id'),
    'oldest': ('tournament__date', 'tournament_id', 'id'),
    'games': ('-game_count', '-tournament__date', 'id'),
}


@require_GET
@feature_required('replays_public')
def replay_browser(request):
    """/replays/: filterable list of replayed sets. Filters are plain GET params so
    every view has a shareable URL (HTMX pushes it)."""
    base = visible_replay_sets(request.user)
    f = {
        'q': (request.GET.get('q') or '').strip()[:60],
        'tournament': _int(request.GET.get('tournament')),
        'character': _int(request.GET.get('character')),
        'stage': _int(request.GET.get('stage')),
        'date_from': (request.GET.get('date_from') or '').strip()[:10],
        'date_to': (request.GET.get('date_to') or '').strip()[:10],
        'min_damage': _int(request.GET.get('min_damage')),
        'region': 'all' if request.GET.get('region') == 'all' else 'mi',
        'sort': request.GET.get('sort') if request.GET.get('sort') in SORTS else 'recent',
    }
    qs = base
    if f['region'] == 'mi' and not f['tournament']:
        qs = qs.filter(tournament__region_code_id=MICHIGAN_REGION_CODE)
    if f['q']:
        qs = qs.filter(Q(player1__name__icontains=f['q']) | Q(player2__name__icontains=f['q'])
                       | Q(p1_tag__icontains=f['q']) | Q(p2_tag__icontains=f['q']))
    if f['tournament']:
        qs = qs.filter(tournament_id=f['tournament'])
    if f['character'] is not None:
        qs = qs.filter(id__in=ReplayPlayerGame.objects.filter(character_id=f['character'])
                       .values('game__replay_set_id'))
    if f['stage'] is not None:
        qs = qs.filter(id__in=ReplayGame.objects.filter(stage_id=f['stage']).values('replay_set_id'))
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}', f['date_from']):
        qs = qs.filter(tournament__date__gte=f['date_from'])
    else:
        f['date_from'] = ''
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}', f['date_to']):
        qs = qs.filter(tournament__date__lte=f['date_to'])
    else:
        f['date_to'] = ''
    if f['min_damage']:
        ids = list(qs.values_list('id', flat=True))
        qs = qs.filter(id__in=_sets_with_min_damage(ids, f['min_damage']))

    qs = qs.select_related('tournament', 'set', 'player1', 'player2').annotate(game_count=Count('games'))
    qs = qs.order_by(*SORTS[f['sort']])
    page = Paginator(qs, BROWSER_PAGE_SIZE).get_page(request.GET.get('page'))
    icons = character_icons()

    params = request.GET.copy()
    params.pop('page', None)
    context = {
        'f': f,
        'page_obj': page,
        'cards': _set_cards(list(page.object_list), icons),
        'page_query': params.urlencode(),
        'total': page.paginator.count,
    }
    if request.headers.get('HX-Request') and request.headers.get('HX-Target') == 'replay-results':
        return render(request, 'main/replays/_browser_results.html', context)

    visible_ids = base.values('id')
    tournaments = (Tournament.objects.filter(replay_sets__in=base).distinct()
                   .order_by('-date', '-id').values('id', 'name', 'date')[:300])
    char_ids = sorted(set(ReplayPlayerGame.objects.filter(game__replay_set_id__in=visible_ids)
                          .exclude(character_id__isnull=True).values_list('character_id', flat=True)),
                      key=character_name)
    stage_ids = sorted(set(ReplayGame.objects.filter(replay_set_id__in=visible_ids)
                           .exclude(stage_id__isnull=True).values_list('stage_id', flat=True)),
                       key=lambda s: (s not in LEGAL_STAGES, stage_name(s)))
    context.update({
        'tournaments': list(tournaments),
        'characters': [_char(c, icons) for c in char_ids],
        'stages': [{'id': s, 'name': stage_name(s)} for s in stage_ids],
    })
    return render(request, 'main/replays/browser.html', context)


# --- player page tab -------------------------------------------------------------

def _player_stats(pgs):
    """Averages over a player's ReplayPlayerGame rows (a list)."""
    if not pgs:
        return None
    decided = [pg for pg in pgs if pg.won is not None]
    won = sum(1 for pg in decided if pg.won)
    kills = sum(pg.kills or 0 for pg in pgs if pg.kills is not None)
    conversions = [pg.conversions for pg in pgs if pg.conversions is not None]
    opk_vals = [pg.openings_per_kill for pg in pgs if pg.openings_per_kill is not None]
    if conversions and kills:
        opk = sum(conversions) / kills
    else:
        opk = sum(opk_vals) / len(opk_vals) if opk_vals else None
    neutral = [pg.neutral_wins for pg in pgs if pg.neutral_wins is not None]
    ok = sum(pg.l_cancel_success for pg in pgs if pg.l_cancel_success is not None)
    bad = sum(pg.l_cancel_fail for pg in pgs if pg.l_cancel_fail is not None)
    ipm = [pg.inputs_per_minute for pg in pgs if pg.inputs_per_minute is not None]
    icons = character_icons()
    stages = Counter(pg.game.stage_id for pg in pgs if pg.game.stage_id is not None).most_common(3)
    chars = Counter(pg.character_id for pg in pgs if pg.character_id is not None).most_common(3)
    return {
        'games': len(pgs),
        'win_pct': round(100 * won / len(decided)) if decided else None,
        'wins': won,
        'losses': len(decided) - won,
        'opk': opk,
        'neutral_per_game': sum(neutral) / len(neutral) if neutral else None,
        'l_cancel_pct': 100 * ok / (ok + bad) if ok + bad else None,
        'ipm': sum(ipm) / len(ipm) if ipm else None,
        'stages': [{'name': stage_name(s), 'count': n} for s, n in stages],
        'chars': [{**_char(c, icons), 'count': n} for c, n in chars],
    }


@require_GET
@feature_required('replays_public')
def player_replays_tab(request, pk):
    """HTMX fragment for the Replays tab on the player page (loaded into #table-content)."""
    player = get_object_or_404(Player, pk=pk)
    visible = visible_replay_sets(request.user)
    mine = visible.filter(Q(player1_id=pk) | Q(player2_id=pk)
                          | Q(id__in=ReplayPlayerGame.objects.filter(player_id=pk).values('game__replay_set_id')))
    f = {
        'character': _int(request.GET.get('character')),
        'stage': _int(request.GET.get('stage')),
        'opponent': _int(request.GET.get('opponent')),
    }
    pgs_all = list(ReplayPlayerGame.objects.filter(player_id=pk, game__replay_set__in=visible)
                   .select_related('game'))

    filtered = mine
    pgs = pgs_all
    if f['character'] is not None:
        filtered = filtered.filter(id__in=ReplayPlayerGame.objects.filter(
            player_id=pk, character_id=f['character']).values('game__replay_set_id'))
        pgs = [pg for pg in pgs if pg.character_id == f['character']]
    if f['stage'] is not None:
        filtered = filtered.filter(id__in=ReplayGame.objects.filter(stage_id=f['stage']).values('replay_set_id'))
        pgs = [pg for pg in pgs if pg.game.stage_id == f['stage']]
    if f['opponent'] is not None:
        filtered = filtered.filter(Q(player1_id=f['opponent']) | Q(player2_id=f['opponent']))
        opp_sets = set(filtered.values_list('id', flat=True))
        pgs = [pg for pg in pgs if pg.game.replay_set_id in opp_sets]

    filtered = (filtered.select_related('tournament', 'set', 'player1', 'player2')
                .annotate(game_count=Count('games')).order_by('-tournament__date', '-tournament_id', 'id'))
    page = Paginator(filtered, PLAYER_TAB_PAGE_SIZE).get_page(request.GET.get('page'))
    icons = character_icons()

    opponents = {}
    for rs in mine.select_related('player1', 'player2'):
        other = rs.player2 if rs.player1_id == pk else rs.player1
        if other is not None and other.id != pk:
            opponents[other.id] = other.name or 'Unknown'
    params = request.GET.copy()
    params.pop('page', None)
    context = {
        'player': player,
        'f': f,
        'stats': _player_stats(pgs),
        'page_obj': page,
        'cards': _set_cards(list(page.object_list), icons),
        'page_query': params.urlencode(),
        'characters': [_char(c, icons) for c in sorted({pg.character_id for pg in pgs_all
                                                         if pg.character_id is not None}, key=character_name)],
        'stages': [{'id': s, 'name': stage_name(s)} for s in sorted({pg.game.stage_id for pg in pgs_all
                                                                      if pg.game.stage_id is not None},
                                                                     key=stage_name)],
        'opponents': sorted(opponents.items(), key=lambda kv: kv[1].lower()),
        'has_any': bool(pgs_all) or mine.exists(),
    }
    return render(request, 'main/replays/player_tab.html', context)
