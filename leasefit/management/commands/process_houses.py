import time
from collections import Counter
from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections, transaction
from django.db.models import Q
from leasefit.house_lookup import process_batch, schedule, house_key
from leasefit.location import LocationContext, decide
from leasefit.models import Premises, HousePoint


class Command(BaseCommand):
    help = "Queue missing house coordinates and process local jobs without Metrapi."

    def add_arguments(self, parser):
        parser.add_argument("--backfill", action="store_true")
        parser.add_argument("--watch", action="store_true")

    def handle(self, *args, **opts):
        if opts["backfill"]:
            if not HousePoint.objects.exists():
                raise CommandError("Сначала загрузите адресный индекс через index_houses.")
            ctx = LocationContext()
            for p in Premises.objects.filter(location_confirmed=False).filter(
                    ~Q(location_result__has_key="method") | ~Q(location_result__method="coordinates")
            ).prefetch_related("publications").iterator(chunk_size=200):
                result = decide(p,ctx)
                if house_key(p, result):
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
