"""Fill Game rows (stage, characters, game winners) from start.gg for tournaments already in the DB.

Safe to re-run: start.gg rows are updated in place, replay and manual rows are never touched.
One event is fetched at a time, with a pause between requests and a backoff on 429s
(see main/games_import.py for the page size and why).
"""
import datetime
import time

import environ
from django.core.management.base import BaseCommand, CommandError

from main.games_import import new_stats, fetch_event_game_sets, import_set_nodes, summarise
from main.models import Game, SyncErrorLog, Tournament


class Command(BaseCommand):
    help = 'Import per-game stage and character data from start.gg for existing tournaments.'

    def add_arguments(self, parser):
        parser.add_argument('--after', help='Only tournaments on or after YYYY-MM-DD')
        parser.add_argument('--before', help='Only tournaments before YYYY-MM-DD')
        parser.add_argument('--tournament', type=int, action='append',
                            help='Tournament.id (start.gg event id); can be repeated')
        parser.add_argument('--missing-only', action='store_true',
                            help='Skip tournaments that already have any Game rows')
        parser.add_argument('--limit', type=int, help='Process at most this many tournaments')
        parser.add_argument('--delay', type=float, default=1.0, help='Seconds between tournaments')
        parser.add_argument('--dry-run', action='store_true', help='Fetch and report without saving')

    @staticmethod
    def _date(value, name):
        try:
            return datetime.datetime.strptime(value, '%Y-%m-%d').date()
        except ValueError:
            raise CommandError(f'{name} must be YYYY-MM-DD')

    def handle(self, *args, **options):
        qs = Tournament.objects.all()
        if options['tournament']:
            qs = qs.filter(id__in=options['tournament'])
        if options['after']:
            qs = qs.filter(date__gte=self._date(options['after'], '--after'))
        if options['before']:
            qs = qs.filter(date__lt=self._date(options['before'], '--before'))
        if options['missing_only']:
            # The null filter matters: NOT IN over a list holding NULL matches nothing in SQL.
            qs = qs.exclude(id__in=Game.objects.filter(set__tournament__isnull=False).values('set__tournament_id'))
        # id > 0: hand-entered legacy events have no start.gg event.
        tournaments = list(qs.filter(id__gt=0).order_by('date', 'id').values_list('id', 'name', 'slug'))
        if options['limit']:
            tournaments = tournaments[:options['limit']]
        if not tournaments:
            self.stdout.write('No tournaments match.')
            return

        env = environ.Env()
        environ.Env.read_env()
        token = env('SMASHGG_TOKEN')
        total = new_stats()
        failed = 0
        for i, (tid, name, slug) in enumerate(tournaments, 1):
            try:
                nodes = fetch_event_game_sets(token, tid)
                stats = import_set_nodes(nodes, dry_run=options['dry_run'])
            except Exception as exc:  # StartggError, network or database
                failed += 1
                self.stdout.write(self.style.ERROR(f'[{i}/{len(tournaments)}] {name} ({tid}): {exc}'))
                if not options['dry_run']:
                    SyncErrorLog.objects.create(
                        tournament_name=(name or '')[:255], tournament_slug=(slug or '')[:255] or None,
                        error_message=f'backfill_games for event {tid}: {exc}')
                continue
            self.stdout.write(f'[{i}/{len(tournaments)}] {name} ({tid}): {summarise(stats)}')
            for key, value in stats.items():
                if isinstance(value, set):
                    total[key] |= value
                else:
                    total[key] += value
            if i < len(tournaments):
                time.sleep(options['delay'])

        prefix = 'Dry run: ' if options['dry_run'] else ''
        self.stdout.write(self.style.SUCCESS(f'{prefix}{len(tournaments) - failed} tournaments done, '
                                             f'{failed} failed. {summarise(total)}'))
