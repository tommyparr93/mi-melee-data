"""Background processing for web uploads.

An archive can take a minute or more to analyse, far beyond gunicorn's request
timeout, so the upload view saves the file, creates a ReplayUpload and starts
`manage.py ingest_replays --upload <id>` as its own process (the same pattern
as main.elo.start_background_recompute). The page then polls the upload's
status and log. ingest.ingest_lock() makes several uploads queue instead of
running side by side.
"""
import os
import traceback

from django.utils import timezone

from . import storage


def log_path():
    return os.path.join(storage.replay_root(), 'ingest.log')


def start_background_ingest(upload_id):
    import subprocess
    import sys
    from django.conf import settings

    if os.name == 'nt':
        kwargs = {'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP}
    else:
        kwargs = {'start_new_session': True}
    os.makedirs(storage.replay_root(), exist_ok=True)
    with open(log_path(), 'a') as log:
        subprocess.Popen([sys.executable, os.path.join(settings.BASE_DIR, 'manage.py'), 'ingest_replays',
                          '--upload', str(int(upload_id))],
                         cwd=settings.BASE_DIR, stdout=log, stderr=subprocess.STDOUT,
                         stdin=subprocess.DEVNULL, **kwargs)


def run_upload(upload, publish=False, echo=None):
    """Process one ReplayUpload. Safe to call again on a failed upload."""
    from .ingest import Log, ingest_archive, ingest_lock

    if not upload.tournament_id:
        upload.status = 'failed'
        upload.log += 'No tournament chosen.\n'
        upload.finished_at = timezone.now()
        upload.save()
        return None
    path = storage.abspath(upload.archive_path) if upload.archive_path else ''
    if not path or not os.path.exists(path):
        upload.status = 'failed'
        upload.log += 'The uploaded file is gone; upload it again.\n'
        upload.finished_at = timezone.now()
        upload.save()
        return None

    upload.status = 'pending'
    upload.save(update_fields=['status'])
    with ingest_lock():
        upload.refresh_from_db()
        upload.status = 'processing'
        upload.save(update_fields=['status'])
        label = os.path.splitext(upload.original_name or '')[0] or None
        try:
            res = ingest_archive(path, upload.tournament, upload=upload, publish=publish, echo=echo, label=label)
        except Exception as e:
            upload.refresh_from_db()
            upload.log += f'FAILED: {e.__class__.__name__}: {e}\n'
            upload.log += ''.join(traceback.format_exc().splitlines(True)[-6:])
            upload.status = 'failed'
            upload.finished_at = timezone.now()
            upload.save()
            return None

    upload.refresh_from_db()
    upload.set_count = res.sets
    upload.game_count = res.games
    upload.matched_count = res.matched
    upload.status = 'published' if publish else 'review'
    upload.finished_at = timezone.now()
    # The games are stored one by one; the archive itself isn't needed any more.
    try:
        os.remove(path)
        upload.archive_path = ''
    except OSError:
        pass
    upload.save()
    return res
