"""Upload -> parse -> analyse -> match -> rows.

    result = ingest_archive('/path/export.zip', tournament, upload=None, dry_run=False, publish=False)

1. Read the archive one set at a time (archive.py), run the slippi-js analyser
   on that set's games (analyze.py) and gzip them into REPLAY_ROOT (storage.py).
   Only the small analysis results stay in memory.
2. Match all sets at once (matching.py): the multi-pass matcher needs the whole
   list, because aliases learned on one set unlock others.
3. Write rows one set per transaction, so one bad set doesn't sink the upload.

Idempotent: a game is known by the sha256 of its raw bytes. Uploading the same
archive again updates the same ReplaySet / ReplayGame rows. Hand decisions made on
the review page survive a re-upload: a set matched by hand keeps its match, a
port mapping picked by hand keeps its mapping, a name linked by hand stays linked,
and nothing gets unpublished.

One person's upload never touches another person's replays: games somebody else
already uploaded are skipped, and the log says so. Only staff can move them, by
uploading the games themselves to the right event. See may_change().
"""
import collections
import contextlib
import datetime
import os
import time

from django.db import transaction
from django.utils import timezone

from . import archive, storage
from .analyze import analyze_paths
from .constants import LEGAL_STAGES, stage_name
from .review import sync_game_rows
from .matching import (Candidate, SiteSet, char_ids, classify, map_ports, norm, resolve_tag,
                       score_from_games)

PLAYER_STAT_FIELDS = ('stocks_remaining', 'kills', 'damage_dealt', 'openings_per_kill', 'damage_per_opening',
                      'neutral_wins', 'counter_hits', 'trades', 'conversions', 'successful_conversions',
                      'l_cancel_success', 'l_cancel_fail', 'inputs_per_minute', 'avg_kill_percent')


class Log:
    """Collects progress lines; writes them to ReplayUpload.log (throttled) and an optional echo."""

    def __init__(self, upload=None, echo=None, every=2.0):
        self.upload = upload
        self.echo = echo
        self.every = every
        self._last = 0.0
        self.lines = []
        if upload is not None and upload.log:
            self.lines = upload.log.rstrip('\n').split('\n')

    def __call__(self, msg, flush=False):
        self.lines.append(msg)
        if self.echo:
            self.echo(msg)
        if self.upload is not None and (flush or time.monotonic() - self._last > self.every):
            self.flush()

    def flush(self, **fields):
        if self.upload is None:
            return
        self.upload.log = '\n'.join(self.lines[-2000:]) + '\n'
        for k, v in fields.items():
            setattr(self.upload, k, v)
        self.upload.save(update_fields=['log'] + list(fields))
        self._last = time.monotonic()


@contextlib.contextmanager
def ingest_lock():
    """One ingest at a time per machine: Node + a big archive is the heaviest thing the
    site does, and the small production server can't run several side by side."""
    try:
        import fcntl
    except ImportError:   # Windows dev machine
        yield
        return
    os.makedirs(storage.replay_root(), exist_ok=True)
    with open(os.path.join(storage.replay_root(), 'ingest.lock'), 'a') as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


# --- the steps ---------------------------------------------------------------------

class ParsedSet:
    def __init__(self, index, aset):
        self.key = index
        self.title = aset.title
        self.parsed = aset.parsed
        self.problems = list(aset.problems)
        self.games = []   # dicts: number, name, sha256, raw_size, file_path, file_size, result, name_info

    @property
    def bracket(self):
        return self.parsed['bracket'] if self.parsed else ''

    @property
    def round(self):
        return self.parsed['round'] if self.parsed else ''

    def tag(self, side):
        return (self.parsed or {}).get('p1_tag' if side == 0 else 'p2_tag', '')

    def chars(self, side):
        return (self.parsed or {}).get('p1_chars' if side == 0 else 'p2_chars', '')


