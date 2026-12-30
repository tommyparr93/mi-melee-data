"""Stage and character statistics from Game rows.

Every function runs a small number of GROUP BY queries and folds at most a few
hundred result rows in Python (26 characters x 30 stages at worst), so memory
stays flat however many games there are.

Scope (the `scope` dict, built by make_scope):
    season    PRSeason id: tournament__pr_season_id
    year      tournament year
    pr_only   the site's PR rules: Set.pr_eligible, both players pr_eligible and the
              tournament in a PR season (the selected one, if any)
    region    'mi_events' (default): tournaments in Michigan (Tournament.region_code 7).
              Most Player rows have no region, so "Michigan players" is taken to mean
              "games at Michigan events".
              'mi_players': both players marked Michigan (Player.region_code 7).
              'all': no region filter.
    sets      only these Set ids (the player page's PR view picks its own)
    close     only sets where both players had 40% to 60% odds beforehand (CLOSE_ODDS, from their Elo).
              Without it a character's win rate mostly shows how good its players are: Fox beats Marth in
              66% of all games at Michigan events. Sets without a rating are left out.

A game's winner is stored as a Player, so "player 1 won" is winner_id = set.player1_id.
Games whose winner is empty count towards pick rates and usage but not win rates.
Mirror matches are left out of character win rates (they are always 50%).
"""
from collections import defaultdict

from django.db.models import Case, Count, F, IntegerField, Q, When
from django.db.models.functions import ExtractYear

from .models import MICHIGAN_REGION_CODE, Character, Game, Set, Stage
from .query_params import safe_year

REGIONS = ('mi_events', 'mi_players', 'all')
SOURCES = ('replay', 'startgg', 'manual')
CLOSE_ODDS = (0.4, 0.6)


def make_scope(season=None, year=None, pr_only=False, region='mi_events', close=False, sets=None):
    return {'season': season, 'year': safe_year(year), 'pr_only': bool(pr_only),
            'region': region if region in REGIONS else 'mi_events', 'close': bool(close), 'sets': sets}


def set_filter(scope=None, prefix=''):
    """Q over Set fields for the scope. prefix='set__' applies it to Game."""
    scope = scope or make_scope(region='all')
    p = prefix
    q = Q(**{f'{p}player1_score__gte': 0, f'{p}player2_score__gte': 0})  # no DQs
    if scope.get('season'):
        q &= Q(**{f'{p}tournament__pr_season_id': scope['season']})
    if scope.get('year'):
        q &= Q(**{f'{p}tournament__date__year': scope['year']})
    if scope.get('pr_only'):
        q &= Q(**{f'{p}pr_eligible': True, f'{p}player1__pr_eligible': True,
                  f'{p}player2__pr_eligible': True, f'{p}tournament__pr_season__isnull': False})
    if scope.get('sets') is not None:
        q &= Q(**{f'{p}id__in': scope['sets']})
    if scope.get('close'):
        q &= Q(**{f'{p}rating__player1_expected__range': CLOSE_ODDS})
    region = scope.get('region', 'all')
    if region == 'mi_events':
        q &= Q(**{f'{p}tournament__region_code_id': MICHIGAN_REGION_CODE})
    elif region == 'mi_players':
        q &= Q(**{f'{p}player1__region_code_id': MICHIGAN_REGION_CODE,
                  f'{p}player2__region_code_id': MICHIGAN_REGION_CODE})
    return q


def _player_q(player_id, prefix=''):
    return Q(**{f'{prefix}player1_id': player_id}) | Q(**{f'{prefix}player2_id': player_id})


def games_in_scope(scope=None, player_id=None):
    qs = Game.objects.filter(set_filter(scope, 'set__'))
    if player_id:
        qs = qs.filter(_player_q(player_id, 'set__'))
    return qs


def _pct(wins, games):
    return round(wins * 100.0 / games, 1) if games else None


# --- Coverage ------------------------------------------------------------------

