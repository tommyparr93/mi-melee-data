"""Stage and character pages (switch: stage_analytics). Queries live in main/game_stats.py.

Fragments:
    analytics_stages    the analytics "Stages & Characters" tab
    player_stages_tab   the player page tab
    h2h_stage_record    a small card loaded into the analytics H2H tab
"""
import json
from functools import wraps

from django.core.cache import cache
from django.db.models import Sum, Count, Max
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, render

from . import game_stats
from .models import MICHIGAN_REGION_CODE, Game, Player, PRSeason, Stage, Tournament
from .site_settings import feature_required

MATRIX_MAX_CHARACTERS = 16
STAGE_TABLE_MAX_CHARACTERS = 12
MIN_GAMES_OPTIONS = (1, 3, 5, 10, 20)
PLAYER_MIN_GAMES = 5

# Diverging pair (blue = row wins more, red = row loses more) around a neutral gray.
NEUTRAL = (0xF0, 0xEF, 0xEC)
POSITIVE = (0x2A, 0x78, 0xD6)
NEGATIVE = (0xE3, 0x49, 0x48)
# Categorical order for character series (fixed, never cycled; the rest fold into "Other").
SERIES = ('#2a78d6', '#eb6834', '#1baf7a', '#eda100', '#e87ba4', '#008300', '#6250d6')
OTHER_COLOR = '#898781'


def _int(request, name):
    raw = request.GET.get(name)
    try:
        return int(raw) if raw not in (None, '', 'all') else None
    except ValueError:
        return None


def _scope_from_request(request, default_region='mi_events'):
    return game_stats.make_scope(
        season=_int(request, 'season'), year=_int(request, 'year'),
        pr_only=request.GET.get('pr_only') in ('1', 'on', 'true'),
        region=request.GET.get('region') or default_region)


def _seasons():
    return list(PRSeason.objects.filter(region_code=MICHIGAN_REGION_CODE)
                .order_by('-start_date').values('id', 'name'))


def diverging_style(win_pct):
    """Inline CSS for a cell: gray at 50%, full colour at 80% / 20%."""
    if win_pct is None:
        return ''
    t = max(-1.0, min(1.0, (win_pct - 50) / 30.0))
    pole = POSITIVE if t > 0 else NEGATIVE
    a = abs(t)
    rgb = tuple(round(n + (p - n) * a) for n, p in zip(NEUTRAL, pole))
    ink = '#ffffff' if a > 0.6 else '#0b0b0b'
    return 'background:#%02x%02x%02x;color:%s' % (rgb + (ink,))


def _game_data_version():
    """Changes when Game rows are added or removed (backfills don't move the set ids),
    and when a replay overwrites a start.gg row in place (the replay count moves)."""
    from django.db.models import Q
    agg = Game.objects.aggregate(m=Max('id'), n=Count('id'), r=Count('id', filter=Q(source='replay')),
                                 rg=Sum('replay_game_id'))
    return f"{agg['m'] or 0}-{agg['n']}-{agg['r']}-{agg['rg'] or 0}"


def cached_fragment(timeout=900):
    """Like views.cached_partial, with Game rows in the key too. The fragment must not
    vary by user; put it inside feature_required so the gate is checked first."""
    def decorator(view_func):
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            from .views import _data_version
            key = f"stg:{request.get_full_path()}:{_data_version()}:{_game_data_version()}"
            cached = cache.get(key)
            if cached is not None:
                return HttpResponse(cached)
            response = view_func(request, *args, **kwargs)
            if getattr(response, 'status_code', None) == 200:
                cache.set(key, response.content, timeout)
            return response
        return wrapper
    return decorator


