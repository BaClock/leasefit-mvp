"""Consolidate an explicit Django export, preserving originals and source identity."""
import base64
import hashlib
import json
import uuid
from collections import Counter, defaultdict
from copy import deepcopy
from django.apps import apps
from django.db import models, transaction, connection
from .models import MigrationRecord, Premises, ListingPublication, ListingPublicationVersion, Agency

ORDER=['auth.user','leasefit.agency','leasefit.membership','leasefit.characteristic','leasefit.clientrequest','leasefit.requirement','leasefit.premises','leasefit.premiseslisting','leasefit.listingpublication','leasefit.listingpublicationversion','leasefit.parserconfiguration','leasefit.parserrun','leasefit.requestpremises','leasefit.attachment','leasefit.observation','leasefit.evaluation','leasefit.report','leasefit.reportissuereceipt','leasefit.invitation','leasefit.listingcheck','leasefit.pilotapplication','leasefit.auditevent']
COMPARE_FIELDS=['area','rent','rate','operating','utilities','other_monthly','vat_mode','vat_rate','deposit','deposit_months','commission','premises_type','floor','area_scope','permitted_uses']

def equal(a,b):
    if a is None or b is None: return a is b
    return str(a)==str(b) or isinstance(a,(list,dict)) and a==b

def consolidate(records, source, agency_id, *, apply=False):
    """Default preview is read-only, with no sequence allocation or row writes."""
    if not source or len(source)>80: raise ValueError('Invalid source identity')
    Agency.objects.get(pk=agency_id)
    grouped=defaultdict(list)
    for row in records:
        if row['model'] not in ORDER: raise ValueError('Unsupported source model: '+row['model'])
        grouped[row['model']].append(row)
    maps={}; existing={}
    for entry in MigrationRecord.objects.filter(source_system=source).iterator():
        key=(entry.source_model,entry.source_id); maps[key]=entry.target_id; existing[key]=entry
    if all((r['model'],r['pk']) in existing for r in records):
        changed=[{'model':r['model'],'source_id':r['pk'],'kind':'source_changed_since_previous_import'} for r in records if existing[(r['model'],r['pk'])].payload!=r['fields']]
        pub_premises={r['fields']['premises'] for r in grouped['leasefit.listingpublication']}
        demo=sum(r['pk'] not in pub_premises and r['fields']['label'].casefold().startswith(('демо','demo')) for r in grouped['leasefit.premises'])
        return {'source':source,'applied':apply,'stats':{'already_mapped':len(records)},'conflicts':changed,'mapping':[{'model':r['model'],'old':r['pk'],'new':maps[(r['model'],r['pk'])],'action':'already_mapped'} for r in records],'source_count':len(records),'demo_premises':demo}
    pubs={(p.source,p.source_id):p for p in ListingPublication.objects.filter(agency_id=agency_id)}
    properties={p.pk:p for p in Premises.objects.filter(agency_id=agency_id)}
    publication_versions={p.pk:p.version for p in pubs.values()}
    source_pubs=defaultdict(list)
    for row in grouped['leasefit.listingpublication']: source_pubs[row['fields']['premises']].append(row)
    source_demo={r['pk'] for r in grouped['leasefit.premises'] if not source_pubs[r['pk']] and r['fields']['label'].casefold().startswith(('демо','demo'))}
    conflicts=[]; stats=Counter(); mappings=[]; fake=-1; touched={}; new_versions=Counter()
    version_keys={}
    for v in ListingPublicationVersion.objects.filter(publication__agency_id=agency_id).iterator():
        key=(v.publication_id,str(v.captured_at.isoformat()),json.dumps(v.snapshot,sort_keys=True,ensure_ascii=False))
        version_keys[key]=v.pk
    def lookup(label, old):
        if old is None:return None
        key=(label,old)
        if key not in maps:raise ValueError('Missing source relation '+str(key))
        return maps[key]
    def scalar(field,value):
        if value is None:return None
        if isinstance(field,models.BinaryField):return base64.b64decode(value)
        return field.to_python(value)
    with transaction.atomic():
        if apply:
            # Serialize same-target transfers and honor the parser's agency lock.
            Agency.objects.select_for_update().get(pk=agency_id)
            for entry in MigrationRecord.objects.filter(source_system=source).iterator():
                key=(entry.source_model,entry.source_id); maps[key]=entry.target_id; existing[key]=entry
        for label in ORDER:
            model=apps.get_model(label); pending=[]; ledgers=[]
            keys=set(str(k) for k in model.objects.values_list('creation_key',flat=True)) if any(f.name=='creation_key' for f in model._meta.fields) else set()
            listing_ids=set(model.objects.values_list('pk',flat=True)) if label=='leasefit.premiseslisting' else set()
            for row in grouped[label]:
                old=row['pk']; key=(label,old); raw=deepcopy(row['fields'])
                if key in existing:
                    stats['already_mapped']+=1
                    if existing[key].payload!=raw: conflicts.append({'model':label,'source_id':old,'kind':'source_changed_since_previous_import'})
                    mappings.append({'model':label,'old':old,'new':maps[key],'action':'already_mapped'})
                    continue
                data={}
                for field in model._meta.concrete_fields:
                    if field.primary_key and not field.is_relation:continue
                    if field.primary_key and field.is_relation and field.name not in raw:
                        data[field.attname]=lookup(field.related_model._meta.label_lower,old)
                        continue
                    if field.name not in raw:continue
                    value=raw[field.name]
                    data[field.attname]=lookup(field.related_model._meta.label_lower,value) if field.is_relation else scalar(field,value)
                match=None; disposition='created'
                if label=='auth.user':
                    if raw.get('groups') or raw.get('user_permissions'):raise ValueError('Explicit permission mapping required for staff/group account')
                    data.update(is_active=False,is_staff=False,is_superuser=False)
                    if model.objects.filter(username=data['username']).exists():data['username']=f"showcase-{old}-"+data['username'][:120]
                elif label=='leasefit.agency':match=Agency.objects.get(pk=agency_id); disposition='explicit_agency_merge'
                elif label=='leasefit.membership':data['active']=False
                elif label=='leasefit.characteristic':
                    candidate=model.objects.filter(code=data['code']).first()
                    if candidate and candidate.value_type==data['value_type'] and candidate.unit==data['unit'] and candidate.agency_id==data.get('agency_id'):
                        match=candidate
                    elif candidate:data['code']=f"{data['code'][:65]}-showcase-{old}"
                elif label=='leasefit.clientrequest':
                    data['is_demo']=True
                    data['version']+=1  # Historical evaluations stay immutable and become stale.
                elif label=='leasefit.premises':
                    targets={pubs[(r['fields']['source'],r['fields']['source_id'])].premises_id for r in source_pubs[old] if (r['fields']['source'],r['fields']['source_id']) in pubs}
                    if len(targets)>1:
                        raise ValueError('Ambiguous publication grouping for source premises '+str(old)+': '+str(sorted(targets)))
                    if targets:
                        match=properties[targets.pop()]
                        differences=[]
                        for name in COMPARE_FIELDS:
                            a,b=getattr(match,name),data.get(name)
                            if b not in (None, '', 'unknown') and b != [] and a not in (None, '', 'unknown') and a != [] and not equal(a,b):
                                field=Premises._meta.get_field(name)
                                choices=dict(field.choices or ())
                                differences.append({'field':name,'label':str(field.verbose_name),'mvp':str(a),'showcase':str(b),'mvp_display':choices.get(a,str(a)),'showcase_display':choices.get(b,str(b)),'source_system':source,'source_id':old})
                        if differences:
                            conflicts.append({'model':label,'source_id':old,'target_id':match.pk,'kind':'property_values','differences':differences})
                            if apply:
                                updates=deepcopy(match.migration_conflicts)
                                for d in differences:
                                    if d not in updates:updates.append(d)
                                Premises.objects.filter(pk=match.pk).update(migration_conflicts=updates,version=models.F('version')+1)
                    else:data['is_demo']=old in source_demo
                elif label=='leasefit.premiseslisting':
                    if data['premises_id'] in listing_ids:match=model(pk=data['premises_id'])
                elif label=='leasefit.listingpublication':
                    match=pubs.get((data['source'],data['source_id']))
                    if match and match.premises_id!=data['premises_id']:raise ValueError('Publication/premises mismatch')
                elif label=='leasefit.listingpublicationversion':
                    pub_id=data['publication_id']
                    key_v=(pub_id,data['captured_at'].isoformat(),json.dumps(data['snapshot'],sort_keys=True,ensure_ascii=False))
                    found=version_keys.get(key_v)
                    if found:match=model(pk=found)
                    else:
                        if pub_id not in touched:
                            touched[pub_id]=publication_versions.get(pub_id,0)
                        touched[pub_id]+=1; data['number']=touched[pub_id]
                        data['origin_number']=raw['number'];data['origin_system']=source
                elif label=='leasefit.parserconfiguration':
                    match=model.objects.filter(agency_id=agency_id,category=data['category']).first()
                    if match:
                        changed=[name for name in ('enabled','interval_minutes','offset_minutes','filters','priority') if name in data and getattr(match,name)!=data[name]]
                        if changed:conflicts.append({'model':label,'source_id':old,'target_id':match.pk,'kind':'scheduler_configuration','fields':changed,'kept':'mvp','source_settings_archived':True})
                elif label=='leasefit.parserrun' and data.get('status')=='running':
                    raise ValueError('Unfinished source parser run: explicit archival needed before apply')
                elif label=='leasefit.attachment':
                    if data['premises_id']>0:match=model.objects.filter(premises_id=data['premises_id'],sha256=data['sha256']).first()
                elif label=='leasefit.evaluation':
                    data['link_identity']=maps.get(('leasefit.requestpremises',raw.get('link_identity')),0)
                    if raw.get('link_identity') and not data['link_identity']:
                        conflicts.append({'model':label,'source_id':old,'kind':'historical_removed_selection','original_link_id':raw['link_identity']})
                if match:
                    maps[key]=match.pk;disposition=disposition if disposition!='created' else 'matched'
                    stats[label+':matched']+=1
                    ledgers.append((row,match.pk,disposition))
                    mappings.append({'model':label,'old':old,'new':match.pk,'action':disposition})
                else:
                    if 'creation_key' in data and str(data['creation_key']) in keys:
                        data['creation_key']=uuid.uuid5(uuid.NAMESPACE_URL,f'{source}/{label}/{old}')
                    obj=model(**data)
                    if apply:pending.append((obj,row,data))
                    else:
                        maps[key]=fake;fake-=1;stats[label+':created']+=1
                        mappings.append({'model':label,'old':old,'new':None,'action':'create'})
            if apply:
                model.objects.bulk_create([p[0] for p in pending],batch_size=400)
                auto=[f.attname for f in model._meta.concrete_fields if getattr(f,'auto_now',False) or getattr(f,'auto_now_add',False)]
                for obj,row,data in pending:
                    maps[(label,row['pk'])]=obj.pk;stats[label+':created']+=1
                    ledgers.append((row,obj.pk,'created'))
                    mappings.append({'model':label,'old':row['pk'],'new':obj.pk,'action':'created'})
                    for field in auto:
                        if field in data:setattr(obj,field,data[field])
                if auto and pending:model.objects.bulk_update([p[0] for p in pending],auto,batch_size=400)
                MigrationRecord.objects.bulk_create([MigrationRecord(source_system=source,source_model=label,source_id=row['pk'],target_model=label,target_id=target,disposition=action,payload=row['fields']) for row,target,action in ledgers],batch_size=400)
                if label=='leasefit.listingpublication':
                    pubs={(p.source,p.source_id):p for p in ListingPublication.objects.filter(agency_id=agency_id)}
                    publication_versions={p.pk:p.version for p in pubs.values()}
        if apply:
            for pub_id,number in touched.items():
                ListingPublication.objects.filter(pk=pub_id).update(version=number)
            with connection.cursor() as cursor:cursor.execute('SET CONSTRAINTS ALL IMMEDIATE')
    return {'source':source,'applied':apply,'stats':dict(stats),'conflicts':conflicts,'mapping':mappings,'source_count':len(records),'demo_premises':len(source_demo)}