def coverage(scope=None, player_id=None, opponent_id=None):
    """How many sets in scope have game data, by source.

    {'total_sets', 'sets_with_games', 'percent', 'games', 'by_source': {source: sets}}
    A set with games from two sources counts once in sets_with_games and once per source.
    """
    sets = Set.objects.filter(set_filter(scope))
    if player_id:
        sets = sets.filter(_player_q(player_id))
    if opponent_id:
        sets = sets.filter(_player_q(opponent_id))
    total = sets.count()
    games = Game.objects.filter(set__in=sets.values('id'))
    agg = games.aggregate(sets_with=Count('set', distinct=True), games=Count('id'))
    by_source = {s: 0 for s in SOURCES}
    for row in games.values('source').annotate(n=Count('set', distinct=True)):
        by_source[row['source']] = row['n']
    return {'total_sets': total, 'sets_with_games': agg['sets_with'], 'games': agg['games'],
            'percent': _pct(agg['sets_with'], total) or 0.0, 'by_source': by_source}


# --- Lookups -------------------------------------------------------------------

def _stages():
    return {s.id: s for s in Stage.objects.all()}


def _characters():
    return {c.id: c for c in Character.objects.all()}


def _stage_label(stage):
    return stage.short_name or stage.name


# --- Player --------------------------------------------------------------------

def _mine(player_id, p1_field, p2_field):
    return Case(When(set__player1_id=player_id, then=F(p1_field)), default=F(p2_field),
                output_field=IntegerField())


def player_stage_records(player_id, scope=None):
    """[{stage, label, games, wins, losses, win_pct}] most played first. Unknown stage is left out."""
    rows = (games_in_scope(scope, player_id).exclude(stage=None).values('stage')
            .annotate(games=Count('id'), wins=Count('id', filter=Q(winner_id=player_id)),
                      decided=Count('id', filter=Q(winner__isnull=False))))
    stages = _stages()
    out = []
    for r in rows:
        st = stages.get(r['stage'])
        losses = r['decided'] - r['wins']
        out.append({'stage': st, 'label': _stage_label(st) if st else '?', 'games': r['games'],
                    'wins': r['wins'], 'losses': losses, 'win_pct': _pct(r['wins'], r['decided'])})
    out.sort(key=lambda x: (-x['games'], x['label']))
    return out


def player_character_usage(player_id, scope=None):
    """{'overall': [{character, games, pct}], 'years': [y, ...], 'by_year': {char_id: {year: games}}}."""
    rows = (games_in_scope(scope, player_id)
            .annotate(my_char=_mine(player_id, 'player1_character_id', 'player2_character_id'),
                      year=ExtractYear('set__tournament__date'))
            .exclude(my_char=None).values('my_char', 'year').annotate(games=Count('id')))
    chars = _characters()
    totals, by_year, years = defaultdict(int), defaultdict(dict), set()
    for r in rows:
        totals[r['my_char']] += r['games']
        if r['year']:
            by_year[r['my_char']][r['year']] = r['games']
            years.add(r['year'])
    grand = sum(totals.values())
    overall = [{'character': chars.get(cid), 'id': cid, 'games': n, 'pct': _pct(n, grand)}
               for cid, n in sorted(totals.items(), key=lambda kv: -kv[1])]
    return {'overall': overall, 'years': sorted(years), 'by_year': dict(by_year), 'total': grand}


def player_vs_characters(player_id, scope=None):
    """Record against each opposing character: [{character, games, wins, losses, win_pct}]."""
    rows = (games_in_scope(scope, player_id)
            .annotate(opp_char=_mine(player_id, 'player2_character_id', 'player1_character_id'))
            .exclude(opp_char=None).values('opp_char')
            .annotate(games=Count('id'), wins=Count('id', filter=Q(winner_id=player_id)),
                      decided=Count('id', filter=Q(winner__isnull=False))))
    chars = _characters()
    out = [{'character': chars.get(r['opp_char']), 'games': r['games'], 'wins': r['wins'],
            'losses': r['decided'] - r['wins'], 'win_pct': _pct(r['wins'], r['decided'])} for r in rows]
    out.sort(key=lambda x: (-x['games'], x['character'].name if x['character'] else ''))
    return out


