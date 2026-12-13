"""Resumable offline jobs. Inputs are frozen; writes use agency lock and CAS."""
import uuid
from collections import Counter
from datetime import timedelta
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from .models import Agency, Premises, LocationJob, LocationJobItem
from .location import LocationContext, decide, signature, policy, location_state
from .house_lookup import schedule
from .location_address import key_string


def plan_job(*, agency=None, city=None, premises=(), apply=False):
    qs = Premises.objects.order_by('pk').prefetch_related('publications')
    if agency is not None:
        qs = qs.filter(agency_id=agency)
    if city:
        qs = qs.filter(Q(city__iexact=city) | Q(city=''))
    if premises:
        qs = qs.filter(pk__in=premises)
    objects = list(qs)
    context = LocationContext(objects)
    with transaction.atomic():
        job = LocationJob.objects.create(filters={'agency':agency,'city':city,'premises':list(premises)}, apply=apply, boundary_version=policy()['boundaries'])
        rows = [LocationJobItem(job=job,premises=p,source_premises_id=p.pk,premises_version=p.version,
            signature=signature(p),before={'version':p.version,'location':location_state(p)},proposal=decide(p,context),status='pending' if apply else 'preview') for p in objects]
        # Coordinate decisions first. Never learn cache entries from an unchecked ad.
        rows.sort(key=lambda i: not bool(i.proposal.get('coordinate_candidates')))
        LocationJobItem.objects.bulk_create(rows,batch_size=200)
        job.status = 'queued' if apply else 'preview'
        job.finished_at = None if apply else timezone.now()
        job.save(update_fields=['status','finished_at'])
    return job


@transaction.atomic
def apply_item(item_id, context):
    item = LocationJobItem.objects.select_related('job').get(pk=item_id)
    if item.status != 'pending':
        return item.status
    agency_id = Premises.objects.filter(pk=item.premises_id).values_list('agency_id',flat=True).first()
    if agency_id is not None:
        Agency.objects.select_for_update().get(pk=agency_id)
    item = LocationJobItem.objects.select_for_update().get(pk=item_id)
    if item.status != 'pending':
        return item.status
    p = Premises.objects.select_for_update().filter(pk=item.premises_id).prefetch_related('publications').first()
    if not p:
        item.status,item.error = 'skipped','Помещение удалено после предварительной проверки'
    elif p.version != item.premises_version or signature(p) != item.signature:
        item.status,item.error = 'stale','Исходные данные или версия карточки изменились; требуется новый предварительный просмотр'
    else:
        # Re-evaluate current manual-cache dependencies and duplicate-point risks.
        address = key_string(context.address(p,list(p.publications.all())))
        for key in ((p.agency_id,address),):
            entries=context.cache.get(key,[])
            valid=[]
            for entry in entries:
                source_id=entry.get('source_premises_id')
                if source_id:
                    source=Premises.objects.select_for_update().filter(pk=source_id,agency_id=p.agency_id).prefetch_related('publications').first()
                    if not source or not source.location_confirmed or signature(source)!=entry['source_signature']:
                        continue
                valid.append(entry)
            context.cache[key]=valid
        result = decide(p,context)
        changed = schedule(p, result)
        item.proposal = p.location_result
        item.status = 'changed' if changed else 'unchanged'
    item.processed_at=timezone.now()
    item.save(update_fields=['status','error','proposal','processed_at'])
    return item.status


def run_job_batch(job_id=None, *, limit=200):
    token=uuid.uuid4()
    with transaction.atomic():
        qs=LocationJob.objects.select_for_update(skip_locked=True).filter(apply=True).filter(
            Q(status='queued') | Q(status='running',claimed_at__isnull=True) | Q(status='running',claimed_at__lt=timezone.now()-timedelta(minutes=10)))
        if job_id:
            qs=qs.filter(pk=job_id)
        job=qs.order_by('created_at').first()
        if not job:
            return None
        job.status,job.claimed_at,job.worker_token='running',timezone.now(),token
        job.save(update_fields=['status','claimed_at','worker_token'])
    try:
        context=LocationContext()
        ids=list(job.items.filter(status='pending').order_by('pk').values_list('pk',flat=True)[:limit])
        for item_id in ids:
            try:
                apply_item(item_id,context)
            except Exception as exc:
                LocationJobItem.objects.filter(pk=item_id,status='pending').update(status='error',error='Не удалось определить район: '+type(exc).__name__,processed_at=timezone.now())
            LocationJob.objects.filter(pk=job.pk,worker_token=token).update(claimed_at=timezone.now())
    finally:
        with transaction.atomic():
            current=LocationJob.objects.select_for_update().get(pk=job.pk)
            if current.worker_token == token:
                pending=current.items.filter(status='pending').exists()
                current.status='queued' if pending else 'needs_review' if current.items.filter(status__in=['stale','error']).exists() else 'complete'
                current.finished_at=None if pending else timezone.now()
                current.worker_token=None
                current.save(update_fields=['status','finished_at','worker_token'])
    return job.pk


def job_report(job):
    return {'id':str(job.pk),'apply':job.apply,'status':job.status,'boundary_version':job.boundary_version,
        'counts':dict(Counter(job.items.values_list('status',flat=True))),
        'locations':dict(Counter(item.proposal.get('status','unknown') for item in job.items.all())),
        'items':[{'premises_id':i.source_premises_id,'action':i.status,'before':i.before,'new':i.proposal,'reason':i.error or i.proposal.get('reason','')} for i in job.items.order_by('pk')]}
