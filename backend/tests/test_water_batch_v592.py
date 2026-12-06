"""Official backup and access diagnostics, using synthetic public-page fixtures."""
import json
import sys
import unittest
from datetime import date
from copy import deepcopy
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import water_notices as w
import resumir_agua_v590 as summary
import build_water_feed
import verify_water_merge

STAMP='2026-12-03T18:12:13Z'; NOW=w.checked_instant(STAMP)
SALTA='aguas_del_norte_salta'; ROSA='santa_rosa_municipal_lp'
CHACO='sameep_chaco'; CHACO_PRESS='sameep_chaco_prensa_gobierno'
SI=w._PRESS_FALLBACKS[SALTA]['index']; RI=w._PRESS_FALLBACKS[ROSA]['index']
SU='https://www.salta.gob.ar/prensa/noticias/aguas-del-norte-informa-corte-de-agua-en-tartagal-111300'
RU='https://aguasdelcolorado.com.ar/reducen-el-suministro-de-agua-a-santa-rosa-y-toay-por-una-perdida-en-el-acueducto/'
ST='Aguas del Norte informa corte de agua potable en Tartagal'
RT='Reducen el suministro de agua a Santa Rosa y Toay por una pérdida en el Acueducto'
SB='Aguas del Norte informa que habrá un corte de agua potable en Tartagal por reparación de una cañería distribuidora.'
RB='Aguas del Colorado informa que se reduce el suministro de agua a Santa Rosa y Toay por una reparación del acueducto troncal.'
EMPTY='<html><div>Cargando</div><script src="app.js"></script></html>'

def index(url,title):return f'<h2><a href="{url}">{title}</a></h2>'
def salta(title=ST,body=SB,day='03/12/2026',extra=''):
    return f'<h1>{title}</h1><div>Jefatura de Gabinete Noticias de Salta <a>Aguas del Norte</a> {day} 11:46</div><p>{body}</p>{extra}'
def rosa(title=RT,body=RB,day='diciembre 3, 2026',extra=''):
    return f'<h1>{title}</h1><div>{day}</div><p>{body}</p>{extra}'
def http(url,code):return HTTPError(url,code,'fixture',None,None)