def read_and_analyze(source, tournament_id, log, store=True, label=None):
    """Steps 1: returns ([ParsedSet], archive report)."""
    workdir = storage.make_workdir()
    out = []
    seen = set()
    try:
        total = archive.count_sets(source)
        if total:
            log(f'About {total} sets to read', flush=True)
        reader, sets = archive.iter_sets(source, workdir, label=label)
        for i, aset in enumerate(sets):
            ps = ParsedSet(i, aset)
            games = []
            for g in aset.games:
                if g.sha256 in seen:
                    log(f'Skipped {g.name} in {aset.title}: the same file appears earlier in the archive')
                else:
                    seen.add(g.sha256)
                    games.append(g)
            if not games:
                continue
            results = analyze_paths([g.path for g in games])
            for g in games:
                rel, size = (storage.store_game(tournament_id, g.path, g.sha256) if store else ('', 0))
                ps.games.append({'number': g.game_number, 'name': g.name, 'sha256': g.sha256, 'raw_size': g.size,
                                 'file_path': rel, 'file_size': size, 'result': results.get(g.path) or {},
                                 'name_info': g.name_info})
            bad = sum(1 for g in ps.games if not g['result'].get('ok'))
            log(f'Read set {i + 1}: {ps.title} ({len(ps.games)} games{f", {bad} unreadable" if bad else ""})')
            out.append(ps)
        return out, reader.report
    finally:
        archive.remove_workdir(workdir)


# How the log line for skipped games starts. The review page looks for it.
SKIPPED_THEIRS = 'ALREADY UPLOADED '


def may_change(upload, replay_set):
    """May this upload move or update a set that is already here? Your own sets: yes. Someone
    else's, or one with no known owner: staff only. The command line (no uploader) counts as staff."""
    me = upload.uploaded_by if upload is not None else None
    if me is None:
        return upload is None or not upload.archive_path    # a sent file whose account is gone isn't staff
    if me.is_staff:
        return True
    owner = replay_set.upload.uploaded_by_id if replay_set.upload_id else None
    return owner == me.pk


def leave_others_alone(sets, existing_games, upload, log, res):
    """Drop every game that is in somebody else's replay set, and sets with nothing left."""
    left = []
    for ps in sets:
        theirs = [g for g in ps.games
                  if g['sha256'] in existing_games and not may_change(upload, existing_games[g['sha256']].replay_set)]
        if theirs:
            res.skipped_games += len(theirs)
            # Reading the archive may have stored a second copy under this event's folder.
            res.stale_files += [g['file_path'] for g in theirs if g['file_path']]
            ps.games = [g for g in ps.games if g not in theirs]
            log(f'{SKIPPED_THEIRS}{ps.title}: {len(theirs)} game{"" if len(theirs) == 1 else "s"} skipped')
        if ps.games:
            left.append(ps)
    return left


def _alias_map():
    from main.models import PlayerTagAlias
    m = collections.defaultdict(set)
    for alias, pid in PlayerTagAlias.objects.values_list('alias', 'player_id'):
        m[alias].add(pid)
    return m


def _name_map():
    from main.models import Player
    m = collections.defaultdict(set)
    for pid, name in Player.objects.values_list('id', 'name'):
        n = norm(name)
        if n:
            m[n].add(pid)
    return m


def _side_norms(ps, player_ids, names, aliases_by_player):
    out = []
    for side in (0, 1):
        s = {norm(ps.tag(side))}
        pid = player_ids[side]
        if pid:
            s.add(norm(names.get(pid, '')))
            s |= aliases_by_player.get(pid, set())
        out.append({x for x in s if x})
    return tuple(out)


def _parse_dt(s):
    if not s:
        return None
    try:
        dt = datetime.datetime.fromisoformat(s.replace('Z', '+00:00'))
    except ValueError:
        return None
    return dt if timezone.is_aware(dt) else timezone.make_aware(dt, datetime.timezone.utc)


def build_stats(result, mapping, method, source_name=''):
    """The ReplayGame.stats JSON (see main/FEATURES.md and the backend report for its shape)."""
    if not result.get('ok'):
        return {'error': result.get('error') or 'not analysed', 'source_name': source_name,
                'mapping': _mapping_json(mapping, method)}
    stats = dict(result.get('stats') or {})
    stats.update({
        'stats_version': result.get('stats_version'),
        'settings': result.get('settings'),
        'metadata': result.get('metadata'),
        'game_end': result.get('game_end'),
        'duration_frames': result.get('duration_frames'),
        'players': result.get('players') or [],
        'source_name': source_name,
        'mapping': _mapping_json(mapping, method),
    })
    return stats


