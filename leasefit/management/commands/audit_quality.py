from django.core.management.base import BaseCommand
from leasefit.quality import audit_catalog


class Command(BaseCommand):
    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, **opts):
        self.stdout.write(str(audit_catalog(opts["apply"])))
