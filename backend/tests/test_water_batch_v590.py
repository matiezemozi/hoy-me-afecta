"""v5.90: historical regression repairs and conservative integration checks."""
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import water_notices as w
import verify_water_merge as verifier
from test_water_batch_v532 import AYSAM, STAMP
from test_water_batch_v582 import article as jujuy_article, ARTICLE as JUJUY_ARTICLE, TITLE as JUJUY_TITLE, INDEX as JUJUY_INDEX, index as jujuy_index
from test_water_batch_v544 import ARTICLE_URL as OSSE_ARTICLE, ARTICLE as OSSE_HTML, INDEX_URL as OSSE_INDEX

NOW=w.checked_instant(STAMP)
MENDOZA='aysam_mendoza'
ARSA='aguas_rionegrinas_arsa'
ARSA_HOME='https://aguasrionegrinas.com/'


def schedule():
    return w._parse_aysam(AYSAM,NOW,w.SOURCES[MENDOZA][2])[0][0]


def err(url,code):
    return HTTPError(url,code,'fixture',None,None)


class MendozaSchedule(unittest.TestCase):
    def test_official_schedule_has_correct_kind_and_no_invented_publication_day(self):
        n=schedule()
        self.assertEqual(n['kind'],'planned_water_service_impact')
        self.assertEqual(n['status'],'scheduled_not_confirmed')
        self.assertNotIn('published_on',n)
        self.assertEqual(n['schedule_observed_at'],STAMP)
        self.assertEqual(n['publication_date_basis'],'not_provided_by_official_schedule_table')
        self.assertFalse(n['notification_allowed'])
        self.assertEqual(w._validate_water_notice(n,NOW),(n,None))

    def test_schedule_survives_full_collection_and_exact_merge(self):
        water=w.collect_water(STAMP,lambda u: AYSAM if 'aysam.com.ar' in u else '<p>Sin datos</p>')
        self.assertEqual(len(water['notices']),1)
        self.assertEqual(water['notices'],water['sources'][MENDOZA]['notices'])
        self.assertEqual(water['sources'][MENDOZA]['status'],'ok')
        self.assertEqual(water['sources'][MENDOZA]['latest_scheduled_date'],'2026-11-12')
        self.assertNotIn('latest_published_date',water['sources'][MENDOZA])
        self.assertEqual(water['source_health']['source_notice_contract_rejections'],{})
        before={'schema_version':1,'generated_at':STAMP,'alerts':[{'id':'electric-test'}]}
        after=dict(before,water_services=water)
        self.assertEqual(verifier.verify(before,after,water)['water_notices'],1)
        self.assertEqual(after['alerts'],before['alerts'])

    def test_forged_or_incomplete_table_exceptions_fail_closed(self):
        for changes in (
            {'source_url':'https://other.example/cortes/'}, {'company':'Otro'},
            {'province':'Otra'}, {'published_on':'2026-11-10'}, {'schedule_observed_at':'2026-11-09T00:00:00Z'},
            {'schedule_observed_at':None}, {'scheduled_start':'2026-11-12T09:00'},
            {'scheduled_end':None}, {'scheduled_end':'2026-11-11T14:00-03:00'},
            {'scheduled_date':'2026-11-13'}, {'status':'publication_only_not_live'},
            {'water_service_type':13}, {'water_service_type':'Imprevisto'},
            {'zone_detail':'corte'}, {'locality_hint':''}, {'notification_allowed':True},
            {'scheduled_start':'2026-12-01T09:00-03:00','scheduled_end':'2026-12-01T14:00-03:00','scheduled_date':'2026-12-01'},
            {'scheduled_end':'2026-11-17T09:00-03:00'},
        ):
            with self.subTest(changes=changes):
                n=dict(schedule(),**changes)
                self.assertIsNone(w._validate_water_notice(n,NOW)[0])

    def test_missing_article_date_not_allowed_for_other_sources(self):
        n=dict(schedule(),company='ABSA',source_url=w.SOURCES['absa_buenos_aires'][2])
        self.assertIsNone(w._validate_water_notice(n,NOW)[0])
        n.pop('publication_date_basis')
        self.assertEqual(w._validate_water_notice(n,NOW)[1],'invalid_publication_date')

    def test_expired_or_started_table_row_not_a_future_schedule(self):
        n=schedule()
        self.assertFalse(w.valid_aysam_table_schedule(n,NOW+timedelta(days=2)))
        self.assertFalse(w._parse_aysam(AYSAM,NOW+timedelta(days=2),w.SOURCES[MENDOZA][2])[0])

    def test_duplicate_rows_dedup_but_distinct_areas_and_windows_retained(self):
        row='<tr><td>Barrio Centro</td><td>Capital</td><td>Programado</td><td>12-11-2026</td><td>09:00</td><td>12-11-2026</td><td>14:00</td></tr>'
        same_day=row.replace('Barrio Centro','Barrio Parque')
        another_window=row.replace('09:00','10:00')
        notes,count,_=w._parse_aysam('<table>'+row+row+same_day+another_window+'</table>',NOW,w.SOURCES[MENDOZA][2])
        self.assertEqual(count,4)
        self.assertEqual(len(notes),3)
        self.assertEqual(len({n['id'] for n in notes}),3)
        self.assertTrue(all(w.valid_aysam_table_schedule(n,NOW) for n in notes))

    def test_table_row_with_missing_department_not_accepted(self):
        self.assertFalse(w._parse_aysam(AYSAM.replace('<td>Capital</td>','<td></td>'),NOW,w.SOURCES[MENDOZA][2])[0])

    def test_table_cannot_be_injected_by_other_source(self):
        r=w._safe_source_result(ARSA,{'status':'ok','notices':[schedule()]},STAMP)
        self.assertEqual(r['status'],'unverified')
        self.assertIn('official_table_schedule_wrong_source',r['contract_rejection_reasons'])

    def test_merge_rejects_mutated_schedule(self):
        water=w.collect_water(STAMP,lambda u: AYSAM if 'aysam.com.ar' in u else '<p>Sin datos</p>')
        water['notices']=deepcopy(water['notices'])
        water['notices'][0]['zone_detail']='Barrio distinto'
        before={'schema_version':1,'alerts':[]}
        with self.assertRaises(verifier.WaterMergeError):
            verifier.verify(before,dict(before,water_services=water),water)

    def test_merge_rejects_schedule_with_invented_publication_date(self):
        water=w.collect_water(STAMP,lambda u: AYSAM if 'aysam.com.ar' in u else '<p>Sin datos</p>')
        water['notices'][0]['published_on']='2026-11-10'
        before={'schema_version':1,'alerts':[]}
        with self.assertRaises(verifier.WaterMergeError):
            verifier.verify(before,dict(before,water_services=water),water)

    def test_merge_rejects_duplicate_id_in_two_sources(self):
        water=w.collect_water(STAMP,lambda u: AYSAM if 'aysam.com.ar' in u else '<p>Sin datos</p>')
        water['sources'][ARSA]['notices']=deepcopy(water['notices'])
        before={'schema_version':1,'alerts':[]}
        with self.assertRaisesRegex(verifier.WaterMergeError,'duplicado'):
            verifier.verify(before,dict(before,water_services=water),water)


