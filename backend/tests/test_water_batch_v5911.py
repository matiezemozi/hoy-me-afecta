"""ARSA calendar consistency regression, based on the 1 December notice."""
import sys
import unittest
import json
from pathlib import Path
from datetime import date
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import water_notices as w
import resumir_agua_v590 as summary

STAMP='2026-12-02T18:13:45Z'
NOW=w.checked_instant(STAMP)
URL='https://aguasrionegrinas.com/bariloche-aguas-rionegrinas-realiza-trabajos-de-optimizacion-en-la-planta-de-captacion-de-manantiales/'
KEY='aguas_rionegrinas_arsa'
TITLE='Bariloche: Aguas Rionegrinas realiza trabajos de optimización en la planta de captación de Manantiales'
# Short synthetic fixture preserving the contradictory weekday/day pairs
# of the official notice, not a copy of the complete news article.
INTRO='Aguas Rionegrinas llevará adelante este miércoles 2 de diciembre trabajos de renovación de equipos de bombeo de la planta de captación de Manantiales, en Bariloche.'
MID='Se prevé una nueva perforación para mejorar la producción de agua potable.'
IMPACT='Por este motivo, este jueves 2, entre las 10 y las 16 horas, se registrará baja presión de agua en sectores del centro y este de la ciudad.'

def article(impact=IMPACT, extra=''):
    return f'<h1>{TITLE}</h1>1 diciembre, 2026<p>{INTRO}</p><p>{MID}</p><p>{impact}</p>{extra}'

class ArsaCalendarConsistency(unittest.TestCase):
    def notice(self, html):
        notes, day=w._arsa_article(html,URL,NOW)
        self.assertEqual(day,date(2026,12,1));self.assertEqual(len(notes),1)
        return notes[0]
    def test_real_shape_conflict_not_schedule(self):
        n=self.notice(article());self.assertEqual(n['status'],'publication_only_not_live');self.assertEqual(n['kind'],'water_service_bulletin');self.assertTrue(n['reported_calendar_conflict']);self.assertNotIn('scheduled_date',n)
    def test_no_times_from_conflicting_day(self):
        n=self.notice(article());self.assertIsNone(n['scheduled_start']);self.assertIsNone(n['scheduled_end']);self.assertNotIn('scheduled_end_estimate',n);self.assertFalse(n['notification_allowed'])
    def test_corrected_weekday_keeps_schedule(self):
        n=self.notice(article(IMPACT.replace('jueves','miércoles')));self.assertEqual(n['status'],'scheduled_not_confirmed');self.assertEqual(n['scheduled_date'],'2026-12-02');self.assertNotIn('reported_calendar_conflict',n)
    def test_explicit_month_conflict(self):
        self.assertTrue(self.notice(article(IMPACT.replace('jueves 2,','jueves 2 de diciembre,')))['reported_calendar_conflict'])
    def test_different_month_not_same_day_conflict(self):
        self.assertFalse(w._arsa_impact_day_conflict([IMPACT.replace('jueves 2,','jueves 2 de enero,')],date(2026,12,2)))
    def test_office_hours_not_calendar_conflict(self):
        n=self.notice(article(IMPACT.replace('jueves','miércoles'),'<p>La oficina de atención al público abre este jueves 2 entre las 10 y las 16 horas.</p>'));self.assertNotIn('reported_calendar_conflict',n)
    def test_negated_impact_not_conflict(self):
        self.assertFalse(w._arsa_impact_day_conflict(['Este jueves 2 no habrá baja presión de agua potable en el centro de la ciudad.'],date(2026,12,2)))
    def test_conflict_remains_valid_publication_in_aggregate_and_summary(self):
        def fetch(url):
            if url==w.SOURCES[KEY][2]: return f'<h4><a href="{URL}">{TITLE}</a></h4>'
            if url==URL: return article()
            return '<p>Sin registros publicados</p>'
        report=w.collect_water(STAMP,fetcher=fetch)
        self.assertEqual(len(report['sources']),30)
        self.assertEqual(len(report['sources'][KEY]['notices']),1)
        self.assertIn(report['sources'][KEY]['notices'][0],report['notices'])
        self.assertFalse(report['notifications_enabled']);self.assertFalse(report['android_display_enabled'])
        rows=[json.loads(x) for x in summary.summary_lines(report)[2:-1]]
        entry=next(r for r in rows if r['fuente']==KEY)['localidades'][0]
        self.assertTrue(entry['calendario_inconsistente']);self.assertIsNone(entry['programado'])

if __name__=='__main__': unittest.main()
