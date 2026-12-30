"""Views for the journey feature (v2: MapLibre map, Elo timeline, three layouts).

Gate every public view with main.site_settings.feature_required.

* journey_v2_page: the page itself. views.JourneyView hands over to it when the
  journey_v2 switch is on, so /journey/ keeps one URL for both versions.
* journey_api: the JSON the page runs on (/journey/api/?player=&year=).
* map_files: serves MAP_FILES_ROOT (the .pmtiles basemap, fonts and sprites)
  with HTTP Range support, only when DEBUG is on. In production nginx serves
  that folder; see static/vendor/README-journey.md.

The page is plain server-rendered HTML plus static ES modules in
static/js/journey/; all journey data arrives through journey_api.
"""
import json
import mimetypes
import os
import re

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import SuspiciousFileOperation
from django.http import FileResponse, Http404, HttpResponse, JsonResponse, StreamingHttpResponse
from django.shortcuts import render
from django.templatetags.static import static
from django.urls import NoReverseMatch, reverse
from django.utils._os import safe_join
from django.views.decorators.http import require_GET, require_http_methods

from .models import Player
from .site_settings import feature_enabled, feature_required, get_site_settings

LAYOUTS = ('timeline', 'split', 'cinematic')
LAYOUT_LABELS = {'timeline': 'Timeline', 'split': 'Split', 'cinematic': 'Cinematic'}
API_CACHE_SECONDS = 900


# ---------------------------------------------------------------------------
# Page
# ---------------------------------------------------------------------------

def _chosen_layout(request):
    """?layout= wins when it names a real layout; otherwise the admin default."""
    asked = (request.GET.get('layout') or '').strip().lower()
    if asked in LAYOUTS:
        return asked, True
    default = getattr(get_site_settings(), 'journey_default_layout', 'timeline')
    return (default if default in LAYOUTS else 'timeline'), False


def _map_files_url():
    url = getattr(settings, 'MAP_FILES_URL', '/maps/') or '/maps/'
    return url if url.endswith('/') else url + '/'


def _map_files_root():
    return getattr(settings, 'MAP_FILES_ROOT', os.path.join(settings.BASE_DIR, 'media', 'maps'))


def map_config():
    """Which basemap the page should draw, and where its files are.

    'protomaps' when MAP_PMTILES_FILE names a file that exists in MAP_FILES_ROOT.
    Glyphs (fonts/) and sprites (sprites/v4/) are optional extras in the same
    folder: without glyphs the map has no text labels from the basemap, without
    sprites it skips the icon layers. Otherwise 'fallback': US states, counties,
    lakes and world land from static/geo/, which needs no downloads at all.
    """
    root = _map_files_root()
    url = _map_files_url()
    pmtiles = (getattr(settings, 'MAP_PMTILES_FILE', '') or '').strip()
    cfg = {'mode': 'fallback', 'geo_url': static('geo/')}
    if pmtiles and os.path.isfile(os.path.join(root, pmtiles)):
        cfg.update({
            'mode': 'protomaps',
            'pmtiles_url': url + pmtiles,
            'glyphs': (url + 'fonts/{fontstack}/{range}.pbf'
                       if os.path.isdir(os.path.join(root, 'fonts')) else None),
            'sprite': (url + 'sprites/v4/' if os.path.isfile(os.path.join(root, 'sprites', 'v4', 'light.json'))
                       else None),
        })
    return cfg


def _url_template(name):
    """A reversed URL with '{id}' where the id goes, for the JS to fill in."""
    try:
        return reverse(name, args=[987654321]).replace('987654321', '{id}')
    except NoReverseMatch:
        return None


