"""Per-game data (stage, characters, game winner) from start.gg into Game rows.

pysmashgg's event_show_sets already asks start.gg for `games { winnerId selections }`,
but its filter flattens them into entrant1Chars / entrant2Chars / gameWinners lists:
no stage, no game number, no game id, and a game with no selections is dropped from
the character lists but kept in gameWinners, so the lists can fall out of step. So
this module sends its own GraphQL query (GAMES_QUERY) per event, paginated.

Rules:
  * Game.player1_* / player2_* follow Set.player1 / Set.player2. enter_tournament
    takes player1 from slot 0, so slot order is used, swapped only when the slot
    player ids clearly match the Set the other way round.
  * Only source='startgg' rows are ever written or deleted. A set that has any
    'replay' or 'manual' Game is skipped entirely: replays are exact and win.
  * DQ sets (a score of -1) are skipped.
  * Unknown start.gg character or stage ids are logged and counted, not fatal;
    the game is stored with that field empty.
  * Running it twice changes nothing the second time.

Query size: start.gg rejects a request whose estimated object count is over
1000. One set node here is about 9 objects (set, 2 slots, 2 entrants,
2 participants, 2 players) plus about 6 per game (game, stage, 2 selections,
2 selection entrants); a best-of-5 set is about 40. PER_PAGE = 20 keeps a page
near 800. If start.gg still answers with a complexity error the page size is
halved and the page retried.
"""
import logging
import time

import requests
from django.db import transaction

from .models import Character, Game, Set, Stage
from .startgg_ids import STAGE_ALIASES, site_key

logger = logging.getLogger(__name__)

STARTGG_ENDPOINT = 'https://api.start.gg/gql/alpha'
PER_PAGE = 20
MIN_PER_PAGE = 4
REQUEST_DELAY = 1.0          # seconds between pages (start.gg allows about 80 requests a minute)
BACKOFF_SECONDS = (10, 20, 40, 80)
PROTECTED_SOURCES = ('replay', 'manual')

GAMES_QUERY = """
query EventGames($eventId: ID!, $page: Int!, $perPage: Int!) {
  event(id: $eventId) {
    id
    sets(page: $page, perPage: $perPage, sortType: STANDARD) {
      pageInfo { total totalPages }
      nodes {
        id
        slots {
          entrant {
            id
            participants { player { id } }
          }
        }
        games {
          id
          orderNum
          winnerId
          stage { id name }
          selections {
            selectionType
            selectionValue
            entrant { id }
          }
        }
      }
    }
  }
}
"""


class StartggError(Exception):
    pass


def _is_complexity_error(errors):
    text = ' '.join(str(e.get('message', '')) for e in errors or []).lower()
    return 'complexity' in text or 'too many objects' in text or 'query cost' in text


