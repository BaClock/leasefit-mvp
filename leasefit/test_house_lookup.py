from unittest.mock import patch
from django.test import TestCase
from django.contrib.auth.models import User
from .models import Agency, Premises, HousePoint, AddressLookup, Membership
from .house_lookup import process
from .location import refresh_location
from .location_address import key_string, address_key
from .listing_catalog import import_listings
from .metrapi import preview_item


class AddressTests(TestCase):
    def setUp(self):
        self.agency=Agency.objects.create(name="Тест домов")
        self.user=User.objects.create_user("test-house")
        Membership.objects.create(user=self.user,agency=self.agency,role="manager")
        for num,lat,lon in [(18,55.021754,82.9233864),(153,55.0571427,82.9118354)]:
            HousePoint.objects.create(key=self.key(num), osm=f"way/{num}",latitude=lat,longitude=lon,dataset="fixture")

    def key(self, n):
        return key_string(address_key("Новосибирск",f"Красный проспект, {n}"))

    def manual(self, n):
        p=Premises.objects.create(agency=self.agency,city="Новосибирск",label=f"Красный проспект, {n}")
        refresh_location(p)
        return p

    def test_house_and_reuse(self):
        for num, district in [(18,"Центральный"),(153,"Заельцовский")]:
            p=self.manual(num)
            self.assertIsNone(p.latitude)
            self.assertEqual(process(p.pk),"done")
            p.refresh_from_db()
            self.assertEqual(p.district,district)
            self.assertFalse(p.location_confirmed)
            self.assertEqual(p.location_result["coordinate_source"],"osm")
            with patch("leasefit.house_lookup.lookup", side_effect=AssertionError):
                self.assertFalse(refresh_location(p))
                self.assertEqual(process(p.pk),"skipped")
            p.label = "Красный проспект, 18/2"
            p.save()
            refresh_location(p)
            process(p.pk)
            p.refresh_from_db()
            self.assertIsNone(p.latitude)
            self.assertFalse(p.location_result["district"]["trusted"])

    def test_stale_manual_and_ambiguous(self):
        p=self.manual(18)
        Premises.objects.filter(pk=p.pk).update(label="Красный проспект, 153")
        self.assertEqual(process(p.pk),"stale")
        p=self.manual(18)
        p.location_confirmed=True
        p.district="Советский"
        p.save()
        self.assertEqual(process(p.pk),"stale")
        HousePoint.objects.create(key=self.key(153), osm="node/19",latitude=55,longitude=83,dataset="test")
        p=self.manual(153)
        process(p.pk)
        p.refresh_from_db()
        self.assertEqual(p.location_result["status"],"ambiguous")
        self.assertFalse(p.location_result["district"]["trusted"])
        self.assertIsNone(p.latitude)

    def test_no_guess_for_variants_and_incomplete_address(self):
        for n in ("30","30А","30/1","30 корпус 1","30 строение 1","30 литера А"):
            p=self.manual(n)
            process(p.pk)
            p.refresh_from_db()
            self.assertIsNone(p.latitude)
        self.assertFalse(AddressLookup.objects.filter(premises=self.manual("")).exists())

    def test_refresh_index_without_fake_revision(self):
        from django.core.management import call_command
        from io import StringIO

        p = self.manual(18)
        process(p.pk)
        p.refresh_from_db()
        expected = (p.version, p.latitude, p.district)
        HousePoint.objects.update(dataset="new")
        call_command("process_houses", backfill=True, stdout=StringIO())
        p.refresh_from_db()
        self.assertEqual((p.version, p.latitude, p.district), expected)
        self.assertEqual(p.location_result["house_lookup"]["dataset"], "new")

    def test_missing_coordinates_import(self):
        item=preview_item(dict(source="avito",source_id="house1",url="https://avito.ru/house1",
                               locality="Новосибирск",address="Красный проспект, 153",area_total=40))
        p=import_listings(self.agency.pk,self.user,[item])[0]["premises"]
        self.assertEqual(process(p.pk),"done")
        p.refresh_from_db()
        self.assertEqual(p.district,"Заельцовский")
        self.assertFalse(p.location_confirmed)
