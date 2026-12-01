"""Recoverable, version-checked shadow queue shared by imports and offline runs."""
import uuid
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from leasefit.description_reparse import changes, digest, source_hash, apply_item
from leasefit.models import (Agency, DescriptionReparseItem, DescriptionReparseJob,
    ListingPublication, Premises, SemanticEvaluation, SemanticRun)
from .adapter import project
from .model_client import PROMPT_VERSION, ModelUnavailable, infer
from .schema import SCHEMA_VERSION, InvalidExtraction

PIPELINE_REVISION = digest({name: Path(__file__).with_name(name).read_text(encoding="utf-8")
    for name in ("adapter.py", "schema.py", "model_client.py", "evaluation.py", "queue.py")})


def model_metadata():
    result = {"id": settings.SEMANTIC_MODEL_ID, "revision": settings.SEMANTIC_MODEL_REVISION,
        "sha256": settings.SEMANTIC_MODEL_SHA256, "prompt": PROMPT_VERSION, "schema": SCHEMA_VERSION,
        "pipeline_revision": PIPELINE_REVISION, "subject_selector": settings.SEMANTIC_SELECT_SUBJECTS}
    return {**result, "key": digest(result)}


def enqueue(publication, reason="offline", *, force=False):
    if not (settings.SEMANTIC_ENABLED or force) or not publication.snapshot.get("description"):
        return None
    model = model_metadata()
    return SemanticRun.objects.get_or_create(source_publication_id=publication.pk,
        source_hash=source_hash(publication), model_key=model["key"], defaults={
            "publication": publication, "source_version": publication.version,
            "agency_id": publication.agency_id, "premises_version": publication.premises.version,
            "model": model, "before": publication.snapshot, "reason": reason})[0]


@transaction.atomic
def claim_next():
    now = timezone.now()
    SemanticRun.objects.filter(status="running", lease_until__lt=now).update(
        status="retry", available_at=now, error="Истёк срок обработки; задача возвращена в очередь.", claim=None)
    run = SemanticRun.objects.filter(status__in=["pending", "retry"], available_at__lte=now,
        model_key=model_metadata()["key"]).select_for_update(skip_locked=True).order_by("created_at").first()
    if run is None:
        return None
    run.status, run.started_at, run.claim = "running", now, uuid.uuid4()
    run.attempts += 1
    # All chunks have a bounded aggregate processing budget (client checks it too).
    run.lease_until = now + timedelta(minutes=30)
    run.save(update_fields=["status", "started_at", "claim", "attempts", "lease_until"])
    return run


def process_one():
    run = claim_next()
    if run is None:
        return None
    try:
        facts = infer(run.before.get("description") or "")
        analyzed_at = timezone.now().isoformat()
        facts = [{**fact, "publication_id": run.source_publication_id, "publication_version": run.source_version,
            "model": run.model, "analyzed_at": analyzed_at} for fact in facts]
        after = project(run.before, facts, {**run.model, "analyzed_at": analyzed_at,
            "publication_id": run.source_publication_id, "publication_version": run.source_version})
        with transaction.atomic():
            locked = SemanticRun.objects.select_for_update().get(pk=run.pk)
            if locked.claim != run.claim or locked.status != "running":
                return locked
            pub = ListingPublication.objects.select_related("premises").filter(pk=run.publication_id).first()
            locked.status = "ready" if (pub and source_hash(pub) == run.source_hash
                and pub.premises.version == run.premises_version) else "stale"
            locked.facts, locked.after = facts, after
            locked.changes = changes(run.before, after)
            locked.finished_at, locked.error = timezone.now(), ""
            locked.save(update_fields=["facts", "after", "changes", "status", "finished_at", "error"])
            return locked
    except (ModelUnavailable, InvalidExtraction) as exc:
        invalid = isinstance(exc, InvalidExtraction)
        SemanticRun.objects.filter(pk=run.pk, claim=run.claim, status="running").update(
            status="invalid" if invalid else "retry", error=str(exc)[:500], finished_at=timezone.now(),
            available_at=timezone.now() + timedelta(seconds=min(3600, 60 * 2 ** min(run.attempts, 5))))
        run.refresh_from_db()
        return run
    except Exception:
        # Do not leak descriptions, contacts, URLs or server responses to logs.
        SemanticRun.objects.filter(pk=run.pk, claim=run.claim, status="running").update(
            status="error", error="Внутренняя ошибка анализа; исходные данные сохранены.", finished_at=timezone.now())
        raise


