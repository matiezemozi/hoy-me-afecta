"""Regression tests: EDOS municipal channels and access vs coverage (offline)."""
import json
import sys
import unittest
from pathlib import Path
from urllib.error import HTTPError, URLError
from unittest.mock import patch
from tempfile import TemporaryDirectory
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import water_notices as w
import resumir_agua_v590 as summary
import build_water_feed
import verify_water_merge

STAMP='2026-12-04T01:32:25Z'
NOW=w.checked_instant(STAMP)
KEY='edos_concordia'
BASE=w.SOURCES[KEY][2]
NEW=w._EDOS_NEW_INDEX
URL='https://web.concordia.gob.ar/es/noticias/cortes-programados-de-agua-potable'
TITLE='Cortes programados de agua potable'
BODY=('La Municipalidad de Concordia, por medio del Ente Descentralizado de Obras Sanitarias (EDOS), informa que se realizarán dos cortes programados de agua potable a partir de las 7:30. '
      'Los barrios afectados serán La Bianca y Pampa Soler.')
EMPTY='<p>Sin novedades</p>'
INDEX=f'<a href="{URL}">{TITLE}</a>'

def article(day='3 de diciembre de 2026',body=BODY,title=TITLE,extra='',before=''):
    return f'<nav>{before}</nav><div>Noticia {day}</div><h1>{title}</h1><p>{body}</p>{extra}'

def denied(url,code=403):return HTTPError(url,code,'fixture',{},None)

