import json
from collections import Counter

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from leasefit.description_analysis import VERSION
from leasefit.description_reparse import apply_item, plan
from leasefit.models import DescriptionReparseJob, DescriptionReparseItem, ListingPublication


def ruleset():
    from hashlib import sha256
    from pathlib import Path
    root=Path(__file__).resolve().parents[2]
    h=sha256()
    for module in ("description_reparse","description_analysis","description_finance","listing_keywords",
                   "offer_price","offer_area","charge_terms","listing_catalog","service_charges",
                   "claim_context","rent_schedule","tax_terms","fact_context","location_address"):
        h.update((root/(module+".py")).read_bytes().replace(b"\r\n",b"\n"))
    return h.hexdigest()


class Command(BaseCommand):
    help = "Analyze saved descriptions offline; preserve API check dates and historical reports."

    def add_arguments(self, parser):
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument("--dry-run", action="store_true")
        mode.add_argument("--apply", action="store_true")
        parser.add_argument("--resume")
        parser.add_argument("--changes-only",action="store_true",help="Проверить все снимки и записать в журнал только отличия")
        parser.add_argument("--from-preview", help="UUID завершённого предварительного просмотра, только с --apply")
        parser.add_argument("--agency", type=int)
        parser.add_argument("--publication", type=int)
        parser.add_argument("--limit", type=int)
        parser.add_argument("--batch-size", type=int, default=200)
        parser.add_argument("--report", help="JSON report path (optional; data remains in the job ledger)")

    def handle(self, **options):
        if options["batch_size"] < 1 or options.get("limit") is not None and options["limit"] < 1:
            raise CommandError("Размер пакета и лимит должны быть положительными")
        if options["from_preview"]:
            if not options["apply"] or any(options.get(k) for k in ("resume","agency","publication","limit","changes_only")):
                raise CommandError("Укажите --apply --from-preview UUID без дополнительных фильтров")
            from django.db import transaction
            with transaction.atomic():
                job=DescriptionReparseJob.objects.select_for_update().get(pk=options["from_preview"])
                if (job.apply or job.status!="complete" or job.extractor_version!=VERSION or job.filters.get("ruleset")!=ruleset()
                        or job.items.exclude(status="preview").exists()
                        or len(job.filters.get("publication_ids",[]))!=job.items.count()):
                    raise CommandError("Нужен завершённый просмотр текущей версии без ошибок")
                job.items.update(status="pending")
                job.apply=True
                job.status="running"
                job.finished_at=None
                job.save(update_fields=["apply","status","finished_at"])
        elif options["resume"]:
            if any(options.get(k) for k in ("apply", "dry_run", "agency", "publication", "limit","changes_only")):
                raise CommandError("Продолжение использует исходные режим и фильтры задания")
            try:
                job = DescriptionReparseJob.objects.get(pk=options["resume"])
            except (DescriptionReparseJob.DoesNotExist, ValueError):
                raise CommandError("Задание не найдено")
            if job.extractor_version != VERSION or job.filters.get("ruleset") not in (None,ruleset()):
                raise CommandError("Версия извлечения изменилась; создайте новое задание")
        else:
            filters = {k: options[k] for k in ("agency", "publication", "limit","changes_only") if options.get(k)}
            filters["ruleset"]=ruleset()
            job = DescriptionReparseJob.objects.create(apply=options["apply"], extractor_version=VERSION, filters=filters)
            publications = ListingPublication.objects.select_related("premises").order_by("pk")
            if filters.get("agency"):
                publications = publications.filter(agency_id=filters["agency"])
            if filters.get("publication"):
                publications = publications.filter(pk=filters["publication"])
            if filters.get("limit"):
                publications = publications[:filters["limit"]]
            # Freeze the selection before planning so an interrupted planning
            # phase can resume without silently omitting the remaining sources.
            job.filters["publication_ids"] = list(publications.values_list("pk", flat=True))
            job.save(update_fields=["filters"])
        selected = job.filters.get("publication_ids")
        if selected is not None:
            remaining = ListingPublication.objects.filter(pk__in=selected).exclude(
                pk__in=job.items.values("source_publication_id")).select_related("premises").order_by("pk")
            try:
                batch = []
                for pub in remaining.iterator(chunk_size=options["batch_size"]):
                    try:
                        item=plan(job,pub)
                        if job.filters.get("changes_only") and item.before==item.after:
                            continue
                        batch.append(item)
                    except Exception as exc:
                        from leasefit.description_reparse import source_hash
                        batch.append(DescriptionReparseItem(job=job, publication=pub, source_publication_id=pub.pk,
                            source_hash=source_hash(pub), premises_version=pub.premises.version,
                            before=pub.snapshot, status="invalid", error=f"{type(exc).__name__}: {exc}"))
                    if len(batch) >= options["batch_size"]:
                        DescriptionReparseItem.objects.bulk_create(batch, ignore_conflicts=True)
                        batch = []
                DescriptionReparseItem.objects.bulk_create(batch, ignore_conflicts=True)
            except KeyboardInterrupt:
                DescriptionReparseItem.objects.bulk_create(batch, ignore_conflicts=True)
                job.status = "paused"
                job.save(update_fields=["status"])
                self.stdout.write(f"Планирование приостановлено; продолжить: --resume {job.pk}")
                return
        if job.filters.get("changes_only") and selected is not None and "inspected" not in job.filters:
            # From now on an apply/resume must process precisely the reviewed changes.
            job.filters["inspected"]=len(selected)
            job.filters["publication_ids"]=list(job.items.values_list("source_publication_id",flat=True))
            job.save(update_fields=["filters"])
            self.stdout.write(f"В выборке {len(selected)}, отличий или ошибок {job.items.count()}")
        self.stdout.write(f"Задание {job.pk}; {'применение' if job.apply else 'предварительный просмотр'}; записей {job.items.count()}")
        job.status = "running"
        job.save(update_fields=["status"])
        if not job.apply:
            job.items.filter(status="pending").update(status="preview")
        try:
            for item in job.items.exclude(status__in=["applied", "preview", "conflict", "invalid", "missing"]).only("id").order_by("pk").iterator(chunk_size=options["batch_size"]):
                try:
                    if job.apply:
                        apply_item(item.pk)
                    else:
                        item.status = "preview"
                        item.save(update_fields=["status"])
                except Exception as exc:
                    item.status, item.error = "error", f"{type(exc).__name__}: {exc}"
                    item.save(update_fields=["status", "error"])
                if item.pk % options["batch_size"] == 0:
                    self.stdout.write(f"Обработано {job.items.exclude(status='pending').count()} из {job.items.count()}")
        except KeyboardInterrupt:
            job.status = "paused"
            job.save(update_fields=["status"])
            self.stdout.write(f"Приостановлено; продолжить: --resume {job.pk}")
            return
        counts = dict(Counter(job.items.values_list("status", flat=True)))
        job.status = "complete" if not any(counts.get(k) for k in ("error", "conflict", "pending", "invalid")) else "needs_review"
        job.finished_at = timezone.now()
        job.save(update_fields=["status", "finished_at"])
        if options.get("report"):
            with open(options["report"], "w", encoding="utf-8") as target:
                json.dump({"job_id": str(job.pk), "counts": counts,
                    "items": list(job.items.values("publication_id", "source_publication_id", "status", "changes", "error"))}, target, ensure_ascii=False, indent=2)
        self.stdout.write(json.dumps(counts, ensure_ascii=False))
