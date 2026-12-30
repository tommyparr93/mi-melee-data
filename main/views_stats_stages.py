"""The Characters and stages tab of the Stats page. The numbers come from game_stats.py.

Win rates count close matches only (40% to 60% odds), unless ?close=0: counting every match mostly shows who
has the stronger players, not which character does better. Stage picks always count every game.
"""
from . import game_stats
from .models import Stage
from .stats_book import kept
from .views_stages import MATRIX_MAX_CHARACTERS, STAGE_TABLE_MAX_CHARACTERS, _game_data_version

REGIONS = (('mi_events', 'Michigan events'), ('mi_players', 'Michigan players only'), ('all', 'All events'))
MIN_GAMES, MIN_GAMES_OPTIONS = 20, (1, 3, 5, 10, 20, 50)
FULL = 30       # points away from an even 50% where a cell's color is at its strongest


def cell(found, min_games):
    """One win rate with its color, or only the game count when there are too few games."""
    if not found or not found['games']:
        return {'games': 0}
    rate = found['win_pct']
    out = {'games': found['games'], 'wins': found['wins'], 'losses': found['decided'] - found['wins']}
    if found['games'] < min_games or rate is None:
        return out
    return {**out, 'rate': rate, 'shown': round(rate), 'way': 'up' if rate > 50 else 'down' if rate < 50 else '',
            'strength': round(min(abs(rate - 50) / FULL, 1), 2)}


def tables(scope, min_games, close):
    out = {'coverage': game_stats.coverage(scope)}
    if not out['coverage']['games']:
        return out
    matrix = game_stats.matchup_matrix(scope)       # every game: which characters to show, and in what order
    fair = {**scope, 'close': True} if close else scope
    cells = game_stats.matchup_matrix(fair)['cells'] if close else matrix['cells']
    rates = game_stats.character_stage_win_rates(fair)
    chars = matrix['characters'][:MATRIX_MAX_CHARACTERS]
    legal = list(Stage.objects.filter(is_legal=True).order_by('name'))
    picks = game_stats.stage_pick_frequency(scope)
    most = picks[0]['games'] if picks else 0
    return {
        **out, 'counted': game_stats.games_in_scope(fair).count(), 'chars': chars, 'all_chars': len(matrix['characters']), 'legal': legal,
        'matchups': [{'char': a, 'games': matrix['played'].get(a.id, 0),
                      'cells': [{'same': True} if a.id == b.id else {'other': b, **cell(cells.get((a.id, b.id)), min_games)}
                                for b in chars]} for a in chars],
        'picks': [{**pick, 'width': round(100 * pick['games'] / most, 1)} for pick in picks],
        'by_stage': [{'char': char, 'cells': [{'other': stage, **cell(rates.get((char.id, stage.id)), min_games)} for stage in legal]}
                     for char in matrix['characters'][:STAGE_TABLE_MAX_CHARACTERS]]}


def stages_tab(request, page):
    params = request.GET
    season = page['season'].id if page['season'] else None
    pr_only = params.get('pr_only') in ('1', 'on', 'true')
    scope = game_stats.make_scope(season=season, year=page['year'], pr_only=pr_only, region=params.get('region') or 'mi_events')
    wanted = params.get('min_games') or ''
    min_games = int(wanted) if wanted.isdigit() and int(wanted) in MIN_GAMES_OPTIONS else MIN_GAMES
    close = params.get('close') != '0'       # on unless switched off
    key = f"games:{_game_data_version()}:{season}:{page['year']}:{pr_only}:{scope['region']}:{min_games}:{close}"
    return {
        **kept(key, lambda: tables(scope, min_games, close)), 'close': close,
        'region': scope['region'], 'regions': REGIONS, 'pr_only': pr_only,
        'min_games': min_games, 'min_choices': MIN_GAMES_OPTIONS,
        'own': {'region': scope['region'] if scope['region'] != 'mi_events' else None, 'pr_only': pr_only and '1',
                'min_games': min_games if min_games != MIN_GAMES else None, 'close': None if close else '0'}}
