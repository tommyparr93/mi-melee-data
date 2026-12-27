"""Pull tournament pictures from start.gg into Tournament.image_url / Tournament.image.

    manage.py pull_tournament_images [--after YYYY-MM-DD] [--tournament ID] [--limit N]
                                     [--dry-run] [--overwrite] [--delay SECONDS]

Fill-only by default: tournaments that already have a local image are skipped
(--overwrite re-fetches them). Online events are skipped. Requests are spaced by
--delay (0.85 s keeps under start.gg's 80 requests a minute) and back off on 429.
Failures go to SyncErrorLog and the run carries on.
"""
import os
import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q

from main.models import SyncErrorLog, Tournament
from main.tournament_images import RateLimited, fetch_image_url, save_tournament_image, with_backoff


def _token():
    token = os.environ.get('SMASHGG_TOKEN') or getattr(settings, 'SMASHGG_TOKEN', '')
    if not token:
        import environ
        env = environ.Env()
        environ.Env.read_env()
        token = env('SMASHGG_TOKEN', default='')
    return token


class Command(BaseCommand):
    help = 'Download tournament images from start.gg (fill-only unless --overwrite).'

    def add_arguments(self, parser):
        parser.add_argument('--after', help='Only tournaments on or after this date (YYYY-MM-DD).')
        parser.add_argument('--tournament', type=int, help='Only this tournament (event) id.')
        parser.add_argument('--limit', type=int, help='Stop after this many tournaments.')
        parser.add_argument('--dry-run', action='store_true', help='Look up images but save nothing.')
        parser.add_argument('--overwrite', action='store_true', help='Replace images that are already stored.')
        parser.add_argument('--delay', type=float, default=0.85, help='Seconds between start.gg requests.')

    def handle(self, *args, **opts):
        token = _token()
        if not token:
            raise CommandError('SMASHGG_TOKEN is not set.')
        qs = Tournament.objects.exclude(online=True).order_by('-date', '-id')
        if opts['tournament']:
            qs = qs.filter(id=opts['tournament'])
        if opts['after']:
            qs = qs.filter(date__gte=opts['after'])
        if not opts['overwrite']:
            qs = qs.filter(Q(image='') | Q(image__isnull=True))
        if opts['limit']:
            qs = qs[:opts['limit']]

        counts = {}
        for t in qs:
            try:
                if opts['dry_run']:
                    url = with_backoff(lambda: fetch_image_url(token, t.id))
                    result = 'would-save' if url else 'no-image'
                    if url and opts['verbosity'] > 1:
                        self.stdout.write(f'  {t.id} {t.name}: {url}')
                else:
                    result = with_backoff(lambda: save_tournament_image(t, token, overwrite=opts['overwrite']))
            except RateLimited:
                result = 'rate-limited'
                SyncErrorLog.objects.create(tournament_name=(t.name or '')[:255], tournament_slug=t.slug,
                                            error_message=f'Tournament image for event {t.id}: rate limited')
            except Exception as e:  # network, bad JSON, storage: log and carry on
                result = 'error'
                SyncErrorLog.objects.create(tournament_name=(t.name or '')[:255], tournament_slug=t.slug,
                                            error_message=f'Tournament image for event {t.id}: {e}')
            counts[result] = counts.get(result, 0) + 1
            if opts['verbosity'] > 1:
                self.stdout.write(f'{t.id} {t.name}: {result}')
            time.sleep(opts['delay'])
        summary = ', '.join(f'{k} {v}' for k, v in sorted(counts.items())) or 'nothing to do'
        self.stdout.write(self.style.SUCCESS(f'Tournament images: {summary}'))