class Edos593(unittest.TestCase):
    def parse(self,html,url=URL):return w._edos_article(html,url,NOW)
    def test_long_navigation_no_false_date(self):
        n,d=self.parse(article(before='Noticia 1 de enero de 2020 '+('menu '*800)))
        self.assertEqual(str(d),'2026-12-03');self.assertEqual(n['locality_hint'],'Concordia');self.assertIn('La Bianca',n['zone_detail']);self.assertFalse(n['notification_allowed']);self.assertEqual(n['status'],'publication_only_not_live')
    def test_date_after_heading(self):
        n,d=self.parse(f'<h1>{TITLE}</h1><div>Publicado el 3 de diciembre de 2026</div><p>{BODY}</p>');self.assertIsNotNone(n);self.assertEqual(str(d),'2026-12-03')
    def test_conflicting_publication_markers(self):
        self.assertEqual(self.parse(article().replace(f'<h1>{TITLE}</h1>',f'<h1>{TITLE}</h1><div>Publicado el 2 de diciembre de 2026</div>')),(None,None))
    def test_event_date_not_publication(self):
        self.assertEqual(self.parse(f'<h1>{TITLE}</h1><p>3 de diciembre de 2026. {BODY}</p>'),(None,None))
    def test_related_date_not_publication(self):
        self.assertEqual(self.parse(f'<h1>{TITLE}</h1><p>{BODY}</p><h2>Noticias relacionadas</h2><div>Noticia 3 de diciembre de 2026</div>'),(None,None))
    def test_related_body_not_accepted(self):
        self.assertIsNone(self.parse(article(body='La Municipalidad de Concordia anunció una jornada educativa sobre el agua potable.',extra=f'<h2>Noticias relacionadas</h2><p>{BODY}</p>'))[0])
    def test_old_actual_date(self):
        n,d=self.parse(article('24 de noviembre de 2026'));self.assertIsNone(n);self.assertEqual(str(d),'2026-11-24')
    def test_future_date(self):self.assertIsNone(self.parse(article('4 de diciembre de 2026'))[0])
    def test_invalid_date(self):self.assertEqual(self.parse(article('31 de noviembre de 2026')),(None,None))
    def test_body_must_confirm_impact(self):self.assertIsNone(self.parse(article(body='EDOS informa sobre las medidas educativas para el consumo responsable de agua potable.'))[0])
    def test_negated_cut(self):self.assertIsNone(self.parse(article(body='EDOS informa que no habrá cortes de agua potable durante las tareas de mantenimiento.'))[0])
    def test_fake_news(self):self.assertIsNone(self.parse(article(title='EDOS desmiente rumores de cortes de agua potable'))[0])
    def test_wrong_provider(self):self.assertIsNone(self.parse(article(body='Una empresa de otra provincia informa cortes programados de agua potable por obras en su red.'))[0])
    def test_title_mismatch_in_backup(self):self.assertEqual(w._edos_article(article(),URL,NOW,'Corte de agua en otra zona'),(None,None))
    def test_no_live_or_unproven_hours(self):
        n,_=self.parse(article());self.assertIsNone(n['scheduled_start']);self.assertIsNone(n['scheduled_end']);self.assertNotIn('scheduled_date',n)
    def test_url_safety(self):
        for url in (URL+'?a=1',URL+'#x',URL.replace('https:','http:'),URL.replace('web.concordia','bad.concordia'),URL.replace('/es/','/en/'),URL.replace('web.concordia.gob.ar','x@web.concordia.gob.ar'),URL.replace('web.concordia.gob.ar','web.concordia.gob.ar:99')):
            with self.subTest(url=url):self.assertFalse(w._edos_allowed_url(url));self.assertEqual(self.parse(article(),url),(None,None))
    def test_redirect_same_resource_only(self):
        self.assertTrue(w._edos_same_resource(URL,URL.replace('/es/','/')+'/'));self.assertFalse(w._edos_same_resource(URL,NEW));self.assertFalse(w._edos_same_resource(URL,URL.replace('/es/','/en/')))
    def test_primary_no_dates_uses_backup(self):
        calls=[]
        def fetch(u):
            calls.append(u)
            if u==BASE:return '<a href="/noticias/sin-fecha">Cortes programados de agua potable</a>'
            if u==NEW:return INDEX
            if u==URL:return article()
            return EMPTY
        r=w.collect_one(KEY,STAMP,fetch,public_press_fallback=True);self.assertEqual(calls,[BASE,'https://www.concordia.gob.ar/noticias/sin-fecha',NEW,URL]);self.assertEqual(r['status'],'ok');self.assertTrue(r['municipal_fallback_used']);self.assertEqual(len(r['notices']),1)
    def test_primary_verified_old_no_extra_calls(self):
        calls=[]
        def fetch(u):calls.append(u);return INDEX if u==BASE else article('24 de noviembre de 2026')
        r=w.collect_one(KEY,STAMP,fetch,public_press_fallback=True);self.assertEqual(calls,[BASE,URL]);self.assertEqual(r['status'],'stale');self.assertFalse(r['notices'])
    def test_403_429_stop(self):
        for code in (403,429):
            calls=[]
            def fetch(u):calls.append(u);raise denied(u,code)
            r=w.collect_one(KEY,STAMP,fetch,public_press_fallback=True);self.assertEqual(calls,[BASE]);self.assertEqual(r['index_attempts'][0]['http_status'],code);self.assertFalse(r['notices'])
    def test_backup_readable_does_not_change_failed_primary(self):
        def fetch(u):
            if u==BASE:raise URLError('fixture')
            return INDEX if u==NEW else article()
        r=w.collect_one(KEY,STAMP,fetch,public_press_fallback=True);self.assertEqual(r['status'],'ok');self.assertEqual(w.source_health_summary({KEY:r})['primary_technical_access'][KEY],'connection_failed')
    def test_fallback_budget(self):
        calls=[]
        def fetch(u):
            calls.append(u)
            if u==BASE:return EMPTY
            if u==NEW:return ''.join(INDEX.replace('agua-potable','agua-potable-'+str(i)) for i in range(8))
            return article('24 de noviembre de 2026')
        r=w.collect_one(KEY,STAMP,fetch,public_press_fallback=True);self.assertEqual(len(calls),5);self.assertFalse(r['notices'])

