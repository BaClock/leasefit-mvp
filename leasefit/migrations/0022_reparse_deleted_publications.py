from django.db import migrations, models
import django.db.models.deletion


def preserve_source_ids(apps, schema_editor):
    apps.get_model("leasefit", "DescriptionReparseItem").objects.update(source_publication_id=models.F("publication_id"))


class Migration(migrations.Migration):
    dependencies = [("leasefit", "0021_description_access_label")]
    operations = [
        migrations.RemoveConstraint(model_name="descriptionreparseitem", name="unique_description_reparse_item"),
        migrations.AddField(model_name="descriptionreparseitem", name="source_publication_id", field=models.PositiveBigIntegerField(default=0), preserve_default=False),
        migrations.RunPython(preserve_source_ids, migrations.RunPython.noop),
        migrations.AlterField(model_name="descriptionreparseitem", name="publication", field=models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, to="leasefit.listingpublication")),
        migrations.AddConstraint(model_name="descriptionreparseitem", constraint=models.UniqueConstraint(fields=["job", "source_publication_id"], name="unique_description_reparse_item")),
    ]
