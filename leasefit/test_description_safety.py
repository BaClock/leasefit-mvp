"""Fictional regressions for denied power and independently billed services."""
from copy import deepcopy
from decimal import Decimal
from io import BytesIO, StringIO
from uuid import uuid4
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone
from pypdf import PdfReader

from .description_analysis import VERSION, extract
from .description_reparse import analyze
from .listing_catalog import import_listings
from .metrapi import preview_item
from .models import Agency, Membership, ClientRequest, Requirement, Characteristic, RequestPremises, Observation
from .services import check_requirement, economics, evaluate, issue_report, rank_premises

DENIED = 'Мощности 15 кВт нет. Подключение обсуждается с собственником'
BILLS = 'Коммунальные платежи 4\u202f200 рублей в месяц и эксплуатационные расходы 2\u202f300 рублей в месяц'


class PowerAndPaymentRules(SimpleTestCase):
    def test_denial_scope_and_current_values(self):
        cases = [(DENIED, None), ('15 кВт отсутствуют; сейчас выделено 8 кВт', '8.00'),
                 ('Выделено 15 кВт, увеличение невозможно', '15.00'),
                 ('Мощность 15 кВт нет возможности увеличения', '15.00'),
                 ('Нет отдельного входа. Мощность 15 кВт', '15.00'),
                 ('Мощность 8 кВт, можно увеличить до 50', '8.00'),
                 ('Возможно подключение 50 кВт', None), ('Мощность 0 кВт', '0.00'),
                 ('Нет мощности 15 кВт', None), ('Мощность не выделена 15 кВт', None)]
        for text, value in cases:
            with self.subTest(text=text):
                result = extract(text)
                self.assertEqual(result['facts'].get('power_kw', {}).get('value'), value)
                if value is None:
                    self.assertTrue(any(note.get('reason') and note.get('quote') for note in result['notes']))
        result = extract('Мощность 8 кВт, можно увеличить до 50')
        self.assertTrue(result['facts']['power_upgrade']['boolean'])
        self.assertTrue(any(n.get('value') == '50.00' for n in result['notes']))

    def test_lower_bound_is_not_negation_or_an_exact_value(self):
        result = extract('Мощность не менее 15 кВт')
        self.assertTrue(result['facts']['power_kw']['conflicting'])
        self.assertTrue(any(n.get('minimum') == '15.00' for n in result['notes']))
        self.assertFalse(any(n.get('exclusion') == 'negated' for n in result['notes']))

    def test_payment_binding_order_punctuation_and_units(self):
        variants = [BILLS, 'Эксплуатационные расходы 2 300 рублей в месяц и коммунальные платежи 4 200 рублей в месяц',
                    'Коммунальные 4 200 ₽/мес., эксплуатационные 2 300 ₽/мес.',
                    'Коммунальные 4 200 ₽/мес.\nЭксплуатационные 2 300 ₽/мес.',
                    'Коммунальные 4,2 тыс. руб./мес.; эксплуатационные 2,3 тыс. р./мес.']
        for text in variants:
            with self.subTest(text=text):
                result = extract(text)['card']
                self.assertEqual(result['utilities']['value'], '4200.00')
                self.assertEqual(result['operating']['value'], '2300.00')
                self.assertEqual(result['utilities']['currency'], 'RUB')
                self.assertEqual(result['operating']['period'], 'month')

    def test_rent_deposit_months_and_commission(self):
        for text in ('Аренда 67 000 ₽ в месяц, залог 134 000 ₽', 'Обеспечительный платёж 134 000 ₽. Аренда 67 000 ₽/мес.'):
            card = extract(text)['card']
            self.assertEqual(card['rent']['value'], '67000.00')
            self.assertEqual(card['deposit']['value'], '134000.00')
            self.assertEqual(card['deposit']['period'], 'once')
        card = extract('Аренда 52 000 ₽, залог — две месячные ставки')['card']
        self.assertEqual(card['rent']['value'], '52000.00')
        self.assertEqual(card['deposit_months']['value'], '2.00')
        self.assertEqual(extract('Без комиссии')['card']['commission']['value'], '0.00')
        self.assertIsNone(extract('Комиссия не указана')['card']['commission']['value'])

    def test_shared_payment_keeps_total_and_does_not_duplicate(self):
        result = extract('Коммунальные и эксплуатационные расходы 6 500 рублей в месяц')
        self.assertIsNone(result['card']['utilities']['value'])
        self.assertIsNone(result['card']['operating']['value'])
        self.assertEqual(result['notes'][0]['value'], '6500.00')
        self.assertEqual(result['notes'][0]['kind'], 'service_bundle')

    def test_no_binding_of_rent_to_services_or_square_meter_rates(self):
        card=extract('Стоимость аренды: 60 000 рублей в месяц, коммунальные услуги оплачиваются отдельно')['card']
        self.assertEqual(card['rent']['value'],'60000.00')
        self.assertIsNone(card['utilities']['value'])
        self.assertIsNone(extract('Цена: 60 000 руб. + коммуналка по счетчикам')['card'].get('utilities',{}).get('value'))
        card=extract('Коммунальные и эксплуатационные услуги не входят в арендную плату и оплачиваются отдельно')['card']
        self.assertIsNone(card['utilities']['value']);self.assertIsNone(card['operating']['value'])
        self.assertIsNone(extract('Коммунальные платежи 245 руб./м² в месяц')['card']['utilities']['value'])
        self.assertEqual(extract('Аренда 2.300,0 руб./м² в месяц')['card']['rate']['value'],'2300.00')
        self.assertIsNone(extract('Ставка 2.400,0,0 руб/м2')['card'].get('rate',{}).get('value'))
        self.assertEqual(extract('850 р. (все коммунальные платежи включены в стоимость аренды)')['card']['utilities']['value'],'0.00')
        self.assertEqual(extract('Аренда 1.000.000 рублей в месяц')['card']['rent']['value'],'1000000.00')
        self.assertEqual(extract('Аренда 1 000.000 рублей в месяц')['card']['rent']['value'],'1000000.00')

    def test_denied_structured_value_retains_both_sources_as_conflict(self):
        item = preview_item({'power_kw': 15, 'description': DENIED})
        self.assertTrue(item['facts']['power_kw']['conflicting'])
        self.assertEqual(item['structured_facts']['power_kw']['value'], '15.00')
        self.assertIsNone(item['power'])
        self.assertEqual(preview_item({'power_kw': 8, 'description': DENIED})['power'], '8.00')


