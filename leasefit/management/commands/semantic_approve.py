import json
from pathlib import Path
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from leasefit.models import SemanticEvaluation
from leasefit.semantic.evaluation import reviewed_hash


class Command(BaseCommand):
    help = "Record explicit human model approval AFTER independent evaluation and a successful copy rehearsal."

    def add_arguments(self, parser):
        parser.add_argument("--evaluation", required=True)
        parser.add_argument("--reviewer", type=int, required=True)
        parser.add_argument("--rehearsal-report", required=True)

    @transaction.atomic
    def handle(self, **options):
        try:
            actor = get_user_model().objects.get(pk=options["reviewer"], is_active=True, is_staff=True)
            evaluation = SemanticEvaluation.objects.select_for_update().get(pk=options["evaluation"])
            rehearsal = json.loads(Path(options["rehearsal_report"]).read_text(encoding="utf-8"))
        except (ValueError, OSError, get_user_model().DoesNotExist, SemanticEvaluation.DoesNotExist):
            raise CommandError("Проверьте сотрудника, оценку и файл пробного применения")
        if not evaluation.eligible or evaluation.dataset_hash != reviewed_hash():
            raise CommandError("Независимая разметка и пороги качества ещё не выполнены либо изменены")
        if not (rehearsal.get("kind") == "copy-rehearsal" and rehearsal.get("passed") is True
                and rehearsal.get("model_key") == evaluation.model_key
                and rehearsal.get("dataset_hash") == evaluation.dataset_hash
                and rehearsal.get("applied_count", 0) > 0
                and rehearsal.get("source_dates_preserved") is True
                and rehearsal.get("manual_edits_preserved") is True
                and rehearsal.get("historical_reports_preserved") is True):
            raise CommandError("Нужен успешный журнал пробного применения на копии для этой модели и выборки")
        evaluation.report = {**evaluation.report, "rehearsal": rehearsal}
        evaluation.approved_by, evaluation.approved_at = actor, timezone.now()
        evaluation.save(update_fields=["report", "approved_by", "approved_at"])
        self.stdout.write("Допуск сохранён. Применение дополнительно требует SEMANTIC_ALLOW_APPLY=1 и ручного просмотра каждой записи.")
