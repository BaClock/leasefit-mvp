import json
from pathlib import Path
from django.core.management.base import BaseCommand, CommandError
from leasefit.consolidation import consolidate


class Command(BaseCommand):
    help = 'Preview/apply an explicit showcase export into the selected MVP agency.'

    def add_arguments(self, parser):
        parser.add_argument('--input', required=True)
        parser.add_argument('--source', required=True)
        parser.add_argument('--agency', type=int, required=True)
        parser.add_argument('--report', required=True)
        parser.add_argument('--apply', action='store_true')

    def handle(self, **options):
        try:
            records = json.loads(Path(options['input']).read_text())
            result = consolidate(records, options['source'], options['agency'], apply=options['apply'])
            Path(options['report']).write_text(json.dumps(result, ensure_ascii=False, indent=2))
        except (ValueError, KeyError) as exc:
            Path(options['report']).write_text(json.dumps({'source':options['source'],'applied':False,'error':str(exc),'transaction_committed':False},ensure_ascii=False,indent=2))
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps({k:v for k,v in result.items() if k not in {'mapping','conflicts'}},ensure_ascii=False))
        self.stdout.write(f"Conflicts: {len(result['conflicts'])}; full report: {options['report']}")
