"""v5.91: official provincial press fallback, local and no live claims."""
import sys
from pathlib import Path
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
import json
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import water_notices as w
import resumir_agua_v590 as summary

STAMP='2026-11-28T18:00:00Z'
NOW=w.checked_instant(STAMP)
RN='aguas_rionegrinas_arsa'; SAT='sat_tucuman_noticias'
RI=w._PRESS_FALLBACKS[RN]['index']; TI=w._PRESS_FALLBACKS[SAT]['index']
RU='https://rionegro.gov.ar/articulo/63100/viedma-corte-de-agua'
TU='https://www.comunicaciontucuman.gob.ar/noticia/obras-infraestructura-transporte/243163/trabajos-acueducto-cadillal'
RT='Viedma: Aguas Rionegrinas informa un corte de agua potable'
TT='Trabajos en el Acueducto El Cadillal podrían afectar el servicio de agua potable en distintos sectores de la Capital'
RP='Aguas Rionegrinas informa que por la reparación de una cañería habrá un corte de agua potable en sectores de Viedma durante la tarde.'
TP='La Sociedad Aguas del Tucumán informa que podría haber una disminución en la presión del servicio de agua potable en distintos sectores de San Miguel de Tucumán por trabajos programados.'
SHELL='<html><p>Loading</p><script src="app.js"></script></html>'
def article(key,title=None,body=None,day=None,extra=''):
    if key==RN:
        return f'<h1>{title or RT}</h1><h4>Comunicado oficial</h4><h6>Fecha: {day or "28 de noviembre de 2026"}</h6><p>{body or RP}</p>{extra}'
    return f'<h2>{title or TT}</h2><div>{day or "28 Nov 2026"} 08:37</div><p>{body or TP}</p>{extra}'
def idx(url,title):return f'<a href="{url}">{title}</a>'
def http(url,code):return HTTPError(url,code,'fixture',None,None)

