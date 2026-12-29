"""What the new look's upload pages show about one upload: how far it is, and what still needs a person.

Nothing here changes anything; the changes are in review.py.
"""
import re

from . import review
from .ingest import SKIPPED_THEIRS
from .matching import norm

_ABOUT = re.compile(r'^About (\d+) sets to read$', re.M)
_READ = re.compile(r'^Read set (\d+):', re.M)
_ALL_READ = re.compile(r'^(\d+) games in (\d+) sets read in ', re.M)
_SKIPPED = re.compile(rf'^{SKIPPED_THEIRS}(.*): (\d+) games? skipped$', re.M)


def last_run(log):
    """The log of the latest try: a retry starts again with "Reading ..."."""
    parts = re.split(r'^(?=Reading .* for .* \(\d+\))', log or '', flags=re.M)
    return parts[-1] if len(parts) > 1 else ''


def progress(upload):
    """{'step': 'waiting' | 'reading' | 'matching', 'done', 'total', 'percent'}, read from the log."""
    log = last_run(upload.log)
    if upload.status == 'pending' or not log:
        return {'step': 'waiting', 'done': 0, 'total': None, 'percent': None}
    if _ALL_READ.search(log):
        return {'step': 'matching', 'done': 0, 'total': int(_ALL_READ.search(log)[2]), 'percent': None}
    about, read = _ABOUT.search(log), _READ.findall(log)
    done, total = int(read[-1]) if read else 0, int(about[1]) if about else None
    return {'step': 'reading', 'done': done, 'total': max(total, done) if total else None,
            'percent': min(99, 100 * done // total) if total else None}      # `total` is a rough count


def skipped(upload):
    """[(set title, games)] somebody else had already uploaded."""
    return [(title, int(n)) for title, n in _SKIPPED.findall(last_run(upload.log))]


def names(replay_sets):
    """The typed names of sets that aren't in our results, one entry for each name, open ones first:
    {'tag', 'player' (None = nobody yet), 'sets', 'against', 'chars'}. Names that already are the
    player's own name need no checking, so they aren't here."""
    found = {}
    for rs in replay_sets:
        if rs.set_id:
            continue
        for tag, player, chars, other in ((rs.p1_tag, rs.player1, rs.p1_chars, rs.p2_tag), (rs.p2_tag, rs.player2, rs.p2_chars, rs.p1_tag)):
            key = norm(tag)
            if not key or (player is not None and norm(player.name) == key):
                continue
            row = found.setdefault((key, player.pk if player else None), {'tag': tag, 'player': player, 'sets': 0, 'against': [], 'chars': []})
            row['sets'] += 1
            row['against'] += [other] if other and other not in row['against'] else []
            row['chars'] += [c for c in (part.strip() for part in chars.split(',')) if c and c not in row['chars']]
    return sorted(found.values(), key=lambda r: (r['player'] is not None, -r['sets'], r['tag'].lower()))


def trouble(row):
    """Why a person should look at this set, or ''. A set somebody published has been looked at.
    `row` comes from views_replay_upload._review_context."""
    if row['rs'].match_status == 'unmatched':
        return 'unmatched'
    if row['rs'].is_published:
        return ''
    if any(g['error'] for g in row['games']):       # first, because it is often why the score differs
        return 'unreadable'
    if row['agree'] is False:
        return 'score'
    return 'ports' if row['weak'] else ''


def ready(rows):
    """How many hidden sets the Publish button would publish: the same rule as review.publish_good."""
    return sum(1 for row in rows if not row['rs'].is_published and review.is_publishable(row['rs']))
