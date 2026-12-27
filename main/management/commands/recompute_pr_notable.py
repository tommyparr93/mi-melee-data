from django.core.management.base import BaseCommand

from main.models import Player
from main.pr_notable import recompute_pr_notable


class Command(BaseCommand):
    help = 'Set pr_notable from the active PR season: PR-eligible players plus anyone who beat one.'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Show the changes without saving them.')

    def handle(self, *args, **opts):
        result = recompute_pr_notable(dry_run=opts['dry_run'])
        if result is None:
            self.stdout.write('No active PR season: nothing changed.')
            return
        names = dict(Player.objects.filter(id__in=result['added'] + result['removed']).values_list('id', 'name'))
        self.stdout.write(f"Season: {result['season'].name}. Notable after this: {result['total']}.")
        self.stdout.write(f"Added ({len(result['added'])}): " + ', '.join(names.get(i, str(i)) for i in result['added']))
        self.stdout.write(f"Removed ({len(result['removed'])}): " + ', '.join(names.get(i, str(i)) for i in result['removed'][:40])
                          + (' ...' if len(result['removed']) > 40 else ''))
        if opts['dry_run']:
            self.stdout.write('Dry run: nothing saved.')
