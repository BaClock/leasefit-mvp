from django.core.management.base import BaseCommand
from leasefit.duplicates import scan
from leasefit.models import Agency, DuplicatePair


class Command(BaseCommand):
    def handle(self, *args, **opts):
        for agency in Agency.objects.iterator():
            self.stdout.write(str(scan(agency)))
        self.stdout.write(str(DuplicatePair.objects.filter(first_id=2888,second_id=10439).values_list('status','evidence').first()))
