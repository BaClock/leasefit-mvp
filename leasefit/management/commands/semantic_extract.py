import json
import time
from collections import Counter
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from leasefit.models import ListingPublication, SemanticRun
from leasefit.semantic.queue import enqueue, process_one, model_metadata


class Command(BaseCommand):
    help = "Queue or process saved descriptions offline. Default: shadow only; no Metrapi calls."

    def add_arguments(self, parser):
        parser.add_argument("--enqueue", action="store_true")
        parser.add_argument("--agency", type=int)
        parser.add_argument("--publication", type=int)
        parser.add_argument("--limit", type=int, default=25)
        parser.add_argument("--work", action="store_true")
        parser.add_argument("--watch", action="store_true")
        parser.add_argument("--retry", help="UUID of an invalid/error/stale run to retry with a fresh preview")

    def handle(self, **options):
        if options["limit"] < 1:
            raise CommandError("Лимит должен быть положительным")
        if options["retry"]:
            try:
                run = SemanticRun.objects.select_related("publication__premises").get(pk=options["retry"])
            except (ValueError, SemanticRun.DoesNotExist):
                raise CommandError("Задание не найдено")
            if not run.publication_id or run.status not in {"retry", "invalid", "error", "stale"}:
                raise CommandError("Повтор недоступен для этого задания")
            current = enqueue(run.publication, "retry", force=True)
            if current.pk == run.pk:
                current.status, current.available_at = "pending", timezone.now()
                current.premises_version = run.publication.premises.version
                current.reviewed_by, current.reviewed_at = None, None
                current.save(update_fields=["status", "available_at", "premises_version", "reviewed_by", "reviewed_at"])
        if options["enqueue"]:
            pubs = ListingPublication.objects.filter(active=True).select_related("premises").order_by("pk")
            if options["agency"]:
                pubs = pubs.filter(agency_id=options["agency"])
            if options["publication"]:
                pubs = pubs.filter(pk=options["publication"])
            for pub in pubs[:options["limit"]]:
                enqueue(pub, force=True)
        if options["work"] or options["watch"]:
            try:
                count = 0
                while options["watch"] or count < options["limit"]:
                    run = process_one()
                    if run is None:
                        if not options["watch"]:
                            break
                        time.sleep(5)
                        continue
                    count += 1
                    self.stdout.write(f"{run.pk} {run.status}")
            except KeyboardInterrupt:
                self.stdout.write("Обработка остановлена. Очередь и результаты сохранены; незавершённые задания будут восстановлены.")
        self.stdout.write(json.dumps(dict(Counter(SemanticRun.objects.filter(model_key=model_metadata()["key"]).values_list("status", flat=True)))))
