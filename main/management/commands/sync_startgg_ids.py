import json

import environ
from django.core.management.base import BaseCommand, CommandError

from main.startgg_ids import apply_ids, fetch_ids, parse_payload


class Command(BaseCommand):
    help = ("Fill Character.startgg_id and Stage.startgg_id from start.gg's Melee (videogame 1) lists, "
            "matching by name. Existing ids are kept unless --overwrite.")

    def add_arguments(self, parser):
        parser.add_argument('--from-json', help='Read a saved start.gg response (or {"characters": [...], '
                                                '"stages": [...]}) instead of calling start.gg')
        parser.add_argument('--save-json', help='Also write what start.gg returned to this file')
        parser.add_argument('--overwrite', action='store_true', help='Replace ids that are already set')
        parser.add_argument('--dry-run', action='store_true', help='Report without saving')

    def handle(self, *args, **options):
        if options['from_json']:
            with open(options['from_json'], encoding='utf-8') as fh:
                data = parse_payload(json.load(fh))
        else:
            env = environ.Env()
            environ.Env.read_env()
            try:
                data = fetch_ids(env('SMASHGG_TOKEN'))
            except Exception as exc:  # network, HTTP or GraphQL
                raise CommandError(f'Could not fetch ids from start.gg: {exc}')
            if options['save_json']:
                with open(options['save_json'], 'w', encoding='utf-8') as fh:
                    json.dump(data, fh, indent=1, ensure_ascii=False)
        if not data['characters'] and not data['stages']:
            raise CommandError('No characters or stages in the data.')

        report = apply_ids(data, overwrite=options['overwrite'], dry_run=options['dry_run'])
        prefix = 'Dry run: would fill' if options['dry_run'] else 'Filled'
        for label, r in report.items():
            self.stdout.write(self.style.SUCCESS(f"{prefix} {len(r['filled'])} {label}: {', '.join(r['filled']) or '-'}"))
            if r['kept']:
                self.stdout.write(f"  Kept existing ids (use --overwrite): {', '.join(r['kept'])}")
            if r['conflicts']:
                self.stdout.write(self.style.WARNING(f"  Id already used by another row: {', '.join(r['conflicts'])}"))
            if r['unmatched_remote']:
                self.stdout.write(f"  start.gg names with no site match: {', '.join(map(str, r['unmatched_remote']))}")
            if r['site_without_id']:
                self.stdout.write(self.style.WARNING(
                    f"  Site {label} still without a start.gg id: {', '.join(r['site_without_id'])}"))
