from pathlib import Path
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from leasefit.models import SemanticSample
from leasefit.semantic.dataset import record_review


class Command(BaseCommand):
    help = "Save whole-ad gold ONLY AFTER explicit human confirmation in chat; drafts must never use this command."

    def add_arguments(self, parser):
        parser.add_argument("--sample", required=True)
        parser.add_argument("--gold-file", required=True)
        parser.add_argument("--reviewer", required=True, type=int)
        parser.add_argument("--expected-version", required=True, type=int)
        parser.add_argument("--chat-reference", required=True)
        parser.add_argument("--human-confirmed", action="store_true", required=True)

    def handle(self, **options):
        try:
            actor = get_user_model().objects.get(pk=options["reviewer"])
            row = record_review(options["sample"], Path(options["gold_file"]).read_text(encoding="utf-8-sig"), actor,
                options["expected_version"], method="user-chat", reference=options["chat_reference"])
        except (ValueError, PermissionError, OSError, get_user_model().DoesNotExist, SemanticSample.DoesNotExist) as exc:
            raise CommandError(str(exc))
        self.stdout.write(f"Saved human review {row.pk} version {row.label_version}")
