from django.test import SimpleTestCase
from .models import Premises,PremisesListing
from .duplicates import features, compare_pair, scored


class PairMatrix(SimpleTestCase):
    def item(self,**kwargs):
        p=Premises(**dict(dict(area=70,floor="1",number="Б",area_scope="block",
                                 rent=60000,premises_type="office"),**kwargs))
        p.listing=PremisesListing(description="Светлый зал на первой линии, отдельный вход, две витрины, вентиляция, санузел и зона разгрузки.")
        return p

    def test_candidate_gates_and_soft_factors(self):
        for terms in ({},{"rent":None},{"rent":85000},{"rent":None,"rate":950},
                      {"premises_type":"warehouse"},{"premises_type":"other","rent":30000}):
            for attrs,expected in [
                ({},True), ({"area":71},True), ({"area":72},False),
                ({"number":"В"},False), ({"floor":"подвал"},False), ({"area_scope":"division_unknown"},False),
                ({"number":""},True), ({"floor":""},True), ({"floor":"","number":""},True),
                ({"area_scope":"whole"},True),
            ]:
                a=self.item()
                b=self.item(**terms,**attrs)
                with self.subTest(terms=terms,attrs=attrs):
                    info=compare_pair(a,b,features(a),features(b))
                    self.assertEqual(bool(info),expected)
                    if info:
                        self.assertLessEqual(info["score"],info["coverage"])
                        if attrs.get("floor") == "":
                            self.assertNotIn("этаж",info["weights"])
                        if b.rent is None and b.rate is None:
                            self.assertNotIn("стоимость",info["weights"])
                        one=scored(info,dict(available=1,matched=1))
                        self.assertLess(one["score"]-info["score"],20)

    def test_facade_only_and_distance(self):
        a,b=self.item(number=""),self.item(number="")
        self.assertIsNone(compare_pair(a,b,(set(),set()),(set(),set())))
        a.latitude=b.latitude=55
        a.longitude,b.longitude=82,83
        info=compare_pair(a,b,features(a),features(b))
        self.assertEqual(info["level"],"Существенное противоречие")
