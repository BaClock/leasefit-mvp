"""Reproduce the synthetic MVP presentation without copying a working database."""
import json

from django.core.exceptions import ObjectDoesNotExist
from django.core.management.base import BaseCommand, CommandError

from leasefit.presentation_demo import create_presentation


class Command(BaseCommand):
    help = "Создать три учебных бизнес-профиля и девять помещений для показа MVP."

    def add_arguments(self, parser):
        parser.add_argument("--owner", type=int, required=True, help="ID действующего сотрудника — владельца профилей.")

    def handle(self, *args, **options):
        try:
            result = create_presentation(options["owner"])
        except (ObjectDoesNotExist, ValueError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps(result, ensure_ascii=False))
