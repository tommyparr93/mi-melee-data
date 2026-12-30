"""Match replay sets to the site's Set rows, and replay ports to players.

Ported from offline/replays/match_replays.py. The pieces:

norm(tag)
    Sponsor, "(#20, ...)" notes, case and punctuation dropped; NFKC folds
    full-width characters. Every tag comparison goes through it.

match_sets(candidates, site_sets, aliases)
    The 4-pass matcher. Pass 0 needs the round and both tags to agree. Passes
    1-3 accept the round plus one known tag, but only when exactly one unused
    site set fits; each such match teaches an alias (replay tag -> site player),
    which can unlock more sets in the next pass. That is how renamed players are
    found without a hand-made list.

classify(candidates, site_sets, aliases)
    Decides which brackets are the site's main event and which are side
    brackets (amateur, redemption ...) that the site never imported: keyword
    brackets are side at once; of the rest, a bracket where no set matches on
    both tags while another bracket does is side too.

map_ports(...)
    Which port is which player in one game: in-game names first, then the
    game's file name (tags and characters in order), then the set's characters,
    then port order as a last resort (flagged for review).
"""
import collections
import re
import unicodedata

from .constants import SHORT_CHARACTER_NAMES

# Same list the start.gg sync uses to skip side events (sync_mi_tournaments.py).
SIDE_BRACKET_KEYWORDS = ('amateur', 'am bracket', 'am s bracket', 'side', 'item', 'redemption', 'ladder', 'crew',
                         'doubles', '2v2', 'secondary')
_SIDE_WORD = re.compile(r'(^|\W)(am|ams|amateurs?|redemption|redemptions?|side|ladder|crew|doubles|2v2|'
                        r'secondary|items?)($|\W)', re.I)


def norm(name):
    """Drop sponsor, '(#20, ...)' notes, case and punctuation. NFKC folds full-width characters."""
    name = re.sub(r'\s*\(#.*\)$', '', (name or '').split('|')[-1])
    return re.sub(r'[\W_]', '', unicodedata.normalize('NFKC', name).casefold())


def round_code(text):
    """'Winners Round 1' -> 'WR1', 'Losers Semi-Final' -> 'LSF', 'Grand Final Reset' -> 'GF'."""
    t = (text or '').lower()
    if 'grand' in t:
        return 'GF'
    side = 'W' if 'winner' in t else 'L'
    n = re.search(r'\d+', t)
    return side + ('QF' if 'quarter' in t else 'SF' if 'semi' in t else 'F' if 'final' in t
                   else 'R' + (n[0] if n else '?'))


def is_side_bracket_name(bracket):
    b = (bracket or '').lower()
    return any(k in b for k in SIDE_BRACKET_KEYWORDS if ' ' in k) or bool(_SIDE_WORD.search(b))


_SHORT_LOWER = {k.lower(): v for k, v in SHORT_CHARACTER_NAMES.items()}


def char_ids(text):
    """'DK, Falcon' -> {1, 0}. Unknown names are ignored."""
    out = set()
    for part in re.split(r'[,/]', text or ''):
        p = part.strip().lower()
        if p in _SHORT_LOWER:
            out.add(_SHORT_LOWER[p])
    return out


# --- set matching ---------------------------------------------------------------

class Candidate:
    """One replay set as the matcher sees it."""

    def __init__(self, key, bracket, rnd, p1_tag, p2_tag, suffix=None):
        self.key = key
        self.bracket = bracket
        self.round = rnd
        self.p1_tag, self.p2_tag = p1_tag, p2_tag
        self.a, self.b = norm(p1_tag), norm(p2_tag)
        self.suffix = suffix or 0


class SiteSet:
    """One site Set: id, round code and the two players' (id, normalised name)."""

    def __init__(self, id, location, p1_id, p1_name, p2_id, p2_name, p1_score=None, p2_score=None):
        self.id = id
        self.round = round_code(location)
        self.p1_id, self.p2_id = p1_id, p2_id
        self.t1, self.t2 = norm(p1_name), norm(p2_name)
        self.p1_score, self.p2_score = p1_score, p2_score

    @classmethod
    def from_model(cls, s):
        return cls(s.id, s.location, s.player1_id, getattr(s.player1, 'name', ''), s.player2_id,
                   getattr(s.player2, 'name', ''), s.player1_score, s.player2_score)


