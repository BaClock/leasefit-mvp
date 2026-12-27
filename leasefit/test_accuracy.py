from decimal import Decimal
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from . import test_business_fit as fixtures, test_unified as forms
from .description_analysis import extract
from .models import Characteristic, Requirement
from .unified import sync_process_rules


class Evidence(SimpleTestCase):
    def test_scopes(self):
        for text in ("На каждый из трёх блоков по 15 кВт", "Каждому арендатору выделено 15 кВт"):
            with self.subTest(text=text):
                self.assertEqual(extract(text)["facts"].get("power_kw",{}).get("value"),"15.00")
        for text in ("Выделенная э/мощность - 30 кВт уже в процессе оформления",
                     "Мощность комплекса 50 кВт", "На всех арендаторов выделено 20 кВт"):
            with self.subTest(text=text):
                self.assertFalse(extract(text)["facts"].get("power_kw",{}).get("value"))
        info=extract("Здание оснащено:\n- водоснабжение и канализация")["facts"]
        self.assertNotIn("water_supply",info)
        self.assertNotIn("sewerage",info)

    def test_shared_or_each(self):
        for text in ("Мощность 50 кВт общая на все арендуемые помещения",
                     "Мощность общая для всех арендаторов 50 кВт",
                     "Для всего комплекса выделено 50 кВт"):
            with self.subTest(text=text):
                self.assertNotIn("power_kw",extract(text)["facts"])
        for text in ("На каждое из двух помещений выделено по 50 кВт",
                     "На каждый из двух блоков по 50 кВт"):
            with self.subTest(text=text):
                self.assertEqual(extract(text)["facts"]["power_kw"]["value"],"50.00")

    def test_unloading(self):
        self.assertEqual(extract("Разгрузка через вход со двора")["facts"]["unloading_methods"]["structured_value"],["yard"])
        for text in ("Пандус для грузов","Грузовой пандус","Ворота для разгрузки"):
            facts=extract(text)["facts"]
            self.assertTrue(facts["loading_access"]["boolean"])
            self.assertNotIn("accessible_entrance",facts)
        self.assertTrue(extract("Возможность подъезда грузового транспорта")["facts"]["truck_access"]["boolean"])

    def test_phrases(self):
        for text,code in [
            ("Две мокрые точки","wet_points"), ("Есть раковина с подключением","wet_points"),
            ("Вода заведена в помещение","water_supply"), ("Подведено водоснабжение","water_supply"),
            ("Своя вытяжка","separate_exhaust"), ("Вытяжная вентиляция","ventilation"),
            ("Удобная разгрузка с улицы","loading_access"), ("Дебаркадер","loading_access")]:
            with self.subTest(text=text):
                self.assertTrue(extract(text)["facts"].get(code,{}).get("boolean"))
        self.assertNotIn("separate_exhaust",extract("Вытяжная вентиляция")["facts"])
        self.assertNotIn("wet_points",extract("Санузел на этаже")["facts"])


class Processes(TestCase):
    setUp=forms.UnifiedTests.setUp
    payload=forms.UnifiedTests.payload

    def test_process_choices(self):
        from .business_fit import defaults
        self.req.business_format="pickup.standard"
        self.req.business_answers={"oversize":"yes"}
        self.assertTrue(all(defaults(self.req)[k] for k in ("truck","loading","storage")))
        from .operation_forms import structured_field
        self.assertNotIn("visitors",dict(structured_field("enum","visitor_entry",requirement=True).choices))

    def test_levels_roundtrip(self):
        data=self.payload(self.client.get(self.url))
        data.update(heating_priority="info",wet_points_priority="critical",action="save")
        response=self.client.post(self.url,data)
        self.assertEqual(response.status_code,302)
        self.req.refresh_from_db()
        for code,level,priority in [("heating","info","na"),("wet_points","critical","required")]:
            self.assertEqual(self.req.business_answers["levels"][code],level)
            self.assertEqual(self.req.requirements.get(characteristic__code=code).priority,priority)
            self.assertEqual(self.payload(self.client.get(self.url))[code+"_priority"],[level])

    def test_flow_and_direct_condition(self):
        self.req.business_format="office.internal"
        self.req.business_answers={"public_flow":"yes"}
        self.req.requirements.filter(characteristic__code="visitor_entry").update(origin="office.internal@1")
        sync_process_rules(self.req,set())
        rule=self.req.requirements.get(characteristic__code="visitor_entry")
        self.assertEqual((rule.priority,rule.structured_value,rule.origin),("required","open","process:public_flow"))
        rule.origin="client"
        rule.priority="desired"
        rule.save()
        sync_process_rules(self.req,set())
        rule.refresh_from_db()
        self.assertEqual(rule.priority,"desired")


