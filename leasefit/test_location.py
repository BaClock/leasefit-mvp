from datetime import timedelta
from decimal import Decimal
from io import StringIO
import json
from pathlib import Path
from unittest.mock import patch
from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase, SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from shapely.affinity import affine_transform
from .location_address import address_key
from .location_geometry import boundaries, locate
from .location import LocationContext, decide, refresh_location, geography_result, location_state
from .location_jobs import plan_job, run_job_batch
from .models import Agency, Premises, ListingPublication, LocationAddressCache, LocationDecision, ClientRequest, Membership

LAT, LON = Decimal('54.9733810'), Decimal('82.9224260')


class GeometryTests(SimpleTestCase):
    def test_ten_valid_districts_and_city_partition(self):
        manifest, polygons, city, _ = boundaries()
        self.assertEqual(len(polygons),10)
        self.assertTrue(all(g.is_valid for g in polygons.values()))
        self.assertEqual(manifest['license'],'ODbL-1.0')

    def test_prigorodnaya_30_and_bad_coordinates(self):
        self.assertEqual(locate('Новосибирск',LAT,LON)['district'],'Кировский')
        for lat,lon in ((None,None),(91,82),(55,181),('nan',82)):
            self.assertEqual(locate('Новосибирск',lat,lon)['status'],'unknown')
        self.assertIn('перепутаны',locate('Новосибирск',LON,LAT)['reason'])
        self.assertEqual(locate('Новосибирск',55,37)['status'],'conflict')
        self.assertEqual(locate('Омск',55,73)['status'],'unknown')

    def test_shared_boundary_and_accuracy_buffer(self):
        _,polygons,_,transform=boundaries()
        shared=polygons['Кировский'].boundary.intersection(polygons['Ленинский'].boundary)
        point=shared.interpolate(.5,normalized=True)
        sx,_,_,sy,tx,ty=transform
        lon,lat=(point.x-tx)/sx,(point.y-ty)/sy
        self.assertEqual(locate('Новосибирск',lat,lon)['status'],'ambiguous')
        # A large accuracy radius crosses a boundary even for this valid house.
        self.assertEqual(locate('Новосибирск',LAT,LON,accuracy=2000)['status'],'ambiguous')

    def test_full_address_variants_and_city_separation(self):
        base=address_key('Новосибирск','Новосибирск, ул. Пригородная, д. 30')
        self.assertIsNotNone(base)
        self.assertEqual(base,address_key('г. Новосибирск','Пригородная улица, 30'))
        self.assertEqual(base,address_key('Новосибирск','ул.Пригородная,30'))
        variants=['30А','30/1','30 корпус 1','30 строение 1','30 литера А']
        keys=[address_key('Новосибирск','улица Пригородная, '+h) for h in variants]
        self.assertTrue(all(keys))
        self.assertEqual(len({str(x) for x in [base,*keys]}),6)
        self.assertNotEqual(base,address_key('Омск','улица Пригородная, 30'))
        self.assertIsNone(address_key('Новосибирск','улица Пригородная'))
        self.assertIsNone(address_key('Новосибирск','Омск, улица Пригородная, 30'))
        self.assertEqual(base,address_key('Новосибирск','улица Пригородная, 30',street='Пригородная',house='30'))
        self.assertEqual(address_key('Новосибирск','микрорайон Академгородок, Российская улица, 8'),address_key('Новосибирск','Нижняя зона Академгородка м-н, Российская улица, 8'))

    def test_control_houses_and_all_ten_polygon_interiors(self):
        fixtures=json.loads((Path(__file__).parent/'data/geography/novosibirsk/control_addresses.json').read_text(encoding='utf-8'))
        self.assertEqual(len(fixtures),4)
        self.assertEqual(len({f['expected'] for f in fixtures if 'Красный' in f['address']}),3)
        for f in fixtures:
            self.assertEqual(locate('Новосибирск',f['latitude'],f['longitude'])['district'],f['expected'])
        _,polygons,_,transform=boundaries()
        sx,_,_,sy,tx,ty=transform
        for district,poly in polygons.items():
            point=poly.representative_point()
            self.assertEqual(locate('Новосибирск',(point.y-ty)/sy,(point.x-tx)/sx,accuracy=0,guard=0)['district'],district)