class Match:
    def __init__(self, site_set, flipped, step):
        self.site_set = site_set
        self.flipped = flipped   # True when the replay's first tag is the site's player2
        self.step = step         # 0 = both tags agreed; 1-3 = found through one tag

    @property
    def player1_id(self):
        return self.site_set.p2_id if self.flipped else self.site_set.p1_id

    @property
    def player2_id(self):
        return self.site_set.p1_id if self.flipped else self.site_set.p2_id

    def site_score(self):
        """The site's score oriented like the replay (first tag first)."""
        s = self.site_set
        return (s.p2_score, s.p1_score) if self.flipped else (s.p1_score, s.p2_score)


def match_sets(candidates, site_sets, aliases=None, used_set_ids=()):
    """The 4-pass matcher.

    aliases: {normalised tag: {player_id, ...}} already known (PlayerTagAlias).
    used_set_ids: site sets already taken by other replay sets.
    Returns (matches {candidate.key: Match}, learned [(replay_norm, replay_tag, player_id)]).
    """
    alias = collections.defaultdict(set)
    for k, v in (aliases or {}).items():
        alias[k] |= set(v)
    used = set(used_set_ids)
    learned, matches = [], {}

    def same(replay, tag, pid):
        return bool(replay) and (replay == tag or pid in alias.get(replay, ()))

    todo = sorted(candidates, key=lambda c: (c.suffix, str(c.key)))
    for step in range(4):
        for c in todo[:]:
            fits = []
            for s in site_sets:
                if s.id in used or s.round != c.round:
                    continue
                both = ((same(c.a, s.t1, s.p1_id) and same(c.b, s.t2, s.p2_id))
                        or (same(c.a, s.t2, s.p2_id) and same(c.b, s.t1, s.p1_id)))
                one = (same(c.a, s.t1, s.p1_id) or same(c.a, s.t2, s.p2_id)
                       or same(c.b, s.t1, s.p1_id) or same(c.b, s.t2, s.p2_id))
                if both or (step and one):
                    fits.append((s, both))
            if len(fits) > 1 and c.round == 'GF':
                # Grand final and its reset: same players, same round. Take them in order.
                both_fits = sorted((s for s, both in fits if both), key=lambda s: s.id)
                fits = [(both_fits[0], True)] if both_fits else fits
            if len(fits) != 1:
                continue
            s = fits[0][0]
            flipped = not (same(c.a, s.t1, s.p1_id) or same(c.b, s.t2, s.p2_id))
            first, second = (c.b, c.a) if flipped else (c.a, c.b)
            first_tag, second_tag = (c.p2_tag, c.p1_tag) if flipped else (c.p1_tag, c.p2_tag)
            for replay, tag, pid, raw in ((first, s.t1, s.p1_id, first_tag), (second, s.t2, s.p2_id, second_tag)):
                if replay and replay != tag and pid and pid not in alias.get(replay, ()):
                    alias[replay].add(pid)
                    learned.append((replay, raw, pid))
            todo.remove(c)
            used.add(s.id)
            matches[c.key] = Match(s, flipped, step)
    return matches, learned


def classify(candidates, site_sets, aliases=None, used_set_ids=()):
    """Split candidates into matched, side-bracket and unmatched.

    Returns (matches {key: Match}, side_keys set, learned aliases, main_brackets set).
    """
    side = set()
    by_bracket = collections.defaultdict(list)
    for c in candidates:
        if is_side_bracket_name(c.bracket):
            side.add(c.key)
        else:
            by_bracket[c.bracket].append(c)
    if not site_sets or not by_bracket:
        return {}, side, [], set()

    # Which brackets are the site's event? The ones where sets match on both tags.
    exact = {}
    for bracket, cands in by_bracket.items():
        m, _ = match_sets(cands, site_sets, aliases, used_set_ids)
        exact[bracket] = sum(1 for x in m.values() if x.step == 0)
    main = {b for b, n in exact.items() if n > 0}
    if not main:
        main = {max(by_bracket, key=lambda b: len(by_bracket[b]))}
    for bracket, cands in by_bracket.items():
        if bracket not in main:
            side.update(c.key for c in cands)
    primary = [c for b in main for c in by_bracket[b]]
    matches, learned = match_sets(primary, site_sets, aliases, used_set_ids)
    return matches, side, learned, main


