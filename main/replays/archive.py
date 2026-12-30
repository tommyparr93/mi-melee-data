"""Read a tournament's replay export safely.

Accepted inputs:
- a zip of per-set zips (the usual Slippi/TO export), optionally inside a folder in the zip;
- a zip with loose .slp files, grouped into sets by the folder they sit in;
- a folder holding set zips, and/or sub-folders of .slp files, and/or loose .slp files.

A set's title is its zip name (or folder name), e.g.
``Melee Singles WSF - Keaton (Marth) vs Walrus (Sheik)``, and each game's number
comes from the start of its file name (``1 - Keaton (Marth), Walrus (Sheik) - Battlefield.slp``).

Safety, because the archive comes from a web upload:
- Entry names are never used as paths on disk. Extracted files get random names
  in a scratch folder, so ``../`` or absolute names can't escape; such names are
  also refused outright.
- Limits on entry count, bytes per file, total bytes and compression ratio, counted
  on the bytes actually produced (not just the sizes the zip claims): zip bombs stop early.
- Only .slp entries that start with the Slippi header are taken. Everything else,
  including the TO's private ``enforcer.csv``, is skipped without being read.
- Everything streams to disk in 1 MB chunks; a 180 MB archive never sits in memory.

iter_sets() yields one set at a time so the caller can analyse and store its
games and then delete the scratch copies before the next set is extracted.
"""
import hashlib
import os
import re
import shutil
import uuid
import zipfile
import zlib
from dataclasses import dataclass, field

SLP_HEADER = b'{U\x03raw[$U#l'
CHUNK = 1024 * 1024

MAX_ENTRIES = 20000               # entries across every zip in the archive
MAX_SLP_BYTES = 64 * 1024 ** 2    # one game is ~2-6 MB; an 8-minute timeout game ~10 MB
MAX_NESTED_ZIP_BYTES = 1024 ** 3  # one set zip
MAX_TOTAL_BYTES = 16 * 1024 ** 3  # everything extracted from one archive
MAX_RATIO = 200                   # .slp deflates about 4-6:1; bombs are 1000:1 and up
MAX_DEPTH = 3                     # zip in zip in zip

# From offline/replays/match_replays.py: "<Bracket> <Round>[ n] - <Tag> (<Chars>) vs <Tag> (<Chars>)[ n]"
SET_NAME = re.compile(r'(.+?) (GF|[WL](?:QF|SF|F|R\d+))( \d+)? - (.+) \((.+?)\) vs (.+) \((.+?)\)( \d+)?$')
# "1 - Keaton (Marth), TrevMoney (Falco) - Yoshi's Story.slp"
GAME_NAME = re.compile(r'^(\d+)\s*-\s*(.+) \((.+?)\), (.+) \((.+?)\) - (.+?)\.slp$', re.I)
GAME_NUMBER = re.compile(r'^\s*(?:game\s*)?(\d+)', re.I)


class ArchiveError(Exception):
    """The archive as a whole can't be read or breaks a limit."""


@dataclass
class ArchiveGame:
    game_number: int
    name: str            # entry name inside its set (for messages and tag/char hints)
    path: str            # scratch copy on disk
    sha256: str
    size: int
    name_info: dict = None   # parsed GAME_NAME parts, or None


@dataclass
class ArchiveSet:
    title: str
    games: list = field(default_factory=list)
    parsed: dict = None      # parse_set_title(title), or None
    problems: list = field(default_factory=list)


@dataclass
class Report:
    entries: int = 0
    bytes: int = 0
    skipped_other: int = 0   # non-replay files (csv, txt, images ...). Names are not recorded.
    skipped_bad: list = field(default_factory=list)  # (name, reason) for refused .slp/.zip entries


def parse_set_title(title):
    """Parts of a set title, or None if it doesn't follow the export format."""
    m = SET_NAME.match((title or '').strip())
    if not m:
        return None
    return {
        'bracket': m[1].strip(), 'round': m[2], 'round_n': int(m[3]) if m[3] else None,
        'p1_tag': m[4].strip(), 'p1_chars': m[5].strip(), 'p2_tag': m[6].strip(), 'p2_chars': m[7].strip(),
        'suffix': int(m[8]) if m[8] else None,
    }


def parse_game_name(name):
    base = os.path.basename(name)
    m = GAME_NAME.match(base)
    if not m:
        return None
    return {'number': int(m[1]), 'tag_a': m[2].strip(), 'chars_a': m[3].strip(), 'tag_b': m[4].strip(),
            'chars_b': m[5].strip(), 'stage': m[6].strip()}


def game_number_from_name(name):
    m = GAME_NUMBER.match(os.path.basename(name))
    return int(m[1]) if m else None


def _unsafe_name(name):
    n = name.replace('\\', '/')
    return n.startswith('/') or re.match(r'^[A-Za-z]:', n) is not None or '..' in n.split('/') or '\x00' in n