class LocationTests(TestCase):
    def setUp(self):
        self.agency=Agency.objects.create(name='Location agency')
        self.user=User.objects.create_user('geo-manager')
        Membership.objects.create(user=self.user,agency=self.agency,role='manager')
        self.client.force_login(self.user)

    def card(self,**changes):
        return Premises.objects.create(agency=self.agency,label='Новосибирск, улица Пригородная, 30',city='Новосибирск',**changes)

    def publication(self,p,**changes):
        details=changes.pop('details',{'lat':str(LAT),'lon':str(LON)})
        return ListingPublication.objects.create(agency=self.agency,premises=p,source='avito',source_id=str(p.pk),active=True,
            snapshot={'city':'Новосибирск','address':p.label,'details':details,'state':'active',**changes})

    def test_automatic_coordinates_dont_set_manual_flag_and_are_idempotent(self):
        p=self.card(); self.publication(p)
        self.assertTrue(refresh_location(p))
        self.assertEqual(p.district,'Кировский')
        self.assertFalse(p.location_confirmed)
        version=p.version
        p=Premises.objects.get(pk=p.pk)
        self.assertFalse(refresh_location(p))
        self.assertEqual(p.version,version)
        self.assertEqual(p.location_history.count(),1)
        self.assertFalse(LocationAddressCache.objects.exists())

    def test_no_coordinates_uses_checked_full_address_only(self):
        for fixture in json.loads((Path(__file__).parent/'data/geography/novosibirsk/control_addresses.json').read_text(encoding='utf-8')):
            obj=self.card()
            obj.label=fixture["address"]
            obj.save()
            from .models import HousePoint
            from .house_lookup import process
            from .location_address import address_key, key_string
            HousePoint.objects.create(key=key_string(address_key(obj.city,obj.label)),osm=f"way/{obj.pk}",
                                      latitude=fixture["latitude"],longitude=fixture["longitude"],dataset="fixture")
            refresh_location(obj)
            process(obj.pk)
            obj.refresh_from_db()
            self.assertTrue(obj.location_result["district"]["trusted"])
            self.assertEqual(obj.district,fixture["expected"])
        p=self.card(); result=decide(p)
        self.assertEqual(result['method'],'address_cache')
        self.assertEqual(result['district']['value'],'Кировский')
        for address in ('улица Пригородная, 30А','улица Пригородная, 30/1','улица Пригородная, 30 корпус 1','улица Пригородная'):
            p.label=address
            self.assertFalse(decide(p)['district']['trusted'])

    def test_advertised_district_and_address_conflicts_preserved(self):
        p=self.card(); self.publication(p,district='Ленинский')
        result=decide(p)
        self.assertEqual(result['status'],'conflict')
        self.assertEqual(result['computed_district'],'Кировский')
        self.assertIn('Ленинский',result['advertised_districts'])
        self.assertFalse(result['district']['trusted'])

    def test_manual_priority_and_cache_invalidated_after_edit(self):
        p=self.card(district='Ленинский',location_confirmed=True); self.publication(p)
        refresh_location(p)
        self.assertEqual(p.district,'Ленинский')
        self.assertTrue(p.location_result['district']['trusted'])
        self.assertTrue(LocationAddressCache.objects.filter(active=True).exists())
        p.label='улица Пригородная, 31'; p.save(); refresh_location(p)
        self.assertEqual(LocationAddressCache.objects.filter(active=True).count(),1)
        p.location_confirmed=False; p.save();refresh_location(p)
        self.assertFalse(LocationAddressCache.objects.filter(active=True).exists())

    def test_approximate_center_repeated_and_conflicting_points(self):
        p=self.card(coordinate_quality='approximate'); self.publication(p)
        self.assertEqual(decide(p)['status'],'ambiguous')
        p.coordinate_quality='unknown';p.save()
        pub=p.publications.get();pub.snapshot['details']={'lat':'55.03045','lon':'82.92017'};pub.save()
        self.assertEqual(decide(p)['status'],'ambiguous')
        pub.snapshot['details']={'lat':str(LAT),'lon':str(LON)};pub.save()
        for i in range(5):
            other=Premises.objects.create(agency=self.agency,label=f'улица Мира, {i+1}',city='Новосибирск')
            self.publication(other)
        self.assertIn('множества',decide(p)['reason'])

    def test_multiple_publications_of_one_card_count_as_one_address(self):
        p=self.card();self.publication(p)
        for i in range(6):
            ListingPublication.objects.create(agency=self.agency,premises=p,source='cian',source_id=str(i),active=True,
                snapshot={'city':p.city,'address':'микрорайон Тестовый, '+p.label,'details':{'lat':str(LAT),'lon':str(LON)}})
        ctx=LocationContext()
        self.assertTrue(all(len(values)==1 for values in ctx.duplicates.values()))

    def test_batch_and_single_card_use_identical_duplicate_and_cache_context(self):
        objects=[]
        for i in range(6):
            p=Premises.objects.create(agency=self.agency,label=f'Рабочая метка {i}',city='Новосибирск')
            self.publication(p,address='Адрес в описании',details={'lat':str(LAT),'lon':str(LON),'street':'Пригородная улица','house_number':'30'})
            objects.append(p)
        batch=LocationContext(objects)
        single=LocationContext()
        self.assertEqual(batch.duplicates,single.duplicates)
        for p in objects:
            self.assertEqual(decide(p,batch),decide(p,single))
            self.assertEqual(decide(p,batch)['status'],'defined')

    def test_any_district_checks_city_without_requiring_known_district(self):
        p=self.card();p.label='Неизвестный адрес';p.commercial_source_type='listing';p.save()
        refresh_location(p)
        req=ClientRequest(city='Новосибирск',districts=[],geography='')
        self.assertEqual(geography_result(req,p)[0],'pass')
        req.districts=['Кировский']
        self.assertEqual(geography_result(req,p)[0],'clarify')
        req.city='Омск'
        self.assertEqual(geography_result(req,p)[0],'blocker')

    def test_dry_run_resume_cas_and_history(self):
        p=self.card();self.publication(p)
        preview=plan_job(premises=[p.pk])
        p.refresh_from_db();self.assertEqual(p.district,'')
        p.label='улица Мира, 2';p.version+=1;p.save()
        call_command('resolve_districts',resume=str(preview.pk),apply=True,stdout=StringIO())
        self.assertEqual(preview.items.get().status,'stale')
        p.refresh_from_db();self.assertEqual(p.district,'')
        fresh=plan_job(premises=[p.pk],apply=True)
        run_job_batch(fresh.pk)
        self.assertEqual(fresh.items.get().status,'changed')
        fresh.refresh_from_db();self.assertEqual(fresh.status,'complete')
        version=Premises.objects.get(pk=p.pk).version
        second=plan_job(premises=[p.pk],apply=True);run_job_batch(second.pk)
        self.assertEqual(second.items.get().status,'unchanged')
        self.assertEqual(Premises.objects.get(pk=p.pk).version,version)

    @override_settings(METRAPI_API_KEY='')
    @patch('leasefit.management.commands.refresh_metrapi_listings.find_rental',side_effect=AssertionError('Network forbidden'))
    def test_offline_worker_without_api_key(self,api):
        p=self.card();job=plan_job(premises=[p.pk],apply=True)
        call_command('refresh_metrapi_listings',once=True,stdout=StringIO())
        job.refresh_from_db();self.assertEqual(job.status,'complete')
        api.assert_not_called()

    def test_catalog_filter_and_property_show_canonical_location(self):
        p=self.card();self.publication(p);refresh_location(p)
        page=self.client.get(reverse('catalog_premises',args=[p.pk]))
        self.assertContains(page,'Район определён автоматически по координатам')
        self.assertContains(page,'OpenStreetMap')
        page=self.client.get(reverse('all_premises'),{'district':'Кировский'})
        self.assertContains(page,p.label)
        p.location_result['district']['trusted']=False;p.save()
        self.assertNotContains(self.client.get(reverse('all_premises'),{'district':'Кировский'}),p.label)

    def test_publication_changed_after_preview_is_not_overwritten(self):
        p=self.card();pub=self.publication(p)
        job=plan_job(premises=[p.pk],apply=True)
        pub.snapshot['details']['lat']='55.05';pub.version+=1;pub.save()
        run_job_batch(job.pk)
        self.assertEqual(job.items.get().status,'stale')
        p.refresh_from_db();self.assertEqual(p.location_result,{})

    def test_manual_full_address_cache_is_agency_scoped(self):
        checked=Premises.objects.create(agency=self.agency,label='улица Мира, 123',city='Новосибирск',district='Кировский',location_confirmed=True)
        refresh_location(checked)
        own=Premises.objects.create(agency=self.agency,label=checked.label,city=checked.city)
        self.assertEqual(decide(own)['method'],'address_cache')
        foreign=Agency.objects.create(name='Other')
        own.agency=foreign
        self.assertFalse(decide(own)['district']['trusted'])
        checked.label='улица Мира, 124';checked.save()
        own.agency=self.agency
        self.assertFalse(decide(own)['district']['trusted'])

    def test_recover_unfinished_job_and_keep_one_decision(self):
        p=self.card();job=plan_job(premises=[p.pk],apply=True)
        job.status='running';job.claimed_at=None;job.save()
        run_job_batch(job.pk)
        self.assertEqual(job.items.get().status,'changed')
        self.assertIsNone(run_job_batch(job.pk))
        self.assertEqual(p.location_history.count(),1)

    @override_settings(METRAPI_API_KEY='test')
    @patch('leasefit.management.commands.refresh_metrapi_listings.run_due_discovery',return_value=False)
    @patch('leasefit.management.commands.refresh_metrapi_listings.quota_paused',return_value=True)
    @patch('leasefit.management.commands.refresh_metrapi_listings.find_rental',side_effect=AssertionError('Network forbidden'))
    def test_local_queue_runs_during_api_quota_pause(self,api,quota,discovery):
        p=self.card();job=plan_job(premises=[p.pk],apply=True)
        call_command('refresh_metrapi_listings',once=True,stdout=StringIO())
        job.refresh_from_db();self.assertEqual(job.status,'complete');api.assert_not_called()
