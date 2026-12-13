from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("leasefit", "0028_shortlist_index")]
    operations = [migrations.AddField(
        model_name="premises", name="pricing",
        field=models.JSONField(default=dict, blank=True, editable=False),
    )]
