from django.db import migrations, models


def populate(apps,schema_editor):
    P=apps.get_model("leasefit","Premises")
    for root in P.objects.filter(aliases__isnull=False).distinct():
        ids=[root.pk,*root.aliases.filter(agency_id=root.agency_id).values_list("pk",flat=True)]
        P.objects.filter(pk__in=ids).update(group_members=ids)


class Migration(migrations.Migration):
    dependencies=[("leasefit","0030_catalog_quality")]
    operations=[
        migrations.AddField(model_name="premises",name="group_members",
                            field=models.JSONField(default=list, blank=True,editable=False)),
        migrations.RunPython(populate,migrations.RunPython.noop),
    ]
