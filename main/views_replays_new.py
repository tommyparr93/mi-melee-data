"""Replays on the new look: browse, watch, the piece for a player's page, and uploads.

The old pages are views_replays.py and views_replay_upload.py. Files, downloads, the viewer page,
daily limits and permission checks still live there; this file only draws them the new way. The
same switches decide who sees what (`replays_public`, `replay_downloads`, `replay_upload`).
"""
import re
from urllib.parse import urlencode

from django.core.paginator import Paginator
from django.db.models import (Case, Count, Exists, F, FloatField, IntegerField, OuterRef, Q, Sum, Value, When)
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.cache import patch_vary_headers
from django.views.decorators.http import require_GET

from . import views_replays as old
from .models import MICHIGAN_REGION_CODE, Player, ReplayGame, ReplayPlayerGame, ReplaySet, Tournament
from .query_params import safe_date
from .replays.constants import LEGAL_STAGES, character_name, stage_name
from .site_settings import can_upload_replays, feature_enabled, feature_required
from .templatetags.ui import show_name

PER_PAGE = 20
MAIN_BRACKET = 'melee singles'      # how the usual export names the main event


# --- Shared by the list, the panel, the watch page and the player's tab ------------------

def _late():
    """How far into a bracket a round is, from its code (WR1, LSF, GF ...): bigger is later."""
    named = {'GFR': 100, 'GF': 99, 'LF': 95, 'WF': 92, 'LSF': 90, 'LQF': 85, 'WSF': 80, 'WQF': 70}
    whens = [When(round_code=code, then=Value(n)) for code, n in named.items()]
    for n in range(1, 13):
        whens += [When(round_code=f'LR{n}', then=Value(25 + n * 3)), When(round_code=f'WR{n}', then=Value(23 + n * 3))]
    return Case(*whens, default=Value(0), output_field=IntegerField())


def _seconds(frames):
    return None if not frames else max(frames + old.PLAYABLE_FRAME_OFFSET, 0) // 60


def _clock(seconds):
    return '' if seconds is None else f'{seconds // 60}:{seconds % 60:02d}'


def bracket_name(rs):
    return 'Singles' if rs.bracket.lower() == MAIN_BRACKET else rs.bracket


def _score(rs):
    """(player 1's, player 2's) games won: what the replays say, else the site's own score."""
    if rs.p1_score is not None and rs.p2_score is not None:
        return rs.p1_score, rs.p2_score
    s = rs.set
    if s is None or s.player1_score is None or s.player2_score is None:
        return None
    return (s.player2_score, s.player1_score) if rs.player1_id and s.player2_id == rs.player1_id else (s.player1_score, s.player2_score)


def set_rows(sets, show_elo):
    """Replay sets as rows with the winner first. Each side has `player`, `name`, `chars`, `score` and
    `elo` (before the set); `delta` and `odds` are the winner's. Needs `set__rating` and players loaded."""
    icons = old.character_icons()
    cards = old._set_cards(sets, icons)
    lengths = dict(ReplayGame.objects.filter(replay_set__in=sets).values_list('replay_set').annotate(Sum('duration_frames')).order_by())
    rows = []
    for card in cards:
        rs = card['rs']
        score = _score(rs)
        none = {'elo': None, 'after': None, 'delta': None, 'odds': None}
        sides = [dict(card['left'], **none, score=score and score[0]), dict(card['right'], **none, score=score and score[1])]
        rating = getattr(rs.set, 'rating', None) if show_elo and rs.set_id else None
        if rating:
            one = (rating.player1_before, rating.player1_after, rating.player1_expected)
            two = (rating.player2_before, rating.player2_after, 1 - rating.player1_expected)
            if rs.player1_id and rs.player1_id == rs.set.player2_id:
                one, two = two, one
            for side, (before, after, chance) in zip(sides, (one, two)):
                side.update(elo=before, after=after, delta=after - before, odds=round(100 * chance))
        decided = bool(score) and score[0] != score[1]
        flipped = decided and score[1] > score[0]
        if flipped:
            sides.reverse()
        frames = lengths.get(rs.id)
        rows.append({
            'rs': rs, 'url': card['url'], 'win': sides[0], 'lose': sides[1], 'score': score, 'decided': decided, 'flipped': flipped,
            'round': card['round_text'], 'games': card['games'], 'length': _clock(_seconds(frames)) if frames else '',
            'stages': list(dict.fromkeys(card['stages'])), 'bracket': bracket_name(rs)})
    return rows