class SourceSafety(unittest.TestCase):
    def test_production_budget_stops_real_requests_after_429(self):
        called=[]
        def fetch(url):
            called.append(url)
            raise err(url,429)
        f=w._budgeted_fetcher(fetch)
        for url in ('https://example.test/one','https://example.test/two'):
            with self.assertRaises(HTTPError) as ex: f(url)
            self.assertEqual(ex.exception.code,429)
        self.assertEqual(len(called),1)
        self.assertTrue(f.rate_limited)

    def test_aysam_explicit_block_does_not_try_alias(self):
        for code in (403,429):
            calls=[]
            def fetch(url):
                calls.append(url)
                raise err(url,code)
            result=w.collect_one(MENDOZA,STAMP,fetch)
            self.assertEqual(len(calls),1)
            self.assertEqual(result['http_status'],code)
            self.assertEqual(result['status'],'unverified')
            self.assertEqual(result['notices'],[])

    def test_arsa_fallback_429_preserves_evidence(self):
        calls=[]
        def fetch(url):
            calls.append(url)
            if url==ARSA_HOME:raise err(url,429)
            return '<h1>Interrupciones</h1>'
        r=w.collect_one(ARSA,STAMP,fetch)
        self.assertEqual(len(calls),2)
        self.assertTrue(r['rate_limited'])
        self.assertEqual(r['index_attempts'][-1]['http_status'],429)
        self.assertEqual(r['status'],'unverified')
        self.assertEqual(w.source_health_summary({ARSA:r})['rate_limited_sources'],[ARSA])

    def test_arsa_primary_403_classified(self):
        r=w.collect_one(ARSA,STAMP,lambda u: (_ for _ in ()).throw(err(u,403)))
        self.assertEqual(w.source_health_summary({ARSA:r})['all_index_requests_rejected_http_403'],[ARSA])
        self.assertEqual(r['notices'],[])

    def test_arsa_malformed_and_nonpublic_urls_not_followed(self):
        calls=[]
        path='/bariloche-arsa-interrupcion-del-servicio-de-agua-potable/'
        bad=['https://aguasrionegrinas.com:invalid'+path,'https://user@aguasrionegrinas.com'+path,
             'https://aguasrionegrinas.com'+path+'?account=1','https://aguasrionegrinas.com'+path+'#section',
             'https://aguasrionegrinas.com.evil.test'+path]
        html=''.join(f'<a href="{u}">Bariloche: ARSA interrupción del servicio de agua potable</a>' for u in bad)
        r=w.collect_one(ARSA,STAMP,lambda u: calls.append(u) or html)
        self.assertEqual(calls,[w.SOURCES[ARSA][2],ARSA_HOME])
        self.assertEqual(r['article_links_seen'],0)
        self.assertEqual(r['notices'],[])

    def test_arsa_old_index_dates_do_not_need_article_fetch(self):
        url='https://aguasrionegrinas.com/bariloche-arsa-interrupcion-del-servicio-de-agua-potable/'
        html=f'<div>01 noviembre, 2026 <a href="{url}">Bariloche: ARSA interrupción del servicio de agua potable</a></div>'
        calls=[]
        r=w.collect_one(ARSA,STAMP,lambda u: calls.append(u) or html)
        self.assertEqual(calls,[w.SOURCES[ARSA][2]])
        self.assertEqual(r['status'],'stale')
        self.assertEqual(r['latest_published_date'],'2026-11-01')
        self.assertEqual(r['notices'],[])

    def test_aysam_shell_is_not_readable_status(self):
        html='<h1>Cortes programados</h1><script src="app.js"></script>'
        r=w.collect_one(MENDOZA,STAMP,lambda u:html)
        h=w.source_health_summary({MENDOZA:r})
        self.assertEqual(h['possible_client_rendered_or_interstitial_sources'],[MENDOZA])
        self.assertEqual(h['readable_sources_without_accepted_bulletins'],[])
        self.assertEqual(h['unverified_without_readable_index'],[MENDOZA])

    def test_parana_empty_shell_is_not_zero_alerts_verified(self):
        key='parana_radio_municipal_agua'
        r=w.collect_one(key,STAMP,lambda u:'<p>Loading</p><script src="app.js"></script>')
        h=w.source_health_summary({key:r})
        self.assertEqual(h['possible_client_rendered_or_interstitial_sources'],[key])
        self.assertEqual(h['readable_sources_without_accepted_bulletins'],[])
        self.assertEqual(r['notices'],[])

    def test_santa_fe_date_marker_alone_does_not_prove_publication_age(self):
        key='aguas_santafesinas'
        r=w.collect_one(key,STAMP,lambda u:'<p>Trabajos 01/01/2025</p><a href="/contacto">Contacto</a>')
        self.assertEqual(r['status'],'unverified')
        self.assertEqual(r['date_markers_checked'],1)
        self.assertEqual(r['html_anchors_seen'],1)
        self.assertEqual(r['notices'],[])

    def test_san_juan_shell_not_counted_as_readable_index(self):
        key='osse_san_juan_prensa'
        r=w.collect_one(key,STAMP,lambda u:'<div id="app"></div><script src="app.js"></script>')
        h=w.source_health_summary({key:r})
        self.assertEqual(h['possible_client_rendered_or_interstitial_sources'],[key])
        self.assertNotIn(key,h['readable_sources_without_accepted_bulletins'])

    def test_osse_rss_429_does_not_fetch_html_fallback(self):
        calls=[]
        def fetch(url):
            calls.append(url)
            raise err(url,429)
        r=w.collect_one('osse_mar_del_plata',STAMP,fetch)
        self.assertEqual(calls,[w._OSSE_RSS])
        self.assertTrue(r['rate_limited'])
        self.assertEqual(r['notices'],[])

    def test_osse_plain_anchor_does_not_borrow_neighbor_date(self):
        html=f'<a href="{OSSE_ARTICLE}">OSSE ejecutará tareas en la estación elevadora de agua</a><h2>Otra noticia de la ciudad</h2><div>Nov 14, 2026</div>'
        entries=w._osse_html_index(html)
        self.assertEqual(entries[0][0],OSSE_ARTICLE)
        self.assertIsNone(entries[0][2])

    def test_jujuy_same_bulletin_on_day_three_vs_day_four(self):
        def fetch(u):return jujuy_index() if u==JUJUY_INDEX else jujuy_article()
        r3=w.collect_one('agua_potable_jujuy_prensa','2026-11-27T17:49:24Z',fetch)
        r4=w.collect_one('agua_potable_jujuy_prensa','2026-11-28T17:49:24Z',fetch)
        self.assertEqual(len(r3['notices']),1)
        self.assertEqual(r3['notices'][0]['status'],'publication_only_not_live')
        self.assertEqual(r4['status'],'stale')
        self.assertEqual(r4['notices'],[])
        self.assertEqual(r4['source_attempts'][0]['result'],'outside_publication_window')

    def test_30_sources_still_registered_and_water_push_off(self):
        result=w.collect_water(STAMP,lambda u:'<p>Sin datos</p>')
        self.assertEqual(len(result['sources']),30)
        self.assertEqual(len(result['notices']),0)
        self.assertFalse(result['notifications_enabled'])
        self.assertFalse(result['android_display_enabled'])
        self.assertTrue(all(r['notifications_enabled'] is False for r in result['sources'].values()))


