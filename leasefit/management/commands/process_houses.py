import time
from collections import Counter
from django.core.management.base import BaseCommand
from django.db import close_old_connections
from leasefit.house_lookup import process_batch, schedule, house_key
from leasefit.location import LocationContext, decide
from leasefit.models import Premises


class Command(BaseCommand):
    help = "Queue missing house coordinates and process local jobs without Metrapi."

    def add_arguments(self, parser):
        parser.add_argument("--backfill", action="store_true")
        parser.add_argument("--watch", action="store_true")

    def handle(self, *args, **opts):
        if opts["backfill"]:
            ctx = LocationContext()
            for p in Premises.objects.exclude(location_confirmed=True).exclude(
                    location_result__method="coordinates").prefetch_related("publications").iterator(chunk_size=200):
                result = decide(p,ctx)
                if house_key(p, result):
                    from django.db import transaction
                    with transaction.atomic():
                        locked = Premises.objects.select_for_update().get(pk=p.pk)
                        if locked.version == p.version and not locked.location_confirmed:
                            schedule(locked, result, force=True)
        while True:
            batch = process_batch()
            if batch:
                self.stdout.write(str(Counter(batch)))
            elif opts["watch"]:
                close_old_connections()
                time.sleep(3)
            else:
                return