def _mapping_json(mapping, method):
    return {'ports': {str(p): s for p, s in (mapping or {}).items()}, 'method': method}


def mapping_from_stats(stats):
    m = (stats or {}).get('mapping') or {}
    return {int(p): s for p, s in (m.get('ports') or {}).items()}, m.get('method') or ''


def apply_analysis(game, result, mapping, method, player_for_side, source_name=None):
    """Copy one analyser result onto a ReplayGame and its ReplayPlayerGame rows."""
    from main.models import ReplayPlayerGame
    ok = bool(result.get('ok'))
    settings_ = result.get('settings') or {}
    game.stage_id = settings_.get('stage_id')
    game.start_at = _parse_dt((result.get('metadata') or {}).get('start_at'))
    game.duration_frames = result.get('duration_frames')
    game.winner_port = (result.get('game_end') or {}).get('winner_port')
    game.end_method = (result.get('game_end') or {}).get('method')
    game.slippi_version = (settings_.get('slp_version') or '')[:20]
    game.stats_version = int(result.get('stats_version') or 0) if ok else 0
    if source_name is None:
        source_name = (game.stats or {}).get('source_name') or ''
    game.stats = build_stats(result, mapping, method, source_name)
    game.highlights = (result.get('highlights') or []) if ok else []
    game.analyzed_at = timezone.now()
    game.save()

    by_port = {p['port']: p for p in settings_.get('players') or []}
    stat_rows = {p['port']: p for p in result.get('players') or []}
    keep = []
    for port, sp in by_port.items():
        st = stat_rows.get(port, {})
        side = mapping.get(port)
        defaults = {
            'player_id': player_for_side[side] if side in (0, 1) else None,
            'character_id': sp.get('character_id'),
            'costume': sp.get('costume'),
            'tag': (sp.get('display_name') or sp.get('nametag') or '')[:100],
            'connect_code': (sp.get('connect_code') or '')[:20],
            'won': st.get('won'),
        }
        for f in PLAYER_STAT_FIELDS:
            defaults[f] = st.get(f)
        ReplayPlayerGame.objects.update_or_create(game=game, port=port, defaults=defaults)
        keep.append(port)
    ReplayPlayerGame.objects.filter(game=game).exclude(port__in=keep).delete()


class IngestResult:
    def __init__(self):
        self.sets = 0
        self.games = 0
        self.matched = 0
        self.same_score = 0
        self.side = 0
        self.unmatched = 0
        self.created_sets = 0
        self.updated_sets = 0
        self.created_games = 0
        self.updated_games = 0
        self.failed_sets = 0
        self.published = 0
        self.unreadable_games = 0
        self.skipped_games = 0  # already uploaded by somebody else, so left alone
        self.stale_files = []   # relative paths of games dropped from a set; removed at the end
        self.lines = []