def journey_v2_page(request):
    """The MapLibre journey page. Called by views.JourneyView when journey_v2 is on."""
    from .views import _journey_initial_context
    layout, explicit = _chosen_layout(request)
    elo_on = feature_enabled('elo_journey', request.user)
    replays_on = feature_enabled('replays_public', request.user)
    ctx = _journey_initial_context(request)
    page_cfg = {
        'api_url': reverse('journey_api'),
        'page_url': reverse('journey'),
        'geocode_url': reverse('journey_geocode_zip'),
        'player_url': _url_template('player_detail'),
        'tournament_url': _url_template('tournament_details'),
        'pr_season_url': _url_template('pr_season_details'),
        'layout': layout,
        'layout_explicit': explicit,
        'elo': elo_on,
        'replays': replays_on,
        'initial_player': ctx.get('initial_player'),
        'initial_year': ctx.get('initial_year'),
        'map': map_config(),
        'vendor': {
            'maplibre': static('vendor/maplibre-gl-6.22.0/maplibre-gl.js'),
            'maplibre_worker': static('vendor/maplibre-gl-6.22.0/maplibre-gl-worker.js'),
        },
    }
    ctx.update({
        'layout': layout,
        'layouts': [{'key': k, 'label': LAYOUT_LABELS[k]} for k in LAYOUTS],
        'journey_cfg': page_cfg,
        'elo_on': elo_on,
    })
    return render(request, f'main/journey/{layout}.html', ctx)


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------

def _replay_url(set_id):
    from .replays.lookup import replay_url_for_set
    try:
        return replay_url_for_set(set_id)
    except NoReverseMatch:          # the replay pages aren't installed
        return None


def build_journey_api_payload(request, player):
    """The journey payload for one player: views._journey_payload (the same data
    the Leaflet page uses) plus replay links and, with elo_journey on, Elo."""
    from .views import _journey_payload
    data = _journey_payload(request, player)
    journey = data['journey']
    elo_on = feature_enabled('elo_journey', request.user)
    replays_on = feature_enabled('replays_public', request.user)

    # Pictures: the tournament's own image, else its confirmed series' logo (one query).
    from .models import Tournament
    from .tournament_images import tournament_image_url
    pictures = {
        t.id: tournament_image_url(t)
        for t in Tournament.objects.filter(id__in=[e['tournament_id'] for e in journey])
        .select_related('series').only('id', 'image', 'series_id', 'series__status', 'series__logo')
    }
    for event in journey:
        event['image'] = pictures.get(event['tournament_id'])

    # Replays: one query for every set on the map.
    published = set()
    if replays_on:
        from .replays.lookup import published_replay_set_ids
        published = published_replay_set_ids([s['set_id'] for e in journey for s in e['sets']])
    for event in journey:
        for s in event['sets']:
            s['has_replay'] = s['set_id'] in published
            if s['has_replay']:
                s['replay_url'] = _replay_url(s['set_id'])

    # Elo: per event before/after/delta, plus the set-by-set series for the chart.
    elo_series = None
    if elo_on:
        from .elo_queries import key_win_ids, player_elo_by_tournament, player_elo_series, player_placements
        series = player_elo_series(player.id)
        by_tournament = player_elo_by_tournament(player.id, series)
        # The career's hardest event wins (same rule as the player Elo chart).
        key_wins = key_win_ids(by_tournament, player_placements(player.id))
        for event in journey:
            t = by_tournament.get(event['tournament_id'])
            event['elo_before'] = t['before'] if t else None
            event['elo_after'] = t['after'] if t else None
            event['elo_delta'] = t['delta'] if t else None
            event['elo_key_win'] = event['tournament_id'] in key_wins
        _add_upsets(journey, series)
        year = data['selected_year']
        elo_series = [
            {k: item[k] for k in ('set_id', 'date', 'tournament_id', 'before', 'after', 'delta', 'won')}
            for item in series
            if not year or (item['date'] or '').startswith(str(year))
        ]

    else:
        _add_pr_wins(journey)
    for event in journey:
        event.pop('notable_wins', None)       # the pr_notable list; v2 uses the rules above

    player_obj = data['player']
    char = player_obj.main_char
    out = {
        'player': {
            'id': player_obj.id,
            'name': data['player_display_name'],
            'char_name': char.name if char else None,
            'char_icon': char.icon_path if char and char.icon_path else None,
        },
        'years': data['years'],
        'selected_year': data['selected_year'],
        'journey_count': data['journey_count'],
        'total_journey_count': data['total_journey_count'],
        'pr_seasons': data['pr_seasons'],
        'pr_summary': data['pr_summary'],
        'elo_enabled': elo_on,
        'replays_enabled': replays_on,
        'journey': journey,
    }
    if elo_on:
        out['elo_series'] = elo_series
    return out