def _loaded(sets):
    return sets.select_related('tournament', 'set__rating', 'player1', 'player2')


# --- Browse --------------------------------------------------------------------------------

SORTS = {'recent': 'Newest first', 'oldest': 'Oldest first', 'upset': 'Biggest upsets', 'elo': 'Most Elo won',
         'long': 'Longest', 'games': 'Most games'}
DAMAGE = (40, 60, 80, 100)


def _winners(field1, field2):
    """A SetRating number read from the winner's side."""
    return Case(When(set__winner_id=F('set__player1_id'), then=field1), When(set__winner_id=F('set__player2_id'), then=field2),
                default=None, output_field=FloatField())


def _ordered(qs, sort):
    newest = ['-tournament__date', '-tournament_id']
    if sort == 'upset':
        return qs.annotate(x=_winners(F('set__rating__player1_expected'), 1 - F('set__rating__player1_expected'))).order_by(F('x').asc(nulls_last=True), *newest, 'id')
    if sort == 'elo':
        return qs.annotate(x=_winners(F('set__rating__player1_after') - F('set__rating__player1_before'),
                                      F('set__rating__player2_after') - F('set__rating__player2_before'))).order_by(F('x').desc(nulls_last=True), *newest, 'id')
    if sort == 'long':
        return qs.annotate(x=Sum('games__duration_frames')).order_by(F('x').desc(nulls_last=True), *newest, 'id')
    if sort == 'games':
        return qs.annotate(x=Count('games')).order_by('-x', *newest, 'id')
    # Event by event: its main bracket first, and finals before round one.
    main = Exists(ReplaySet.objects.filter(tournament=OuterRef('tournament'), bracket=OuterRef('bracket'), set__isnull=False))
    day = newest if sort == 'recent' else ['tournament__date', 'tournament_id']
    return qs.annotate(main=main, late=_late()).order_by(*day, '-main', 'bracket', '-late', 'id')


def _fitting_games(character, against, stage):
    """The single games that fit, so "Fox against Marth on Battlefield" only finds sets that had that game.
    None when nothing is asked of a game."""
    if character is None and against is None and stage is None:
        return None
    games = ReplayGame.objects.all()
    if stage is not None:
        games = games.filter(stage_id=stage)
    played = ReplayPlayerGame.objects.filter(game=OuterRef('pk'))
    if character is not None and character == against:
        both = played.filter(character_id=character).order_by().values('game').annotate(n=Count('id')).filter(n__gt=1)
        return games.filter(Exists(both))
    for wanted in (character, against):
        if wanted is not None:
            games = games.filter(Exists(played.filter(character_id=wanted)))
    return games


def _choices(visible, params_event):
    """What the filter menus offer: only events, characters and stages that have a replay."""
    icons = old.character_icons()
    events = list(Tournament.objects.filter(replay_sets__in=visible).distinct().order_by('-date', '-id').only('id', 'name', 'date')[:300])
    if params_event and not any(e.id == params_event for e in events):
        events += Tournament.objects.filter(pk=params_event).only('id', 'name', 'date')
    chars = ReplayPlayerGame.objects.filter(game__replay_set__in=visible, character_id__isnull=False).values_list('character_id', flat=True).distinct().order_by()
    stages = ReplayGame.objects.filter(replay_set__in=visible, stage_id__isnull=False).values_list('stage_id', flat=True).distinct().order_by()
    return {'events': events, 'characters': [old._char(c, icons) for c in sorted(chars, key=character_name)],
            'stages': [(s, stage_name(s)) for s in sorted(stages, key=lambda s: (s not in LEGAL_STAGES, stage_name(s)))]}


