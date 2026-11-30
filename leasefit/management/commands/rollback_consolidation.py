"""Non-destructive logical rollback: archive imported requests, retain subsequent work."""
import json
from pathlib import Path
from django.core.management.base import BaseCommand
from django.db import transaction, models
from leasefit.models import MigrationRecord, ClientRequest, Evaluation, Premises, Observation, RequestPremises

class Command(BaseCommand):
    def add_arguments(self,p):
        p.add_argument('--source',required=True)
        p.add_argument('--report',required=True)
        p.add_argument('--apply',action='store_true')
    @transaction.atomic
    def handle(self,**o):
        rows=list(MigrationRecord.objects.filter(source_system=o['source']))
        mapping={(r.source_model,r.source_id):r.target_id for r in rows}
        archived=[];protected=[];observations=[];conflicts=[]
        for r in rows:
            if r.source_model=='leasefit.clientrequest' and r.disposition=='created':
                req=ClientRequest.objects.get(pk=r.target_id)
                changed=(req.version!=r.payload.get('version',1)+1 or req.report_sequence!=r.payload.get('report_sequence',0) or req.selection_version!=r.payload.get('selection_version',1) or Evaluation.objects.filter(request=req,created_at__gt=r.captured_at).exists())
                baseline={x.target_id:x.payload.get('version',1) for x in rows if x.source_model=='leasefit.requestpremises' and x.payload.get('request')==r.source_id}
                current=dict(RequestPremises.objects.filter(request=req).values_list('pk','version'))
                changed=changed or baseline!=current
                if changed:protected.append(req.pk)
                else:
                    archived.append(req.pk)
                    if o['apply']:ClientRequest.objects.filter(pk=req.pk).update(archived=True)
            elif r.source_model=='leasefit.observation' and r.disposition=='created':
                obj=Observation.objects.get(pk=r.target_id)
                unchanged=True
                for f in obj._meta.concrete_fields:
                    if f.primary_key or f.name in {'creation_key','created_at'} or f.name not in r.payload:continue
                    raw=r.payload[f.name]
                    expected=mapping.get((f.related_model._meta.label_lower,raw)) if f.is_relation and raw is not None else raw
                    if not f.is_relation and expected is not None:expected=f.to_python(expected)
                    if getattr(obj,f.attname)!=expected:unchanged=False;break
                if unchanged and not obj.superseded:
                    observations.append(obj.pk)
            elif r.source_model=='leasefit.premises' and r.disposition=='matched':
                p=Premises.objects.get(pk=r.target_id)
                current=[x for x in p.migration_conflicts if x.get('source_system')!=o['source']]
                if current!=p.migration_conflicts:
                    conflicts.append(p.pk)
                    if o['apply']:Premises.objects.filter(pk=p.pk).update(migration_conflicts=current,version=models.F('version')+1)
        if o['apply']:Observation.objects.filter(pk__in=observations).update(superseded=True)
        result={'source':o['source'],'applied':o['apply'],'archived_requests':archived,'protected_requests_with_new_work':protected,'superseded_observations':observations,'cleared_migration_conflicts':conflicts,'deleted_records':0}
        Path(o['report']).write_text(json.dumps(result,ensure_ascii=False,indent=2))
        self.stdout.write(json.dumps({k:(len(v) if isinstance(v,list) else v) for k,v in result.items()},ensure_ascii=False))