@feature_required('analytics_access', 'stage_analytics')
@cached_fragment()
def analytics_stages(request):
    scope = _scope_from_request(request)
    min_games = _int(request, 'min_games') or 5
    cov = game_stats.coverage(scope)
    ctx = {
        'available_seasons': _seasons(),
        'available_years': _years(),
        'scope': scope, 'min_games': min_games, 'min_games_options': MIN_GAMES_OPTIONS,
        'coverage': cov,
    }
    if cov['games']:
        matrix = game_stats.matchup_matrix(scope)
        chars = matrix['characters'][:MATRIX_MAX_CHARACTERS]
        rows = []
        for a in chars:
            cells = []
            for b in chars:
                c = matrix['cells'].get((a.id, b.id))
                if a.id == b.id:
                    cells.append({'mirror': True})
                elif not c:
                    cells.append({'games': 0})
                else:
                    shown = c['games'] >= min_games and c['win_pct'] is not None
                    cells.append({'games': c['games'], 'wins': c['wins'], 'losses': c['decided'] - c['wins'],
                                  'win_pct': c['win_pct'], 'shown': shown, 'opp': b,
                                  'style': diverging_style(c['win_pct']) if shown else ''})
            rows.append({'character': a, 'games': matrix['played'].get(a.id, 0), 'cells': cells})
        ctx['matrix_chars'] = chars
        ctx['matrix_rows'] = rows
        ctx['matrix_hidden'] = max(0, len(matrix['characters']) - len(chars))

        picks = game_stats.stage_pick_frequency(scope)
        ctx['stage_picks'] = picks
        ctx['stage_pick_height'] = 60 + 30 * len(picks)
        ctx['stage_pick_json'] = json.dumps([{'label': p['stage'].name if p['stage'] else '?',
                                              'games': p['games'], 'pct': p['pct']} for p in picks])

        legal = list(Stage.objects.filter(is_legal=True).order_by('name'))
        rates = game_stats.character_stage_win_rates(scope)
        stage_rows = []
        for ch in matrix['characters'][:STAGE_TABLE_MAX_CHARACTERS]:
            cells = []
            for st in legal:
                c = rates.get((ch.id, st.id))
                shown = bool(c) and c['games'] >= min_games and c['win_pct'] is not None
                cells.append({'stage': st, 'games': c['games'] if c else 0, 'win_pct': c['win_pct'] if c else None,
                              'wins': c['wins'] if c else 0, 'losses': (c['decided'] - c['wins']) if c else 0,
                              'shown': shown, 'style': diverging_style(c['win_pct']) if shown else ''})
            stage_rows.append({'character': ch, 'cells': cells})
        ctx['legal_stages'] = legal
        ctx['stage_rows'] = stage_rows
    return render(request, 'main/stages/analytics_stages.html', ctx)


def _years():
    return sorted({d.year for d in Tournament.objects.dates('date', 'year')}, reverse=True)


@feature_required('stage_analytics')
def player_stages_tab(request, pk):
    player = get_object_or_404(Player, pk=pk)
    scope = _scope_from_request(request, default_region='all')
    cov = game_stats.coverage(scope, player_id=pk)
    ctx = {'player': player, 'scope': scope, 'coverage': cov, 'available_seasons': _seasons()}
    if cov['games']:
        ctx['stage_records'] = game_stats.player_stage_records(pk, scope)
        usage = game_stats.player_character_usage(pk, scope)
        ctx['usage'] = usage
        ctx['vs_characters'] = game_stats.player_vs_characters(pk, scope)
        # Stacked usage by year: the most used characters keep a fixed colour, the rest fold into Other.
        top = [u for u in usage['overall'] if u['character']][:len(SERIES)]
        top_ids = {u['id'] for u in top}
        datasets = [{'label': u['character'].name, 'color': SERIES[i],
                     'data': [usage['by_year'].get(u['id'], {}).get(y, 0) for y in usage['years']]}
                    for i, u in enumerate(top)]
        other = [sum(n for cid, years in usage['by_year'].items() if cid not in top_ids
                     for yr, n in years.items() if yr == y) for y in usage['years']]
        if any(other):
            datasets.append({'label': 'Other', 'color': OTHER_COLOR, 'data': other})
        for u in usage['overall']:
            u['color'] = next((d['color'] for d in datasets if u['character'] and d['label'] == u['character'].name),
                              OTHER_COLOR)
        ctx['usage_json'] = json.dumps({'years': usage['years'], 'datasets': datasets})
        for r in ctx['stage_records'] + ctx['vs_characters']:
            # Colour only records with enough games; a 2-0 shouldn't look like a strong result.
            r['style'] = diverging_style(r['win_pct']) if r['games'] >= PLAYER_MIN_GAMES else ''
    return render(request, 'main/stages/player_stages_tab.html', ctx)


@feature_required('analytics_access', 'stage_analytics')
def h2h_stage_record(request):
    p1_id, p2_id = _int(request, 'p1'), _int(request, 'p2')
    if not p1_id or not p2_id or p1_id == p2_id:
        return HttpResponse('')
    p1 = get_object_or_404(Player, pk=p1_id)
    p2 = get_object_or_404(Player, pk=p2_id)
    scope = game_stats.make_scope(season=_int(request, 'season'), region='all')
    cov = game_stats.coverage(scope, player_id=p1_id, opponent_id=p2_id)
    if not cov['total_sets']:
        return HttpResponse('')  # they never played: nothing to add to the H2H tab
    rows = game_stats.head_to_head_stages(p1_id, p2_id, scope) if cov['games'] else []
    return render(request, 'main/stages/h2h_stage_record.html',
                  {'p1': p1, 'p2': p2, 'coverage': cov, 'rows': rows})