def fetch_event_game_sets(token, event_id, per_page=PER_PAGE, post=None, sleep=time.sleep):
    """All set nodes (with games) for one start.gg event. Raises StartggError on failure.

    `post` and `sleep` can be replaced in tests.
    """
    post = post or requests.post
    headers = {'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}
    nodes, page, total_pages = [], 1, 1
    while page <= total_pages:
        data, err = None, ''
        for attempt in range(len(BACKOFF_SECONDS) + 1):
            try:
                resp = post(STARTGG_ENDPOINT, json={'query': GAMES_QUERY, 'variables': {
                    'eventId': event_id, 'page': page, 'perPage': per_page}}, headers=headers, timeout=30)
            except requests.RequestException as exc:
                resp, err = None, str(exc)
            if resp is not None and resp.status_code == 200:
                body = resp.json()
                if body.get('errors') and _is_complexity_error(body['errors']) and per_page > MIN_PER_PAGE:
                    # Same items, smaller pages: restart at the page holding the item this
                    # page began at. If that page starts earlier (first_item not a multiple
                    # of the new size), drop the kept items from there on so none repeat.
                    first_item = (page - 1) * per_page
                    per_page = max(MIN_PER_PAGE, per_page // 2)
                    page = first_item // per_page + 1
                    nodes = nodes[:(page - 1) * per_page]
                    err = 'query complexity'
                    continue
                if body.get('errors') and not body.get('data'):
                    raise StartggError(f"GraphQL error for event {event_id}: {body['errors']}")
                data = body.get('data') or {}
                break
            err = f'HTTP {resp.status_code}' if resp is not None else err
            if resp is not None and resp.status_code not in (429, 500, 502, 503, 504):
                raise StartggError(f'start.gg returned {err} for event {event_id}')
            if attempt < len(BACKOFF_SECONDS):
                logger.info('start.gg %s for event %s, retrying in %ss', err, event_id, BACKOFF_SECONDS[attempt])
                sleep(BACKOFF_SECONDS[attempt])
        if data is None:
            raise StartggError(f'start.gg kept failing for event {event_id} ({err})')
        event = data.get('event')
        if not event:
            raise StartggError(f'Event {event_id} not found on start.gg')
        sets = event.get('sets') or {}
        total_pages = (sets.get('pageInfo') or {}).get('totalPages') or 0
        nodes.extend(sets.get('nodes') or [])
        page += 1
        if page <= total_pages:
            sleep(REQUEST_DELAY)
    return nodes


# --- Parsing -------------------------------------------------------------------

def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _slot_entrants(node):
    """[(entrant_id, player_id), ...] in slot order."""
    out = []
    for slot in node.get('slots') or []:
        entrant = (slot or {}).get('entrant') or {}
        participants = entrant.get('participants') or []
        player = ((participants[0] or {}).get('player') or {}) if participants else {}
        out.append((_int(entrant.get('id')), _int(player.get('id'))))
    return out


def parse_set_node(node):
    """One start.gg set node -> {'set_id', 'entrants': [(entrant, player), ...], 'games': [...]}.

    Each game: {'number', 'startgg_game_id', 'winner_entrant', 'stage': (id, name) or None,
    'characters': {entrant_id: startgg_character_id}}.
    """
    games = []
    for i, g in enumerate(node.get('games') or []):
        if not g:
            continue
        chars = {}
        for sel in g.get('selections') or []:
            if not sel:
                continue
            if sel.get('selectionType') not in (None, 'CHARACTER'):
                continue
            entrant = _int(((sel.get('entrant') or {}).get('id')))
            if entrant is not None and entrant not in chars:
                chars[entrant] = _int(sel.get('selectionValue'))
        stage = g.get('stage')
        games.append({
            'number': _int(g.get('orderNum')) or i + 1,
            'startgg_game_id': _int(g.get('id')),
            'winner_entrant': _int(g.get('winnerId')),
            'stage': (_int(stage.get('id')), stage.get('name') or '') if stage else None,
            'characters': chars,
        })
    return {'set_id': _int(node.get('id')), 'entrants': _slot_entrants(node), 'games': games}


# --- Import --------------------------------------------------------------------

class IdMaps:
    """start.gg id -> site id for characters and stages, loaded once per import."""

    def __init__(self):
        self.characters = dict(Character.objects.exclude(startgg_id=None).values_list('startgg_id', 'id'))
        self.stages = dict(Stage.objects.exclude(startgg_id=None).values_list('startgg_id', 'id'))
        self.stage_names = {site_key(n): i for i, n in Stage.objects.values_list('id', 'name')}

    def stage(self, stage):
        if not stage:
            return None
        sid, name = stage
        if sid in self.stages:
            return self.stages[sid]
        key = site_key(name)
        key = STAGE_ALIASES.get(key, key)
        return self.stage_names.get(key)


def new_stats():
    return {'sets_seen': 0, 'sets_with_games': 0, 'created': 0, 'updated': 0, 'unchanged': 0, 'deleted': 0,
            'skipped_dq': 0, 'skipped_protected': 0, 'skipped_unknown_set': 0, 'skipped_unmatched': 0,
            'unknown_characters': set(), 'unknown_stages': set()}


GAME_FIELDS = ('stage_id', 'winner_id', 'player1_character_id', 'player2_character_id', 'startgg_game_id')


def import_set_nodes(nodes, dry_run=False, id_maps=None, stats=None):
    """Write Game rows for already-fetched start.gg set nodes. Returns a stats dict."""
    stats = stats if stats is not None else new_stats()
    maps = id_maps or IdMaps()
    parsed = [parse_set_node(n) for n in nodes]
    parsed = [p for p in parsed if p['set_id']]
    stats['sets_seen'] += len(parsed)
    with_games = [p for p in parsed if p['games']]
    stats['sets_with_games'] += len(with_games)
    if not with_games:
        return stats

    set_ids = [p['set_id'] for p in with_games]
    sets = {s['id']: s for s in Set.objects.filter(id__in=set_ids).values(
        'id', 'player1_id', 'player2_id', 'player1_score', 'player2_score')}
    existing = {}
    protected = set()
    for g in Game.objects.filter(set_id__in=set_ids):
        if g.source in PROTECTED_SOURCES:
            protected.add(g.set_id)
        else:
            existing.setdefault(g.set_id, {})[g.game_number] = g
    incoming_game_ids = [g['startgg_game_id'] for p in with_games for g in p['games'] if g['startgg_game_id']]
    taken_game_ids = dict(Game.objects.filter(startgg_game_id__in=incoming_game_ids)
                          .values_list('startgg_game_id', 'set_id'))

    to_create, to_update, to_delete = [], [], []
    for p in with_games:
        s = sets.get(p['set_id'])
        if s is None:
            stats['skipped_unknown_set'] += 1
            continue
        if (s['player1_score'] is not None and s['player1_score'] < 0) or \
                (s['player2_score'] is not None and s['player2_score'] < 0):
            stats['skipped_dq'] += 1
            continue
        if p['set_id'] in protected:
            stats['skipped_protected'] += 1
            continue
        entrants = p['entrants']
        if len(entrants) < 2:
            stats['skipped_unmatched'] += 1
            continue
        (e1, pl1), (e2, pl2) = entrants[0], entrants[1]
        if pl1 == s['player2_id'] and pl2 == s['player1_id'] and pl1 != pl2:
            e1, e2 = e2, e1   # slots reported the other way round from the Set
        side_player = {e1: s['player1_id'], e2: s['player2_id']}

        current = existing.get(p['set_id'], {})
        seen_numbers = set()
        for g in p['games']:
            n = g['number']
            if n in seen_numbers:
                continue
            seen_numbers.add(n)
            c1, c2 = g['characters'].get(e1), g['characters'].get(e2)
            char1 = maps.characters.get(c1) if c1 is not None else None
            char2 = maps.characters.get(c2) if c2 is not None else None
            for raw, mapped in ((c1, char1), (c2, char2)):
                if raw is not None and mapped is None:
                    stats['unknown_characters'].add(raw)
            stage_id = maps.stage(g['stage'])
            if g['stage'] and stage_id is None:
                stats['unknown_stages'].add(g['stage'])
            winner = side_player.get(g['winner_entrant'])
            if winner is None and char1 is None and char2 is None and stage_id is None:
                continue  # nothing useful reported for this game
            game_id = g['startgg_game_id']
            if game_id and taken_game_ids.get(game_id) not in (None, p['set_id']):
                game_id = None  # the id already sits on another set's row; keep the unique field clean
            values = {'stage_id': stage_id, 'winner_id': winner, 'player1_character_id': char1,
                      'player2_character_id': char2, 'startgg_game_id': game_id}
            row = current.get(n)
            if row is None:
                to_create.append(Game(set_id=p['set_id'], game_number=n, source='startgg', **values))
            elif any(getattr(row, f) != v for f, v in values.items()):
                for f, v in values.items():
                    setattr(row, f, v)
                to_update.append(row)
            else:
                stats['unchanged'] += 1
        to_delete.extend(row.pk for num, row in current.items() if num not in seen_numbers)

    for raw in stats['unknown_characters']:
        logger.warning('Unknown start.gg character id %s (run sync_startgg_ids)', raw)
    for raw in stats['unknown_stages']:
        logger.warning('Unknown start.gg stage %s (run sync_startgg_ids)', raw)

    stats['created'] += len(to_create)
    stats['updated'] += len(to_update)
    stats['deleted'] += len(to_delete)
    if dry_run:
        return stats
    with transaction.atomic():
        if to_delete:
            Game.objects.filter(pk__in=to_delete, source='startgg').delete()
        if to_update:
            # Clear ids first so two rows swapping game ids can't trip the unique constraint.
            Game.objects.filter(pk__in=[r.pk for r in to_update]).update(startgg_game_id=None)
            Game.objects.bulk_update(to_update, GAME_FIELDS)
        if to_create:
            Game.objects.bulk_create(to_create, ignore_conflicts=True)
    return stats


def import_event_games(event_id, token, dry_run=False, post=None, sleep=time.sleep, per_page=PER_PAGE):
    """Fetch and import all games for one event (Tournament.id). Returns a stats dict."""
    nodes = fetch_event_game_sets(token, event_id, per_page=per_page, post=post, sleep=sleep)
    return import_set_nodes(nodes, dry_run=dry_run)


def summarise(stats):
    parts = [f"{stats['created']} created", f"{stats['updated']} updated", f"{stats['deleted']} removed",
             f"{stats['unchanged']} unchanged", f"{stats['sets_with_games']}/{stats['sets_seen']} sets had games"]
    for key in ('skipped_dq', 'skipped_protected', 'skipped_unknown_set', 'skipped_unmatched'):
        if stats[key]:
            parts.append(f"{key.replace('_', ' ')}: {stats[key]}")
    if stats['unknown_characters']:
        parts.append(f"unknown character ids: {sorted(stats['unknown_characters'])}")
    if stats['unknown_stages']:
        parts.append(f"unknown stages: {sorted(stats['unknown_stages'], key=str)}")
    return ', '.join(parts)
