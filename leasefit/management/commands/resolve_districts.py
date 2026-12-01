import json
from pathlib import Path
from django.core.management.base import BaseCommand, CommandError
from leasefit.location_jobs import plan_job, run_job_batch, job_report
from leasefit.models import LocationJob


class Command(BaseCommand):
    help='Offline district backfill: preview by default; --apply [--enqueue], --resume UUID, --report file.json.'

    def add_arguments(self, parser):
        parser.add_argument('--agency',type=int)
        parser.add_argument('--city')
        parser.add_argument('--premises',type=int,nargs='+',default=[])
        parser.add_argument('--apply',action='store_true')
        parser.add_argument('--dry-run',action='store_true',help='Explicit preview; this is also the default.')
        parser.add_argument('--enqueue',action='store_true')
        parser.add_argument('--resume')
        parser.add_argument('--batch-size',type=int,default=200)
        parser.add_argument('--report')

    def handle(self,*args,**o):
        if o['dry_run'] and o['apply']:
            raise CommandError('Выберите --dry-run или --apply')
        if o['enqueue'] and not (o['apply'] or o['resume']):
            raise CommandError('--enqueue требует --apply или --resume')
        if o['resume']:
            try: job=LocationJob.objects.get(pk=o['resume'])
            except (LocationJob.DoesNotExist,ValueError): raise CommandError('Задание не найдено')
            if job.status=='preview' and o['apply']:
                job.items.filter(status='preview').update(status='pending')
                job.apply,job.status,job.finished_at=True,'queued',None
                job.save(update_fields=['apply','status','finished_at'])
        else:
            job=plan_job(agency=o['agency'],city=o['city'],premises=o['premises'],apply=o['apply'])
        if job.apply and not o['enqueue']:
            while run_job_batch(job.pk,limit=max(1,min(1000,o['batch_size']))) is not None:
                pass
        job.refresh_from_db()
        result=job_report(job)
        if o['report']:
            Path(o['report']).write_text(json.dumps(result,ensure_ascii=False,indent=2,default=str)+'\n',encoding='utf-8')
        self.stdout.write(json.dumps({k:v for k,v in result.items() if k!='items'},ensure_ascii=False))