def head_to_head_stages(p1_id, p2_id, scope=None):
    """Stage record between two players, from p1's side: [{stage, label, games, p1_wins, p2_wins}]."""
    qs = games_in_scope(scope).filter(
        Q(set__player1_id=p1_id, set__player2_id=p2_id) | Q(set__player1_id=p2_id, set__player2_id=p1_id))
    rows = (qs.exclude(stage=None).values('stage')
            .annotate(games=Count('id'), p1_wins=Count('id', filter=Q(winner_id=p1_id)),
                      p2_wins=Count('id', filter=Q(winner_id=p2_id))))
    stages = _stages()
    out = [{'stage': stages.get(r['stage']), 'label': _stage_label(stages[r['stage']]) if r['stage'] in stages else '?',
            'games': r['games'], 'p1_wins': r['p1_wins'], 'p2_wins': r['p2_wins']} for r in rows]
    out.sort(key=lambda x: (-x['games'], x['label']))
    return out


# --- Global --------------------------------------------------------------------

def _p1_won():
    return Q(winner_id=F('set__player1_id'))


def _p2_won():
    return Q(winner_id=F('set__player2_id'))


def matchup_matrix(scope=None):
    """Character vs character results, mirrors excluded.

    Returns {'characters': [Character, ...] ordered by games played,
             'cells': {(row_char_id, col_char_id): {'games', 'wins', 'win_pct'}}}
    where wins are the row character's. cells[a, b].wins + cells[b, a].wins equals
    the decided games between them.
    """
    rows = (games_in_scope(scope).exclude(player1_character=None).exclude(player2_character=None)
            .exclude(player1_character=F('player2_character'))
            .values('player1_character', 'player2_character')
            .annotate(games=Count('id'), p1_wins=Count('id', filter=_p1_won()),
                      p2_wins=Count('id', filter=_p2_won())))
    cells = defaultdict(lambda: {'games': 0, 'wins': 0, 'decided': 0})
    played = defaultdict(int)
    for r in rows:
        a, b = r['player1_character'], r['player2_character']
        decided = r['p1_wins'] + r['p2_wins']
        for x, y, w in ((a, b, r['p1_wins']), (b, a, r['p2_wins'])):
            c = cells[(x, y)]
            c['games'] += r['games']
            c['wins'] += w
            c['decided'] += decided
        played[a] += r['games']
        played[b] += r['games']
    for c in cells.values():
        c['win_pct'] = _pct(c['wins'], c['decided'])
    chars = _characters()
    order = [chars[cid] for cid, _ in sorted(played.items(), key=lambda kv: -kv[1]) if cid in chars]
    return {'characters': order, 'cells': dict(cells), 'played': dict(played)}


def stage_pick_frequency(scope=None):
    """[{stage, label, games, pct}] for games with a known stage, most picked first."""
    rows = games_in_scope(scope).exclude(stage=None).values('stage').annotate(games=Count('id'))
    stages = _stages()
    total = sum(r['games'] for r in rows)
    out = [{'stage': stages.get(r['stage']), 'label': _stage_label(stages[r['stage']]) if r['stage'] in stages else '?',
            'games': r['games'], 'pct': _pct(r['games'], total)} for r in rows]
    out.sort(key=lambda x: -x['games'])
    return out


def character_stage_win_rates(scope=None):
    """Win rate of each character on each stage, mirrors excluded.

    {(char_id, stage_id): {'games', 'wins', 'decided', 'win_pct'}}
    """
    base = (games_in_scope(scope).exclude(stage=None).exclude(player1_character=None)
            .exclude(player2_character=None).exclude(player1_character=F('player2_character')))
    cells = defaultdict(lambda: {'games': 0, 'wins': 0, 'decided': 0})
    decided = Q(winner__isnull=False)
    for side, won in (('player1_character', _p1_won()), ('player2_character', _p2_won())):
        for r in base.values(side, 'stage').annotate(games=Count('id'), wins=Count('id', filter=won),
                                                     decided=Count('id', filter=decided)):
            c = cells[(r[side], r['stage'])]
            c['games'] += r['games']
            c['wins'] += r['wins']
            c['decided'] += r['decided']
    for c in cells.values():
        c['win_pct'] = _pct(c['wins'], c['decided'])
    return dict(cells)