class PressBackup592(unittest.TestCase):
    def parse_s(self,**kw):return w._press_article(SALTA,salta(**kw),SU,ST,NOW)
    def parse_r(self,**kw):return w._press_article(ROSA,rosa(**kw),RU,RT,NOW)
    def test_salta_dated_notice(self):
        n,d,reason=self.parse_s();self.assertEqual(reason,'parsed');self.assertEqual(d,date(2026,12,3));self.assertEqual(n['locality_hint'],'Tartagal');self.assertEqual(n['publication_channel'],'official_provincial_press');self.assertFalse(n['notification_allowed']);self.assertIsNone(n['scheduled_start']);self.assertEqual(n['status'],'publication_only_not_live')
    def test_salta_rejects_old(self):self.assertEqual(self.parse_s(day='18/11/2026')[2],'outside_publication_window')
    def test_salta_rejects_future(self):self.assertIsNone(self.parse_s(day='04/12/2026')[0])
    def test_salta_invalid_date(self):self.assertIsNone(self.parse_s(day='31/11/2026')[0])
    def test_salta_date_in_body_does_not_count(self):
        html=f'<h1>{ST}</h1><p>Aguas del Norte 03/12/2026 11:46. {SB}</p>'
        self.assertEqual(w._press_article(SALTA,html,SU,ST,NOW)[2],'publication_date_not_verified')
    def test_salta_conflicting_dates(self):
        html=salta().replace('</div>',' Aguas del Norte 02/12/2026 10:20</div>')
        self.assertEqual(w._press_article(SALTA,html,SU,ST,NOW)[2],'publication_date_not_verified')
    def test_salta_no_date_from_related_article(self):
        html=f'<h1>{ST}</h1><p>{SB}</p><h2>Otra noticia</h2><div>Aguas del Norte 03/12/2026 11:46</div>'
        self.assertIsNone(w._press_article(SALTA,html,SU,ST,NOW)[0])
    def test_salta_negated(self):self.assertIsNone(self.parse_s(body=SB.replace('habrá','no habrá'))[0])
    def test_salta_ambiguous_locality(self):self.assertIsNone(self.parse_s(body=SB.replace('Tartagal','Tartagal y Embarcación'))[0])
    def test_salta_city_mismatch(self):self.assertIsNone(self.parse_s(body=SB.replace('Tartagal','Embarcación'))[0])
    def test_salta_unrelated_work(self):self.assertIsNone(self.parse_s(body='Aguas del Norte anuncia mejoras en el acueducto de Tartagal para ampliar el suministro de agua potable.')[0])
    def test_salta_debt_not_network_cut(self):self.assertIsNone(self.parse_s(body=SB.replace('por reparación de una cañería distribuidora','por deuda de usuarios morosos'))[0])
    def test_salta_index_allowlist(self):
        html=index(SU,ST)+index(SU,ST)+index('https://evil.test/prensa/noticias/agua-123',ST)+index(SU+'?x=1',ST)+index('https://www.salta.gob.ar/prensa/noticias/tema-aguas-del-norte-104',ST)
        self.assertEqual(w._press_index(SALTA,html),(1,[(SU,ST)]))
    def test_salta_primary_explicit_empty_unchanged(self):
        calls=[]
        def fetch(u):calls.append(u);return '<h1>Cortes programados</h1><p>Los trabajos en desarrollo no afectan el servicio</p>'
        r=w.collect_one(SALTA,STAMP,fetch,public_press_fallback=True);self.assertEqual(r['status'],'ok');self.assertEqual(calls,[w.SOURCES[SALTA][2]]);self.assertNotIn('public_press_fallback',r)
    def test_salta_primary_unreachable_backup_works(self):
        calls=[]
        def fetch(u):
            calls.append(u)
            if u==SI:return index(SU,ST)
            if u==SU:return salta()
            raise URLError('fixture')
        r=w.collect_one(SALTA,STAMP,fetch,public_press_fallback=True);self.assertEqual(r['status'],'ok');self.assertEqual(calls,[w.SOURCES[SALTA][2],SI,SU]);self.assertEqual(r['public_press_fallback']['accepted_bulletins'],1);self.assertEqual(w.source_health_summary({SALTA:r})['all_index_requests_failed_url_error'],[SALTA])
    def test_salta_429_stops_even_before_backup(self):
        calls=[]
        def fetch(u):calls.append(u);raise http(u,429)
        r=w.collect_one(SALTA,STAMP,fetch,public_press_fallback=True);self.assertEqual(calls,[w.SOURCES[SALTA][2]]);self.assertTrue(r['rate_limited']);self.assertFalse(r['notices'])
    def test_rosa_reduced_supply_accepted_but_not_domicile(self):
        n,d,reason=self.parse_r();self.assertEqual(reason,'parsed');self.assertEqual(d,NOW.date());self.assertEqual(n['company'],'Aguas del Colorado SAPEM');self.assertEqual(n['locality_hint'],'Santa Rosa');self.assertEqual(n['publication_channel'],'official_upstream_provider');self.assertIn('no acredita un corte domiciliario',n['message']);self.assertFalse(n['notification_allowed']);self.assertEqual(n['status'],'publication_only_not_live')
    def test_rosa_reject_old_actual_archive_shape(self):self.assertEqual(self.parse_r(day='enero 31, 2026')[2],'outside_publication_window')
    def test_rosa_future(self):self.assertIsNone(self.parse_r(day='diciembre 4, 2026')[0])
    def test_rosa_invalid_date(self):self.assertIsNone(self.parse_r(day='noviembre 31, 2026')[0])
    def test_rosa_no_date_from_first_paragraph(self):
        self.assertIsNone(w._press_article(ROSA,f'<h1>{RT}</h1><p>diciembre 3, 2026. {RB}</p>',RU,RT,NOW)[0])
    def test_rosa_no_inference_from_address(self):
        self.assertIsNone(self.parse_r(body='Aguas del Colorado informa que habrá un corte de agua en General Acha. La oficina está en Santa Rosa.')[0])
    def test_rosa_only_toay(self):self.assertIsNone(self.parse_r(body=RB.replace('Santa Rosa y Toay','Toay'))[0])
    def test_rosa_unrelated_impact_same_sentence(self):
        self.assertIsNone(self.parse_r(body='Aguas del Colorado informa un corte de agua en Toay mientras envía agua a Santa Rosa para cubrir sus necesidades.')[0])
    def test_rosa_upstream_repair_without_direct_reduction(self):
        self.assertIsNone(self.parse_r(body='Aguas del Colorado trabaja en el acueducto cerca de Santa Rosa y continúa abasteciendo a la ciudad con reservas de agua potable.')[0])
    def test_rosa_no_title_city_no_candidate(self):self.assertFalse(w._press_candidate_for(ROSA,'Corte de agua potable por una reparación del acueducto'))
    def test_rosa_false_rumor_no_candidate(self):self.assertFalse(w._press_candidate_for(ROSA,'Aguas del Colorado desmiente un corte de agua en Santa Rosa'))
    def test_rosa_primary_blocked_independent_backup(self):
        calls=[]
        def fetch(u):
            calls.append(u)
            if u==RI:return index(RU,RT)
            if u==RU:return rosa()
            raise http(u,403)
        r=w.collect_one(ROSA,STAMP,fetch,public_press_fallback=True);self.assertEqual(r['status'],'ok');self.assertEqual(calls[-2:],[RI,RU]);self.assertEqual(len(calls),6);self.assertEqual(w.source_health_summary({ROSA:r})['all_index_requests_rejected_http_403'],[ROSA]);self.assertEqual(r['public_press_fallback']['channel'],'official_upstream_provider')
    def test_rosa_primary_rate_limited_no_backup(self):
        calls=[]
        def fetch(u):calls.append(u);raise http(u,429)
        r=w.collect_one(ROSA,STAMP,fetch,public_press_fallback=True);self.assertEqual(len(calls),1);self.assertNotIn('public_press_fallback',r)
    def test_backup_max_two_articles(self):
        calls=[]
        def fetch(u):
            calls.append(u)
            if u==SI:return ''.join(index(SU.replace('111300',str(111300+i)),ST) for i in range(5))
            return salta(day='01/11/2026')
        r=w._with_public_press_fallback(SALTA,w._result(SALTA,STAMP),NOW,fetch);self.assertEqual(len(calls),3);self.assertEqual(r['public_press_fallback']['articles_deferred_by_budget'],3);self.assertEqual(r['status'],'unverified')
    def test_backup_same_resource_only(self):
        self.assertTrue(w._press_same_resource(SALTA,SU,SU.replace('www.','')+'/'))
        self.assertFalse(w._press_same_resource(SALTA,SU,SI));self.assertFalse(w._press_same_resource(ROSA,RU,RU+'?x=1'))

