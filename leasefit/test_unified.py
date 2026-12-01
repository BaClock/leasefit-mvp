from html.parser import HTMLParser
from collections import defaultdict
from copy import deepcopy
from django.test import TestCase
from django.urls import reverse
from .management.commands.seed_novosibirsk import seed
from .models import ClientRequest,Evaluation,Report,Requirement
from .services import rank_premises
from .presentation import concise
from .business import FORMATS


class BrowserForm(HTMLParser):
    """Successful controls of the main form, including multi-value widgets."""
    def __init__(self,html):
        super().__init__(convert_charrefs=True);self.data=defaultdict(list);self.active=False;self.select=None;self.option=None;self.textarea=None;self.template=0
        self.feed(html)
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=='template':self.template+=1
        if self.template:return
        if tag=='form':self.active='data-unified-business' in a
        if not self.active:return
        if tag=='input' and a.get('name') and 'disabled' not in a and a.get('type') not in ('submit','button'):
            if a.get('type') not in ('checkbox','radio') or 'checked' in a:self.data[a['name']].append(a.get('value','on' if a.get('type') in ('checkbox','radio') else ''))
        if tag=='select' and 'disabled' not in a:self.select={'name':a.get('name'),'multi':'multiple' in a,'options':[]}
        if tag=='option' and self.select is not None:self.option=[a.get('value'),'', 'selected' in a]
        if tag=='textarea' and 'disabled' not in a:self.textarea=[a.get('name'),'']
    def handle_data(self,data):
        if self.option is not None:self.option[1]+=data
        if self.textarea is not None:self.textarea[1]+=data
    def handle_endtag(self,tag):
        if tag=='template':self.template-=1;return
        if self.template:return
        if tag=='form':self.active=False
        if not self.active:return
        if tag=='option' and self.option is not None:self.select['options'].append(self.option);self.option=None
        if tag=='select' and self.select is not None:
            options=self.select['options'];selected=[o for o in options if o[2]]
            if not selected and not self.select['multi']:selected=options[:1]
            if self.select['name']:
                self.data[self.select['name']].extend(o[0] if o[0] is not None else o[1] for o in selected)
            self.select=None
        if tag=='textarea' and self.textarea is not None:self.data[self.textarea[0]].append(self.textarea[1]);self.textarea=None


