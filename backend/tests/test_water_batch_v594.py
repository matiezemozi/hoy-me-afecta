"""Only extend ARSA's bounded official backup when the primary is stale."""
import json
import sys
import unittest
from pathlib import Path
from urllib.error import HTTPError, URLError
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import water_notices as w
import resumir_agua_v590 as summary

STAMP='2026-12-06T22:33:33Z'
NOW=w.checked_instant(STAMP)
KEY='aguas_rionegrinas_arsa'
BASE=w.SOURCES[KEY][2]
INDEX=w._PRESS_FALLBACKS[KEY]['index']
URL='https://rionegro.gov.ar/articulo/63300/viedma-corte-de-agua'
TITLE='Viedma: Aguas Rionegrinas informa un corte de agua potable'
BODY='Aguas Rionegrinas informa que por la reparación de una cañería habrá un corte de agua potable en sectores de Viedma durante la tarde.'

def listing(url=URL,title=TITLE):return f'<a href="{url}">{title}</a>'
def article(day='6 de diciembre de 2026',body=BODY):return f'<h1>{TITLE}</h1><h6>Fecha: {day}</h6><p>{body}</p>'
def stale(key=KEY):
    r=w._result(key,STAMP)
    r.update(status='stale',article_links_seen=4,articles_checked=0,latest_published_date='2026-12-03',index_attempts=[{'url':BASE,'result':'article_links_found'}])
    return r

