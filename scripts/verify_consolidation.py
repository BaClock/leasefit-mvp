import base64,hashlib,json,os
from collections import Counter
from copy import copy,deepcopy
from pathlib import Path
from django.apps import apps
from django.contrib.auth.models import User
from django.test import Client
from django.conf import settings
from django.utils.dateparse import parse_datetime
from leasefit.models import *
from leasefit.services import assess_premises,active_requirements,current_evaluation
from leasefit.recommendations import for_request_city
source=os.environ.get('VERIFY_SOURCE_SYSTEM','showcase-2026-11-30')
rows=json.loads(Path(os.environ.get('VERIFY_SOURCE_FILE','/work/showcase.json')).read_text())
baseline=json.loads(Path('/work/mvp-before-fingerprints.json').read_text())
ledger={(r.source_model,r.source_id):r for r in MigrationRecord.objects.filter(source_system=source).iterator()}
assert len(ledger)==len(rows),(len(ledger),len(rows))
ids={m._meta.label_lower:set(m.objects.values_list('pk',flat=True)) for m in [User,*apps.get_app_config('leasefit').get_models()]}
for row in rows:
    record=ledger[(row['model'],row['pk'])]
    assert record.target_id in ids[record.target_model],(record.source_model,record.source_id)
    assert record.payload==row['fields']
counts=Counter();removed=0
for row in rows:
    label,raw=row['model'],row['fields'];record=ledger[(label,row['pk'])]
    if label=='leasefit.report':
        report=Report.objects.get(pk=record.target_id)
        assert bytes(report.pdf)==base64.b64decode(raw['pdf'])
        assert report.snapshot==raw['snapshot'] and report.version==raw['version'] and report.fingerprint==raw['fingerprint']
        assert report.created_at==parse_datetime(raw['created_at'])
        counts['pdf_exact']+=1
    elif label=='leasefit.attachment':
        file=Attachment.objects.get(pk=record.target_id)
        assert bytes(file.data)==base64.b64decode(raw['data'])
        assert hashlib.sha256(bytes(file.data)).hexdigest()==raw['sha256'];counts['attachments_exact']+=1
    elif label=='leasefit.evaluation':
        evaluation=Evaluation.objects.get(pk=record.target_id)
        assert evaluation.result==raw['result'] and evaluation.rules_version==raw['rules_version']
        assert evaluation.created_at==parse_datetime(raw['created_at'])
        assert not evaluation.current
        counts['evaluations_exact']+=1
    elif label=='leasefit.clientrequest':
        req=ClientRequest.objects.get(pk=record.target_id)
        assert req.business_answers==raw['business_answers'] and req.financial_plan==raw['financial_plan']
        assert req.report_sequence==raw['report_sequence']
        assert req.title==raw['title'];counts['profiles_exact']+=1
    elif label=='leasefit.reportissuereceipt':
        receipt=ReportIssueReceipt.objects.get(pk=record.target_id)
        assert receipt.version==raw['version']
        if raw['report'] is None:assert receipt.report_id is None;removed+=1
pub_rows=[r for r in rows if r['model']=='leasefit.listingpublication']
assert len({(p.source,p.source_id) for p in ListingPublication.objects.filter(agency_id=1)})==ListingPublication.objects.filter(agency_id=1).count()
assert all(ledger[(r['model'],r['pk'])].disposition=='matched' for r in pub_rows)
assert Premises.objects.filter(is_demo=True).count()==20
assert ClientRequest.objects.count()==len(baseline['leasefit.clientrequest'])+sum(r.disposition=='created' and r.source_model=='leasefit.clientrequest' and str(r.target_id) not in baseline['leasefit.clientrequest'] for r in ledger.values())
assert Report.objects.count()==len(baseline['leasefit.report'])+sum(r.disposition=='created' and r.source_model=='leasefit.report' and str(r.target_id) not in baseline['leasefit.report'] for r in ledger.values())
assert Evaluation.objects.count()==len(baseline['leasefit.evaluation'])+sum(r.disposition=='created' and r.source_model=='leasefit.evaluation' and str(r.target_id) not in baseline['leasefit.evaluation'] for r in ledger.values())
assert Membership.objects.filter(active=True,role='manager').count()==1
assert Membership.objects.filter(active=True,role='realtor').count()==2
manager=User.objects.get(pk=1);assert manager.first_name=='Мария'
client=Client(HTTP_HOST='localhost');client.force_login(manager)
requests=[ledger[('leasefit.clientrequest',r['pk'])].target_id for r in rows if r['model']=='leasefit.clientrequest']
for request_id in requests:
    assert client.get(f'/app/requests/{request_id}/compare').status_code==200
