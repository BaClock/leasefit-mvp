from django.db import migrations, models
import django.db.models.deletion


def preserve_numbers_and_requests(apps, schema_editor):
    Request = apps.get_model("leasefit", "ClientRequest")
    Report = apps.get_model("leasefit", "Report")
    Receipt = apps.get_model("leasefit", "ReportIssueReceipt")
    db = schema_editor.connection.alias
    for req in Request.objects.using(db).all().iterator():
        last = Report.objects.using(db).filter(request_id=req.pk).aggregate(last=models.Max("version"))["last"] or 0
        Request.objects.using(db).filter(pk=req.pk).update(report_sequence=last)
    batch = []
    for report in Report.objects.using(db).values("pk", "request_id", "creation_key", "version").iterator():
        batch.append(Receipt(request_id=report["request_id"], report_id=report["pk"], creation_key=report["creation_key"], version=report["version"]))
        if len(batch) == 500:
            Receipt.objects.using(db).bulk_create(batch)
            batch = []
    if batch:
        Receipt.objects.using(db).bulk_create(batch)


class Migration(migrations.Migration):
    dependencies = [("leasefit", "0017_listingcheck")]
    operations = [
        migrations.AddField(model_name="clientrequest", name="report_sequence", field=models.PositiveIntegerField(default=0, editable=False)),
        migrations.RemoveConstraint(model_name="report", name="unique_report_snapshot"),
        migrations.CreateModel(name="ReportIssueReceipt", fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("creation_key", models.UUIDField(unique=True)),
            ("version", models.PositiveIntegerField()),
            ("report", models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, to="leasefit.report")),
            ("request", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="report_receipts", to="leasefit.clientrequest")),
        ]),
        migrations.RunPython(preserve_numbers_and_requests, migrations.RunPython.noop),
    ]