@transaction.atomic
def apply(run_id, actor):
    initial = SemanticRun.objects.get(pk=run_id)
    Agency.objects.select_for_update().get(pk=initial.agency_id)
    run = SemanticRun.objects.select_for_update().get(pk=run_id)
    member = getattr(actor, "membership", None)
    if not actor.is_active or not member or not member.active or member.agency_id != run.agency_id or member.role != "manager":
        raise PermissionError("Применение доступно руководителю своего агентства")
    if run.status == "applied":
        return run
    from .evaluation import current_approval
    if not settings.SEMANTIC_ALLOW_APPLY or not current_approval(run.model_key):
        raise PermissionError("Применение закрыто: необходима независимая проверка качества и одобрение версии модели")
    if run.status != "ready" or not run.reviewed_at:
        raise PermissionError("Сначала проверьте факты и подтвердите предварительный просмотр")
    if not run.publication_id:
        raise PermissionError("Исходная публикация удалена")
    pub = ListingPublication.objects.select_for_update().get(pk=run.publication_id)
    premises = Premises.objects.select_for_update().get(pk=pub.premises_id)
    if source_hash(pub) != run.source_hash or premises.version != run.premises_version:
        run.status = "stale"
        run.save(update_fields=["status"])
        return run
    job = DescriptionReparseJob.objects.create(extractor_version="semantic-1", apply=True, filters={"semantic_run": str(run.pk)})
    item = DescriptionReparseItem.objects.create(job=job, publication=pub, source_publication_id=pub.pk,
        source_hash=run.source_hash, premises_version=run.premises_version,
        before=run.before, after=run.after, changes=run.changes)
    item = apply_item(item.pk)
    run.application, run.status = item, item.status
    run.save(update_fields=["application", "status"])
    job.status, job.finished_at = item.status, timezone.now()
    premises.refresh_from_db()
    job.filters["post_premises_version"] = premises.version
    job.save(update_fields=["status", "finished_at", "filters"])
    return run


@transaction.atomic
def rollback(run_id, actor):
    initial = SemanticRun.objects.get(pk=run_id)
    Agency.objects.select_for_update().get(pk=initial.agency_id)
    run = SemanticRun.objects.select_for_update(of=("self",)).select_related("application__job").get(pk=run_id)
    member = getattr(actor, "membership", None)
    if not actor.is_active or not member or not member.active or member.agency_id != run.agency_id or member.role != "manager":
        raise PermissionError("Откат доступен руководителю своего агентства")
    if run.status == "rolled_back":
        return run
    if run.status != "applied" or not run.publication_id or not run.application_id:
        raise PermissionError("Нет применённого изменения для отката")
    pub = ListingPublication.objects.select_for_update().get(pk=run.publication_id)
    premises = Premises.objects.select_for_update().get(pk=pub.premises_id)
    if (pub.snapshot != run.after or pub.version != run.source_version
        or premises.version != run.application.job.filters.get("post_premises_version")
        or digest({"snapshot": run.before, "version": run.source_version, "checked_at": pub.checked_at}) != run.source_hash):
        raise PermissionError("После применения источник или карточка изменились. Нужен отдельный предварительный просмотр отката")
    job = DescriptionReparseJob.objects.create(extractor_version="semantic-rollback", apply=True, filters={"rollback_of": str(run.pk)})
    item = DescriptionReparseItem.objects.create(job=job, publication=pub, source_publication_id=pub.pk,
        source_hash=source_hash(pub), premises_version=premises.version, before=pub.snapshot, after=run.before,
        changes=changes(pub.snapshot, run.before))
    item = apply_item(item.pk)
    if item.status == "applied":
        run.status = "rolled_back"
        run.save(update_fields=["status"])
    job.status, job.finished_at = item.status, timezone.now()
    job.save(update_fields=["status", "finished_at"])
    return run