# "Notable wins" on the v2 page. Elo says how likely each result was, so a
# notable win is one the player was not expected to get:
UPSET_MAX_CHANCE = 0.35        # a won set counts when the pre-set win chance was at most 35%
OUTPERFORM_MIN_SETS = 1.0      # event line: won at least one set more than Elo expected


def _add_upsets(journey, series):
    """Per event, from the Elo series (one row per rated set):
    `upsets`: sets won at <= UPSET_MAX_CHANCE, hardest first, as
      {set_id, opp, opp_id, chance, delta};
    `elo_rated_sets`, `elo_rated_wins`, `elo_expected_wins` for the
      "won N sets, M expected" line (sum of the pre-set chances)."""
    by_t = {}
    for item in series:
        by_t.setdefault(item['tournament_id'], []).append(item)
    for event in journey:
        rows = by_t.get(event['tournament_id'], [])
        event['upsets'] = sorted(
            ({'set_id': r['set_id'], 'opp': r['opponent_name'], 'opp_id': r['opponent_id'],
              'chance': r['expected'], 'delta': r['delta']}
             for r in rows if r['won'] and r['expected'] <= UPSET_MAX_CHANCE),
            key=lambda u: u['chance'])
        event['elo_rated_sets'] = len(rows)
        event['elo_rated_wins'] = sum(1 for r in rows if r['won'])
        event['elo_expected_wins'] = round(sum(r['expected'] for r in rows), 2)
        event['elo_outperformed'] = (
            bool(rows) and event['elo_rated_wins'] - event['elo_expected_wins'] >= OUTPERFORM_MIN_SETS)


def _add_pr_wins(journey):
    """Without Elo: wins over players ranked (with a number) on the Michigan PR
    season in effect at the event: the season whose dates cover the event, or
    else the latest one that had started by then (the same season as the
    "PR at the time" chip). `pr_wins`: [{opp, opp_id, rank, season}], best first.
    Two queries."""
    from .models import MICHIGAN_REGION_CODE, PRSeason, PRSeasonResult
    seasons = sorted(PRSeason.objects.filter(region_code_id=MICHIGAN_REGION_CODE, start_date__isnull=False)
                     .values('id', 'name', 'start_date', 'end_date'), key=lambda x: (x['start_date'], x['id']))

    def in_effect(iso):
        started = [x for x in seasons if x['start_date'].isoformat() <= iso]
        covering = [x for x in started if x['end_date'] and x['end_date'].isoformat() >= iso]
        return (covering or started or [None])[-1]

    event_season = {e['tournament_id']: (in_effect(e['date']) if e['date'] else None) for e in journey}
    beaten = {s['opp_id'] for e in journey for s in e['sets'] if s['won'] and s['opp_id']}
    season_ids = {x['id'] for x in event_season.values() if x}
    ranks = {}
    if beaten and season_ids:
        for player_id, season_id, rank in PRSeasonResult.objects.filter(
                player_id__in=beaten, pr_season_id__in=season_ids).values_list('player_id', 'pr_season_id', 'rank'):
            rank = (rank or '').strip()
            if rank.isdigit():
                ranks[(player_id, season_id)] = int(rank)
    for event in journey:
        season = event_season.get(event['tournament_id'])
        wins = []
        for s in event['sets']:
            rank = ranks.get((s['opp_id'], season['id'])) if season and s['won'] else None
            if rank:
                wins.append({'opp': s['opp'], 'opp_id': s['opp_id'], 'rank': rank,
                             'season': re.sub(r'\s*Power Rankings\s*', ' ', season['name']).strip()})
        event['pr_wins'] = sorted(wins, key=lambda w: w['rank'])