def _group(rows, before, counts):
    """Rows under one heading for each event and bracket. `before` is the heading "Show more" was clicked under."""
    groups = []
    for row in rows:
        key = f"{row['rs'].tournament_id}|{row['rs'].bracket}"
        if not groups or groups[-1]['key'] != key:
            groups.append({'key': key, 'event': row['rs'].tournament, 'bracket': row['bracket'], 'rows': [],
                           'count': counts.get((row['rs'].tournament_id, row['rs'].bracket)), 'joined': not groups and key == before})
        groups[-1]['rows'].append(row)
    return groups


@require_GET
@feature_required('replays_public')
def browse(request):
    """/replays/. Same filter names as the old page, so shared links keep working, plus `vs`."""
    params, number = request.GET, old._int
    show_elo = feature_enabled('elo_page', request.user)
    visible = old.visible_replay_sets(request.user)
    sorts = {k: v for k, v in SORTS.items() if show_elo or k not in ('upset', 'elo')}
    f = {'q': (params.get('q') or '').strip()[:60], 'character': number(params.get('character')), 'vs': number(params.get('vs')),
         'tournament': number(params.get('tournament')), 'stage': number(params.get('stage')), 'min_damage': number(params.get('min_damage')),
         'date_from': (params.get('date_from') or '').strip()[:10], 'date_to': (params.get('date_to') or '').strip()[:10],
         'region': 'all' if params.get('region') == 'all' else '', 'sort': params.get('sort') if params.get('sort') in sorts else 'recent'}
    for name in ('date_from', 'date_to'):
        if not safe_date(f[name]):
            f[name] = ''

    found = visible
    if not f['region'] and not f['tournament']:
        found = found.filter(tournament__region_code_id=MICHIGAN_REGION_CODE)
    if f['q']:
        found = found.filter(Q(player1__name__icontains=f['q']) | Q(player2__name__icontains=f['q'])
                             | Q(p1_tag__icontains=f['q']) | Q(p2_tag__icontains=f['q']))
    if f['tournament']:
        found = found.filter(tournament_id=f['tournament'])
    if f['date_from']:
        found = found.filter(tournament__date__gte=f['date_from'])
    if f['date_to']:
        found = found.filter(tournament__date__lte=f['date_to'])
    fitting = _fitting_games(f['character'], f['vs'], f['stage'])
    if fitting is not None:
        found = found.filter(id__in=fitting.values('replay_set_id'))
    if f['min_damage']:
        found = found.filter(id__in=old._sets_with_min_damage(list(found.values_list('id', flat=True)), f['min_damage']))

    page = Paginator(_loaded(_ordered(found, f['sort'])), PER_PAGE).get_page(params.get('page'))
    rows = set_rows(list(page.object_list), show_elo)
    grouped = f['sort'] in ('recent', 'oldest')
    games = (fitting if fitting is not None else ReplayGame.objects).filter(replay_set__in=found)
    counts = {(event, bracket): n for event, bracket, n in found.order_by().values_list('tournament_id', 'bracket').annotate(n=Count('id'))} if grouped else {}
    groups = _group(rows, params.get('after', ''), counts) if grouped else [{'key': '', 'rows': rows, 'joined': True}] if rows else []

    kept = {k: v for k, v in f.items() if v not in ('', None) and (k, v) != ('sort', 'recent')}
    target = None if request.headers.get('HX-History-Restore-Request') else request.headers.get('HX-Target')
    context = {
        'f': f, 'groups': groups, 'rows': rows, 'grouped': grouped, 'page': page, 'total': page.paginator.count, 'game_total': games.count(),
        'show_elo': show_elo, 'filtered': bool(kept), 'page_query': urlencode(kept), 'next_after': groups[-1]['key'] if grouped and groups else '',
        'versus': _versus(games, f['character'], f['vs']), 'adding': target == 'more', 'swapped': target == 'list',
        'event': Tournament.objects.filter(pk=f['tournament']).first() if f['tournament'] else None}
    if target not in ('list', 'more'):
        context.update(_choices(visible, f['tournament']), sorts=sorts.items(), damages=DAMAGE,
                       can_upload=can_upload_replays(request.user) and feature_enabled('replay_upload'),
                       in_use=[k for k in ('stage', 'min_damage', 'date_from', 'date_to', 'region') if k in kept])
    response = render(request, 'main/ui/_replays_list.html' if target in ('list', 'more') else 'main/ui/replays_browse.html', context)
    patch_vary_headers(response, ['HX-Target'])
    return response


