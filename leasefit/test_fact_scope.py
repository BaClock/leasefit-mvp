from django.test import SimpleTestCase
from .description_analysis import extract

FEATURES={
    "water_supply":"водоснабжение", "sewerage":"канализация",
    "ventilation":"вентиляция","separate_exhaust":"отдельная вытяжка",
    "heating":"отопление","parking":"парковка","wet_points":"мокрая точка",
    "separate_entrance":"отдельный вход","loading_access":"разгрузка",
    "truck_access":"подъезд грузового транспорта","display_windows":"витринные окна",
    "cold_storage":"холодильная камера", "restroom":"санузел",
    "first_line":"первая линия","storage_zone":"зона хранения",
    "accessible_entrance":"пандус","gas_supply":"газоснабжение",
    "service_entrance":"служебный вход","three_phase":"трехфазное питание",
    "air_conditioning":"кондиционер",
}


class FactScope(SimpleTestCase):
    def test_explicit_and_unavailable(self):
        for code,feature in FEATURES.items():
            for pattern,expected in [
                ("Есть {}",True), ("{}: да",True), ("В помещении есть {}",True),
                ("В сдаваемом блоке имеется {}",True), ("{} отсутствует",False),
                ("{}: нет",False), ("{} не предусмотрено",False),
                ("{} в соседнем помещении",None), ("Планируется {}",None),
                ("После переоборудования будет {}",None), ("В здании есть {}",None),
                ("На участке есть {}",None), ("Нужна {}",None),
            ]:
                text=pattern.format(feature)
                with self.subTest(code=code,text=text):
                    fact=extract(text)["facts"].get(code,{})
                    self.assertIs(fact.get("boolean"),expected,fact)
    def test_local_scope(self):
        for phrase in ("В соседнем блоке", "В соседнем здании", "На все здание","Для всего этажа",
                       "На участок","На весь комплекс","Для соседнего помещения","После переоборудования"):
            with self.subTest(phrase=phrase):
                self.assertNotIn("power_kw",extract(phrase+" выделено 200 кВт")["facts"])
        self.assertEqual(extract("Первый этаж пятиэтажного здания")["facts"]["floor"]["text"],"1")
        self.assertIs(extract("Вход общий, отдельного входа нет")["facts"]["separate_entrance"]["boolean"],False)
        for text,kind in (("Есть возможность провести воду","potential_water"),
                          ("Разгрузка возможна только ночью","restricted_unloading"),
                          ("Возможна установка вытяжки","potential_exhaust")):
            self.assertIn(kind,[x["kind"] for x in extract(text)["notes"]])
        self.assertIs(extract("Вывеска на фасаде разрешена")["facts"]["signage"]["boolean"],True)
        self.assertIs(extract("Размещение вывески запрещено")["facts"]["signage"]["boolean"],False)