class Access593(unittest.TestCase):
    def test_generic_santa_fe_403_recorded(self):
        k='aguas_santafesinas';r=w.collect_one(k,STAMP,lambda u:(_ for _ in ()).throw(denied(u)));self.assertEqual(w.source_health_summary({k:r})['primary_technical_access'][k],'access_denied')
    def test_generic_santa_fe_shell_not_readable(self):
        k='aguas_santafesinas';r=w.collect_one(k,STAMP,lambda u:'<script src="app.js"></script><p>Cargando</p>');self.assertEqual(w.source_health_summary({k:r})['primary_technical_access'][k],'possible_dynamic_or_interstitial')
    def test_parana_empty_shell(self):
        k='parana_radio_municipal_agua';r=w.collect_one(k,STAMP,lambda u:'<script src="app.js"></script><p>Cargando</p>');self.assertEqual(w.source_health_summary({k:r})['primary_technical_access'][k],'possible_dynamic_or_interstitial')
    def test_eight_priority_sources_distinct_primary_access(self):
        failed=lambda kind,code=None:{'status':'unverified','notices':[],'index_attempts':[{'result':'fetch_or_parse_error','error_type':kind,**({'http_status':code} if code else {})}]}
        shell={'status':'unverified','notices':[],'access_mode':'client_rendered_shell_suspected'}
        reports={'aguas_del_norte_salta':failed('URLError'),'aysam_mendoza':shell,'aguas_santafesinas':{'status':'unverified','notices':[],'page_read':True},'sat_tucuman_noticias':shell,'santa_rosa_municipal_lp':failed('HTTPError',403),'aosc_corrientes_regulador':failed('HTTPError',403),'parana_radio_municipal_agua':shell,'edos_concordia':{'status':'unverified','notices':[],'article_links_seen':3}}
        for k in ('aguas_del_norte_salta','sat_tucuman_noticias','santa_rosa_municipal_lp'):reports[k]=dict(reports[k],public_press_fallback={'result':'official_index_read','article_links_seen':10})
        h=w.source_health_summary(reports);self.assertEqual(len(h['primary_technical_access']),8);self.assertEqual(h['primary_technical_access']['aguas_del_norte_salta'],'connection_failed');self.assertEqual(h['primary_technical_access']['santa_rosa_municipal_lp'],'access_denied');self.assertEqual(h['primary_technical_access']['sat_tucuman_noticias'],'possible_dynamic_or_interstitial');self.assertEqual(h['primary_technical_access']['edos_concordia'],'readable');self.assertEqual(len(h['official_public_press_fallback_readable']),3)
    def test_accepted_press_bulletin_does_not_certify_dynamic_primary(self):
        k='sat_tucuman_noticias';r={'status':'ok','notices':[{'id':'agua-example'}],'access_mode':'client_rendered_shell_suspected','public_press_fallback':{'result':'official_index_read','article_links_seen':10,'accepted_bulletins':1}}
        self.assertEqual(w.source_health_summary({k:r})['primary_technical_access'][k],'possible_dynamic_or_interstitial')
    def test_accepted_press_bulletin_does_not_certify_unknown_primary(self):
        k='aguas_rionegrinas_arsa';r={'status':'ok','notices':[{'id':'agua-example'}],'public_press_fallback':{'result':'official_index_read','article_links_seen':10,'accepted_bulletins':1}}
        self.assertEqual(w.source_health_summary({k:r})['primary_technical_access'][k],'not_verified')
    def test_summary_full_30_compact_and_merge(self):
        def fetch(u):
            if u==BASE:return EMPTY
            if u==NEW:return INDEX
            if u==URL:return article()
            return EMPTY
        with patch.object(w,'fetch_html',side_effect=fetch),patch.object(w,'sleep',return_value=None):report=w.collect_water(STAMP)
        self.assertEqual(len(report['sources']),30);self.assertEqual(len(report['notices']),1);self.assertFalse(report['notifications_enabled']);self.assertFalse(report['android_display_enabled']);self.assertFalse(report['notices'][0]['notification_allowed'])
        lines=summary.summary_lines(report);self.assertEqual(len(lines),33);h=json.loads(lines[1]);self.assertEqual(h['revision_recolector'],w.WATER_COLLECTOR_REVISION);self.assertEqual(sum(h['accesos_primarios'].values()),30)
        rows={r['fuente']:r for r in map(json.loads,lines[2:-1])};self.assertTrue(rows[KEY]['respaldo_municipal']);self.assertEqual(rows[KEY]['revision_fechas'],'EDOS-ARTICLE-HEADER-v5.93')
        before=json.loads((Path(__file__).resolve().parents[2]/'docs'/'feed.json').read_text());after=dict(before,water_services=report);self.assertEqual(verify_water_merge.verify(before,after,report)['water_sources'],30)

if __name__=='__main__':unittest.main()
