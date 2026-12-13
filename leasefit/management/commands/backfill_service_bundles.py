from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Q
from leasefit.models import ListingPublication, Premises
from leasefit.service_charges import bundle_evidence


class Command(BaseCommand):
    help = "Refresh automatic combined-charge evidence without rewriting original publications."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, **options):
        ids = ListingPublication.objects.filter(active=True, snapshot__description__icontains="эксплуатац").values("premises_id")
        qs = Premises.objects.filter(Q(pk__in=ids) | ~Q(bundle_sources=[])).order_by("pk")
        changes = 0
        with transaction.atomic():
            if options["apply"]:
                qs = qs.select_for_update()
            for p in qs.only("pk", "version", "bundle_sources").prefetch_related("publications").iterator(chunk_size=200):
                rows = bundle_evidence(sorted((pub for pub in p.publications.all() if pub.active), key=lambda pub: pub.pk))
                if rows == p.bundle_sources:
                    continue
                changes += 1
                if options["apply"]:
                    p.bundle_sources = rows
                    p.version += 1
                    p.save(update_fields=["version","bundle_sources","updated_at"])
        self.stdout.write(f"apply={options['apply']} changed={changes}")