def ingest_archive(source, tournament, upload=None, dry_run=False, publish=False, echo=None, label=None):
    """Ingest one archive or folder for one tournament. See the module docstring."""
    from main.models import Player, PlayerTagAlias, ReplayGame, ReplaySet, Set

    log = Log(upload, echo)
    res = IngestResult()
    started = time.monotonic()
    log(f'Reading {label or os.path.basename(str(source))} for {tournament.name} ({tournament.id})'
        f'{" - dry run, nothing is saved" if dry_run else ""}', flush=True)

    sets, report = read_and_analyze(source, tournament.id, log, store=not dry_run, label=label)
    log(f'{sum(len(s.games) for s in sets)} games in {len(sets)} sets read in {time.monotonic() - started:.0f}s'
        f'{f"; {report.skipped_other} other files skipped" if report.skipped_other else ""}', flush=True)
    for name, why in report.skipped_bad:
        log(f'Skipped {os.path.basename(name)}: {why}')

    # --- existing rows (re-upload) ---
    all_shas = [g['sha256'] for s in sets for g in s.games]
    existing_games = {g.sha256: g for g in ReplayGame.objects.filter(sha256__in=all_shas)
                      .select_related('replay_set__upload')}
    sets = leave_others_alone(sets, existing_games, upload, log, res)
    res.sets = len(sets)
    res.games = sum(len(s.games) for s in sets)
    res.unreadable_games = sum(1 for s in sets for g in s.games if not g['result'].get('ok'))
    existing_rs = {}
    for ps in sets:
        rs = next((existing_games[g['sha256']].replay_set for g in ps.games if g['sha256'] in existing_games), None)
        if rs is None:
            same_name = ReplaySet.objects.filter(tournament=tournament, source_name=ps.title[:255])
            rs = next((r for r in same_name.select_related('upload').order_by('pk') if may_change(upload, r)), None)
        if rs is not None and rs.pk not in {x.pk for x in existing_rs.values()}:
            existing_rs[ps.key] = rs
    being_updated = {rs.pk for rs in existing_rs.values()}

    # --- match ---
    site_rows = list(Set.objects.filter(tournament=tournament).select_related('player1', 'player2'))
    site_by_id = {s.id: s for s in site_rows}
    taken = set(ReplaySet.objects.filter(set__tournament=tournament).exclude(pk__in=being_updated)
                .values_list('set_id', flat=True))
    manual = {k: rs for k, rs in existing_rs.items() if rs.match_status == 'manual'}
    taken |= {rs.set_id for rs in manual.values() if rs.set_id}
    aliases = _alias_map()
    candidates = [Candidate(ps.key, ps.bracket, ps.round, ps.tag(0), ps.tag(1), (ps.parsed or {}).get('suffix'))
                  for ps in sets if ps.parsed and ps.key not in manual]
    site_sets = [SiteSet.from_model(s) for s in site_rows]
    matches, side_keys, learned, main_brackets = classify(candidates, site_sets, aliases, taken)

    entrant_ids = {pid for s in site_rows for pid in (s.player1_id, s.player2_id) if pid}
    names = {p.id: p.name for p in Player.objects.filter(id__in=entrant_ids)}
    name_map = None
    aliases_by_player = collections.defaultdict(set)
    for a, pids in aliases.items():
        for pid in pids:
            aliases_by_player[pid].add(a)
    for n, _raw, pid in learned:
        aliases_by_player[pid].add(n)

    # --- per set: players, mapping, score ---
    plans = []
    for ps in sets:
        plan = {'ps': ps, 'status': 'unmatched', 'set_id': None, 'players': [None, None], 'site_score': None}
        if ps.key in manual:
            rs = manual[ps.key]
            plan.update(status='manual', set_id=rs.set_id, players=[rs.player1_id, rs.player2_id])
        elif ps.key in matches:
            m = matches[ps.key]
            plan.update(status='auto', set_id=m.site_set.id, players=[m.player1_id, m.player2_id],
                        site_score=m.site_score(), step=m.step)
        else:
            if ps.key in side_keys:
                plan['status'] = 'side'
            if ps.parsed:
                if name_map is None:
                    name_map = _name_map()
                plan['players'] = [resolve_tag(ps.tag(i), aliases, name_map, entrant_ids) for i in (0, 1)]
                old = existing_rs.get(ps.key)     # a name linked on the review page stays linked
                if old is not None and (old.p1_tag, old.p2_tag) == (ps.tag(0)[:100], ps.tag(1)[:100]):
                    plan['players'] = [new or had for new, had in zip(plan['players'], (old.player1_id, old.player2_id))]
        for pid in plan['players']:
            if pid and pid not in names:
                names.update({p.id: p.name for p in Player.objects.filter(id=pid)})
        norms = _side_norms(ps, plan['players'], names, aliases_by_player)
        chars = (char_ids(ps.chars(0)), char_ids(ps.chars(1)))
        old_games = {}
        if ps.key in existing_rs:
            old_games = {g.sha256: g for g in existing_rs[ps.key].games.all()}
        plan['maps'] = []
        for g in ps.games:
            r = g['result']
            old = old_games.get(g['sha256'])
            old_map, old_method = mapping_from_stats(old.stats) if old else ({}, '')
            if old_method == 'manual':
                mapping, method = old_map, 'manual'
            else:
                mapping, method = map_ports((r.get('settings') or {}).get('players') or [], norms, chars,
                                            g['name_info'])
            plan['maps'].append((mapping, method))
        plan['score'] = score_from_games([(g['result'].get('game_end') or {}).get('winner_port'), mp]
                                         for g, (mp, _m) in zip(ps.games, plan['maps']))
        if plan['site_score'] is None and plan['set_id'] and plan['set_id'] in site_by_id:
            s = site_by_id[plan['set_id']]
            plan['site_score'] = ((s.player1_score, s.player2_score) if s.player1_id == plan['players'][0]
                                  else (s.player2_score, s.player1_score))
        plans.append(plan)

    # --- report ---
    _report(log, res, plans, site_rows, learned, names, main_brackets, sets)
    if dry_run:
        log(f'Dry run finished in {time.monotonic() - started:.0f}s.', flush=True)
        res.lines = log.lines
        return res

    # --- write ---
    for n, raw, pid in learned:
        PlayerTagAlias.objects.get_or_create(alias=n[:100], player_id=pid,
                                             defaults={'display': raw[:100], 'source': 'replay'})
    # Sets whose automatic match moved: free their old link first, so two replay
    # sets that trade site sets don't trip the one-to-one constraint.
    moved = [existing_rs[p['ps'].key].pk for p in plans if p['ps'].key in existing_rs and p['status'] != 'manual'
             and existing_rs[p['ps'].key].set_id != p['set_id']]
    if moved:
        ReplaySet.objects.filter(pk__in=moved).update(set=None)
        for rs in existing_rs.values():
            if rs.pk in moved:
                rs.set_id = None
    for plan in plans:
        ps = plan['ps']
        try:
            with transaction.atomic():
                created = _write_set(plan, tournament, upload, existing_rs.get(ps.key), existing_games, publish, res)
            if created:
                res.created_sets += 1
            else:
                res.updated_sets += 1
        except Exception as e:  # one bad set must not sink the upload
            res.failed_sets += 1
            log(f'FAILED to save {ps.title}: {e.__class__.__name__}: {e}', flush=True)

    # Only now, with every set committed, remove files no game points at any more.
    for rel in set(res.stale_files):
        storage.remove_if_unreferenced(rel)

    log(f'Saved: {res.created_sets} new sets, {res.updated_sets} updated, {res.created_games} new games, '
        f'{res.updated_games} updated{f", {res.failed_sets} failed" if res.failed_sets else ""}'
        f'{f"; {res.published} published" if publish else ""}'
        f'{f"; {res.skipped_games} games left alone, someone else uploaded them" if res.skipped_games else ""}. Took {time.monotonic() - started:.0f}s.', flush=True)
    res.lines = log.lines
    return res


