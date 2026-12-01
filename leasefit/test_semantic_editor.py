from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from .models import Agency, Membership, SemanticAnnotation, SemanticSample
from .semantic.forms import initial_fact
from .semantic.model_client import example
from .semantic.schema import validate


@override_settings(SEMANTIC_ENABLED=True)
class AnnotationEditorTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('annotation-staff', is_staff=True)
        self.agency = Agency.objects.create(name='Annotation lab')
        Membership.objects.create(user=self.user, agency=self.agency, role='manager')
        self.client.force_login(self.user)
        self.sample = SemanticSample.objects.create(key='e' * 64, group='d' * 64, split='train',
            text='Площадь 624 кв. м. Мощность 40 кВт. Потолки от 3 до 4 м. Санузел. '
                'Коммунальные и эксплуатационные вместе 6 000 ₽/мес. Возможно увеличение до 80 кВт.')
        self.url = reverse('semantic_sample', args=[self.sample.pk])

    def payload(self, *facts, version=0, **extra):
        result = {'editor': 'fields', 'version': str(version), 'confirm': 'yes',
            'facts-TOTAL_FORMS': str(len(facts)), 'facts-INITIAL_FORMS': '0',
            'facts-MIN_NUM_FORMS': '0', 'facts-MAX_NUM_FORMS': '100'}
        for i, fact in enumerate(facts):
            result.update({f'facts-{i}-{key}': '' if value is None else value for key, value in initial_fact(fact).items()})
        return {**result, **extra}

    def test_editor_displays_fields_without_json_and_does_not_promote_drafts(self):
        from .description_analysis import extract
        self.sample.draft = extract('Мощность 40 кВт')
        self.sample.save()
        response = self.client.get(self.url)
        self.assertContains(response, 'Добавить характеристику')
        self.assertContains(response, 'Цитата из описания')
        self.assertContains(response, 'Электрическая мощность: 40.00 кВт')
        self.assertNotContains(response, 'Разметка JSON')
        self.assertNotContains(response, 'name="gold"')
        self.assertEqual(list(response.context['formset'].initial), [])
        self.sample.refresh_from_db()
        self.assertIsNone(self.sample.reviewed_at)

    def test_save_numbers_boolean_ranges_future_and_grouped_payment_with_history(self):
        facts = [example('area_sqm', 624, 'кв. м', 'Площадь 624 кв. м'),
            example('power_kw', 40, 'кВт', 'Мощность 40 кВт'),
            example('restroom', True, '', 'Санузел'),
            example('ceiling_height_m', {'min': 3, 'max': 4, 'qualifier': 'range'}, 'м', 'Потолки от 3 до 4 м'),
            example('power_kw', 80, 'кВт', 'Возможно увеличение до 80 кВт', state='possible'),
            example('combined_payment', 6000, '₽', 'Коммунальные и эксплуатационные вместе 6 000 ₽/мес.',
                period='month', basis='total', services=['utilities', 'operating'])]
        response = self.client.post(self.url, self.payload(*facts))
        self.assertEqual(response.status_code, 302)
        self.sample.refresh_from_db()
        self.assertEqual(self.sample.gold, validate({'facts': facts}, self.sample.text))
        self.assertEqual(self.sample.label_version, 1)
        self.assertEqual(SemanticAnnotation.objects.get().gold, self.sample.gold)
        edit = self.client.get(self.url).context['formset']
        self.assertEqual(edit.initial[2]['value_bool'], 'yes')
        self.assertEqual(edit.initial[3]['minimum'], 3)
        self.assertEqual(edit.initial[5]['services'], ['utilities', 'operating'])

    def test_bad_quote_and_number_keep_entered_values_and_never_save(self):
        fact = example('power_kw', 50, 'кВт', 'Мощность 40 кВт')
        response = self.client.post(self.url, self.payload(fact))
        self.assertContains(response, 'Указанного числа нет в цитате')
        self.assertContains(response, 'value="50"')
        self.assertContains(response, 'Мощность 40 кВт')
        fact['quote'] = 'Мощность 50 кВт'
        response = self.client.post(self.url, self.payload(fact))
        self.assertContains(response, 'Цитата должна точно совпадать')
        self.sample.refresh_from_db()
        self.assertIsNone(self.sample.reviewed_at)
        self.assertFalse(SemanticAnnotation.objects.exists())

    def test_decimal_comma_and_spaces_are_parsed_without_changing_units(self):
        fact = example('power_kw', 40, 'кВт', 'Мощность 40 кВт')
        payload = self.payload(fact)
        payload['facts-0-value_text'] = '4 0,0'
        self.assertEqual(self.client.post(self.url, payload).status_code, 302)
        self.sample.refresh_from_db()
        self.assertEqual(self.sample.gold[0]['value'], 40)

    def test_empty_annotation_requires_explicit_no_facts_and_manual_confirmation(self):
        self.assertContains(self.client.post(self.url, self.payload()), 'Добавьте хотя бы одну характеристику')
        self.assertContains(self.client.post(self.url, self.payload(no_facts='yes', confirm='')), 'Подтвердите ручную проверку')
        self.sample.refresh_from_db()
        self.assertIsNone(self.sample.reviewed_at)
        self.assertEqual(self.client.post(self.url, self.payload(no_facts='yes')).status_code, 302)
        self.sample.refresh_from_db()
        self.assertEqual(self.sample.gold, [])
        self.assertEqual(self.sample.label_version, 1)

    def test_unused_extra_row_is_not_saved_as_unknown_fact(self):
        payload = self.payload(no_facts='yes')
        payload.update({'facts-TOTAL_FORMS': '1', 'facts-0-code': '', 'facts-0-value_mode': 'exact',
            'facts-0-scope': 'premises', 'facts-0-state': 'current', 'facts-0-period': 'unknown',
            'facts-0-basis': 'unknown', 'facts-0-value_text': '', 'facts-0-value_bool': '',
            'facts-0-unit': '', 'facts-0-quote': '', 'facts-0-minimum': '', 'facts-0-maximum': ''})
        self.assertEqual(self.client.post(self.url, payload).status_code, 302)
        self.sample.refresh_from_db()
        self.assertEqual(self.sample.gold, [])

    def test_delete_ignores_invalid_removed_fact_and_no_facts_cannot_contradict_rows(self):
        fact = example('power_kw', 40, 'кВт', 'Мощность 40 кВт')
        self.assertContains(self.client.post(self.url, self.payload(fact, no_facts='yes')), 'Уберите отметку')
        payload = self.payload(fact, fact)
        payload.update({'facts-1-value_text': 'not a number', 'facts-1-DELETE': 'on'})
        self.assertEqual(self.client.post(self.url, payload).status_code, 302)
        self.sample.refresh_from_db()
        self.assertEqual(len(self.sample.gold), 1)

    def test_version_conflict_does_not_overwrite_prior_review(self):
        fact = example('power_kw', 40, 'кВт', 'Мощность 40 кВт')
        self.client.post(self.url, self.payload(fact))
        self.assertContains(self.client.post(self.url, self.payload(no_facts='yes')), 'Разметка уже изменена')
        self.assertEqual(SemanticAnnotation.objects.count(), 1)

    def test_missing_management_form_and_nonstaff_cannot_save(self):
        self.assertContains(self.client.post(self.url, {'editor': 'fields', 'version': 0, 'confirm': 'yes'}), 'Исправьте отмеченные поля')
        self.user.is_staff = False
        self.user.save()
        self.assertEqual(self.client.post(self.url, self.payload(no_facts='yes')).status_code, 403)
        self.assertFalse(SemanticAnnotation.objects.exists())
