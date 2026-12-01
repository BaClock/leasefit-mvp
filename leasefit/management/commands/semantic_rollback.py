from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from leasefit.models import SemanticRun
from leasefit.semantic.queue import rollback


class Command(BaseCommand):
    help = "Undo one applied semantic change without deleting history; abort on concurrent source/card edits."

    def add_arguments(self, parser):
        parser.add_argument("--run", required=True)
        parser.add_argument("--reviewer", required=True, type=int)

    def handle(self, **options):
        try:
            actor = get_user_model().objects.get(pk=options["reviewer"], is_active=True)
            run = rollback(options["run"], actor)
        except (ValueError, PermissionError, get_user_model().DoesNotExist, SemanticRun.DoesNotExist) as exc:
            raise CommandError(str(exc))
        self.stdout.write(run.status)