def _is_slp(name):
    return name.lower().endswith('.slp')


def _is_zip(name):
    return name.lower().endswith('.zip')


def _skip_name(name):
    base = os.path.basename(name.rstrip('/'))
    return name.startswith('__MACOSX/') or '/__MACOSX/' in name or base.startswith('._') or base.startswith('.')


class _Budget:
    def __init__(self):
        self.entries = 0
        self.bytes = 0

    def entry(self):
        self.entries += 1
        if self.entries > MAX_ENTRIES:
            raise ArchiveError(f'More than {MAX_ENTRIES} entries in the archive.')

    def add(self, n):
        self.bytes += n
        if self.bytes > MAX_TOTAL_BYTES:
            raise ArchiveError(f'Archive expands to more than {MAX_TOTAL_BYTES // 1024 ** 3} GB.')


class _EntryRefused(Exception):
    pass


def _copy_limited(src, dest_path, limit, budget, want_hash=False, check_header=False):
    """Stream src to dest_path. Counts real bytes. Returns (size, sha256 or None)."""
    h = hashlib.sha256() if want_hash else None
    size = 0
    first = True
    with open(dest_path, 'wb') as out:
        while True:
            chunk = src.read(CHUNK)
            if not chunk:
                break
            if first and check_header and chunk[:len(SLP_HEADER)] != SLP_HEADER:
                raise _EntryRefused('not a Slippi replay (bad header)')
            first = False
            size += len(chunk)
            if size > limit:
                raise _EntryRefused(f'larger than {limit // 1024 ** 2} MB')
            budget.add(len(chunk))
            if h:
                h.update(chunk)
            out.write(chunk)
    if check_header and size == 0:
        raise _EntryRefused('empty file')
    return size, (h.hexdigest() if h else None)


def _check_ratio(info):
    if info.file_size > 1024 ** 2 and info.file_size > MAX_RATIO * max(info.compress_size, 1):
        raise _EntryRefused('compression ratio too high')


def _finish_set(title, games):
    """Order games by number and fill in numbers the names didn't give."""
    s = ArchiveSet(title=title, parsed=parse_set_title(title))
    games.sort(key=lambda g: (g.game_number is None, g.game_number or 0, g.name))
    used = set()
    for i, g in enumerate(games, 1):
        if g.game_number is None or g.game_number in used or g.game_number < 1:
            if g.game_number is not None:
                s.problems.append(f'duplicate game number in "{g.name}", renumbered')
            g.game_number = max(used | {0, i - 1}) + 1
        used.add(g.game_number)
    s.games = games
    return s


def _cleanup(games):
    for g in games:
        try:
            os.remove(g.path)
        except OSError:
            pass