# --- ports and players ------------------------------------------------------------

def _tag_like(name, tag):
    """Replay in-game names are cut to 15 characters and may be shortened; allow a prefix."""
    if not name or not tag:
        return False
    return name == tag or (len(name) >= 3 and len(tag) >= 3 and (tag.startswith(name) or name.startswith(tag)))


def _side_of(name, side_norms):
    hits = [i for i in (0, 1) if any(_tag_like(name, t) for t in side_norms[i])]
    return hits[0] if len(hits) == 1 else None


def map_ports(players, side_norms, side_chars, name_info=None):
    """Which port belongs to which side of the set (0 = the set's first tag).

    players: [{port, character_id, display_name, nametag}] from the analyser.
    side_norms: ({norms for side 0}, {norms for side 1}): filename tag, site name, aliases.
    side_chars: ({char ids side 0}, {char ids side 1}) from the set title.
    name_info: parse_game_name() of this game's file, if it followed the format.
    Returns ({port: side}, method) where method is name / filename / characters /
    port-order / none.
    """
    if len(players) != 2:
        return {}, 'none'
    ports = [p['port'] for p in players]

    def done(side_of_first):
        return {ports[0]: side_of_first, ports[1]: 1 - side_of_first}

    # 1. In-game names (Slippi display name or nametag).
    sides = [_side_of(norm(p.get('display_name') or p.get('nametag') or ''), side_norms) for p in players]
    if sides[0] is not None and sides[0] != sides[1]:
        return done(sides[0]), 'name'
    if sides[1] is not None and sides[0] is None:
        return done(1 - sides[1]), 'name'

    chars = [p.get('character_id') for p in players]
    # 2. The game's file name: "1 - TagA (Char), TagB (Char) - Stage.slp".
    if name_info and chars[0] != chars[1]:
        a_side = _side_of(norm(name_info['tag_a']), side_norms)
        b_side = _side_of(norm(name_info['tag_b']), side_norms)
        if a_side is not None and b_side == 1 - a_side:
            ca, cb = char_ids(name_info['chars_a']), char_ids(name_info['chars_b'])
            if chars[0] in ca and chars[1] in cb and chars[0] not in cb and chars[1] not in ca:
                return done(a_side), 'filename'
            if chars[0] in cb and chars[1] in ca and chars[0] not in ca and chars[1] not in cb:
                return done(b_side), 'filename'

    # 3. The set's characters.
    c0, c1 = side_chars
    if chars[0] != chars[1]:
        for first_side in (0, 1):
            mine, theirs = (c0, c1) if first_side == 0 else (c1, c0)
            if chars[0] in mine and chars[0] not in theirs and (chars[1] in theirs or not theirs):
                return done(first_side), 'characters'
            if chars[1] in theirs and chars[1] not in mine and (chars[0] in mine or not mine):
                return done(first_side), 'characters'

    # 4. Nothing to go on: lower port is the first tag. Flagged on the review page.
    return done(0), 'port-order'


def score_from_games(games):
    """[wins of side 0, wins of side 1] from [(winner_port, {port: side})]."""
    wins = [0, 0]
    for winner_port, mapping in games:
        side = mapping.get(winner_port) if winner_port is not None else None
        if side in (0, 1):
            wins[side] += 1
    return wins


def resolve_tag(tag, alias_map, name_map, prefer_ids=()):
    """A player id for a tag when confident, else None.

    alias_map: {norm: {player ids}}; name_map: {norm(player name): {player ids}}.
    Players in prefer_ids (this tournament's entrants) win ties.
    """
    n = norm(tag)
    if not n:
        return None
    ids = set(name_map.get(n, ())) | set(alias_map.get(n, ()))
    if len(ids) == 1:
        return next(iter(ids))
    preferred = ids & set(prefer_ids)
    if len(preferred) == 1:
        return next(iter(preferred))
    return None