class UnifiedTests(TestCase):
    def setUp(self):
        self.user,(self.req,*_)=seed();self.client.force_login(self.user)
        self.req.business_format='food.coffee_to_go';self.req.save()
        self.url=reverse('profile',args=[self.req.pk])
    def payload(self,page):
        return dict(BrowserForm(page.content.decode()).data)
    def test_one_screen_and_old_urls_do_not_write(self):
        before=list(ClientRequest.objects.values());rules=list(Requirement.objects.values())
        for name in ('profile','refine','business_setup','business_fit'):
            page=self.client.get(reverse(name,args=[self.req.pk]))
            self.assertContains(page,'data-unified-business')
            self.assertNotContains(page,'Примерные шаблоны бизнеса')
            self.assertNotContains(page,'id="normative-checklist"')
            self.assertContains(page,'name="process-business_format"',count=1)
            self.assertContains(page,'name="floor_load_priority"',count=1)
        self.assertEqual(list(ClientRequest.objects.values()),before);self.assertEqual(list(Requirement.objects.values()),rules)
    def test_unchanged_roundtrip_keeps_versions_and_scores(self):
        before=self.req.version;rules=list(self.req.requirements.order_by('pk').values())
        cards,_=rank_premises(self.req);scores=[(c['score'],c['status'],c['economics']) for c in cards]
        page=self.client.get(self.url);data=self.payload(page);data['action']='save'
        response=self.client.post(self.url,data)
        self.assertEqual(response.status_code,302, {k:str(response.context[k].errors) for k in ('form','grouped','fit','process','formset')} if response.context else '')
        self.req.refresh_from_db();self.assertEqual(self.req.version,before)
        self.assertEqual(list(self.req.requirements.order_by('pk').values()),rules)
        cards,_=rank_premises(self.req);self.assertEqual([(c['score'],c['status'],c['economics']) for c in cards],scores)
    def test_format_preview_preserves_input_and_user_rules(self):
        rules=list(self.req.requirements.filter(origin='client').values_list('pk','minimum','maximum','priority'))
        page=self.client.get(self.url);data=self.payload(page);data['process-business_format']='food.bakery_production';data['title']='Новое название';data['action']='save'
        response=self.client.post(self.url,data);self.assertEqual(response.status_code,200)
        self.assertContains(response,'Проверьте смену формата')
        self.req.refresh_from_db();self.assertEqual(self.req.business_format,'food.coffee_to_go')
        data=self.payload(response);data['action']='apply';response=self.client.post(self.url,data)
        self.assertEqual(response.status_code,302, {k:str(response.context[k].errors) for k in ('form','grouped','fit','process','formset')} if response.context else '')
        self.req.refresh_from_db();self.assertEqual(self.req.title,'Новое название');self.assertEqual(self.req.business_format,'food.bakery_production')
        self.assertEqual(list(self.req.requirements.filter(pk__in=[r[0] for r in rules]).values_list('pk','minimum','maximum','priority')),rules)
        count=self.req.requirements.count();data=self.payload(self.client.get(self.url));data['action']='save';self.client.post(self.url,data)
        self.assertEqual(self.req.requirements.count(),count)
    def test_invalid_hidden_field_is_returned_near_control(self):
        data=self.payload(self.client.get(self.url));data['fit-budget_tolerance']='99'
        response=self.client.post(self.url,data);self.assertEqual(response.status_code,200)
        self.assertTrue(response.context['fit'].errors)
        self.assertContains(response,'data-expand-errors')
    def test_compact_summary_preserves_calculation_and_prioritizes_missing_finance(self):
        cards,_=rank_premises(self.req)
        for card in cards:
            original=deepcopy({k:v for k,v in card.items() if k!='p'})
            view=concise(card);self.assertLessEqual(len(view['reasons']),3)
            self.assertEqual(len(view['reasons']),len(set(view['reasons'])))
            if not card['economics']['complete']:self.assertTrue(any('расходы' in s for s in view['reasons']))
            self.assertEqual({k:v for k,v in card.items() if k!='p'},original)

    def test_create_all_formats_without_optional_financial_model(self):
        for code in FORMATS:
            page=self.client.get(reverse('request_new'));data=self.payload(page)
            data.update({'title':'UX '+code,'process-business_format':code,'budget':'80000','area_sqm_priority':'required','area_sqm_min':'40','area_sqm_max':'100'})
            for key,priority in page.context['format_defaults'][code].items():
                if key+'_priority' in data:data[key+'_priority']=priority
            response=self.client.post(reverse('request_new'),data)
            self.assertEqual(response.status_code,302,code)
            obj=ClientRequest.objects.get(title='UX '+code)
            self.assertEqual(obj.business_format,code);self.assertEqual(obj.financial_plan,{})
            self.assertEqual(obj.requirements.filter(characteristic__code='area_sqm').count(),1)
            version=obj.version;rules=list(obj.requirements.order_by('pk').values())
            url=reverse('profile',args=[obj.pk]);data=self.payload(self.client.get(url));data['action']='save'
            self.assertEqual(self.client.post(url,data).status_code,302,code)
            obj.refresh_from_db();self.assertEqual(obj.version,version,code)
            self.assertEqual(list(obj.requirements.order_by('pk').values()),rules,code)

    def test_basic_pdf_works_without_optional_model_and_keeps_financial_values(self):
        from .services import evaluate,issue_report
        from pypdf import PdfReader
        from io import BytesIO
        from uuid import uuid4
        self.req.financial_plan={};self.req.save()
        p=self.req.premises.first();evaluate(p,self.user,self.req)
        report=issue_report(self.req,[p],'',self.user,uuid4())
        text='\n'.join(page.extract_text() for page in PdfReader(BytesIO(bytes(report.pdf))).pages)
        self.assertIn('Подытог к оплате при въезде',text)
        self.assertNotIn('Безубыточность и сценарии',text)
        self.assertEqual(report.snapshot['layout_version'],'client-short-v2')

    def test_change_does_not_carry_hidden_old_processes_implicitly(self):
        self.req.business_format='pickup.standard'
        self.req.business_answers={'customers':'yes','storage':'yes','unloading':'yes'}
        self.req.save()
        data=self.payload(self.client.get(self.url));data['process-business_format']='food.bakery_production';data['action']='save'
        page=self.client.post(self.url,data)
        self.assertContains(page,'Проверьте смену формата')
        data=self.payload(page);data['action']='apply'
        response=self.client.post(self.url,data);self.assertEqual(response.status_code,302)
        self.req.refresh_from_db()
        self.assertFalse(self.req.business_answers['selection']['customer_access'])
        self.assertFalse(self.req.business_answers['selection']['storage'])
        self.assertTrue(self.req.business_answers['selection']['loading'])
        self.assertNotIn('customers',self.req.business_answers)

    def test_actual_edit_stales_evaluation_and_keeps_saved_pdf(self):
        from .services import evaluate,issue_report
        from uuid import uuid4
        p=self.req.premises.first();evaluation=evaluate(p,self.user,self.req)
        report=issue_report(self.req,[p],'',self.user,uuid4())
        binary=bytes(report.pdf);snapshot=deepcopy(report.snapshot);version=self.req.version
        data=self.payload(self.client.get(self.url));data['power_kw_min']='20';data['action']='save'
        self.assertEqual(self.client.post(self.url,data).status_code,302)
        self.req.refresh_from_db();self.assertEqual(self.req.version,version+1)
        evaluation.refresh_from_db();self.assertNotEqual(evaluation.profile_version,self.req.version)
        report.refresh_from_db();self.assertEqual(bytes(report.pdf),binary);self.assertEqual(report.snapshot,snapshot)