class Diagnostics592(unittest.TestCase):
    def test_sameep_connection_reason(self):
        r=w.collect_one(CHACO,STAMP,lambda u:(_ for _ in ()).throw(URLError('fixture')))
        self.assertEqual(r['index_attempts'][0]['error_type'],'URLError');self.assertEqual(w.source_health_summary({CHACO:r})['all_index_requests_failed_url_error'],[CHACO]);self.assertFalse(r['notices'])
    def test_sameep_403_reason(self):
        r=w.collect_one(CHACO,STAMP,lambda u:(_ for _ in ()).throw(http(u,403)))
        self.assertEqual(r['index_attempts'][0]['http_status'],403);self.assertEqual(w.source_health_summary({CHACO:r})['all_index_requests_rejected_http_403'],[CHACO])
    def test_sameep_article_429_stops_later_requests(self):
        calls=[];base=w.SOURCES[CHACO][2]
        def fetch(u):
            calls.append(u)
            if u==base:return ''.join(index(f'https://sameep.gob.ar/noticias/detalle/{i}/','Corte de agua potable en Resistencia') for i in (161,160,159))
            raise http(u,429)
        r=w.collect_one(CHACO,STAMP,fetch);self.assertEqual(len(calls),2);self.assertTrue(r['rate_limited']);self.assertEqual(r['source_attempts'][0]['http_status'],429)
    def test_sameep_unsafe_article_links_never_requested(self):
        calls=[]
        def fetch(u):
            calls.append(u);return ''.join(index(x,'Corte de agua potable en Resistencia') for x in ('http://sameep.gob.ar/noticias/detalle/1/','https://sameep.gob.ar/noticias/detalle/2/?x=1','https://evil.test/noticias/detalle/1/','https://user@sameep.gob.ar/noticias/detalle/1/'))
        r=w.collect_one(CHACO,STAMP,fetch);self.assertEqual(calls,[w.SOURCES[CHACO][2]]);self.assertEqual(r['article_links_seen'],0)
    def test_chaco_government_429_stops_fallback(self):
        calls=[]
        def fetch(u):calls.append(u);raise http(u,429)
        r=w.collect_one(CHACO_PRESS,STAMP,fetch);self.assertEqual(len(calls),1);self.assertTrue(r['rate_limited']);self.assertFalse(r['notices'])
    def test_sameep_invalid_port_does_not_erase_valid_link(self):
        calls=[];base=w.SOURCES[CHACO][2];good='https://sameep.gob.ar/noticias/detalle/161/'
        def fetch(u):
            calls.append(u)
            if u==base:return index('https://sameep.gob.ar:bad/noticias/detalle/123/','Corte de agua potable en Resistencia')+index(good,'Corte de agua potable en Resistencia')
            return EMPTY
        r=w.collect_one(CHACO,STAMP,fetch);self.assertEqual(calls,[base,good]);self.assertEqual(r['article_links_seen'],1)
    def test_salta_minimal_no_readable_index(self):
        r=w.collect_one(SALTA,STAMP,lambda u:'<p>Sin datos</p>');self.assertEqual(r['status'],'unverified');self.assertEqual(w.source_health_summary({SALTA:r})['unverified_without_readable_index'],[SALTA])
    def test_mendoza_primary_403_health(self):
        key='aysam_mendoza';r=w.collect_one(key,STAMP,lambda u:(_ for _ in ()).throw(http(u,403)));self.assertEqual(w.source_health_summary({key:r})['all_index_requests_rejected_http_403'],[key])
    def test_production_parallel_30_sources_no_live_and_revision(self):
        def fetch(u):
            if u==SI:return index(SU,ST)
            if u==SU:return salta()
            if u==RI:return index(RU,RT)
            if u==RU:return rosa()
            if 'santarosa.gob.ar' in u:raise http(u,403)
            if 'nortesalta' in u:raise URLError('fixture')
            return EMPTY
        with patch.object(w,'fetch_html',side_effect=fetch),patch.object(w,'sleep',return_value=None):report=w.collect_water(STAMP)
        self.assertEqual(len(report['sources']),30);self.assertEqual(len(report['notices']),2);self.assertFalse(report['notifications_enabled']);self.assertFalse(report['android_display_enabled']);self.assertTrue(all(n['notification_allowed'] is False for n in report['notices']))
        with TemporaryDirectory() as directory:
            before=json.loads((Path(__file__).resolve().parents[2]/'docs'/'feed.json').read_text(encoding='utf-8'))
            path=Path(directory)/'feed.json';out=Path(directory)/'water_feed.json';path.write_text(json.dumps(before),encoding='utf-8')
            build_water_feed.main(['--out',str(out),'--merge',str(path)],collector=lambda _:deepcopy(report))
            merged=json.loads(path.read_text(encoding='utf-8'));water=json.loads(out.read_text(encoding='utf-8'))
            checks=verify_water_merge.verify(before,merged,water);self.assertEqual(checks['water_sources'],30);self.assertEqual(checks['water_notices'],2)
            self.assertEqual(checks['electric_alerts_unchanged'],len(before['alerts']))
        lines=summary.summary_lines(report);self.assertEqual(len(lines),33);self.assertIn(summary.VERSION,lines[0]);header=json.loads(lines[1]);self.assertEqual(header['revision_recolector'],w.WATER_COLLECTOR_REVISION);self.assertEqual(header['revision'],summary.REVISION)
        rows={j['fuente']:j for j in map(json.loads,lines[2:-1])};self.assertEqual(rows[SALTA]['errores_fuente'],['URLError']);self.assertEqual(rows[ROSA]['http_fuente'],[403]);self.assertEqual(rows[ROSA]['localidades'][0]['canal'],'official_upstream_provider');self.assertEqual(rows[SALTA]['respaldo_prensa']['accepted_bulletins'],1)

if __name__=='__main__':unittest.main()
