"""Match start.gg's Melee characters and stages to the site's Character and Stage rows.

start.gg reports a game's characters as numeric ids (GameSelection.selectionValue)
and its stage as {id, name}. The ids are start.gg's own, not Melee's, so they are
stored on Character.startgg_id and Stage.startgg_id. This module matches start.gg's
lists to the site's rows by name; the command sync_startgg_ids runs it.
"""
import re
import unicodedata

import requests

STARTGG_ENDPOINT = 'https://api.start.gg/gql/alpha'
MELEE_VIDEOGAME_ID = 1

IDS_QUERY = """
query MeleeIds($id: ID!) {
  videogame(id: $id) {
    id
    name
    characters { id name }
    stages { id name }
  }
}
"""


def normalise_name(name):
    """'Pokémon Stadium' -> 'pokemonstadium', 'Mr. Game & Watch' -> 'mrgameandwatch'."""
    name = unicodedata.normalize('NFKD', name or '').encode('ascii', 'ignore').decode()
    name = name.casefold().replace('&', 'and')
    return re.sub(r'[^a-z0-9]', '', name)


# Other spellings start.gg (or people) use -> the normalised site name.
CHARACTER_ALIASES = {
    'gameandwatch': 'mrgameandwatch', 'gandw': 'mrgameandwatch', 'gnw': 'mrgameandwatch',
    'falcon': 'captainfalcon', 'dk': 'donkeykong', 'doc': 'drmario', 'doctormario': 'drmario',
    'ics': 'iceclimbers', 'icies': 'iceclimbers', 'puff': 'jigglypuff', 'ylink': 'younglink',
    'ganon': 'ganondorf',
}
STAGE_ALIASES = {
    'dreamland64': 'dreamland', 'dreamlandn64': 'dreamland', 'pokemonstadium1': 'pokemonstadium',
    'fod': 'fountainofdreams', 'ps': 'pokemonstadium', 'ys': 'yoshisstory', 'bf': 'battlefield',
    'fd': 'finaldestination', 'dl': 'dreamland', 'peachscastle': 'princesspeachscastle',
    'mushroomkingdom': 'mushroomkingdomi', 'mushroomkingdom1': 'mushroomkingdomi',
    'mushroomkingdom2': 'mushroomkingdomii', 'pokefloat': 'pokefloats',
    'yoshisislandn64': 'yoshisisland64', 'kongojunglen64': 'kongojungle64',
}


def site_key(name):
    """Normalised key for a site name; the N64 stages are written '(N64)' on the site."""
    key = normalise_name(name)
    return key.replace('n64', '64') if key.endswith('n64') else key


def fetch_ids(token, post=None):
    """{'characters': [{id, name}], 'stages': [{id, name}]} from start.gg, or raise."""
    post = post or requests.post
    resp = post(STARTGG_ENDPOINT, json={'query': IDS_QUERY, 'variables': {'id': MELEE_VIDEOGAME_ID}},
                headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}, timeout=30)
    if resp.status_code != 200:
        raise RuntimeError(f'start.gg returned HTTP {resp.status_code}')
    return parse_payload(resp.json())


def parse_payload(payload):
    """Accept the raw GraphQL response or a plain {'characters': [...], 'stages': [...]} dict."""
    if 'data' in payload:
        if payload.get('errors') and not payload.get('data'):
            raise RuntimeError(f"GraphQL error: {payload['errors']}")
        payload = (payload.get('data') or {}).get('videogame') or {}
    return {'characters': list(payload.get('characters') or []), 'stages': list(payload.get('stages') or [])}


def match(remote, site_rows, aliases):
    """Pair remote [{id, name}] with site [(pk, name)] by normalised name.

    Returns (matches {site_pk: remote_id}, unmatched remote names).
    """
    by_key = {site_key(name): pk for pk, name in site_rows}
    matches, unmatched = {}, []
    for item in remote:
        rid = item.get('id')
        try:
            rid = int(rid)
        except (TypeError, ValueError):
            continue
        key = site_key(item.get('name'))
        key = aliases.get(key, key)
        pk = by_key.get(key)
        if pk is None or pk in matches:
            unmatched.append(item.get('name'))
        else:
            matches[pk] = rid
    return matches, unmatched


def apply_ids(data, overwrite=False, dry_run=False):
    """Fill Character.startgg_id and Stage.startgg_id from fetched data.

    Existing ids are kept unless overwrite=True. An id already used by another row
    is skipped (the field is unique). Returns a report dict.
    """
    from django.db import transaction
    from .models import Character, Stage

    report = {}
    with transaction.atomic():
        for label, model, remote, aliases in (
                ('characters', Character, data['characters'], CHARACTER_ALIASES),
                ('stages', Stage, data['stages'], STAGE_ALIASES)):
            rows = {r.pk: r for r in model.objects.all()}
            matches, unmatched = match(remote, [(pk, r.name) for pk, r in rows.items()], aliases)
            used = {r.startgg_id: pk for pk, r in rows.items() if r.startgg_id is not None}
            filled, kept, conflicts = [], [], []
            for pk, rid in matches.items():
                row = rows[pk]
                if row.startgg_id == rid:
                    continue
                if row.startgg_id is not None and not overwrite:
                    kept.append(row.name)
                    continue
                if used.get(rid) not in (None, pk):
                    conflicts.append(row.name)
                    continue
                used.pop(row.startgg_id, None)
                row.startgg_id = rid
                used[rid] = pk
                filled.append(f'{row.name}={rid}')
                if not dry_run:
                    row.save(update_fields=['startgg_id'])
            missing = [r.name for pk, r in rows.items() if pk not in matches and r.startgg_id is None]
            report[label] = {'filled': filled, 'kept': kept, 'conflicts': conflicts,
                             'unmatched_remote': unmatched, 'site_without_id': missing}
        if dry_run:
            transaction.set_rollback(True)
    return report