@require_GET
@feature_required('journey_access', 'journey_v2')
def journey_api(request):
    """GET /journey/api/?player=<id>&year=<yyyy> -> the journey as JSON.

    Elo and replay fields depend on who is asking ('login' access levels), so the
    per-process cache key holds what this visitor may see, never the user: two
    visitors share an entry only when they would get identical bytes. The key also
    has views._data_version(), so imports, Elo rebuilds and switch edits show at once."""
    from .views import _data_version, _parse_int_param
    player_id = _parse_int_param(request, 'player')
    if not player_id:
        return JsonResponse({'error': 'Pick a player.'}, status=400)
    elo = int(feature_enabled('elo_journey', request.user))
    replays = int(feature_enabled('replays_public', request.user))
    year = _parse_int_param(request, 'year') or 0
    key = f'journey_api:{player_id}:{year}:e{elo}r{replays}:{_data_version()}'
    cached = cache.get(key)
    if cached is not None:
        return HttpResponse(cached, content_type='application/json')
    player = Player.objects.select_related('main_char').filter(id=player_id).first()
    if player is None:
        return JsonResponse({'error': 'Player not found.'}, status=404)
    body = json.dumps(build_journey_api_payload(request, player), separators=(',', ':'), default=str)
    cache.set(key, body, API_CACHE_SECONDS)
    return HttpResponse(body, content_type='application/json')


# ---------------------------------------------------------------------------
# Map files (DEBUG only): MAP_FILES_ROOT with HTTP Range support
# ---------------------------------------------------------------------------

_RANGE_RE = re.compile(r'^\s*bytes\s*=\s*(\d*)\s*-\s*(\d*)\s*$', re.I)
_CONTENT_TYPES = {
    '.pmtiles': 'application/octet-stream',
    '.pbf': 'application/x-protobuf',
    '.json': 'application/json',
    '.png': 'image/png',
}
_CHUNK = 64 * 1024


def _parse_range(header, size):
    """(start, end) inclusive for a single 'bytes=' range, 'unsatisfiable', or None
    to ignore the header (missing, malformed or multi-range: send the whole file)."""
    m = _RANGE_RE.match(header or '')
    if not m:
        return None
    first, last = m.groups()
    if first == '' and last == '':
        return None
    if first == '':                          # suffix: the last N bytes
        n = int(last)
        if n == 0:
            return 'unsatisfiable'
        return max(0, size - n), size - 1
    start = int(first)
    end = int(last) if last else size - 1
    if end < start:
        return None
    if start >= size:
        return 'unsatisfiable'
    return start, min(end, size - 1)


def _file_chunks(path, start, length):
    with open(path, 'rb') as fh:
        fh.seek(start)
        remaining = length
        while remaining > 0:
            data = fh.read(min(_CHUNK, remaining))
            if not data:
                break
            remaining -= len(data)
            yield data


@require_http_methods(['GET', 'HEAD'])
def map_files(request, path):
    """Serve a file from MAP_FILES_ROOT, honouring Range (PMTiles needs 206s).

    DEBUG only: production nginx serves MAP_FILES_URL straight from disk.
    Paths are joined with safe_join, so '..' and absolute paths can't leave the
    folder. Symlinks placed inside the folder are followed on purpose, so a large
    .pmtiles file can live elsewhere on disk."""
    if not settings.DEBUG:
        raise Http404('Map files are served by the web server.')
    if '\x00' in path:
        raise Http404
    try:
        full = safe_join(os.path.abspath(_map_files_root()), path)
    except (SuspiciousFileOperation, ValueError):
        raise Http404
    if not os.path.isfile(full):
        raise Http404

    size = os.path.getsize(full)
    ext = os.path.splitext(full)[1].lower()
    content_type = _CONTENT_TYPES.get(ext) or mimetypes.guess_type(full)[0] or 'application/octet-stream'
    rng = _parse_range(request.headers.get('Range'), size)

    if rng == 'unsatisfiable':
        resp = HttpResponse(status=416)
        resp['Content-Range'] = f'bytes */{size}'
    elif rng is None:
        if request.method == 'HEAD':
            resp = HttpResponse(content_type=content_type)
        else:
            resp = FileResponse(open(full, 'rb'), content_type=content_type)
        resp['Content-Length'] = str(size)
    else:
        start, end = rng
        length = end - start + 1
        if request.method == 'HEAD':
            resp = HttpResponse(status=206, content_type=content_type)
        else:
            resp = StreamingHttpResponse(_file_chunks(full, start, length), status=206,
                                         content_type=content_type)
        resp['Content-Range'] = f'bytes {start}-{end}/{size}'
        resp['Content-Length'] = str(length)
    resp['Accept-Ranges'] = 'bytes'
    resp['Cache-Control'] = 'public, max-age=3600'
    return resp
