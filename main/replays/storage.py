"""Where replay files live on disk.

Everything is under settings.REPLAY_ROOT (git-ignored):

    <REPLAY_ROOT>/<tournament_id>/<sha256>.slp.gz   one game, gzipped (about 4x smaller)
    <REPLAY_ROOT>/uploads/<uuid>.zip                an uploaded archive until it is ingested
    <REPLAY_ROOT>/tmp/<uuid>/                       scratch space while an archive is read

Files are named by the sha256 of the raw .slp, so storing the same game twice
is a no-op, and ReplayGame.file_path is stored relative to REPLAY_ROOT so the
folder can be moved.
"""
import gzip
import os
import shutil
import tempfile
import uuid

from django.conf import settings

GZIP_LEVEL = 6


def replay_root():
    return os.path.abspath(settings.REPLAY_ROOT)


def _inside_root(path):
    root = replay_root()
    full = os.path.abspath(os.path.join(root, path))
    if os.path.commonpath([root, full]) != root:
        raise ValueError('Path leaves REPLAY_ROOT')
    return full


def game_relpath(tournament_id, sha256):
    if not sha256 or not all(c in '0123456789abcdef' for c in sha256):
        raise ValueError('Bad sha256')
    return f'{int(tournament_id)}/{sha256}.slp.gz'


def abspath(game_or_relpath):
    """Absolute path of a ReplayGame's stored file (or of a path relative to REPLAY_ROOT)."""
    rel = getattr(game_or_relpath, 'file_path', game_or_relpath)
    return _inside_root(rel)


def open_game(game):
    """The raw .slp bytes of a stored game, as a file object."""
    return gzip.open(abspath(game), 'rb')


def store_game(tournament_id, src_path, sha256):
    """Gzip src_path into place. Returns (relative path, stored size). Skips if already stored."""
    rel = game_relpath(tournament_id, sha256)
    dest = _inside_root(rel)
    if os.path.exists(dest):
        return rel, os.path.getsize(dest)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(dest), suffix='.part')
    try:
        with os.fdopen(fd, 'wb') as raw, open(src_path, 'rb') as src:
            with gzip.GzipFile(fileobj=raw, mode='wb', compresslevel=GZIP_LEVEL, mtime=0) as gz:
                shutil.copyfileobj(src, gz, 1024 * 1024)
        os.replace(tmp, dest)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    return rel, os.path.getsize(dest)


def delete_game_file(game):
    """Remove a game's stored file unless another ReplayGame still points at it."""
    from main.models import ReplayGame
    if ReplayGame.objects.filter(file_path=game.file_path).exclude(pk=game.pk).exists():
        return
    try:
        os.remove(abspath(game))
    except FileNotFoundError:
        pass


def remove_if_unreferenced(rel):
    """Delete a stored game file unless some ReplayGame still points at it."""
    from main.models import ReplayGame
    if not rel or ReplayGame.objects.filter(file_path=rel).exists():
        return
    try:
        os.remove(_inside_root(rel))
    except FileNotFoundError:
        pass


def uploads_dir():
    path = os.path.join(replay_root(), 'uploads')
    os.makedirs(path, exist_ok=True)
    return path


def new_upload_relpath(suffix='.zip'):
    return f'uploads/{uuid.uuid4().hex}{suffix}'


def make_workdir():
    """A fresh scratch folder under REPLAY_ROOT/tmp (same disk as the final files)."""
    base = os.path.join(replay_root(), 'tmp')
    os.makedirs(base, exist_ok=True)
    return tempfile.mkdtemp(dir=base)
