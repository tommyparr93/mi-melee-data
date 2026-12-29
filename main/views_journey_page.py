"""The Journey page on the new look: /journey/?player=<id>&year=<yyyy>.

    journey          the page: the map, playback, trip log, towns and big moments
    journey_trips    one player's whole history as JSON; static/site/journey.js draws it
    journey_players  the names under the page's "Type a name" box

The map and playback engine in static/js/journey/ is shared with the old page. So is the data
(views_journey.build_journey_api_payload), except that records here follow records.py.
"""
import json
import mimetypes

from django.core.cache import cache
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.templatetags.static import static
from django.urls import reverse
from django.views.decorators.http import require_GET

from .models import Player, PRSeasonResult, Set
from .records import counts, is_dq
from .search import find_players
from .site_settings import feature_enabled, feature_required
from .templatetags.ui import initials, show_name
from .views_journey import _chosen_layout, _url_template, build_journey_api_payload, map_config

# Some Windows computers call .js files plain text, and browsers refuse to run such a module from the
# development server. In production the web server sends these files.
mimetypes.add_type('text/javascript', '.js')

CACHE_SECONDS = 900
FULL_SIZE = 'cinematic'     # the old layout that filled the screen


def _number(text):
    return int(text) if (text or '').isdecimal() and len(text) < 10 else None


def _address(player_id):
    return f"{reverse('journey')}?player={player_id}"


@require_GET
@feature_required('journey_access')
def journey(request):
    if not feature_enabled('journey_v2'):       # the street map is switched off
        from .views import JourneyView
        return JourneyView.as_view()(request)
    asked = _number(request.GET.get('player'))
    player = Player.objects.select_related('main_char').filter(id=asked).first() if asked else None
    show_elo = feature_enabled('elo_journey', request.user)
    context = {'player': player, 'missing': bool(request.GET.get('player')) and not player, 'show_elo': show_elo}
    if not player:
        context['ranked'] = _ranked_now()
        return render(request, 'main/ui/journey_page.html', context)
    map_files = map_config()
    context['street_map'] = map_files['mode'] == 'protomaps'
    context['config'] = {
        'player': player.id, 'year': _number(request.GET.get('year')), 'at': _number(request.GET.get('at')),
        'full': _chosen_layout(request)[0] == FULL_SIZE, 'elo': show_elo,
        'page_url': reverse('journey'), 'trips_url': reverse('journey_trips'), 'zip_url': reverse('journey_geocode_zip'),
        'player_url': _url_template('player_detail'), 'event_url': _url_template('tournament_details'),
        'season_url': _url_template('pr_season_details'), 'map': map_files,
        'vendor': {'maplibre': static('vendor/maplibre-gl-6.22.0/maplibre-gl.js'),
                   'maplibre_worker': static('vendor/maplibre-gl-6.22.0/maplibre-gl-worker.js')},
    }
    return render(request, 'main/ui/journey_page.html', context)


def _ranked_now():
    """The latest Michigan ranking, as quick picks for someone who hasn't chosen a player."""
    from .context_processors import active_pr_instance
    season = active_pr_instance(None)['current_mi_pr_season']
    if not season:
        return []
    rows = [r for r in PRSeasonResult.objects.filter(pr_season_id=season.id).select_related('player__main_char')
            if (r.rank or '').strip().isdigit()]
    return sorted(rows, key=lambda r: int(r.rank))


@require_GET
@feature_required('journey_access')
def journey_players(request):
    query = (request.GET.get('q') or '').strip()[:60]
    rows = [(player, _address(player.id)) for player in find_players(query, 8)] if len(query) > 1 else []
    return render(request, 'main/ui/_compare_pick.html', {'rows': rows, 'query': query, 'short': len(query) < 2})


@require_GET
@feature_required('journey_access', 'journey_v2')
def journey_trips(request):
    """Elo and replay links depend on who asks, so the cache key says what this visitor may see."""
    from .views import _data_version
    player_id = _number(request.GET.get('player'))
    elo, replays = (int(feature_enabled(name, request.user)) for name in ('elo_journey', 'replays_public'))
    key = f'journey_trips:{player_id}:{elo}{replays}:{_data_version()}'
    body = cache.get(key)
    if body is None:
        player = Player.objects.select_related('main_char').filter(id=player_id).first() if player_id else None
        if not player:
            return JsonResponse({'error': 'No such player.'}, status=404)
        body = json.dumps(_trips(request, player), separators=(',', ':'), default=str)
        cache.set(key, body, CACHE_SECONDS)
    return HttpResponse(body, content_type='application/json')


def _trips(request, player):
    """The old page's data with this look's names and records: a DQ is neither a win nor a loss,
    and an event where someone only had DQs is no trip."""
    data = build_journey_api_payload(request, player)
    set_ids = [s['set_id'] for event in data['journey'] for s in event['sets']]
    results = {row[0]: ('DQ' if is_dq(row[1], row[2]) else None if not counts(*row[1:]) else 'W' if row[3] == player.id else 'L')
               for row in Set.objects.filter(id__in=set_ids).values_list(
                   'id', 'player1_score', 'player2_score', 'winner_id', 'player1_id', 'player2_id')}
    events = []
    for event in data['journey']:
        for s in event['sets']:
            s['result'] = results.get(s['set_id'])
            s['opp'] = show_name(s['opp'])
            s.pop('won')
        if event['sets'] and all(s['result'] == 'DQ' for s in event['sets']):
            continue
        counted = [s for s in event['sets'] if s['result'] in ('W', 'L')]
        event['wins'] = sum(s['result'] == 'W' for s in counted)
        event['losses'] = len(counted) - event['wins']
        event['opponent_ids'] = sorted({s['opp_id'] for s in counted if s['opp_id']})
        event['initials'] = initials(event['name'])
        for win in event.get('upsets', []) + event.get('pr_wins', []):
            win['opp'] = show_name(win['opp'])
        events.append(event)
    return {'name': show_name(player), 'elo_enabled': data['elo_enabled'], 'replays_enabled': data['replays_enabled'],
            'pr_seasons': data['pr_seasons'], 'journey': events}