class StaleArsa594(unittest.TestCase):
    def run_backup(self,day='6 de diciembre de 2026',body=BODY):
        calls=[]
        def fetch(url):
            calls.append(url)
            return listing() if url==INDEX else article(day,body)
        r=w._with_public_press_fallback(KEY,stale(),NOW,fetch)
        self.assertEqual(calls,[INDEX,URL])
        return r
    def test_recovers_recent_official_notice(self):
        r=self.run_backup();self.assertEqual(r['status'],'ok');self.assertEqual(len(r['notices']),1);self.assertEqual(r['latest_published_date'],'2026-12-06');self.assertEqual(r['public_press_fallback']['primary_latest_published_date'],'2026-12-03');self.assertEqual(r['public_press_fallback']['trigger'],'primary_stale');self.assertEqual(r['notices'][0]['source_url'],URL);self.assertEqual(r['notices'][0]['status'],'publication_only_not_live');self.assertFalse(r['notices'][0]['notification_allowed']);self.assertEqual(w._safe_source_result(KEY,r,STAMP)['notices'],r['notices']);self.assertEqual(w.source_health_summary({KEY:r})['primary_technical_access'][KEY],'readable')
    def test_collector_old_primary_index_then_backup(self):
        from unittest.mock import patch
        old_url='https://aguasrionegrinas.com/viedma-trabajos-en-la-red-de-agua/'
        calls=[]
        def fetch(u):
            calls.append(u)
            if u==BASE:return '<div>3 diciembre, 2026</div>'+listing(old_url,TITLE)
            if u==INDEX:return listing()
            if u==URL:return article()
            return '<p>Sin novedades</p>'
        with patch.object(w,'fetch_html',side_effect=fetch),patch.object(w,'sleep',return_value=None):
            report=w.collect_water(STAMP)
        r=report['sources'][KEY];self.assertEqual(r['status'],'ok');self.assertEqual(r['articles_checked'],0);self.assertEqual(r['article_links_skipped_old'],1);self.assertNotIn(old_url,calls);self.assertEqual(len(report['notices']),1);self.assertEqual(len(report['sources']),30)
        import verify_water_merge
        before=json.loads((Path(__file__).resolve().parents[2]/'docs'/'feed.json').read_text());after=dict(before,water_services=report)
        self.assertEqual(verify_water_merge.verify(before,after,report)['water_sources'],30)
    def test_old_backup_keeps_stale(self):
        r=self.run_backup('3 de diciembre de 2026');self.assertEqual(r['status'],'stale');self.assertFalse(r['notices']);self.assertEqual(r['public_press_fallback']['article_attempts'][0]['result'],'outside_publication_window')
    def test_future_publication_rejected(self):
        r=self.run_backup('7 de diciembre de 2026');self.assertEqual(r['status'],'stale');self.assertFalse(r['notices'])
    def test_negative_impact_rejected(self):
        r=self.run_backup(body=BODY.replace('habrá','no habrá'));self.assertFalse(r['notices']);self.assertEqual(r['status'],'stale')
    def test_unrelated_works_rejected(self):
        r=self.run_backup(body='Aguas Rionegrinas inició trabajos para ampliar la red de agua potable de Viedma.');self.assertFalse(r['notices'])
    def test_primary_accepted_no_extra_call(self):
        r=stale();r['status']='ok';r['notices']=[{'id':'x'}];self.assertNotIn('public_press_fallback',w._with_public_press_fallback(KEY,r,NOW,lambda u:self.fail('unexpected')))
    def test_other_stale_sources_unchanged(self):
        for k in w._PRESS_FALLBACKS:
            if k!=KEY:self.assertNotIn('public_press_fallback',w._with_public_press_fallback(k,stale(k),NOW,lambda u:self.fail('unexpected')))
    def test_unverified_with_links_unchanged(self):
        r=stale();r['status']='unverified';self.assertNotIn('public_press_fallback',w._with_public_press_fallback(KEY,r,NOW,lambda u:self.fail('unexpected')))
    def test_no_fallback_after_rate_limit(self):
        r=stale();r['source_attempts']=[{'http_status':429}];self.assertNotIn('public_press_fallback',w._with_public_press_fallback(KEY,r,NOW,lambda u:self.fail('unexpected')))
    def test_no_fallback_after_budget(self):
        r=stale();r['source_attempts']=[{'error_type':'SourceFetchBudgetExceeded'}];self.assertNotIn('public_press_fallback',w._with_public_press_fallback(KEY,r,NOW,lambda u:self.fail('unexpected')))
    def test_backup_403_is_not_retried(self):
        calls=[]
        def fetch(u):calls.append(u);raise HTTPError(u,403,'fixture',None,None)
        r=w._with_public_press_fallback(KEY,stale(),NOW,fetch);self.assertEqual(calls,[INDEX]);self.assertEqual(r['status'],'stale');self.assertEqual(r['public_press_fallback']['http_status'],403)
    def test_backup_connection_failure_preserves_primary(self):
        def fetch(u):raise URLError('fixture')
        r=w._with_public_press_fallback(KEY,stale(),NOW,fetch);self.assertEqual(r['status'],'stale');self.assertEqual(w.source_health_summary({KEY:r})['primary_technical_access'][KEY],'readable')
    def test_backup_429_stops_articles(self):
        calls=[]
        def fetch(u):
            calls.append(u)
            if u==INDEX:return listing()+listing(URL.replace('63300','63301'))
            raise HTTPError(u,429,'fixture',None,None)
        r=w._with_public_press_fallback(KEY,stale(),NOW,fetch);self.assertEqual(calls,[INDEX,URL]);self.assertTrue(r['rate_limited']);self.assertFalse(r['notices'])
    def test_two_article_limit(self):
        calls=[]
        def fetch(u):
            calls.append(u)
            return ''.join(listing(URL.replace('63300',str(63300+i))) for i in range(5)) if u==INDEX else article('3 de diciembre de 2026')
        r=w._with_public_press_fallback(KEY,stale(),NOW,fetch);self.assertEqual(len(calls),3);self.assertEqual(r['public_press_fallback']['articles_deferred_by_budget'],3)
    def test_no_repeat_same_backup(self):
        r=self.run_backup('3 de diciembre de 2026');self.assertIs(w._with_public_press_fallback(KEY,r,NOW,lambda u:self.fail('unexpected')),r)
    def test_summary_distinguishes_primary_from_backup(self):
        r=self.run_backup();report=w.collect_water(STAMP,lambda u:'<p>Sin novedades</p>');report['sources'][KEY]=r;report['notices']=list(r['notices']);report['source_health']=w.source_health_summary(report['sources']);lines=summary.summary_lines(report);self.assertEqual(len(lines),33);header=json.loads(lines[1]);self.assertEqual(header['revision'],'WATER-SUMMARY-v5.94');self.assertEqual(header['revision_recolector'],'WATER-COLLECTOR-v5.94');self.assertFalse(header['notificaciones_agua']);row=next(json.loads(x) for x in lines[2:-1] if json.loads(x)['fuente']==KEY);self.assertEqual(row['respaldo_prensa']['trigger'],'primary_stale');self.assertEqual(row['acceso_primario'],'readable');self.assertEqual(row['respaldo_prensa']['primary_status'],'stale')

if __name__=='__main__':unittest.main()