def _versus(games, one, two):
    """[(character, games won)] for a matchup of two different characters, else None."""
    if one is None or two is None or one == two:
        return None
    won = dict(ReplayPlayerGame.objects.filter(game__in=games, won=True, character_id__in=(one, two))
               .order_by().values_list('character_id').annotate(n=Count('id')))
    return [(character_name(c), won.get(c, 0)) for c in (one, two)] if won else None


def _game_rows(rs, row):
    """Each game of a set for the panel: stage, who won, stocks left, length."""
    icons, out = old.character_icons(), []
    for game in rs.games.order_by('game_number').prefetch_related('players'):
        left, right = old._sides_for_game(rs, list(game.players.all()))
        won = next((i for i, pg in enumerate((left, right)) if pg is not None and pg.won), None)
        pg = (left, right)[won] if won is not None else None
        out.append({'number': game.game_number, 'stage': stage_name(game.stage_id) if game.stage_id is not None else 'Unknown stage',
                    'stage_id': game.stage_id, 'length': _clock(_seconds(game.duration_frames)),
                    'who': row['win' if (won == 1) == row['flipped'] else 'lose'] if pg else None,
                    'char': old._char(pg.character_id, icons) if pg and pg.character_id is not None else None,
                    'stocks': pg.stocks_remaining if pg else None})
    return out


@require_GET
@feature_required('replays_public')
def peek(request, pk):
    """The panel beside the list: who played, what it was worth, and each game."""
    rs = get_object_or_404(_loaded(old.visible_replay_sets(request.user)), pk=pk)
    row = set_rows([rs], feature_enabled('elo_page', request.user))[0]
    return render(request, 'main/ui/_replays_peek.html', {'row': row, 'rs': rs, 'event': rs.tournament, 'games': _game_rows(rs, row)})


# --- Watch -----------------------------------------------------------------------------------

# The columns of the games table: heading, the old stats table's label, class (which ones drop out
# when there is less room), what it means. Every stat is still in the full table below it.
GAME_COLUMNS = (('Damage', 'Damage dealt', '', 'Damage dealt'), ('Neutral won', 'Neutral wins', '', 'Times they opened the other player up'),
                ('Openings per kill', 'Openings / kill', 'c-o c-x', 'Fewer is better'), ('L-cancels', 'L-cancel %', 'c-o', 'Share of L-cancels hit'),
                ('Inputs a minute', 'Inputs / min', 'c-o c-x', 'How busy their hands were'))
_COMBO = re.compile(r'^(\d+)-hit (?:kill )?conversion, (\d+%)(?:: (.*))?$')


def moments(highlights, names):
    """The stored highlights as moments: a stock and the hits that took it are one, not two.
    `names` is {'left': name, 'right': name}."""
    out = []
    for h in highlights:
        combo = _COMBO.match(h['label'])
        moment = {**{k: h[k] for k in ('seek', 'start', 'end', 'time', 'side')}, 'ko': h['type'] == 'kill', 'name': h['label'],
                  'moves': '', 'who': names.get(h['side'], '')}
        if combo:
            hits, damage, moves = combo.groups()
            moment.update(name=f"{hits} hit{'' if hits == '1' else 's'}, {damage}", moves=(moves or '').replace(' > ', ', '))
        elif h['damage'] and f"{h['damage']}%" not in h['label']:
            moment['moves'] = f"{h['damage']}%"
        same = next((m for m in out if m['ko'] != moment['ko'] and (m['start'], m['side']) == (h['start'], h['side'])), None)
        if same is None:
            out.append(moment)
            continue
        stock, hits = (moment, same) if moment['ko'] else (same, moment)
        same.update(ko=True, name=stock['name'], moves=f"{hits['name']}: {hits['moves']}" if hits['moves'] else hits['name'],
                    end=max(same['end'], moment['end']))
    return out


