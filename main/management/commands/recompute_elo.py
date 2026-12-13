"""Rebuild every Elo rating from scratch.

    python manage.py recompute_elo                    # rebuild and save
    python manage.py recompute_elo --dry-run --report # check the numbers, write nothing
    python manage.py recompute_elo --calibrate-seeds  # suggest SEED_* constants

It runs on its own after the nightly sync imports anything, after a manual
tournament add, a duplicate merge, and admin edits that affect ratings (set or
tournament PR eligibility, tiers, multipliers, seeds). Those background runs
use --queued. Changing constants in main/elo.py needs a deploy and then a run.
"""
from django.core.management.base import BaseCommand
from django.db import connection

from main import elo


class Command(BaseCommand):
    help = 'Rebuild player Elo ratings from all PR-eligible sets.'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true',
                            help='Replay and report, but write nothing.')
        parser.add_argument('--report', action='store_true',
                            help='Print prediction accuracy and agreement with each Michigan PR.')
        parser.add_argument('--calibrate-seeds', action='store_true',
                            help='Fit SSBMRank seed constants from an unseeded run. Writes nothing.')
        parser.add_argument('--top', type=int, default=0,
                            help='Print the top N rated players with at least 20 sets.')
        parser.add_argument('--queued', action='store_true',
                            help='For automatic runs: exit at once if another rebuild is already waiting to '
                                 'start (it will include this change), otherwise wait for any running one.')

    def handle(self, *args, **opts):
        if opts['calibrate_seeds']:
            return self._calibrate()
        if opts['queued'] and connection.vendor == 'postgresql':
            return self._queued()

        backtest = elo.Backtest(since=None) if opts['report'] else None
        if opts['dry_run']:
            engine, stats = elo.run_engine(on_outcome=backtest.observe if backtest else None)
            players = engine.players
            self.stdout.write(f"[DRY RUN] Rated {stats['rated']} sets for {len(players)} players "
                              f"({sum(1 for p in players.values() if p.seed)} seeded). Nothing was written.")
            top = sorted(((st.rating, pid, st.sets) for pid, st in players.items()
                          if st.sets >= elo.ESTABLISHED_SETS), reverse=True)
        else:
            if backtest:
                # The backtest needs its own replay; it's well under a second.
                elo.run_engine(on_outcome=backtest.observe)
            stats = elo.recompute_ratings()
            self.stdout.write(self.style.SUCCESS(
                f"Rated {stats['rated']} sets for {stats['players']} players "
                f"({stats['seeded']} seeded, {stats['skipped']} sets skipped)."))
            from main.models import PlayerRating
            top = [(r.rating, r.player_id, r.sets_played) for r in
                   PlayerRating.objects.filter(sets_played__gte=elo.ESTABLISHED_SETS).order_by('-rating')]

        if backtest:
            self.stdout.write('\nPrediction (each set scored on ratings before it was played):')
            for name, row in backtest.summary().items():
                self.stdout.write(f"  {name:<12} {row['sets']:>7} sets  log loss {row['log_loss']:.4f}  "
                                  f"higher-rated player won {row['accuracy']:.1%}")
            self.stdout.write('\nAgreement with Michigan PR at season end (1.0 = same order):')
            for name, n, rho in elo.pr_agreement():
                shown = f'{rho:.2f}' if rho is not None else 'n/a'
                self.stdout.write(f'  {name:<32} {n:>3} ranked players  {shown}')

        if opts['top']:
            from main.models import Player
            ids = [pid for _, pid, _ in top[:opts['top']]]
            names = dict(Player.objects.filter(id__in=ids).values_list('id', 'name'))
            self.stdout.write(f"\nTop {opts['top']} (20+ sets):")
            for i, (rating, pid, sets) in enumerate(top[:opts['top']], 1):
                self.stdout.write(f'  {i:>3}. {rating:7.1f}  {names.get(pid, pid)}  ({sets} sets)')

    def _queued(self):
        """At most one rebuild running and one waiting.

        Take the queue slot or leave (someone is already waiting and hasn't
        read the data yet, so they'll see our change). Then wait for the run
        lock, give up the queue slot so the next change can queue behind us,
        and rebuild. The run lock is the same key recompute_ratings takes, and
        advisory locks are re-entrant within a session, so that call doesn't
        block on us.
        """
        with connection.cursor() as cur:
            cur.execute('SELECT pg_try_advisory_lock(%s)', [elo.RECOMPUTE_QUEUE_LOCK_ID])
            if not cur.fetchone()[0]:
                self.stdout.write('A rebuild is already queued; it will include this change.')
                return
            try:
                cur.execute('SELECT pg_advisory_lock(%s)', [elo.RECOMPUTE_LOCK_ID])
            finally:
                cur.execute('SELECT pg_advisory_unlock(%s)', [elo.RECOMPUTE_QUEUE_LOCK_ID])
            try:
                stats = elo.recompute_ratings()
            finally:
                cur.execute('SELECT pg_advisory_unlock(%s)', [elo.RECOMPUTE_LOCK_ID])
        from django.utils import timezone
        self.stdout.write(f"{timezone.now():%Y-%m-%d %H:%M:%S} Rated {stats['rated']} sets for "
                          f"{stats['players']} players ({stats['seeded']} seeded).")

    def _calibrate(self):
        self._report_fit('National (SSBMRank)', elo.calibrate_seeds(), 'SEED',
                         elo.SEED_INTERCEPT, elo.SEED_SLOPE, (1, 10, 25, 50, 100))
        self.stdout.write('')
        self._report_fit('Regional (rank in tag)', elo.calibrate_regional_seeds(), 'REGIONAL_SEED',
                         elo.REGIONAL_SEED_INTERCEPT, elo.REGIONAL_SEED_SLOPE, (1, 3, 6, 10, 15))

    def _report_fit(self, title, fit, prefix, cur_a, cur_b, ranks):
        import math
        intercept, slope, pairs, buckets = fit
        self.stdout.write(f'== {title}')
        if intercept is None:
            self.stdout.write(self.style.WARNING(f'Only {len(pairs)} usable entries; not enough to fit.'))
            return
        self.stdout.write(f'Fitted on {len(pairs)} entries for players with {elo.ESTABLISHED_SETS}+ rated sets '
                          f'at the time (unseeded run).')
        self.stdout.write('Median earned rating by rank band:')
        for label, (n, median) in buckets.items():
            self.stdout.write(f'  #{label:<7} {n:>4} entries  {median:7.1f}')
        self.stdout.write(f'Suggested: {prefix}_INTERCEPT = {intercept:.0f}, {prefix}_SLOPE = {slope:.0f}')
        self.stdout.write(f'Current:   {prefix}_INTERCEPT = {cur_a:.0f}, {prefix}_SLOPE = {cur_b:.0f}')
        for r in ranks:
            self.stdout.write(f'  rank {r:>3}: suggested {intercept - slope * math.log(r):7.1f}, '
                              f'current {cur_a - cur_b * math.log(r):7.1f}')
