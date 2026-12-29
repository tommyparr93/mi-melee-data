"""Changes made on the review page, and the per-game Game rows that follow a match.

Used by the upload/review views and by ingest. Each function saves what it
changes; callers wrap them in a transaction.
"""
from django.db import transaction

from .archive import parse_game_name
from .matching import char_ids, map_ports, norm, score_from_games


# --- port mapping ------------------------------------------------------------------

def mapping_of(game):
    m = (game.stats or {}).get('mapping') or {}
    return {int(p): s for p, s in (m.get('ports') or {}).items()}, m.get('method') or ''


def _side_norms(rs):
    from main.models import PlayerTagAlias
    out = []
    for tag, player in ((rs.p1_tag, rs.player1), (rs.p2_tag, rs.player2)):
        s = {norm(tag)}
        if player is not None:
            s.add(norm(player.name))
            s |= set(PlayerTagAlias.objects.filter(player=player).values_list('alias', flat=True))
        out.append({x for x in s if x})
    return tuple(out)


def set_mapping(game, mapping, method, rs=None):
    """Store a port -> side mapping on the game and point its ReplayPlayerGame rows at the players."""
    rs = rs or game.replay_set
    stats = dict(game.stats or {})
    stats['mapping'] = {'ports': {str(p): s for p, s in mapping.items()}, 'method': method}
    game.stats = stats
    game.save(update_fields=['stats'])
    players = (rs.player1_id, rs.player2_id)
    for rpg in game.players.all():
        side = mapping.get(rpg.port)
        pid = players[side] if side in (0, 1) else None
        if rpg.player_id != pid:
            rpg.player_id = pid
            rpg.save(update_fields=['player'])


def remap_set(rs):
    """Recompute the port mapping of every game not mapped by hand, then players and score."""
    norms = _side_norms(rs)
    chars = (char_ids(rs.p1_chars), char_ids(rs.p2_chars))
    for game in rs.games.all():
        mapping, method = mapping_of(game)
        if method != 'manual':
            stats = game.stats or {}
            players = (stats.get('settings') or {}).get('players') or []
            mapping, method = map_ports(players, norms, chars, parse_game_name(stats.get('source_name') or ''))
        set_mapping(game, mapping, method, rs)
    rescore(rs)


def rescore(rs):
    rs.p1_score, rs.p2_score = score_from_games((g.winner_port, mapping_of(g)[0]) for g in rs.games.all())
    rs.save(update_fields=['p1_score', 'p2_score'])


def swap_ports(game):
    """The review page's "swap": flip which port is which player for one game."""
    mapping, _ = mapping_of(game)
    if len(mapping) != 2:
        ports = sorted(p.port for p in game.players.all())[:2]
        mapping = {ports[0]: 0, ports[1]: 1} if len(ports) == 2 else {}
    flipped = {p: 1 - s for p, s in mapping.items()}
    set_mapping(game, flipped, 'manual')
    rs = game.replay_set
    rescore(rs)
    sync_game_rows(rs)


# --- match decisions -----------------------------------------------------------------

def _learn(tag, player):
    from main.models import PlayerTagAlias
    n = norm(tag)
    if player is None or not n or n == norm(player.name):
        return
    PlayerTagAlias.objects.get_or_create(alias=n[:100], player=player,
                                         defaults={'display': tag[:100], 'source': 'review'})


def match_to_set(rs, site_set):
    """Link a ReplaySet to a Set by hand. Works out which tag is which player."""
    from main.models import ReplaySet
    other = ReplaySet.objects.filter(set=site_set).exclude(pk=rs.pk).first()
    if other is not None:
        raise ValueError(f'That set already has replays ({other.source_name}).')
    a, b = norm(rs.p1_tag), norm(rs.p2_tag)
    n1 = norm(getattr(site_set.player1, 'name', ''))
    n2 = norm(getattr(site_set.player2, 'name', ''))
    flipped = (a == n2 or b == n1) and not (a == n1 or b == n2)
    rs.set = site_set
    rs.match_status = 'manual'
    rs.player1, rs.player2 = ((site_set.player2, site_set.player1) if flipped
                              else (site_set.player1, site_set.player2))
    rs.save()
    _learn(rs.p1_tag, rs.player1)
    _learn(rs.p2_tag, rs.player2)
    remap_set(rs)
    sync_game_rows(rs)


def mark_side(rs):
    rs.set = None
    rs.match_status = 'side'
    rs.save()
    sync_game_rows(rs)


def mark_ignored(rs):
    """Not published and not linked. (There is no separate 'ignored' status; see the report.)"""
    rs.set = None
    rs.match_status = 'unmatched'
    rs.is_published = False
    rs.save()
    sync_game_rows(rs)


def scores_agree(rs):
    """None when there's nothing to compare, else whether the replay score matches the site's."""
    s = rs.set
    if s is None or rs.p1_score is None:
        return None
    site = ((s.player1_score, s.player2_score) if rs.player1_id == s.player1_id or rs.player1_id is None
            else (s.player2_score, s.player1_score))
    return (rs.p1_score, rs.p2_score) == site


