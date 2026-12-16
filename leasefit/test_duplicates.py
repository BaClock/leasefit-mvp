from django.test import TestCase
from django.urls import reverse
from . import test_business_fit as fixtures
from .duplicates import scan, decide_pair
from .models import DuplicatePair, RequestPremises, ListingPublication, Observation
from .listing_catalog import import_listings


class DuplicateTests(TestCase):
    setUp=fixtures.BusinessFitTests.setUp
    profile=fixtures.BusinessFitTests.profile
    candidate=fixtures.BusinessFitTests.candidate
    item=fixtures.BusinessFitTests.item

    def copies(self):
        self.req=self.profile("pickup.standard")
        self.info=dict(locality="Новосибирск",floor=1,area_total=63,commercial_types=["retail"],
                       description="Мощность 25 кВт. В центре квартала помещение с ремонтом и отдельным входом, витринами, парковкой и санузлом.")
        a=self.candidate("2888",price=50000,address="Тестовая ул, 5/2",group_id="g1",**self.info)
        b=self.candidate("10439",address="ул Тестовая, 5/2",group_id="g2",price=50000,**self.info)
        return a,b

    def test_review_undo_and_links(self):
        a,b=self.copies()
        for p in (a,b):
            RequestPremises.objects.create(premises=p,request=self.req)
        self.assertEqual(scan(self.agency)["added"],1)
        pair=DuplicatePair.objects.get()
        self.assertEqual(scan(self.agency)["added"],0)
        url=reverse("duplicate_review")
        self.assertContains(self.client.get(url),"Аренда")
        self.client.post(url,{"pair":pair.pk,"action":"merge","revision":"1"})
        self.assertContains(self.client.get(url,{"tab":"merge"}),"Отменить объединение")
        for p in (a,b):
            self.assertEqual(self.client.get(reverse("catalog_premises",args=[p.pk])).status_code,200)
        result=self.client.get(reverse("analysis",args=[self.req.pk]))
        self.assertEqual([x["p"].pk for x in result.context["top"]],[a.pk])
        self.assertEqual(len(result.context["cards"]),1)
        self.assertEqual(len(self.client.get(reverse("compare",args=[self.req.pk])).context["columns"]),1)
        self.assertEqual(RequestPremises.objects.count(),2)
        count=Observation.objects.count()
        import_listings(self.agency.pk,self.user,[self.item("10439",address="ул Тестовая, 5/2",group_id="g2",price=50000,**self.info)])
        self.assertEqual(Observation.objects.count(),count)
        self.assertEqual(ListingPublication.objects.count(),2)
        self.assertEqual(decide_pair(self.user.membership,pair.pk,"undo",2),"")
        self.assertEqual(len(self.client.get(reverse("analysis",args=[self.req.pk])).context["top"]),2)
        self.assertEqual(len(DuplicatePair.objects.get().history),2)

    def test_price_disagreement_and_active_sibling(self):
        from .services import economics
        a,b=self.copies()
        b.rent=65000
        b.save()
        scan(self.agency)
        pair=DuplicatePair.objects.get()
        self.assertFalse(decide_pair(self.user.membership,pair.pk,"merge",pair.revision))
        a.refresh_from_db()
        self.assertTrue(economics(a)["rent_conflict"])
        self.assertIsNone(economics(a)["base"])
        self.assertFalse(self.client.get(reverse("analysis",args=[self.req.pk])).context["top"])
        a.publications.update(active=False)
        top=self.client.get(reverse("analysis",args=[self.req.pk])).context["top"]
        self.assertEqual(len(top),1)
        self.assertEqual(float(top[0]["economics"]["base"]),65000)

    def test_neighbors_and_partial_blocks(self):
        a,b=self.copies()
        a.number="1"; b.number="2"
        a.save(); b.save()
        self.assertEqual(scan(self.agency)["found"],0)
        b.number=""; b.area_scope="division_unknown"; b.save()
        self.assertEqual(scan(self.agency)["found"],0)
        b.area_scope="block"; b.save()
        b.listing.description="Другой соседний офис"
        b.listing.save()
        self.assertEqual(scan(self.agency)["found"],0)

    def test_photos_never_merge_automatically(self):
        from .duplicate_photos import fingerprint
        from io import BytesIO
        from PIL import Image
        im=Image.new("L",(90,90))
        im.paste(255,(25,25,70,70))
        raw=BytesIO()
        im.save(raw,"PNG")
        self.assertIsNotNone(fingerprint(raw.getvalue()))
        self.copies()
        scan(self.agency)
        pair=DuplicatePair.objects.get()
        from unittest.mock import patch
        with patch("leasefit.duplicate_photos.photo_urls",return_value=["https://example.test/a"]), patch("leasefit.duplicate_photos.fetch",return_value=42):
            response=self.client.post(reverse("duplicate_review"),{"action":"photos","pair":pair.pk},follow=True)
            self.assertContains(response,"Общий фасад")
        pair.refresh_from_db()
        self.assertEqual(pair.status,"pending")

    def test_review_decisions_persist(self):
        self.copies()
        scan(self.agency)
        pair=DuplicatePair.objects.get()
        for rev,status in enumerate(("later","different"),1):
            self.assertFalse(decide_pair(self.user.membership,pair.pk,status,rev))
            scan(self.agency)
            self.assertEqual(DuplicatePair.objects.get().status,status)
        self.user.membership.role="realtor"
        self.user.membership.save()
        self.assertEqual(self.client.get(reverse("duplicate_review")).status_code,403)