def _write_set(plan, tournament, upload, rs, existing_games, publish, res):
    from main.models import ReplayGame, ReplaySet
    ps = plan['ps']
    created = rs is None
    if created:
        rs = ReplaySet(tournament=tournament)
    p = ps.parsed or {}
    rs.upload = upload if upload is not None else rs.upload
    rs.tournament = tournament
    rs.bracket = (p.get('bracket') or '')[:100]
    rs.round_code = (p.get('round') or '')[:10]
    rs.source_name = ps.title[:255]
    rs.p1_tag, rs.p2_tag = (p.get('p1_tag') or '')[:100], (p.get('p2_tag') or '')[:100]
    rs.p1_chars, rs.p2_chars = (p.get('p1_chars') or '')[:100], (p.get('p2_chars') or '')[:100]
    if plan['status'] != 'manual':
        rs.match_status = plan['status']
        rs.set_id = plan['set_id']
        rs.player1_id, rs.player2_id = plan['players']
        if rs.set_id is None and rs.match_status == 'unmatched':
            rs.is_published = False
    rs.p1_score, rs.p2_score = plan['score']
    if publish and plan_is_good(plan):
        rs.is_published = True
    rs.save()
    if rs.is_published:
        res.published += 1

    # Games: keep rows by sha256, renumber safely, drop games no longer in this set.
    new_shas = [g['sha256'] for g in ps.games]
    # Files are not removed here: this runs inside the set's transaction (a rollback
    # would restore the row but not the file), and the same sha256 may move to
    # another set later in this upload and reuse the file. See the end of ingest_archive.
    for old in rs.games.exclude(sha256__in=new_shas):
        res.stale_files.append(old.file_path)
        old.delete()
    rows = []
    for i, g in enumerate(ps.games):
        game = existing_games.get(g['sha256'])
        if game is None:
            game = ReplayGame(sha256=g['sha256'])
            res.created_games += 1
        else:
            res.updated_games += 1
        game.replay_set = rs
        game.game_number = 1000 + i  # temporary: avoids unique clashes while renumbering
        game.file_path = g['file_path'] or game.file_path
        game.file_size = g['file_size'] or game.file_size
        game.raw_size = g['raw_size']
        game.save()
        rows.append((game, g))
    for (game, g), (mapping, method) in zip(rows, plan['maps']):
        game.game_number = g['number']
        apply_analysis(game, g['result'], mapping, method, [rs.player1_id, rs.player2_id], g['name'])
    sync_game_rows(rs)
    return created


