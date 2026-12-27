"""Ingest a tournament's Slippi replay export.

    manage.py ingest_replays export.zip --tournament 1710680 --dry-run   # match report only
    manage.py ingest_replays export.zip --tournament 1710680 --publish   # save and publish good sets
    manage.py ingest_replays some/folder --tournament 1710680
    manage.py ingest_replays --upload 12                                  # background worker for web uploads

--tournament is Tournament.id (the start.gg event id). Running it again on the
same archive updates the same rows. See main/replays/ingest.py.
"""
import os
import time

from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Read a Slippi replay archive (zip of set zips, or a folder), match it to a tournament and store stats.'

    def add_arguments(self, parser):
        parser.add_argument('path', nargs='?', help='A .zip export or a folder of set zips / .slp files.')
        parser.add_argument('--tournament', type=int, help='Tournament.id (start.gg event id).')
        parser.add_argument('--dry-run', action='store_true', help='Print the match report; save nothing.')
        parser.add_argument('--publish', action='store_true',
                            help='Publish matched sets whose score agrees with the site, and side-bracket sets.')
        parser.add_argument('--upload', type=int, help='Process this ReplayUpload (used by the upload page).')

    def handle(self, *args, **opts):
        from main.models import ReplayUpload, Tournament
        from main.replays.ingest import ingest_archive, ingest_lock
        from main.replays.jobs import run_upload

        if opts['upload']:
            try:
                upload = ReplayUpload.objects.select_related('tournament').get(pk=opts['upload'])
            except ReplayUpload.DoesNotExist:
                raise CommandError(f'No upload {opts["upload"]}')
            run_upload(upload, publish=opts['publish'], echo=self.stdout.write)
            return

        if not opts['path'] or not opts['tournament']:
            raise CommandError('Give a path and --tournament, or --upload ID.')
        if not os.path.exists(opts['path']):
            raise CommandError(f'Not found: {opts["path"]}')
        try:
            tournament = Tournament.objects.get(pk=opts['tournament'])
        except Tournament.DoesNotExist:
            raise CommandError(f'No tournament {opts["tournament"]}')

        t0 = time.monotonic()
        if opts['dry_run']:
            ingest_archive(opts['path'], tournament, dry_run=True, echo=self.stdout.write)
            return
        from django.utils import timezone
        upload = ReplayUpload.objects.create(tournament=tournament, original_name=os.path.basename(opts['path'])[:255],
                                             status='processing')
        with ingest_lock():
            try:
                res = ingest_archive(opts['path'], tournament, upload=upload, publish=opts['publish'],
                                     echo=self.stdout.write)
            except Exception as e:
                upload.refresh_from_db()
                upload.status = 'failed'
                upload.log += f'FAILED: {e.__class__.__name__}: {e}\n'
                upload.finished_at = timezone.now()
                upload.save()
                raise
        upload.refresh_from_db()
        upload.set_count, upload.game_count, upload.matched_count = res.sets, res.games, res.matched
        upload.status = 'published' if opts['publish'] else 'review'
        upload.finished_at = timezone.now()
        upload.save()
        self.stdout.write(self.style.SUCCESS(f'Done in {time.monotonic() - t0:.0f}s (upload {upload.pk}).'))