class OfficialPress(unittest.TestCase):
    def parse(self,key=RN,**kwargs):
        url,title=(RU,RT) if key==RN else (TU,TT)
        return w._press_article(key,article(key,**kwargs),url,title,NOW)
    def test_rn_positive(self):
        n,d,why=self.parse();self.assertEqual(why,'parsed');self.assertEqual(n['locality_hint'],'Viedma');self.assertEqual(n['source_url'],RU);self.assertFalse(n['notification_allowed']);self.assertEqual(n['status'],'publication_only_not_live');self.assertIsNone(n['scheduled_start'])
    def test_sat_positive_realistic_headline(self):
        n,d,why=self.parse(SAT);self.assertEqual(why,'parsed');self.assertEqual(n['locality_hint'],'San Miguel de Tucumán');self.assertEqual(n['source_url'],TU)
    def test_rn_old(self):self.assertEqual(self.parse(day='24 de noviembre de 2026')[2],'outside_publication_window')
    def test_sat_old(self):self.assertIsNone(self.parse(SAT,day='10 Sep 2026')[0])
    def test_future(self):self.assertIsNone(self.parse(day='29 de noviembre de 2026')[0])
    def test_invalid_day(self):self.assertIsNone(self.parse(day='31 de noviembre de 2026')[0])
    def test_body_date_without_publication(self):self.assertIsNone(w._press_article(RN,f'<h1>{RT}</h1><p>28 de noviembre de 2026. {RP}</p>',RU,RT,NOW)[0])
    def test_sat_header_date_before_title_not_used(self):self.assertIsNone(w._press_article(SAT,f'<div>28 Nov 2026 08:37</div><h2>{TT}</h2><p>{TP}</p>',TU,TT,NOW)[0])
    def test_title_mismatch(self):self.assertIsNone(self.parse(title='Una noticia no relacionada')[0])
    def test_provider_required(self):self.assertIsNone(self.parse(SAT,body=TP.replace('La Sociedad Aguas del Tucumán','Un particular'))[0])
    def test_two_locations_rejected(self):self.assertIsNone(self.parse(body=RP.replace('Viedma','Viedma y Cipolletti'))[0])
    def test_title_conflicting_location(self):self.assertIsNone(self.parse(body=RP.replace('Viedma','Cipolletti'))[0])
    def test_no_locality_in_impact(self):self.assertIsNone(self.parse(body=RP.replace('Viedma','la región'))[0])
    def test_negated(self):self.assertIsNone(self.parse(body=RP.replace('habrá','no habrá'))[0])
    def test_negated_pressure(self):self.assertIsNone(self.parse(body='Aguas Rionegrinas informa que no habrá baja presión de agua potable en Viedma durante las tareas.')[0])
    def test_sewer_not_water_cut(self):self.assertIsNone(self.parse(body='Aguas Rionegrinas anuncia un corte de cañería cloacal en Viedma para mejorar el servicio de agua potable.')[0])
    def test_traffic_not_water_cut(self):self.assertIsNone(self.parse(body='Aguas Rionegrinas anuncia un corte de tránsito en Viedma por obras en la red de agua potable.')[0])
    def test_generic_advice(self):self.assertIsNone(self.parse(body='Aguas Rionegrinas explica cómo actuar en caso de corte de agua potable en Viedma.')[0])
    def test_related_news_not_borrowed(self):self.assertIsNone(self.parse(body='Aguas Rionegrinas informa sobre una obra sin afectación al suministro de Viedma.',extra=f'<h2>Otra noticia</h2><p>{RP}</p>')[0])
    def test_unsafe_links(self):
        for u in (RU+'?login=1',RU+'#x',RU.replace('https:','http:'),RU.replace('rionegro.gov.ar','evil.example'),RU.replace('rionegro.gov.ar','x@rionegro.gov.ar'),RU.replace('rionegro.gov.ar','rionegro.gov.ar:443')):
            self.assertFalse(w._press_allowed_url(RN,u),u)
    def test_redirect_same_resource(self):
        self.assertTrue(w._press_same_resource(RN,RU,RU.replace('rionegro.gov.ar','www.rionegro.gov.ar')+'/'));self.assertFalse(w._press_same_resource(RN,RU,RI));self.assertFalse(w._press_same_resource(RN,RU,RU.replace('63100','63101')))
    def test_index_only_article_links_and_dedup(self):
        n,c=w._press_index(RN,idx(RU,RT)+idx(RU,RT)+idx('https://evil.example/articulo/63100/viedma',RT)+idx('https://rionegro.gov.ar/articulo/63101/obra','Aguas Rionegrinas amplía la red cloacal'))
        self.assertEqual(n,2);self.assertEqual(c,[(RU,RT)])
    def test_finished_headline_rejected(self):self.assertFalse(w._press_candidate('Viedma: finalizaron los trabajos por corte de agua potable'))
    def test_works_without_outage_not_candidate(self):self.assertFalse(w._press_candidate('Allen: obra de mejora de agua potable'))
    def test_fallback_only_when_primary_missing(self):
        r=w._result(RN,STAMP);r['article_links_seen']=1
        self.assertNotIn('public_press_fallback',w._with_public_press_fallback(RN,r,NOW,lambda u:self.fail('unexpected network')))
    def test_fallback_not_after_rate_limit(self):
        r=w._result(RN,STAMP);r['index_attempts']=[{'http_status':429}]
        self.assertNotIn('public_press_fallback',w._with_public_press_fallback(RN,r,NOW,lambda u:self.fail('unexpected network')))
    def test_primary_missing_then_official_backup(self):
        calls=[]
        def fetch(u):
            calls.append(u);return idx(RU,RT) if u==RI else article(RN) if u==RU else SHELL
        r=w.collect_one(RN,STAMP,fetch,public_press_fallback=True)
        self.assertEqual(len(r['notices']),1);self.assertEqual(r['status'],'ok');self.assertEqual(calls[-2:],[RI,RU]);self.assertEqual(r['public_press_fallback']['accepted_bulletins'],1)
        self.assertEqual(w._safe_source_result(RN,r,STAMP)['notices'],r['notices'])
    def test_sat_fallback_without_primary(self):
        def fetch(u):return idx(TU,TT) if u==TI else article(SAT) if u==TU else SHELL
        r=w.collect_one(SAT,STAMP,fetch,public_press_fallback=True);self.assertEqual(r['status'],'ok');self.assertEqual(len(r['notices']),1)
    def test_readable_backup_not_a_live_state(self):
        r=w.collect_one(RN,STAMP,lambda u:idx(RU,'Viedma: trabajos de ampliación de la red de agua') if u==RI else SHELL,public_press_fallback=True)
        self.assertEqual(r['status'],'unverified');self.assertFalse(r['notices']);h=w.source_health_summary({RN:r});self.assertEqual(h['official_public_press_fallback_readable'],[RN]);self.assertEqual(h['readable_sources_without_accepted_bulletins'],[RN]);self.assertNotIn(RN,h['unverified_without_readable_index'])
    def test_fallback_403(self):
        calls=[]
        def fetch(u):
            calls.append(u);raise http(u,403)
        r=w._with_public_press_fallback(RN,w._result(RN,STAMP),NOW,fetch);self.assertEqual(calls,[RI]);self.assertEqual(r['public_press_fallback']['http_status'],403);self.assertFalse(r['notices'])
    def test_fallback_429_stops_after_first_article(self):
        calls=[]
        def fetch(u):
            calls.append(u)
            if u==RI:return idx(RU,RT)+idx(RU.replace('63100','63101'),RT)
            raise http(u,429)
        r=w._with_public_press_fallback(RN,w._result(RN,STAMP),NOW,fetch);self.assertEqual(calls,[RI,RU]);self.assertTrue(r['rate_limited']);self.assertFalse(r['notices'])
    def test_max_two_articles(self):
        calls=[]
        def fetch(u):
            calls.append(u);return ''.join(idx(RU.replace('63100',str(63100+i)),RT) for i in range(5)) if u==RI else article(RN,day='24 de noviembre de 2026')
        r=w._with_public_press_fallback(RN,w._result(RN,STAMP),NOW,fetch);self.assertEqual(len(calls),3);self.assertEqual(r['public_press_fallback']['articles_deferred_by_budget'],3)
    def test_fallback_does_not_change_other_six_priorities(self):
        for key in ('aysam_mendoza','aguas_santafesinas','osse_san_juan_prensa','parana_radio_municipal_agua','santa_rosa_municipal_lp','aosc_corrientes_regulador'):
            r=w._result(key,STAMP);self.assertIs(w._with_public_press_fallback(key,r,NOW,lambda u:self.fail('unexpected network')),r)
    def test_production_collection_calls_backup(self):
        def fetch(u):return idx(RU,RT) if u==RI else article(RN) if u==RU else idx(TU,TT) if u==TI else article(SAT) if u==TU else SHELL
        with patch.object(w,'fetch_html',side_effect=fetch),patch.object(w,'sleep',return_value=None):
            report=w.collect_water(STAMP)
        self.assertEqual(len(report['sources']),30);self.assertEqual(len(report['notices']),2);self.assertFalse(report['notifications_enabled']);self.assertFalse(report['android_display_enabled'])
        self.assertEqual(set(report['source_health']['official_public_press_fallback_readable']),{RN,SAT})
        rows=summary.summary_lines(report);self.assertEqual(len(rows),33);self.assertEqual(json.loads(rows[1])['revision'],'WATER-SUMMARY-v5.91');r=next(json.loads(row) for row in rows[2:-1] if json.loads(row)['fuente']==RN);self.assertEqual(r['respaldo_prensa']['accepted_bulletins'],1)
    def test_santa_fe_summary_discloses_account_lookup(self):
        report=w.collect_water(STAMP,lambda u:'<a href="/contacto">Contacto</a>')
        r=next(json.loads(row) for row in summary.summary_lines(report)[2:-1] if json.loads(row)['fuente']=='aguas_santafesinas')
        self.assertTrue(r['consulta_domicilio_por_cuenta']);self.assertEqual(r['estado'],'unverified')