def plan_is_good(plan):
    """Safe to publish without review: matched with the site's score, or a side-bracket set."""
    if plan['status'] == 'side':
        return True
    if plan['status'] in ('auto', 'manual'):
        return plan.get('site_score') is None or list(plan['site_score']) == list(plan['score'])
    return False


def _report(log, res, plans, site_rows, learned, names, main_brackets, sets):
    res.matched = sum(1 for p in plans if p['status'] in ('auto', 'manual'))
    res.side = sum(1 for p in plans if p['status'] == 'side')
    res.unmatched = sum(1 for p in plans if p['status'] == 'unmatched')
    wrong = [p for p in plans if p['status'] in ('auto', 'manual') and p['site_score'] is not None
             and list(p['site_score']) != list(p['score'])]
    res.same_score = res.matched - len(wrong)
    brackets = collections.Counter(p['ps'].bracket or '(unnamed)' for p in plans)
    log('Brackets: ' + ', '.join(f'{b} ({n} sets{", main event" if b in main_brackets else ""})'
                                  for b, n in brackets.most_common()))
    log(f'{res.matched} sets matched, {res.same_score} with the same score as the site; '
        f'{res.side} side-bracket sets; {res.unmatched} not matched')
    if learned:
        log('Different tags (replay -> site): ' + ', '.join(f'{raw} -> {names.get(pid, pid)}' for _n, raw, pid in learned))
    for p in wrong:
        log(f'SCORE DIFFERS {p["ps"].title}: replays {p["score"][0]}-{p["score"][1]}, '
            f'site {p["site_score"][0]}-{p["site_score"][1]}')
    for p in plans:
        if p['status'] == 'unmatched':
            log(f'NOT MATCHED {p["ps"].title}')
        weak = sum(1 for _m, method in p['maps'] if method == 'port-order')
        if weak:
            log(f'CHECK PORTS {p["ps"].title}: {weak} game(s) mapped by port order only')
        for prob in p['ps'].problems:
            log(f'NOTE {p["ps"].title}: {prob}')
    used = {p['set_id'] for p in plans if p['set_id']}
    log(f'{sum(1 for s in site_rows if s.id not in used)} of {len(site_rows)} site sets have no replay')
    stages = collections.Counter(g['result'].get('settings', {}).get('stage_id') for s in sets for g in s.games
                                 if g['result'].get('ok'))
    odd = {k: v for k, v in stages.items() if k not in LEGAL_STAGES}
    if odd:
        log('Games on non-tournament stages: ' + ', '.join(f'{stage_name(k)} ({v})' for k, v in odd.items()))
    bad = [(s.title, g['name'], g['result'].get('error')) for s in sets for g in s.games if not g['result'].get('ok')]
    for title, name, err in bad:
        log(f'UNREADABLE {title} / {name}: {err}')
