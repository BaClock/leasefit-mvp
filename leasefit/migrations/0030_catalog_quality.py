from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("leasefit", "0029_normalized_pricing")]
    operations = [migrations.AddField(
        model_name="premises", name="quality",
        field=models.JSONField(default=dict, blank=True, editable=False),
    )]