for row in rows:
    if row['model']=='leasefit.report':
        report_id=ledger[('leasefit.report',row['pk'])].target_id
        response=client.get(f'/app/reports/{report_id}/download')
        assert response.status_code==200,(report_id,response.status_code)
for row in rows:
    if row['model']=='leasefit.attachment':
        file_id=ledger[('leasefit.attachment',row['pk'])].target_id
        response=client.get(f'/app/files/{file_id}/download')
        assert response.status_code==200
# Save a test-only browser session without emitting it to logs.
Path('/work/browser-session.json').write_text(json.dumps({'name':settings.SESSION_COOKIE_NAME,'value':client.cookies[settings.SESSION_COOKIE_NAME].value}))
for user in User.objects.filter(membership__active=True,membership__role='realtor'):
    other=Client(HTTP_HOST='localhost');other.force_login(user)
    assert other.get(f'/app/requests/{requests[0]}/compare').status_code in (403,404)
    assert other.get('/app/team').status_code==403
    assert other.get('/app/premises').status_code==200
# Verify the two original oversized warehouse examples against the preserved pickup profile.
pickup=ClientRequest.objects.get(pk=ledger[('leasefit.clientrequest',5)].target_id)
warehouse=[]
for old in (2585,2586):
    p=Premises.objects.get(pk=ledger[('leasefit.premises',old)].target_id)
    card=assess_premises(pickup,p,list(active_requirements(pickup)),list(p.observations.select_related('characteristic')),context=None,preliminary=True)
    assert card['rating']['group']=='excluded' and card['score'] is None
    warehouse.append({'old_id':old,'new_id':p.pk,'group':card['rating']['group'],'reasons':card['rating']['reasons'][:3]})
# Real profiles never receive training inventory by default.
real=ClientRequest.objects.filter(is_demo=False).first()
assert not for_request_city(Premises.objects.all(),real).filter(is_demo=True).exists()
empty=client.get(f'/app/requests/{pickup.pk}/analysis',{'q':'__no_object_for_unification_acceptance__'})
assert empty.status_code==200 and 'Подходящих помещений по имеющимся данным пока нет.' in empty.content.decode()
# Preserve every historical publication snapshot/date/change list.
source_versions={r.target_id:r.payload for r in ledger.values() if r.source_model=='leasefit.listingpublicationversion'}
for v in ListingPublicationVersion.objects.filter(pk__in=source_versions).iterator(chunk_size=300):
    raw=source_versions[v.pk]
    assert v.snapshot==raw['snapshot'] and v.changes==raw['changes'] and v.captured_at==parse_datetime(raw['captured_at'])
    assert v.origin_number==raw['number']
counts['publication_versions_exact']=len(source_versions)
# Read-only acceptance scenarios; no additional business cards are saved.
r=copy(pickup);r.business_answers=deepcopy(pickup.business_answers)
r.business_answers['selection']={'area_min':'40','area_max':'100','preferred':['retail','catering'],'conditional':[],'excluded':[],'customer_access':False,'storage':False,'loading':False,'truck':False,'engineering':[]}
r.business_format='food.bakery_retail'
area_rule=Requirement(request=r,characteristic=Characteristic.objects.get(code='area_sqm'),name='Area acceptance',operator='range',minimum=40,maximum=100,priority='required')
p=Premises.objects.get(pk=ledger[('leasefit.premises',2585)].target_id)
card=assess_premises(r,p,[area_rule],list(p.observations.select_related('characteristic')),context=None,preliminary=True)
assert card['rating']['group']=='excluded' and any(x['code']=='business_area' and x['status']=='blocker' for x in card['compatibility'])
r.business_format='pickup.standard';r.budget=80000;r.business_answers['selection'].update(area_min='35',area_max='55')
p=copy(p);p.area=45;p.rent=300000;p.rate=None;p.operating=p.utilities=p.other_monthly=0;p.vat_mode='included';p.commercial_status='confirmed'
card=assess_premises(r,p,[],list(p.observations.select_related('characteristic')),context=None,preliminary=True)
assert card['rating']['group']=='excluded' and any('220 000' in reason and '275%' in reason for reason in card['rating']['reasons'])
result={'verified_source_records':len(rows),'counts':dict(counts),'deleted_report_receipts_preserved':removed,'warehouses':warehouse,'active_manager':1,'active_realtors':2,'publication_duplicates_created':0,'demo_premises':20,'role_checks':'passed','source_profile_ids':requests}
Path('/work/acceptance.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
print(json.dumps(result,ensure_ascii=False))
