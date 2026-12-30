"""Suggest tournament series from names, venues and schedules.

    manage.py group_tournament_series --dry-run
    manage.py group_tournament_series                  # Michigan (region 7)
    manage.py group_tournament_series --region 0       # every region
    manage.py group_tournament_series --rebuild-suggestions

Safe to run repeatedly. It only creates or edits series with status
'suggested', never touches tournaments staff placed by hand
(series_source='manual'), and only adds unassigned tournaments to confirmed or
hidden series. Staff review the suggestions at /series/review/.
"""
import datetime

from django.core.management.base import BaseCommand

from main import series as S


class Command(BaseCommand):
    help = 'Group recurring tournaments into suggested series.'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Report only; write nothing.')
        parser.add_argument('--region', type=int, default=7, help='Region id to group (0 = all). Default 7 (Michigan).')
        parser.add_argument('--min-size', type=int, default=S.MIN_CLUSTER, help='Smallest cluster to suggest.')
        parser.add_argument('--rebuild-suggestions', action='store_true',
                            help='Delete all suggested series first, then regroup. Confirmed and hidden series stay.')
        parser.add_argument('--top', type=int, default=40, help='How many clusters to list.')

    def handle(self, *args, **opts):
        dry = opts['dry_run']
        if opts['rebuild_suggestions'] and not dry:
            removed = S.rebuild_suggestions()
            self.stdout.write(f'Removed {removed} rows of suggested series before regrouping.')

        tournaments = S.scoped_tournaments(opts['region'] or None)
        clusters = S.build_clusters(tournaments, min_size=opts['min_size'])
        report = S.apply_clusters(clusters, dry_run=dry, region=opts['region'] or None)

        in_clusters = sum(len(c.members) for c in clusters)
        self.stdout.write(f'{len(tournaments)} tournaments in scope, {len(clusters)} clusters '
                          f'covering {in_clusters}.')
        self.stdout.write(f'{"#":>3}  {"events":>6}  {"conf":>6}  {"kind":<9} {"day":<4} {"city":<18} name')
        today = datetime.date.today()
        for i, c in enumerate(clusters[:opts['top']], 1):
            day = S.WEEKDAYS[c.cadence.weekday][:3] if c.cadence.weekday is not None else '-'
            gaps = S.find_gaps([t.date for t in c.members], c.cadence.kind)
            recent = [g for g in gaps if not g['is_break'] and (today - g['after']).days <= 365]
            extra = []
            if recent:
                extra.append(f'{sum(len(g["missed"]) for g in recent)} missed dates in the last year')
            extra += c.notes
            self.stdout.write(f'{i:>3}  {len(c.members):>6}  {c.confidence:>4.2f} {c.label[0].upper()}  '
                              f'{c.cadence.kind:<9} {day:<4} {(c.city or "")[:18]:<18} {c.name}'
                              + (f'   [{"; ".join(extra)}]' if extra else ''))

        doubtful = [c for c in clusters if c.label == 'low' or c.notes]
        if doubtful:
            self.stdout.write('\nDoubtful clusters (low confidence or notes):')
            for c in doubtful:
                self.stdout.write(f'  {c.name} ({len(c.members)}, {c.confidence:.2f}): {"; ".join(c.notes) or "low confidence"}')
        merges = S.possible_merges(clusters)
        if merges:
            self.stdout.write('\nPossible merges (same venue, related names; not merged automatically):')
            for a, b, why in merges:
                self.stdout.write(f'  {a.name} ({len(a.members)})  +  {b.name} ({len(b.members)})  - {why}')

        verb = 'Would create' if dry else 'Created'
        self.stdout.write(self.style.SUCCESS(
            f'\n{verb} {len(report.created)} series, updated {len(report.updated)}, '
            f'extended {len(report.extended)} confirmed/hidden, '
            f'{"would assign" if dry else "assigned"} {report.assigned} tournaments, '
            f'cleared {report.cleared}, deleted {len(report.deleted)} empty suggestions.'))
