"""Run the analyser again on stored games.

    manage.py reanalyze_replays                    # games older than the bundle's STATS_VERSION, or never analysed
    manage.py reanalyze_replays --tournament 1710680 --force

Use after rebuilding main/replays/node/analyze.cjs with a new STATS_VERSION.
Port mappings, matched players and publish state are kept; only the numbers change.
"""
import os

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction


class Command(BaseCommand):
    help = 'Re-run slippi-js analysis on stored replay games whose stats_version is out of date.'

    def add_arguments(self, parser):
        parser.add_argument('--tournament', type=int, help='Only this Tournament.id.')
        parser.add_argument('--force', action='store_true', help='Every game, whatever its stats_version.')
        parser.add_argument('--batch', type=int, default=20, help='Games per analyser run (default 20).')

    def handle(self, *args, **opts):
        import gzip
        import shutil

        from main.models import ReplayGame
        from main.replays import storage
        from main.replays.analyze import AnalyzerError, analyze_paths, bundle_stats_version
        from main.replays.ingest import apply_analysis, ingest_lock
        from main.replays.review import mapping_of, rescore, sync_game_rows

        try:
            version = bundle_stats_version()
        except AnalyzerError as e:
            raise CommandError(str(e))
        qs = ReplayGame.objects.select_related('replay_set').order_by('id')
        if opts['tournament']:
            qs = qs.filter(replay_set__tournament_id=opts['tournament'])
        if not opts['force']:
            qs = qs.filter(stats_version__lt=version)
        ids = list(qs.values_list('id', flat=True))
        self.stdout.write(f'{len(ids)} games to analyse (analyser stats_version {version}).')
        done = failed = 0
        with ingest_lock():
            workdir = storage.make_workdir()
            try:
                for i in range(0, len(ids), opts['batch']):
                    games = list(ReplayGame.objects.filter(id__in=ids[i:i + opts['batch']])
                                 .select_related('replay_set'))
                    paths = {}
                    for g in games:
                        dest = os.path.join(workdir, f'{g.sha256}.slp')
                        try:
                            with storage.open_game(g) as src, open(dest, 'wb') as out:
                                shutil.copyfileobj(src, out, 1024 * 1024)
                        except (OSError, EOFError, gzip.BadGzipFile) as e:
                            self.stderr.write(f'Game {g.id}: stored file unreadable ({e})')
                            failed += 1
                            continue
                        paths[g.id] = dest
                    results = analyze_paths(list(paths.values()), batch_size=opts['batch'])
                    touched = {}
                    for g in games:
                        if g.id not in paths:
                            continue
                        r = results.get(paths[g.id]) or {}
                        mapping, method = mapping_of(g)
                        if not r.get('ok') and g.stats_version > 0:
                            # Keep the old numbers rather than replacing them with an error.
                            failed += 1
                            self.stderr.write(f'Game {g.id}: {r.get("error")} (old stats kept)')
                            os.remove(paths[g.id])
                            continue
                        with transaction.atomic():
                            apply_analysis(g, r, mapping, method, [g.replay_set.player1_id, g.replay_set.player2_id])
                        touched[g.replay_set_id] = g.replay_set
                        if r.get('ok'):
                            done += 1
                        else:
                            failed += 1
                            self.stderr.write(f'Game {g.id}: {r.get("error")}')
                        os.remove(paths[g.id])
                    for rs in touched.values():
                        with transaction.atomic():
                            rescore(rs)
                            sync_game_rows(rs)
                    self.stdout.write(f'{min(i + opts["batch"], len(ids))}/{len(ids)}')
            finally:
                storage_cleanup(workdir)
        self.stdout.write(self.style.SUCCESS(f'Analysed {done} games; {failed} failed.'))


def storage_cleanup(workdir):
    from main.replays.archive import remove_workdir
    remove_workdir(workdir)