class Shortlist(TestCase):
    setUp=fixtures.BusinessFitTests.setUp
    profile=fixtures.BusinessFitTests.profile
    candidate=fixtures.BusinessFitTests.candidate
    item=fixtures.BusinessFitTests.item
    assessment=fixtures.BusinessFitTests.assessment

    def test_access_levels(self):
        req=self.profile("pickup.standard")
        rule=Requirement.objects.create(request=req,characteristic=Characteristic.objects.get(code="visitor_entry"),
            priority="required",operator="eq",name="Приём",structured_value="any_visitor")
        for i,(text,any_access,free) in enumerate([
            ("Доступ посетителей без пропусков","recommended","recommended"),
            ("Вход клиентов через общий торговый зал","recommended","clarify"),
            ("Посетители допускаются по пропускам","recommended","excluded"),
            ("Вход только для сотрудников","excluded","excluded"),
            ("Отдельный вход","clarify","clarify"),
            ("Первая линия","clarify","clarify")]):
            p=self.candidate(str(150+i),price=60000,description="Выделено 25 кВт. "+text)
            for mode,group in [("any_visitor",any_access),("open",free)]:
                with self.subTest(text=text,mode=mode):
                    rule.structured_value=mode
                    rule.save()
                    r=self.assessment(req,p)
                    self.assertEqual(r["rating"]["group"],group)
                    self.assertEqual(bool(r["rating"]["prospect"]),group=="clarify")

    def test_potential_is_separate_from_current(self):
        req=self.profile("pickup.standard")
        req.requirements.update(minimum=40)
        for i,(phrase,group) in enumerate([
            ("Возможно подключение до 50 кВт","clarify"),
            ("Сейчас 15 кВт, возможно увеличение до 50 кВт","excluded")]):
            with self.subTest(phrase=phrase):
                p=self.candidate(str(870+i),price=60000,description=phrase)
                result=self.assessment(req,p)
                self.assertEqual(result["rating"]["group"],group)
                row=next(x for x in result["rows"] if x["code"]=="power_kw")
                self.assertIn("50 кВт",row["reason"])
                self.assertEqual(row["evidence_state"],"potential" if not i else "blocker")
                if i:
                    self.assertIn("25",row["reason"])

    def test_increment_is_not_total(self):
        req=self.profile("pickup.standard")
        req.requirements.update(minimum=40)
        p=self.candidate("881",price=60000,description="Мощность 20 кВт, возможно увеличить ещё на 10 кВт")
        row=next(r for r in self.assessment(req,p)["rows"] if r["code"]=="power_kw")
        self.assertEqual(len(row["potential"]),1)
        self.assertIn("30 кВт",row["potential"][0])

    def test_reports_keep_pending_outside_top(self):
        from io import BytesIO
        from uuid import uuid4
        from pypdf import PdfReader
        from .services import evaluate, issue_report
        from .models import RequestPremises
        req=self.profile("pickup.standard")
        p=self.candidate("933",price=60000,description="Отдельный вход")
        RequestPremises.objects.create(request=req,premises=p)
        evaluate(p,self.user,req)
        page=self.client.get(reverse("analysis",args=[req.pk]))
        self.assertFalse(page.context["top"])
        self.assertContains(page,"Перспективный вариант")
        for kind in ("client_short","broker_detailed"):
            with self.subTest(kind=kind):
                rep=issue_report(req,[p],"",self.user,uuid4(),report_type=kind)
                content=" ".join(page.extract_text() for page in PdfReader(BytesIO(bytes(rep.pdf))).pages)
                self.assertIn("перспективныйвариант","".join(content.lower().split()))

    def test_queue(self):
        req=self.profile("pickup.standard")
        for i in range(7):
            self.candidate(str(200+i),price=50000+i,description="Отдельный вход")
        self.candidate("300",price=110000,description="Отдельный вход")
        self.candidate("301",price=55000,description="Мощность 10 кВт. Мощность 2 кВт")
        for threshold in [1,1000]:
            with patch("leasefit.shortlist_index.MIN_CATALOG_SIZE",threshold):
                seen=set()
                for page,n in [(1,5),(2,2)]:
                    result=self.client.get(reverse("analysis",args=[req.pk]),{"prospects":page})
                    self.assertContains(result,"Перспективные помещения")
                    queue=result.context["recommendation_page"].prospects
                    self.assertEqual(len(queue),n)
                    self.assertEqual(result.context["recommendation_page"].other_clarify,1)
                    self.assertEqual(queue[0]["review_rank"],1 if page==1 else 6)
                    for item in queue:
                        self.assertIsNone(item["score"])
                        seen.add(item["p"].pk)
                    self.assertFalse(result.context["top"])
                self.assertEqual(len(seen),7)

    def test_event_and_month(self):
        req=self.profile("pickup.standard")
        req.budget=Decimal(60500)
        for i,(term,amount,group) in enumerate([
                ("Ежемесячная уборка снега 1000 ₽ за счёт арендатора",61000,"excluded"),
                ("Арендатор оплачивает уборку территории 18000 ₽ в год",61500,"excluded"),
                ("Уборка снега 1000 ₽ за одну уборку",60000,"provisional"),
                ("Уборка снега 1000 ₽ за выезд",60000,"provisional"),
                ("Уборка снега 1000 ₽ за уборку",60000,"provisional"),
                ("Арендатор оплачивает вывоз снега 1000 ₽ в месяц",61000,"excluded"),
                ("Интернет оплачивается отдельно",60000,"recommended")]):
            with self.subTest(term=term):
                p=self.candidate(str(401+i),price=60000,description="Выделено 20 кВт. КУ и эксплуатация включены. "+term)
                result=self.assessment(req,p)
                self.assertEqual(Decimal(result["economics"]["known_monthly"]),amount)
                self.assertEqual(result["rating"]["group"],group)