class ImportPaymentSafety(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('fictional-v6')
        self.agency = Agency.objects.create(name='Вымышленная проверка извлечения v6')
        Membership.objects.create(user=self.user, agency=self.agency, role='manager')
        self.req = ClientRequest.objects.create(owner=self.user, agency=self.agency, title='Учебный профиль 8 кВт',
            city='Новосибирск', districts=[], budget=80000, business_format='other.individual')
        self.power = Requirement.objects.create(request=self.req, characteristic=Characteristic.objects.get(code='power_kw'),
            name='Электрическая мощность', minimum=8, operator='gte', unit='кВт', priority='required')
        Requirement.objects.create(request=self.req, characteristic=Characteristic.objects.get(code='area_sqm'),
            name='Площадь', minimum=40, maximum=100, operator='range', unit='м²', priority='required')
        self.client.force_login(self.user)

    def item(self, description, source_id='v6-1'):
        return preview_item({'source':'avito', 'source_id':source_id, 'url':'https://avito.ru/'+source_id,
            'address':'Вымышленная улица, 1', 'locality':'Новосибирск', 'district':'Центральный',
            'commercial_types':['free_purpose'], 'area_total':60, 'floor':1,
            'price':60000, 'price_period':'в месяц', 'tax_form':'НДС включён', 'description':description})

    def imported(self, description):
        item = self.item(description)
        row = import_listings(self.agency.pk, self.user, [item])[0]
        p = row['premises'];p.other_monthly=0;p.save(update_fields=['other_monthly'])
        RequestPremises.objects.get_or_create(request=self.req, premises=p)
        return item, row['publication'], p

    def test_inclusive_charge_across_selection_comparison_and_pdf(self):
        item, pub, p = self.imported("Мощность 15 кВт. Коммунальные и эксплуатация вместе 6 500 ₽. Залог 120 000 рублей.")
        self.assertEqual(p.bundle_sources[0]["publication"], pub.pk)
        costs = economics(p, self.req)
        self.assertEqual(Decimal(costs["monthly_total"]), 66500)
        self.assertEqual(Decimal(costs["rental_payment"]), 180000)
        self.assertTrue(costs["complete"])
        self.assertEqual(rank_premises(self.req)[0][0]["outcome"]["group"], "recommended")
        evaluate(p, self.user, self.req)
        report = issue_report(self.req, [p], "", self.user, uuid4())
        text = " ".join(page.extract_text() for page in PdfReader(BytesIO(bytes(report.pdf))).pages)
        self.assertIn("66 500", text)
        self.assertIn("6 500", text)
        for name, pk in [("catalog_premises", p.pk), ("objects", self.req.pk), ("compare", self.req.pk)]:
            view = self.client.get(reverse(name, args=[pk]))
            self.assertTrue("66 500" in view.content.decode(), name)
        p.operating, p.utilities = Decimal(2300), Decimal(4200)
        self.assertEqual(Decimal(economics(p)["monthly_total"]), 66500)
        p.utilities = Decimal(1000)
        self.assertFalse(economics(p)["complete"])
        p.bundle_sources.append({**p.bundle_sources[0], "value":"8800"})
        self.assertEqual(Decimal(economics(p)["monthly_total"]), 60000)

    def test_import_denial_never_passes_requirement_or_gets_full_score(self):
        item, pub, p = self.imported(DENIED+'. '+BILLS)
        self.assertEqual(check_requirement(self.power, p)['status'], 'clarify')
        self.assertFalse(p.observations.filter(characteristic__code='power_kw', superseded=False).exists())
        cards, _ = rank_premises(self.req)
        self.assertEqual(cards[0]['outcome']['group'], 'clarify')
        self.assertIsNone(cards[0]['score'])
        self.assertContains(self.client.get(reverse('catalog_premises', args=[p.pk])), 'Значение отрицается')
        self.assertEqual(self.client.get(reverse('compare', args=[self.req.pk])).status_code, 200)

    def test_full_path_distinct_bills_monthly_total_pdf_and_idempotency(self):
        item, pub, p = self.imported('Мощность 15 кВт. '+BILLS+'. Залог 120 000 рублей.')
        self.assertEqual((p.utilities, p.operating), (Decimal(4200), Decimal(2300)))
        self.assertEqual(Decimal(economics(p, self.req)['monthly_total']), Decimal(66500))
        self.assertEqual(check_requirement(self.power, p)['status'], 'pass')
        self.assertEqual(rank_premises(self.req)[0][0]['score'],100)
        before = p.observations.count()
        import_listings(self.agency.pk, self.user, [deepcopy(item)])
        self.assertEqual(p.observations.count(), before)
        p.refresh_from_db();self.assertEqual(p.deposit, Decimal(120000))
        evaluate(p, self.user, self.req)
        report = issue_report(self.req, [p], '', self.user, uuid4())
        text = '\n'.join(page.extract_text() for page in PdfReader(BytesIO(bytes(report.pdf))).pages)
        self.assertIn('66 500', text)
        self.assertIn('120 000', text)
        for name, args in [('catalog_premises',[p.pk]), ('objects',[self.req.pk]), ('compare',[self.req.pk])]:
            self.assertEqual(self.client.get(reverse(name, args=args)).status_code, 200)

    def test_reparse_corrects_known_automatic_values_preserves_manual_pdf_and_versions(self):
        item, pub, p = self.imported(DENIED+'. '+BILLS)
        snapshot = deepcopy(pub.snapshot)
        snapshot['facts']['power_kw']={'value':'15.00','locator':'Описание объявления',
            'extraction':{'version':'5','fragments':[DENIED]}}
        snapshot['description_analysis']['version']='5'
        snapshot['description_analysis']['card']['operating']['value']='4200.00'
        snapshot['operating']='4200.00';pub.snapshot=snapshot;pub.save(update_fields=['snapshot'])
        p.operating=4200;p.listing.projected['operating']='4200.00';p.listing.save();p.save()
        Observation.objects.create(premises=p, characteristic=self.power.characteristic, name='Мощность', unit='кВт',
            value=15, source_type='listing', source_url=item['url'], locator='Описание объявления',
            author=self.user, observed_on=timezone.localdate(), provenance={'publication_id':pub.pk,'version':'5'})
        manual=Observation.objects.create(premises=p, characteristic=Characteristic.objects.get(code='ceiling_height_m'),
            name='Высота', unit='м', value=3, source_type='manual', source='Сотрудник', status='confirmed',
            confirmation='Ручная проверка', author=self.user, observed_on=timezone.localdate())
        evaluate(p,self.user,self.req);report=issue_report(self.req,[p],'',self.user,uuid4());binary=bytes(report.pdf)
        version=p.version;checked=pub.checked_at;source_version=pub.version
        call_command('reparse_listing_descriptions', dry_run=True, publication=pub.pk, stdout=StringIO())
        p.refresh_from_db();self.assertEqual(p.version,version)
        call_command('reparse_listing_descriptions', apply=True, publication=pub.pk, stdout=StringIO())
        p.refresh_from_db();pub.refresh_from_db();manual.refresh_from_db();report.refresh_from_db()
        self.assertEqual(p.operating, Decimal(2300));self.assertGreater(p.version,version)
        self.assertEqual(check_requirement(self.power,p)['status'],'clarify')
        self.assertFalse(manual.superseded);self.assertEqual(bytes(report.pdf),binary)
        self.assertEqual((pub.version,pub.checked_at),(source_version,checked))
        version=p.version;count=p.observations.count()
        call_command('reparse_listing_descriptions', apply=True, publication=pub.pk, stdout=StringIO())
        p.refresh_from_db();self.assertEqual((p.version,p.observations.count()),(version,count))

    def test_recorded_v5_full_score_is_removed_after_corrected_import(self):
        legacy=self.item(DENIED+'. '+BILLS)
        legacy['facts']['power_kw']={'value':'15.00','locator':'Описание объявления',
            'extraction':{'version':'5','fragments':['Мощности 15 кВт нет']}}
        legacy['description_analysis']['version']='5';legacy['description_analysis']['notes']=[]
        legacy['description_analysis']['card']['operating']['value']='4200.00'
        legacy['operating']='4200.00'
        p=import_listings(self.agency.pk,self.user,[legacy])[0]['premises']
        p.other_monthly=0;p.save(update_fields=['other_monthly'])
        RequestPremises.objects.create(request=self.req,premises=p)
        self.assertEqual(rank_premises(self.req)[0][0]['score'],100)
        self.assertEqual(Decimal(economics(p,self.req)['monthly_total']),Decimal(68400))
        import_listings(self.agency.pk,self.user,[self.item(DENIED+'. '+BILLS)])
        p.refresh_from_db()
        self.assertIsNone(rank_premises(self.req)[0][0]['score'])
        self.assertEqual(check_requirement(self.power,p)['status'],'clarify')
        self.assertEqual(Decimal(economics(p,self.req)['monthly_total']),Decimal(66500))

    def test_offline_non_geographic_reparse_does_not_rescan_global_location(self):
        item,pub,p=self.imported(DENIED+'. '+BILLS)
        with patch('leasefit.location.refresh_location',side_effect=AssertionError('unrelated catalog scan')):
            call_command('reparse_listing_descriptions',apply=True,publication=pub.pk,stdout=StringIO())
        self.assertEqual(check_requirement(self.power,p)['status'],'clarify')

    def test_missing_description_does_not_erase_structured_commercial(self):
        item=self.item('Аренда 70 000 рублей в месяц')
        refreshed=analyze(item)
        self.assertEqual(refreshed['rent'],'60000.00')
        self.assertEqual(refreshed['description_analysis']['card']['rent']['value'],'70000.00')
