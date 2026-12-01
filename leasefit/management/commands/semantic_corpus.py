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
        parser.add_argument("--export-train", help="JSONL SFT input: reviewed train only, never holdout or source supplements")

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
        if options["export_train"]:
            from leasefit.semantic.schema import FACT_SCHEMA, validate
            from leasefit.semantic.model_client import SYSTEM, PROMPT_VERSION
            from leasefit.description_reparse import digest
            samples = SemanticSample.objects.filter(split="train", reviewed_at__isnull=False, gold__isnull=False).order_by("key")
            records, manifest = [], []
            for sample in samples:
                facts = [{key: fact[key] for key in FACT_SCHEMA["required"]} for fact in sample.gold]
                validate({"facts": facts}, sample.text)
                records.append({"messages": [{"role": "system", "content": SYSTEM},
                    {"role": "user", "content": sample.text},
                    {"role": "assistant", "content": json.dumps({"facts": facts}, ensure_ascii=False)}]})
                manifest.append({"key": sample.pk, "group": sample.group, "label_version": sample.label_version})
            target = Path(options["export_train"])
            target.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in records), encoding="utf-8")
            target.with_suffix(target.suffix + ".manifest.json").write_text(json.dumps({
                "schema": "semantic-sft-train-1", "split": "train", "prompt": PROMPT_VERSION,
                "count": len(records), "samples": manifest, "dataset_hash": digest(records),
                "holdout_included": False, "source_supplements_included": False}, ensure_ascii=False, indent=2), encoding="utf-8")
            self.stdout.write(f"SFT train records: {len(records)}; holdout and supplements excluded")