class ArchiveReader:
    """Iterate the sets of an archive or folder. Use iter_sets(); see the module docstring."""

    def __init__(self, source, workdir, label=None):
        self.source = source
        self.label = label  # title for replays at the top level of the archive (default: its file name)
        self.workdir = workdir
        self.report = Report()
        self._budget = _Budget()

    def _tmp(self, suffix):
        return os.path.join(self.workdir, uuid.uuid4().hex + suffix)

    def _take_slp(self, opener, name, declared=None):
        """Extract one .slp. Returns an ArchiveGame or None (refused, reason recorded)."""
        dest = self._tmp('.slp')
        try:
            with opener() as src:
                size, sha = _copy_limited(src, dest, MAX_SLP_BYTES, self._budget, want_hash=True, check_header=True)
        except (_EntryRefused, zipfile.BadZipFile, EOFError, ValueError, NotImplementedError, zlib.error) as e:
            if os.path.exists(dest):
                os.remove(dest)
            self.report.skipped_bad.append((name, str(e) or e.__class__.__name__))
            return None
        info = parse_game_name(name)
        num = info['number'] if info else game_number_from_name(name)
        return ArchiveGame(game_number=num, name=os.path.basename(name), path=dest, sha256=sha, size=size,
                           name_info=info)

    def _zip_sets(self, zpath, label, depth):
        """Sets inside one zip file on disk. Nested zips are sets (or more levels of grouping)."""
        if depth > MAX_DEPTH:
            self.report.skipped_bad.append((label, 'zips nested too deep'))
            return
        try:
            zf = zipfile.ZipFile(zpath)
        except (zipfile.BadZipFile, OSError) as e:
            if depth == 0:
                raise ArchiveError(f'Not a readable zip file: {e}')
            self.report.skipped_bad.append((label, 'not a readable zip'))
            return
        with zf:
            loose = {}  # folder inside this zip -> [ArchiveGame]
            infos = zf.infolist()
            for info in infos:
                self._budget.entry()
            for info in infos:
                name = info.filename
                if info.is_dir() or _skip_name(name):
                    continue
                if not (_is_slp(name) or _is_zip(name)):
                    self.report.skipped_other += 1   # e.g. enforcer.csv: never opened
                    continue
                if _unsafe_name(name):
                    self.report.skipped_bad.append((name, 'unsafe path'))
                    continue
                if info.flag_bits & 0x1:
                    self.report.skipped_bad.append((name, 'encrypted'))
                    continue
                try:
                    _check_ratio(info)
                except _EntryRefused as e:
                    self.report.skipped_bad.append((name, str(e)))
                    continue
                if _is_zip(name):
                    inner = self._tmp('.zip')
                    try:
                        with zf.open(info) as src:
                            _copy_limited(src, inner, MAX_NESTED_ZIP_BYTES, self._budget)
                    except (_EntryRefused, zipfile.BadZipFile, EOFError, ValueError, NotImplementedError,
                            zlib.error) as e:
                        if os.path.exists(inner):
                            os.remove(inner)
                        self.report.skipped_bad.append((name, str(e) or 'unreadable'))
                        continue
                    try:
                        yield from self._set_zip(inner, name, depth + 1)
                    finally:
                        if os.path.exists(inner):
                            os.remove(inner)
                else:
                    g = self._take_slp(lambda info=info: zf.open(info), name)
                    if g:
                        folder = os.path.dirname(name.replace('\\', '/'))
                        loose.setdefault(folder, []).append(g)
            for folder, games in loose.items():
                title = os.path.basename(folder) if folder else label
                yield _finish_set(title, games)

    def _set_zip(self, zpath, name, depth):
        """A nested zip: normally one set; if it holds zips itself, recurse."""
        title = os.path.splitext(os.path.basename(name.replace('\\', '/')))[0]
        try:
            with zipfile.ZipFile(zpath) as zf:
                has_zips = any(_is_zip(i.filename) for i in zf.infolist())
        except (zipfile.BadZipFile, OSError):
            self.report.skipped_bad.append((name, 'not a readable zip'))
            return
        if has_zips:
            yield from self._zip_sets(zpath, title, depth)
            return
        # A set zip: all its .slp files form one set, whatever folders they sit in.
        games = []
        for s in self._zip_sets(zpath, title, depth):
            games.extend(s.games)
        if games:
            yield _finish_set(title, games)

    def _dir_sets(self, root):
        root = os.path.abspath(root)
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith('.') and d != '__MACOSX')
            games = []
            for fn in sorted(filenames):
                full = os.path.join(dirpath, fn)
                if os.path.islink(full) or _skip_name(fn):
                    continue
                self._budget.entry()
                if _is_zip(fn):
                    yield from self._set_zip(full, fn, 1)
                elif _is_slp(fn):
                    g = self._take_slp(lambda full=full: open(full, 'rb'), fn)
                    if g:
                        games.append(g)
                else:
                    self.report.skipped_other += 1
            if games:
                yield _finish_set(os.path.basename(dirpath), games)

    def iter_sets(self):
        """Yield ArchiveSet objects. Each set's scratch files are deleted once the consumer moves on."""
        if os.path.isdir(self.source):
            gen = self._dir_sets(self.source)
        elif _is_zip(self.source) or zipfile.is_zipfile(self.source):
            label = self.label or os.path.splitext(os.path.basename(self.source))[0]
            gen = self._zip_sets(self.source, label, 0)
        elif _is_slp(self.source):
            g = self._take_slp(lambda: open(self.source, 'rb'), os.path.basename(self.source))
            gen = iter([_finish_set(os.path.splitext(os.path.basename(self.source))[0], [g])] if g else [])
        else:
            raise ArchiveError('Expected a .zip file or a folder of replays.')
        for s in gen:
            self.report.entries = self._budget.entries
            self.report.bytes = self._budget.bytes
            try:
                yield s
            finally:
                _cleanup(s.games)
        self.report.entries = self._budget.entries
        self.report.bytes = self._budget.bytes


def iter_sets(source, workdir, label=None):
    """Convenience wrapper: (reader, generator). Read reader.report after the loop."""
    reader = ArchiveReader(source, workdir, label)
    return reader, reader.iter_sets()


def count_sets(source):
    """Roughly how many sets an archive holds, without unpacking it: its zips, plus its folders with
    loose games. For showing progress only. None when that can't be told."""
    if os.path.isdir(source):
        return None
    try:
        with zipfile.ZipFile(source) as zf:
            names = [i.filename.replace('\\', '/') for i in zf.infolist()[:MAX_ENTRIES] if not _skip_name(i.filename)]
    except (zipfile.BadZipFile, OSError):
        return None
    return sum(1 for n in names if _is_zip(n)) + len({os.path.dirname(n) for n in names if _is_slp(n)}) or None


def remove_workdir(workdir):
    shutil.rmtree(workdir, ignore_errors=True)