def is_publishable(rs):
    """Safe to publish in bulk: a side-bracket set, a hand match, or an automatic match with the same score."""
    if rs.match_status == 'side' or rs.match_status == 'manual':
        return True
    if rs.match_status == 'auto':
        return scores_agree(rs) is not False
    return False


def publish_good(upload):
    n = 0
    with transaction.atomic():
        for rs in upload.replay_sets.select_related('set'):
            if not rs.is_published and is_publishable(rs):
                set_published(rs, True)
                n += 1
        upload.status = 'published'
        upload.save(update_fields=['status'])
    return n


def set_published(rs, published):
    """Publish or unpublish one ReplaySet, and add or remove its games from the stats."""
    rs.is_published = published
    rs.save(update_fields=['is_published'])
    sync_game_rows(rs)


def unpublish_all(upload):
    with transaction.atomic():
        published = list(upload.replay_sets.filter(is_published=True).select_related('set'))
        for rs in published:
            set_published(rs, False)
        n = len(published)
        upload.status = 'review'
        upload.save(update_fields=['status'])
    return n


# --- Game rows (one per game of a Set) ------------------------------------------------

def sync_game_rows(rs):
    """Make main.models.Game agree with this ReplaySet.

    Published and linked to a Set (auto or manual): one Game per replay game,
    source='replay', replacing any start.gg row for the same (set, game_number),
    because replays are exact. Player 1/2 on Game follow Set.player1/2, not replay
    port order.
    Otherwise (unpublished, side, unmatched): replay-sourced Games of these games are
    deleted, so nothing unreviewed reaches the stats, and any other Game pointing at
    them is unlinked. Start.gg rows that a published replay replaced don't come back
    by themselves: run `backfill_games --tournament <id>`.
    """
    from main.models import Character, Game, Stage
    games = list(rs.games.all().prefetch_related('players'))
    linked = rs.is_published and rs.set_id is not None and rs.match_status in ('auto', 'manual')
    stale = Game.objects.filter(replay_game__in=games)
    if linked:
        stale = stale.exclude(set_id=rs.set_id)
    stale.filter(source='replay').delete()
    stale.exclude(source='replay').update(replay_game=None)
    if not linked:
        return
    site = rs.set
    # Which replay side is Set.player1?
    if rs.player1_id is not None and rs.player1_id == site.player2_id:
        side_of_site = (1, 0)
    elif rs.player2_id is not None and rs.player2_id == site.player1_id:
        side_of_site = (1, 0)
    else:
        side_of_site = (0, 1)
    side_player = {0: rs.player1_id, 1: rs.player2_id}
    stage_ids = set(Stage.objects.values_list('id', flat=True))
    char_by_melee = dict(Character.objects.filter(melee_id__isnull=False).values_list('melee_id', 'id'))
    numbers = set()
    for g in games:
        mapping, _ = mapping_of(g)
        port_of_side = {s: p for p, s in mapping.items()}
        rows = {p.port: p for p in g.players.all()}
        sp1 = rows.get(port_of_side.get(side_of_site[0]))
        sp2 = rows.get(port_of_side.get(side_of_site[1]))
        win_side = mapping.get(g.winner_port) if g.winner_port is not None else None
        defaults = {
            'stage_id': g.stage_id if g.stage_id in stage_ids else None,
            'winner_id': side_player.get(win_side) if win_side in (0, 1) else None,
            'player1_character_id': char_by_melee.get(sp1.character_id) if sp1 else None,
            'player2_character_id': char_by_melee.get(sp2.character_id) if sp2 else None,
            'player1_stocks': sp1.stocks_remaining if sp1 else None,
            'player2_stocks': sp2.stocks_remaining if sp2 else None,
            'source': 'replay',
            'replay_game': g,
        }
        Game.objects.update_or_create(set_id=site.id, game_number=g.game_number, defaults=defaults)
        numbers.add(g.game_number)
    # Replay-sourced rows left over from an earlier, longer version of this set.
    Game.objects.filter(set_id=site.id, source='replay').exclude(game_number__in=numbers).delete()


# --- names of side-bracket players (new look) --------------------------------------------

def link_name(upload, tag, player):
    """Say who a typed name is, in every set of this upload that isn't in our results. `player` None
    takes the link away. Only touches this upload: no alias is learned, so other uploads never change.
    Returns how many sets changed; raises ValueError when the player would face themselves."""
    wanted, changed = norm(tag), []
    if not wanted:
        return 0
    for rs in upload.replay_sets.filter(set__isnull=True).select_related('player1', 'player2'):
        one, two = norm(rs.p1_tag) == wanted, norm(rs.p2_tag) == wanted
        if one == two:      # neither, or a set of two people with the same name: can't tell who is meant
            continue
        if player is not None and (rs.player2_id if one else rs.player1_id) == player.pk:
            raise ValueError(f'{player.name} is already the other player in one of these sets.')
        if one:
            rs.player1 = player
        else:
            rs.player2 = player
        changed.append(rs)
    with transaction.atomic():
        for rs in changed:
            rs.save(update_fields=['player1', 'player2'])
            remap_set(rs)
    return len(changed)
