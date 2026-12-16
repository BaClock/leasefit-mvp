from django.test import SimpleTestCase
from .location_address import address_key,key_string
from .house_lookup import combine


class AddressMatrix(SimpleTestCase):
    def test_house_identity(self):
        for kind,name,abbreviation in (
            ("улица","Речная","ул."),("проспект","Красный","пр-т"),
            ("переулок","Школьный","пер."),("площадь","Зелёная","пл."),
            ("микрорайон","Горский","мкр."),("бульвар","Северный","б-р"),
            ("шоссе","Северное","шоссе"),
        ):
            keys=set()
            for query,canonical in (
                ("д. 30","30"),("30А","30а"),("30/1","30/1"),
                ("дом 30, корпус 1","30к1"),("30, стр. 1","30 строение 1"),
                ("30 лит. А","30 литера А"),("30А/1","30а/1"),("30/1 корп. 2","30/1 корпус 2"),
            ):
                full=address_key("Новосибирск",f"{kind} {name}, {canonical}")
                with self.subTest(kind=kind,house=query):
                    self.assertIsNotNone(full)
                    self.assertEqual(full,address_key("Новосибирск",f"{name} {abbreviation}, {query}"))
                    self.assertEqual(full,address_key("Новосибирск",f"{abbreviation} {name} {query}"))
                    keys.add(key_string(full))
            self.assertEqual(len(keys),8)
        self.assertEqual(address_key("Новосибирск","30, ул. Pечнaя"),address_key("Новосибирск","Речная улица, 30"))
        self.assertIsNone(address_key("Новосибирск","Красный проспект"))

    def test_consensus_not_a_coordinate(self):
        base=dict(city={},district={"trusted":False},address={},coordinate_candidates=[])
        def check(lat,lon):
            return combine(base,dict(count=2,matches=[dict(lat=55.021754,lon=82.9233864),dict(lat=lat,lon=lon)]))
        result=check(55.02175,82.92339)
        self.assertEqual(result["district"]["value"],"Центральный")
        self.assertTrue(result["district"]["trusted"])
        self.assertNotIn("latitude",result)
        self.assertFalse(check(55.0571427,82.9118354)["district"]["trusted"])
        self.assertFalse(check(55,37)["district"]["trusted"])
