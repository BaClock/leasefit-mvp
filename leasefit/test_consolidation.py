import json
import uuid
from django.core import serializers
from django.test import TestCase
from django.contrib.auth.models import User
from leasefit.models import Agency, Premises, ListingPublication, ListingPublicationVersion, MigrationRecord, ClientRequest, Evaluation, Report, Membership, RequestPremises
from leasefit.consolidation import consolidate

class ConsolidationTests(TestCase):
    def setUp(self):
        self.agency=Agency.objects.create(name='Target')
        self.p=Premises.objects.create(agency=self.agency,label='Manual confirmed',area=45,rent=75000,commercial_status='confirmed')
        self.pub=ListingPublication.objects.create(agency=self.agency,premises=self.p,source='avito',source_id='external-1',snapshot={'rent':'75000'})
        self.records=[
            {'model':'auth.user','pk':99,'fields':{'username':'historical','password':'!','is_active':True,'is_staff':False,'is_superuser':False,'groups':[],'user_permissions':[]}},
            {'model':'leasefit.agency','pk':88,'fields':{'name':'Source','parser_paused':True}},
            {'model':'leasefit.membership','pk':77,'fields':{'user':99,'agency':88,'role':'manager','active':True}},
            {'model':'leasefit.clientrequest','pk':66,'fields':{'agency':88,'owner':99,'title':'Old request','version':3,'report_sequence':7}},
            {'model':'leasefit.premises','pk':55,'fields':{'agency':88,'label':'Same publication','area':'45.00','rent':'84000.00','commercial_status':'unverified','version':2}},
            {'model':'leasefit.listingpublication','pk':44,'fields':{'agency':88,'premises':55,'source':'avito','source_id':'external-1','snapshot':{'rent':'84000'},'version':1}},
            {'model':'leasefit.listingpublicationversion','pk':33,'fields':{'publication':44,'number':1,'captured_at':'2026-11-20T00:00:00Z','snapshot':{'rent':'84000'},'changes':['rent']}},
            {'model':'leasefit.requestpremises','pk':22,'fields':{'request':66,'premises':55,'version':2}},
            {'model':'leasefit.evaluation','pk':11,'fields':{'request':66,'premises':55,'author':99,'profile_version':3,'premises_version':2,'context_version':2,'link_identity':22,'rules_version':'p0-old','result':{'original_ids':[66,55]},'created_at':'2026-11-20T12:00:00Z'}},
            {'model':'leasefit.report','pk':10,'fields':{'request':66,'author':99,'version':6,'snapshot':{'original':55},'pdf':'JVBERi10ZXN0','fingerprint':'a'*64,'created_at':'2026-11-20T12:00:00Z'}},
            {'model':'leasefit.reportissuereceipt','pk':9,'fields':{'request':66,'report':None,'version':7,'creation_key':str(uuid.uuid4())}},
        ]

    def test_preview_is_read_only(self):
        self.p.vat_mode='included';self.p.save()
        next(r for r in self.records if r['model']=='leasefit.premises')['fields']['vat_mode']='unknown'
        before=Premises.objects.count(),MigrationRecord.objects.count(),User.objects.count()
        report=consolidate(self.records,'unit',self.agency.pk)
        self.assertFalse(report['applied'])
        self.assertEqual(before,(Premises.objects.count(),MigrationRecord.objects.count(),User.objects.count()))
        self.assertEqual(len(report['conflicts']),1)
        self.assertEqual([d['field'] for d in report['conflicts'][0]['differences']],['rent'])

    def test_repeat_preserves_history_pdf_permissions_and_no_publication_duplicates(self):
        first=consolidate(self.records,'unit',self.agency.pk,apply=True)
        self.assertEqual(MigrationRecord.objects.count(),len(self.records))
        self.assertEqual(ListingPublication.objects.count(),1)
        self.p.refresh_from_db();self.assertEqual(self.p.rent,75000);self.assertTrue(self.p.migration_conflicts)
        req=ClientRequest.objects.get(title='Old request')
        self.assertEqual(req.version,4);self.assertEqual(req.report_sequence,7)
        self.assertTrue(req.is_demo)
        ev=Evaluation.objects.get(request=req)
        self.assertEqual(ev.result,{'original_ids':[66,55]})
        self.assertFalse(ev.current)
        self.assertEqual(ev.link_identity,RequestPremises.objects.get(request=req).pk)
        report=Report.objects.get(request=req)
        self.assertEqual(bytes(report.pdf),b'%PDF-test');self.assertEqual(report.version,6)
        self.assertFalse(req.owner.is_active)
        self.assertFalse(Membership.objects.get(user=req.owner).active)
        history=ListingPublicationVersion.objects.get()
        self.assertEqual(history.origin_number,1);self.assertEqual(history.origin_system,'unit')
        before=(MigrationRecord.objects.count(),Premises.objects.count(),Evaluation.objects.count(),Report.objects.count(),ListingPublicationVersion.objects.count())
        second=consolidate(self.records,'unit',self.agency.pk,apply=True)
        self.assertEqual(second['stats'],{'already_mapped':len(self.records)})
        self.assertEqual(before,(MigrationRecord.objects.count(),Premises.objects.count(),Evaluation.objects.count(),Report.objects.count(),ListingPublicationVersion.objects.count()))

    def test_ambiguous_publication_group_rolls_back_every_insert(self):
        p=Premises.objects.create(agency=self.agency,label='Other')
        ListingPublication.objects.create(agency=self.agency,premises=p,source='cian',source_id='other',snapshot={})
        self.records.append({'model':'leasefit.listingpublication','pk':45,'fields':{'agency':88,'premises':55,'source':'cian','source_id':'other','snapshot':{}}})
        with self.assertRaisesMessage(ValueError,'Ambiguous publication grouping'):
            consolidate(self.records,'unit',self.agency.pk,apply=True)
        self.assertFalse(MigrationRecord.objects.exists())
        self.assertFalse(User.objects.filter(username='historical').exists())

    def test_demo_inventory_is_not_in_real_selection(self):
        from leasefit.recommendations import for_request_city
        demo=Premises.objects.create(agency=self.agency,label='Teaching only',is_demo=True)
        req=ClientRequest(agency=self.agency,city='')
        self.assertNotIn(demo,list(for_request_city(Premises.objects.all(),req)))
        from leasefit.business_fit import compatibility
        self.assertEqual(compatibility(req,demo,[],[])[0]['status'],'blocker')
        req.is_demo=True
        self.assertIn(demo,list(for_request_city(Premises.objects.all(),req)))

    def test_removed_historical_selection_is_not_recreated(self):
        rows=[r for r in self.records if r['model']!='leasefit.requestpremises']
        result=consolidate(rows,'removed',self.agency.pk,apply=True)
        self.assertEqual(Evaluation.objects.get().link_identity,0)
        self.assertFalse(RequestPremises.objects.exists())
        self.assertTrue(any(c['kind']=='historical_removed_selection' for c in result['conflicts']))

    def test_team_has_one_manager_two_realtors_and_repeat_preserves_passwords(self):
        from django.core.management import call_command
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from io import StringIO
        manager=User.objects.create_user('maria-old-login',password='same-password')
        Membership.objects.create(user=manager,agency=self.agency,role='manager')
        legacy=User.objects.create_user('legacy')
        Membership.objects.create(user=legacy,agency=self.agency,role='realtor')
        with TemporaryDirectory() as tmp:
            path=str(Path(tmp)/'credentials.json')
            out=StringIO()
            call_command('provision_unified_team',manager_user=manager.pk,agency=self.agency.pk,credentials_file=path,stdout=out)
            data=json.loads(Path(path).read_text())
            for entry in data['realtors']:
                self.assertTrue(User.objects.get(username=entry['username']).check_password(entry['password']))
                self.assertNotIn(entry['password'],out.getvalue())
            call_command('provision_unified_team',manager_user=manager.pk,agency=self.agency.pk,credentials_file=path,stdout=out)
            self.assertEqual(Membership.objects.filter(active=True,role='manager').count(),1)
            self.assertEqual(Membership.objects.filter(active=True,role='realtor').count(),2)
            manager.refresh_from_db();legacy.refresh_from_db()
            self.assertEqual(manager.first_name,'Мария');self.assertTrue(manager.check_password('same-password'))
            self.assertFalse(legacy.is_active)

    def test_rollback_preserves_work_created_after_merge(self):
        from django.core.management import call_command
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from io import StringIO
        consolidate(self.records,'unit',self.agency.pk,apply=True)
        req=ClientRequest.objects.get(title='Old request')
        req.version+=1;req.save()
        with TemporaryDirectory() as tmp:
            report=str(Path(tmp)/'rollback.json')
            call_command('rollback_consolidation',source='unit',report=report,apply=True,stdout=StringIO())
            req.refresh_from_db()
            self.assertFalse(req.archived)
            self.assertIn(req.pk,json.loads(Path(report).read_text())['protected_requests_with_new_work'])
            self.assertEqual(Report.objects.count(),1)

    def test_conflict_resolution_is_manager_only_csrf_protected_and_audited(self):
        from django.test import Client
        from django.urls import reverse
        self.p.migration_conflicts=[{'field':'rent','mvp':'75000','showcase':'84000','source_system':'unit','source_id':55}]
        self.p.save()
        manager=User.objects.create_user('manager')
        Membership.objects.create(user=manager,agency=self.agency,role='manager')
        realtor=User.objects.create_user('realtor')
        Membership.objects.create(user=realtor,agency=self.agency,role='realtor')
        url=reverse('resolve_migration_conflicts',args=[self.p.pk])
        client=Client(enforce_csrf_checks=True);client.force_login(manager)
        self.assertEqual(client.post(url,{'version':self.p.version,'reason':'Checked'}).status_code,403)
        self.client.force_login(realtor)
        self.assertEqual(self.client.post(url,{'version':self.p.version,'reason':'Checked'}).status_code,403)
        self.client.force_login(manager)
        self.assertEqual(self.client.post(url,{'version':self.p.version,'reason':'Checked current amounts'}).status_code,302)
        self.p.refresh_from_db();self.assertEqual(self.p.migration_conflicts,[])
        saved=MigrationRecord.objects.get(source_system='manual-conflict-resolution')
        self.assertEqual(saved.payload['conflicts'][0]['showcase'],'84000')
        self.assertEqual(saved.payload['values']['rent'],'75000.00')

    def test_temperature_spelling_is_equivalent_without_rewriting_sources(self):
        from django.utils import timezone
        from leasefit.models import Characteristic, Observation, Requirement
        from leasefit.evidence import resolve
        from leasefit.services import check_requirement
        user=User.objects.create_user('temperature-author')
        char,_=Characteristic.objects.get_or_create(code='temperature_mode',defaults={'label':'Температурный режим','group':'specialized','value_type':'text','unit':'','allowed_operators':['eq']})
        readings=[]
        for text in ('теплый склад','тёплый   склад'):
            readings.append(Observation.objects.create(premises=self.p,characteristic=char,name=char.label,text=text,source='Test listing',source_type='listing',observed_on=timezone.localdate(),author=user))
        self.assertFalse(resolve(readings)['conflict'])
        req=ClientRequest.objects.create(agency=self.agency,owner=user,title='Temperature test')
        condition=Requirement.objects.create(request=req,characteristic=char,name=char.label,operator='eq',expected_text='Тёплый склад',priority='required')
        self.assertEqual(check_requirement(condition,self.p)['status'],'pass')
        readings[1].refresh_from_db();self.assertEqual(readings[1].text,'тёплый   склад')
        readings[1].text='холодный склад';readings[1].save()
        self.assertTrue(resolve(list(self.p.observations.select_related('characteristic')))['conflict'])