def _turned(stats, flipped):
    """The old stats table's rows, winner of the set first."""
    if not flipped:
        return stats
    other = {'left': 'right', 'right': 'left', None: None}
    return [{**row, 'left': row['right'], 'right': row['left'], 'better': other[row['better']]} for row in stats]


def _columns(stats):
    by_label = {row['label']: row for row in stats}
    # More inputs isn't better or worse, so that pair is never bold.
    return [{'cls': cls, 'row': by_label.get(label), 'plain': label == 'Inputs / min'} for _, label, cls, _ in GAME_COLUMNS]


def _more_from(rs, request, show_elo):
    """Other replays from the same event with either of these players, latest rounds first."""
    who = Q()
    for player, tag in ((rs.player1_id, rs.p1_tag), (rs.player2_id, rs.p2_tag)):
        if player:
            who |= Q(player1_id=player) | Q(player2_id=player)
        elif tag:
            who |= Q(p1_tag__iexact=tag) | Q(p2_tag__iexact=tag)
    if not who:
        return []
    found = old.visible_replay_sets(request.user).filter(who, tournament_id=rs.tournament_id).exclude(pk=rs.pk)
    return set_rows(list(_loaded(found.annotate(late=_late()).order_by('-late', 'id'))[:6]), show_elo)


def _watch(request, rs):
    show_elo = feature_enabled('elo_page', request.user)
    row = set_rows([rs], show_elo)[0]
    context = old._watch_context(request, rs)       # the same games, stats, links and permissions as the old page
    flipped = row['flipped']
    names = {side: show_name(context[side]['player'] or context[side]['name']) for side in ('left', 'right')}
    first, second = ('right', 'left') if flipped else ('left', 'right')
    for game, sent in zip(context['games'], context['client']['games']):
        game['moments'] = moments(game['highlights'], names)
        last = (game['last_frame'] or 0) - old.FIRST_FRAME
        for moment in game['moments']:
            moment['at'] = round(100 * min(max(moment['start'] - old.FIRST_FRAME, 0) / last, 1), 2) if last > 0 else 0
        sent['highlights'] = [{k: m[k] for k in ('seek', 'start', 'end')} for m in game['moments']]
        game['stats'] = _turned(game['stats'], flipped)
        stocks = next((r for r in game['stats'] if r['label'] == 'Stocks left'), {})
        game['sides'] = [{'char': game[side]['char'], 'name': names[side], 'won': game['winner'] == side, 'stocks': stocks.get(key)}
                         for side, key in ((first, 'left'), (second, 'right'))]
        game['columns'] = _columns(game['stats'])
    total = _turned(context['total_stats'], flipped)
    context.update({
        'row': row, 'show_elo': show_elo, 'names': [names[first], names[second]], 'bracket': row['bracket'],
        'columns': GAME_COLUMNS, 'total_stats': total, 'total_columns': _columns(total), 'more': _more_from(rs, request, show_elo)})
    return render(request, 'main/ui/replays_watch.html', context)


@require_GET
@feature_required('replays_public')
def watch_set(request, set_id):
    """Watch page for a set in our results that has a replay."""
    return _watch(request, get_object_or_404(old._watch_queryset(request), set_id=set_id))


@require_GET
@feature_required('replays_public')
def watch_replay(request, pk):
    """Watch page for a side bracket set. One that is linked to a set moves to that set's address."""
    rs = get_object_or_404(old._watch_queryset(request), pk=pk)
    if rs.set_id:
        query = request.GET.urlencode()
        return redirect(reverse('replay_set_watch', args=[rs.set_id]) + (f'?{query}' if query else ''))
    return _watch(request, rs)


