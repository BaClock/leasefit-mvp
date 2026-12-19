from django.test import SimpleTestCase
from .location_address import address_key


class LocalVariants(SimpleTestCase):
    def test_address_conventions(self):
        for short,full in (
            ("пр-кт Краcный","Красный проспект"),
            ("ш Гусинобродское","Гусинобродское шоссе"),
            ("Старое ш.","Старое шоссе"),
            ("пр-кт им. Карла Маркса","проспект Карла Маркса"),
            ("ул имени Дуси Ковальчук","улица Дуси Ковальчук"),
            ("Новосибирск г, Октябрьский, Большевистская ул","улица Большевистская"),
            ("Плехановский жилмассив, ул. Светлая","улица Светлая"),
            ("Центральный р-н, ул. Coветская","Советская улица"),
            ("ул Кopoлёва","улица Королева"),
            ("Тихий центр м-н, Вокзальная магистраль","магистраль Вокзальная"),
        ):
            for number,canonical in (("зд. 14/1A","14/1а"),("40 к37/2","40 корпус 37/2"),("11, с2","11 строение 2"),("4, корп 3, стр 5","4 корпус 3 строение 5")):
                with self.subTest(short=short,number=number):
                    key=address_key("Новосибирск",short+", "+number)
                    self.assertIsNotNone(key)
                    self.assertEqual(key,address_key("Новосибирск",full+", "+canonical))
                    self.assertNotEqual(key,address_key("Новосибирск",full+", 40"))

    def test_no_guessing(self):
        for text in ("Новосибирск", "Красный пр-кт", "Большевистская, 14", "Омск, ул. Советская, 10",
                     "ул. Кошурникова, с24", "ул. Ленина, 10, 11", "Тихий центр м-н, 12, 14"):
            with self.subTest(text=text):
                self.assertIsNone(address_key("Новосибирск",text))
