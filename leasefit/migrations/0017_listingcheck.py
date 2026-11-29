from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
import django.utils.timezone


class Migration(migrations.Migration):
    dependencies = [("leasefit", "0016_deposit_months"), migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [migrations.CreateModel(
        name="ListingCheck",
        fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("started_at", models.DateTimeField(default=django.utils.timezone.now)),
            ("finished_at", models.DateTimeField(null=True)),
            ("status", models.CharField(default="running", max_length=20)),
            ("results", models.JSONField(default=list)),
            ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
            ("premises", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="listing_checks", to="leasefit.premises")),
        ], options={"ordering": ["-started_at", "-pk"]},
    )]
