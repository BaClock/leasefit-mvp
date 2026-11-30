from django.db import migrations


def forward(apps, schema_editor):
    apps.get_model("leasefit", "Characteristic").objects.filter(
        agency__isnull=True, code="access_24h").update(label="Круглосуточный доступ")


def backward(apps, schema_editor):
    apps.get_model("leasefit", "Characteristic").objects.filter(
        agency__isnull=True, code="access_24h").update(label="Режим работы 24/7")


class Migration(migrations.Migration):
    dependencies = [("leasefit", "0020_descriptionreparsejob_observation_provenance_and_more")]
    operations = [migrations.RunPython(forward, backward)]