# --- A player's Replays tab --------------------------------------------------------------------

def _of_player(user, pk):
    """This player's sets with replays that `user` may see."""
    mine = Q(player1_id=pk) | Q(player2_id=pk) | Q(id__in=ReplayPlayerGame.objects.filter(player_id=pk).values('game__replay_set_id'))
    return old.visible_replay_sets(user).filter(mine)


def has_replays(player, user):
    """Whether this visitor gets a Replays tab for this player."""
    return feature_enabled('replays_public', user) and _of_player(user, player.id).exists()


def player_replays(player, user, params):
    """What main/ui/replays_player_tab.html needs, for one player. Filters: character, stage, opponent (same
    names as the old tab). The numbers count single games, so Fox on Battlefield means just those games."""
    f = {k: old._int(params.get(k)) for k in ('character', 'stage', 'opponent')}
    mine = _of_player(user, player.id)
    played = list(ReplayPlayerGame.objects.filter(player_id=player.id, game__replay_set__in=mine).select_related('game'))
    opponents = {}
    for rs in mine.select_related('player1', 'player2'):
        other = rs.player2 if rs.player1_id == player.id else rs.player1
        if other is not None and other.id != player.id:
            opponents[other.id] = show_name(other)

    found, games = mine, played
    if f['opponent'] is not None:
        found = found.filter(Q(player1_id=f['opponent']) | Q(player2_id=f['opponent']))
        left = set(found.values_list('id', flat=True))
        games = [g for g in games if g.game.replay_set_id in left]
    if f['character'] is not None:
        games = [g for g in games if g.character_id == f['character']]
    if f['stage'] is not None:
        games = [g for g in games if g.game.stage_id == f['stage']]
    if f['character'] is not None or f['stage'] is not None:
        found = found.filter(id__in={g.game.replay_set_id for g in games})

    show_elo = feature_enabled('elo_page', user)
    page = Paginator(_loaded(found).annotate(late=_late()).order_by('-tournament__date', '-tournament_id', '-late', 'id'), PER_PAGE).get_page(params.get('page'))
    rows = set_rows(list(page.object_list), show_elo)
    for row in rows:
        lost = row['lose']['player'] is not None and row['lose']['player'].id == player.id
        row['me'], row['other'] = (row['lose'], row['win']) if lost else (row['win'], row['lose'])
        row['won'] = not lost if row['decided'] else None
    kept = {k: v for k, v in f.items() if v is not None}
    return {'player': player, 'f': f, 'rows': rows, 'page': page, 'total': page.paginator.count, 'show_elo': show_elo, 'filtered': bool(kept),
            'page_query': urlencode(kept), 'stats': old._player_stats(games), 'opponents': sorted(opponents.items(), key=lambda pair: pair[1].lower()),
            'characters': [old._char(c, old.character_icons()) for c in sorted({g.character_id for g in played if g.character_id is not None}, key=character_name)],
            'stages': [(s, stage_name(s)) for s in sorted({g.game.stage_id for g in played if g.game.stage_id is not None}, key=stage_name)]}


@require_GET
@feature_required('replays_public')
def player_tab(request, pk):
    """/player/<id>/replays/: the tab when its filters or "Show more" ask for it, else the player's page with the tab open."""
    player = get_object_or_404(Player, pk=pk)
    here = f"{reverse('player_detail', args=[pk])}?{urlencode({'tab': 'replays', **{k: v for k, v in request.GET.items() if k != 'page' and v}})}"
    if not request.headers.get('HX-Request') or request.headers.get('HX-History-Restore-Request'):
        return redirect(here)
    context = player_replays(player, request.user, request.GET)
    more = request.headers.get('HX-Target') == 'more-replays'
    response = render(request, 'main/ui/_replays_player_rows.html' if more else 'main/ui/replays_player_tab.html', context)
    if not more:
        response['HX-Push-Url'] = here
    patch_vary_headers(response, ['HX-Request', 'HX-Target'])
    return response
