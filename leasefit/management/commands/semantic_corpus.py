import json
from pathlib import Path
from django.core.management.base import BaseCommand, CommandError
from leasefit.semantic.dataset import import_payload
from leasefit.models import SemanticSample


class Command(BaseCommand):
    help = "Import redacted whole ads into an isolated review corpus; never generate gold labels."

    def add_arguments(self, parser):
        parser.add_argument("--import-file")
        parser.add_argument("--export-reviewed")

    def handle(self, **options):
        if options["import_file"]:
            try:
                report = import_payload(json.loads(Path(options["import_file"]).read_text(encoding="utf-8-sig")))
            except ValueError as exc:
                raise CommandError(str(exc))
            self.stdout.write(json.dumps(report))
        if options["export_reviewed"]:
            rows = list(SemanticSample.objects.filter(reviewed_at__isnull=False).order_by("key").values(
                "key", "group", "split", "text", "gold", "label_version", "reviewed_at", "references"))
            Path(options["export_reviewed"]).write_text(json.dumps({"schema": "semantic-gold-1", "samples": rows},
                ensure_ascii=False, default=str, indent=2), encoding="utf-8")
            self.stdout.write(f"Reviewed whole ads: {len(rows)}")
