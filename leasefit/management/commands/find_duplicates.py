from django.core.management.base import BaseCommand
from leasefit.duplicates import scan
from leasefit.models import Agency, Premises, ListingPublication, Observation
from django.db.models import Max
from django.db import close_old_connections
from time import monotonic,sleep


class Command(BaseCommand):
    def add_arguments(self,parser):
        parser.add_argument("--watch",action="store_true")

    def handle(self, *args, **opts):
        previous={}
        last_quality=None
        while True:
            if opts["watch"] and (last_quality is None or monotonic()-last_quality>=3600):
                from leasefit.quality import audit_catalog
                self.stdout.write(str(audit_catalog(apply=True)))
                last_quality=monotonic()
            for agency in Agency.objects.iterator():
                latest=(
                    Premises.objects.filter(agency=agency).aggregate(Max("updated_at")),
                    Observation.objects.filter(premises__agency=agency).aggregate(Max("pk")),
                    ListingPublication.objects.filter(agency=agency).aggregate(Max("checked_at")),
                )
                stamp,last=previous.get(agency.pk,(None,0))
                if latest!=stamp or monotonic()-last>=3600:
                    self.stdout.write(str(scan(agency)))
                    previous[agency.pk]=latest,monotonic()
            if not opts["watch"]:
                return
            close_old_connections()
            sleep(30)
