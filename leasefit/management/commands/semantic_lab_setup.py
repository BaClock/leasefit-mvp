import json
import os
from pathlib import Path
from django.conf import settings
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from leasefit.models import Agency, Membership
from leasefit.models import SemanticSample
from leasefit.description_reparse import digest
from leasefit.listing_catalog import import_listings


class Command(BaseCommand):
    help = "Create an isolated lab reviewer and a small set of real redacted catalog cards. Never usable on production."

    def add_arguments(self, parser):
        parser.add_argument("--corpus-file", required=True)
        parser.add_argument("--limit", type=int, default=10)

    @transaction.atomic
    def handle(self, **options):
        if not settings.DEBUG or not str(settings.DATABASES["default"]["NAME"]).endswith("_lab"):
            raise CommandError("Только отдельная лабораторная база *_lab при DEBUG=1")
        password = os.getenv("SEMANTIC_LAB_PASSWORD", "")
        if len(password) < 16:
            raise CommandError("Передайте локальный SEMANTIC_LAB_PASSWORD длиной от 16 символов")
        agency, _ = Agency.objects.get_or_create(name="ML LAB · извлечение характеристик · изолированная база")
        user, made = User.objects.get_or_create(username="semantic-lab@example.invalid", defaults={"is_staff": True})
        if made:
            user.set_password(password)
            user.save(update_fields=["password"])
        Membership.objects.get_or_create(user=user, defaults={"agency": agency, "role": "manager"})
        corpus = json.loads(Path(options["corpus_file"]).read_text(encoding="utf-8-sig"))
        count = 0
        for record in corpus["records"]:
            if count >= options["limit"]:
                break
            # One source per card in this small smoke set; complete corpus remains separately grouped.
            item = record["items"][0]
            key = digest({"source": item["source"], "id": item["source_id"], "text": item.get("description", "")})
            if not SemanticSample.objects.filter(pk=key, split="train").exists():
                continue  # never inspect holdout ads while adapting the prompt
            item["state"], item["active"] = "active", True
            count += len(import_listings(agency.pk, user, [item]))
        self.stdout.write(f"Lab user: {user.username}; catalog cards: {count}; password is never printed")
