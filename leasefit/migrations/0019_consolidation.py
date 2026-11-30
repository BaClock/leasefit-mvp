from django.db import migrations, models
class Migration(migrations.Migration):
    dependencies=[('leasefit','0018_report_lifecycle')]
    operations=[
        migrations.AddField(model_name='clientrequest',name='is_demo',field=models.BooleanField(default=False,verbose_name='Учебный профиль')),
        migrations.AddField(model_name='premises',name='is_demo',field=models.BooleanField(default=False,db_index=True,verbose_name='Учебное помещение')),
        migrations.AddField(model_name='premises',name='migration_conflicts',field=models.JSONField(default=list,blank=True)),
        migrations.AddField(model_name='listingpublicationversion',name='origin_system',field=models.CharField(max_length=80,blank=True)),
        migrations.AddField(model_name='listingpublicationversion',name='origin_number',field=models.PositiveIntegerField(null=True,blank=True)),
        migrations.CreateModel(name='MigrationRecord',fields=[('id',models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name='ID')),('source_system',models.CharField(max_length=80)),('source_model',models.CharField(max_length=100)),('source_id',models.PositiveBigIntegerField()),('target_model',models.CharField(max_length=100)),('target_id',models.PositiveBigIntegerField()),('disposition',models.CharField(max_length=30)),('payload',models.JSONField()),('captured_at',models.DateTimeField(auto_now_add=True))],options={'constraints':[models.UniqueConstraint(fields=('source_system','source_model','source_id'),name='unique_migration_source_record')]}),
    ]