class CompactReport(unittest.TestCase):
    def test_summary_one_line_per_source_and_no_artifacts(self):
        import resumir_agua_v590 as summary
        import json
        report=w.collect_water(STAMP,lambda u:'<p>Sin datos</p>')
        lines=summary.summary_lines(report)
        self.assertEqual(len(lines),33)
        self.assertEqual(json.loads(lines[1])['fuentes'],30)
        self.assertEqual(json.loads(lines[1])['avisos'],0)
        self.assertEqual({json.loads(line)['fuente'] for line in lines[2:-1]},set(w.SOURCES))
        self.assertIn('INICIO RESUMEN',lines[0])
        self.assertIn('FIN RESUMEN',lines[-1])

    def test_summary_schedule_no_fabricated_publication(self):
        import resumir_agua_v590 as summary
        import json
        report=w.collect_water(STAMP,lambda u:AYSAM if 'aysam.com.ar' in u else '<p>Sin datos</p>')
        row=next(json.loads(line) for line in summary.summary_lines(report)[2:-1] if json.loads(line)['fuente']==MENDOZA)
        self.assertEqual(row['avisos'],1)
        self.assertIsNone(row['localidades'][0]['publicado'])
        self.assertEqual(row['localidades'][0]['programado'],'2026-11-12')

    def test_summary_rejects_unsafe_report(self):
        import resumir_agua_v590 as summary
        report=w.collect_water(STAMP,lambda u:'<p>Sin datos</p>')
        report['notifications_enabled']=True
        with self.assertRaises(ValueError):summary.summary_lines(report)

    def test_summary_rejects_missing_source(self):
        import resumir_agua_v590 as summary
        report=w.collect_water(STAMP,lambda u:'<p>Sin datos</p>')
        del report['sources'][MENDOZA]
        with self.assertRaises(ValueError):summary.summary_lines(report)

    def test_summary_rejects_inconsistent_notice_count(self):
        import resumir_agua_v590 as summary
        report=w.collect_water(STAMP,lambda u:AYSAM if 'aysam.com.ar' in u else '<p>Sin datos</p>')
        report['notices']=[]
        with self.assertRaises(ValueError):summary.summary_lines(report)
