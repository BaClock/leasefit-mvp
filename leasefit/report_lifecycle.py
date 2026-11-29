"""Deleting a report retains its number and request idempotency receipts."""
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404
from .models import AuditEvent, ClientRequest, Report, ReportIssueReceipt


def may_delete_report(user, req):
    member = getattr(user, "membership", None)
    return bool(user.is_active and member and member.active and member.agency_id == req.agency_id
                and (req.owner_id == user.pk or member.role == "manager"))


def deleted_version(req, report_id):
    prefix = f"request:{req.pk};report:{report_id};version:"
    event = AuditEvent.objects.filter(agency_id=req.agency_id, action="report.deleted", resource__startswith=prefix).first()
    return int(event.resource[len(prefix):]) if event else None


@transaction.atomic
def delete_saved_report(req, user, report_id):
    from .services import audit
    req = ClientRequest.objects.select_for_update().get(pk=req.pk)
    if not may_delete_report(user, req):
        raise PermissionDenied("Удалить отчёт может владелец запроса или руководитель его агентства.")
    report = Report.objects.filter(request=req, pk=report_id).first()
    if report is None:
        version = deleted_version(req, report_id)
        if version is None:
            raise Http404
        return version
    last = req.reports.order_by("-version").values_list("version", flat=True).first() or 0
    req.report_sequence = max(req.report_sequence, report.version, last)
    req.save(update_fields=["report_sequence"])
    ReportIssueReceipt.objects.get_or_create(creation_key=report.creation_key, defaults={
        "request": req, "report": report, "version": report.version,
    })
    version = report.version
    resource = f"request:{req.pk};report:{report.pk};version:{version}"
    report.delete()
    audit(user, "report.deleted", resource)
    return version
