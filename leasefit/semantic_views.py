from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.urls import reverse
from django.views.decorators.http import require_http_methods
from .views import workspace
from .models import SemanticRun, SemanticSample, SemanticAnnotation
from .semantic.queue import apply, enqueue, model_metadata
from .semantic.schema import InvalidExtraction, validate
from .semantic.forms import FactFormSet, initial_fact, metadata, readable_facts
from .description_reparse import source_hash

LABELS = {"pending": "В очереди", "running": "Выполняется", "retry": "Ожидает повторения",
    "ready": "Готово к проверке", "invalid": "Ответ отклонён проверкой", "stale": "Данные изменились",
    "applied": "Применено", "error": "Ошибка", "conflict": "Конфликт версий"}


@workspace
def dashboard(request):
    runs = SemanticRun.objects.filter(agency=request.member.agency).select_related("publication__premises").order_by("-created_at")
    status = request.GET.get("status", "")
    if status in LABELS:
        runs = runs.filter(status=status)
    page = Paginator(runs, 25).get_page(request.GET.get("page"))
    for run in page:
        run.label = LABELS.get(run.status, run.status)
        if run.model_key != model_metadata()["key"] and run.status in {"pending", "retry"}:
            run.label = "Ожидает прежнюю версию модели"
    return render(request, "semantic/dashboard.html", {"page": page, "labels": LABELS.items(), "status": status,
        "model": model_metadata(), "corpus_count": SemanticSample.objects.count(),
        "reviewed_count": SemanticSample.objects.filter(reviewed_at__isnull=False).count()})


@workspace
@require_http_methods(["GET", "POST"])
def detail(request, run_id):
    run = get_object_or_404(SemanticRun.objects.select_related("publication__premises"), pk=run_id, agency=request.member.agency)
    if request.method == "POST":
        if request.member.role != "manager":
            raise PermissionDenied("Проверка доступна руководителю")
        action = request.POST.get("action")
        if action == "retry":
            if not run.publication_id:
                return HttpResponseBadRequest("Публикация удалена")
            fresh = enqueue(run.publication, "review-retry", force=True)
            if fresh.pk == run.pk and run.status in {"retry", "invalid", "error", "stale"}:
                SemanticRun.objects.filter(pk=run.pk, status=run.status).update(status="pending", available_at=timezone.now(),
                    premises_version=run.publication.premises.version, reviewed_at=None, reviewed_by=None)
            return redirect("semantic_detail", run_id=fresh.pk)
        if action == "review":
            with transaction.atomic():
                locked = SemanticRun.objects.select_for_update().get(pk=run.pk)
                pub = locked.publication
                if (locked.status != "ready" or not pub or source_hash(pub) != locked.source_hash
                    or pub.premises.version != locked.premises_version):
                    messages.error(request, "Источник или карточка изменились. Нужен новый анализ.")
                elif request.POST.get("confirm") != "yes":
                    messages.error(request, "Подтвердите ручную проверку всех фактов и изменений.")
                else:
                    locked.reviewed_at, locked.reviewed_by = timezone.now(), request.user
                    locked.save(update_fields=["reviewed_at", "reviewed_by"])
                    messages.success(request, "Предварительный просмотр проверен. Допуск модели оценивается отдельно.")
        elif action == "apply":
            try:
                result = apply(run.pk, request.user)
                messages.success(request, "Применено" if result.status == "applied" else "Нужен новый анализ: данные изменились")
            except PermissionError as exc:
                messages.error(request, str(exc))
        return redirect("semantic_detail", run_id=run.pk)
    return render(request, "semantic/detail.html", {"run": run, "label": LABELS.get(run.status, run.status)})


@workspace
@require_http_methods(["GET", "POST"])
def sample(request, key=None):
    if not request.user.is_staff:
        raise PermissionDenied("Разметка доступна назначенному сотруднику лаборатории")
    if key is None:
        split = request.GET.get("split", "train")
        if split not in {"train", "holdout"}:
            return HttpResponseBadRequest("Unknown split")
        candidate = SemanticSample.objects.filter(split=split, reviewed_at__isnull=True).order_by("key").first()
        if candidate:
            return redirect("semantic_sample", key=candidate.key)
        return redirect("semantic_dashboard")
    row = get_object_or_404(SemanticSample, pk=key)
    error = ""
    formset = FactFormSet(request.POST if request.method == "POST" and request.POST.get("editor") == "fields" else None,
        prefix="facts", initial=[initial_fact(f) for f in (row.gold or [])], form_kwargs={"source_text": row.text})
    if request.method == "POST":
        try:
            if request.POST.get("confirm") != "yes":
                raise InvalidExtraction("Подтвердите ручную проверку всего описания")
            if request.POST.get("editor") == "fields":
                if not formset.is_valid():
                    raise InvalidExtraction("Исправьте отмеченные поля. Введённые значения сохранены на странице.")
                facts = [f.fact for f in formset if f.cleaned_data and not f.cleaned_data.get("DELETE") and hasattr(f, "fact")]
                if not facts and request.POST.get("no_facts") != "yes":
                    raise InvalidExtraction("Добавьте хотя бы одну характеристику или подтвердите, что в описании нет поддерживаемых фактов.")
                if facts and request.POST.get("no_facts") == "yes":
                    raise InvalidExtraction("Уберите отметку об отсутствии фактов: вы уже добавили характеристики.")
                gold = validate({"facts": facts}, row.text)
            else:
                # Compatibility for existing internal clients; JSON is not exposed by the human editor.
                gold = validate(request.POST.get("gold", ""), row.text)
            with transaction.atomic():
                locked = SemanticSample.objects.select_for_update().get(pk=row.pk)
                if str(locked.label_version) != request.POST.get("version"):
                    raise InvalidExtraction("Разметка уже изменена другим сотрудником. Откройте актуальную версию")
                locked.gold, locked.reviewed_by, locked.reviewed_at = gold, request.user, timezone.now()
                locked.label_version += 1
                locked.save(update_fields=["gold", "reviewed_by", "reviewed_at", "label_version"])
                SemanticAnnotation.objects.create(sample=locked, version=locked.label_version, gold=gold, reviewer=request.user)
            messages.success(request, "Ручная разметка сохранена")
            return redirect(reverse("semantic_next_sample") + "?split=" + row.split)
        except InvalidExtraction as exc:
            error = str(exc)
    from .semantic.source_notes import display_notes
    draft = row.draft.get("facts", []) if isinstance(row.draft, dict) else row.draft
    return render(request, "semantic/sample.html", {"sample": row, "error": error,
        "source_notes": display_notes(row),
        "formset": formset, "fact_metadata": metadata(), "draft_facts": readable_facts(draft),
        "confirmed": request.POST.get("confirm") == "yes", "no_facts": request.POST.get("no_facts") == "yes"})
