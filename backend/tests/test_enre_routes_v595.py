import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import collector
from change_tracking import compare_feeds

NOW = '2026-12-06T23:52:00Z'
OLD = '2026-12-06T22:52:00Z'
PRIMARY = collector.FEEDS['edenor']
BACKUP = collector.ENRE_ALTERNATE + 'data_EDN.js'


def document(**overrides):
    d = {'empresa': 'EDENOR S.A.', 'ultimaActualizacion': '2026/12/06 20:50',
         'totalUsuariosSinSuministro': 12, 'cortesServicioMedia': [],
         'cortesServicioBaja': [{'partido': 'MORENO', 'localidad': 'LA REJA', 'usuarios': 12}],
         'cortesProgramados': [], 'cortesPreventivos': []}
    d.update(overrides)
    return d


class Response(io.BytesIO):
    def __init__(self, url, data, *, headers=None, status=200):
        super().__init__(data if isinstance(data, bytes) else ('var data = ' + json.dumps(data) + ';').encode())
        self.url, self.headers, self.status = url, headers or {}, status

    def geturl(self):
        return self.url


def error(code):
    return HTTPError(PRIMARY, code, 'test', {}, None)


class RouteTests(unittest.TestCase):
    def fetch(self, *responses, url=PRIMARY):
        with patch.object(collector, 'urlopen', side_effect=responses) as req, patch.object(collector, 'now_utc', return_value=NOW):
            result = collector.fetch_js(url)
            self.calls = [call.args[0].full_url for call in req.call_args_list]
            return result

    def test_primary_success_no_extra_request(self):
        d = self.fetch(Response(PRIMARY, document()))
        self.assertEqual(self.calls, [PRIMARY])
        self.assertEqual(d.actual_url, PRIMARY)

    def test_connection_refused_fallback_fresh(self):
        d = self.fetch(URLError(ConnectionRefusedError(111, 'refused')), Response(BACKUP, document()))
        self.assertEqual(self.calls, [PRIMARY, BACKUP])
        self.assertEqual(d.actual_url, BACKUP)
        self.assertEqual(d.updated_at, '2026-12-06T23:50:00Z')
        self.assertEqual([a['result'] for a in d.attempts], ['error', 'accepted'])

    def test_edesur_backup(self):
        primary = collector.FEEDS['edesur']
        backup = collector.ENRE_ALTERNATE + 'data_EDS.js'
        d = self.fetch(URLError('refused'), Response(backup, document(empresa='EDESUR S.A.')), url=primary)
        self.assertEqual(d.actual_url, backup)

    def test_old_schema_invalid_fallback(self):
        d = self.fetch(Response(PRIMARY, {'message': 'unavailable'}), Response(BACKUP, document()))
        self.assertEqual(d.actual_url, BACKUP)

    def test_redirect_requires_backup_validation(self):
        with self.assertRaises(collector.EnreRoutesUnavailable):
            self.fetch(Response(BACKUP, document(ultimaActualizacion='2026/12/05 20:50')),
                       Response(BACKUP, document(ultimaActualizacion='2026/12/05 20:50')))

    def test_external_redirect_rejected(self):
        with self.assertRaises(collector.EnreRoutesUnavailable):
            self.fetch(URLError('refused'), Response('https://example.org/fake.js', document()))

    def test_explicit_denial_or_rate_limit_no_alternate(self):
        for code in (401, 403, 429):
            with self.subTest(code=code), patch.object(collector, 'urlopen', side_effect=error(code)) as req:
                with self.assertRaises(collector.EnreRoutesUnavailable) as exc:
                    collector.fetch_js(PRIMARY)
                self.assertEqual(req.call_count, 1)
                self.assertEqual(exc.exception.attempts[0]['http_status'], code)

    def test_both_failed_preserve_diagnostics(self):
        with self.assertRaises(collector.EnreRoutesUnavailable) as exc:
            self.fetch(URLError('refused'), error(404))
        self.assertEqual(len(exc.exception.attempts), 2)
        self.assertEqual(exc.exception.attempts[1]['http_status'], 404)

    def test_old_or_future_backup_rejected(self):
        for stamp in ('2026/12/05 20:50', '2026/12/06 21:30'):
            with self.subTest(stamp=stamp), self.assertRaises(collector.EnreRoutesUnavailable):
                self.fetch(URLError('refused'), Response(BACKUP, document(ultimaActualizacion=stamp)))

    def test_time_only_requires_date_evidence(self):
        with self.assertRaises(collector.EnreRoutesUnavailable):
            self.fetch(URLError('refused'), Response(BACKUP, document(ultimaActualizacion='20:50')))

    def test_time_only_recent_last_modified(self):
        d = self.fetch(URLError('refused'), Response(BACKUP, document(ultimaActualizacion='20:50 hs'), headers={'Last-Modified': 'Sun, 06 Dec 2026 23:51:00 GMT'}))
        self.assertEqual(d.updated_at, '2026-12-06T23:50:00Z')

    def test_time_only_mismatched_or_old_header(self):
        for header in ('Sat, 05 Dec 2026 23:51:00 GMT', 'Sun, 06 Dec 2026 23:25:00 GMT'):
            with self.subTest(header=header), self.assertRaises(collector.EnreRoutesUnavailable):
                self.fetch(URLError('refused'), Response(BACKUP, document(ultimaActualizacion='20:50'), headers={'Last-Modified': header}))

    def test_separate_date_and_time(self):
        d = self.fetch(URLError('refused'), Response(BACKUP, document(fechaActualizacion='06/12/2026', ultimaActualizacion='20:50')))
        self.assertEqual(d.updated_at, '2026-12-06T23:50:00Z')

    def test_wrong_company_or_incomplete_schema_rejected(self):
        for d in (document(empresa='EDESUR'), document(cortesServicioMedia=None), document(cortesServicioBaja=[{'usuarios': 12}]), document(cortesServicioBaja=[{'localidad':'PILAR','usuarios':'?'}])):
            with self.subTest(d=d), self.assertRaises(collector.EnreRoutesUnavailable):
                self.fetch(URLError('refused'), Response(BACKUP, d))

    def test_empty_snapshot_requires_zero(self):
        for total in (None, 12):
            with self.subTest(total=total), self.assertRaises(collector.EnreRoutesUnavailable):
                self.fetch(URLError('refused'), Response(BACKUP, document(cortesServicioBaja=[], totalUsuariosSinSuministro=total)))
        d = self.fetch(URLError('refused'), Response(BACKUP, document(cortesServicioBaja=[], totalUsuariosSinSuministro=0)))
        self.assertEqual(collector.parse_enre(d, 'edenor', NOW), [])

    def test_html_not_executed(self):
        with self.assertRaises(collector.EnreRoutesUnavailable):
            self.fetch(URLError('refused'), Response(BACKUP, b'<html>access denied</html>'))

    def test_route_change_skips_comparison(self):
        previous = {'generated_at':OLD, 'alerts':[], 'sources':{'edenor':{'status':'ok','url':PRIMARY}}}
        current = {'generated_at':NOW, 'alerts':collector.parse_enre(document(), 'edenor', NOW), 'sources':{'edenor':{'status':'ok','url':BACKUP}}}
        diff = compare_feeds(previous, current)
        self.assertIn('edenor', diff['providers_skipped'])
        self.assertEqual(diff['new_in_publication_count'], 0)


def water(stamp=OLD, **overrides):
    result = {'schema_version':1, 'category':'agua', 'country':'Argentina',
              'coverage_kind':'public_official_notices_not_live_state',
              'generated_at':stamp,'notifications_enabled':False, 'sources':{}, 'notices':[]}
    result.update(overrides)
    return result


class PreservationTests(unittest.TestCase):
    def run_collect(self, previous=None, independent=None, fetch=None):
        with TemporaryDirectory() as folder:
            dest = Path(folder)/'feed.json'
            if previous is not None:
                dest.write_text(json.dumps(previous), encoding='utf-8')
            if independent is not None:
                dest.with_name('water_feed.json').write_text(json.dumps(independent), encoding='utf-8')
            with patch.object(collector,'now_utc',return_value=NOW), patch.object(collector,'fetch_js',side_effect=fetch or URLError('refused')):
                collector.collect(dest, Path(folder)/'manual.json', Path(folder)/'public.json', fetch_banking=lambda t: {})
            return json.loads(dest.read_text(encoding='utf-8'))

    def test_both_electricity_failed_preserve_water_without_refresh(self):
        w = water()
        d = self.run_collect({'water_services':w})
        self.assertEqual(d['water_services'], w)
        self.assertTrue(all(s['status']=='error' for s in d['sources'].values()))
        self.assertEqual(d['alerts'], [])
        self.assertEqual(d['notification_events']['events'], [])

    def test_recover_newer_independent_water(self):
        w = water('2026-12-06T23:30:00Z')
        d = self.run_collect({'water_services':water()}, w)
        self.assertEqual(d['water_services'], w)

    def test_invalid_or_future_water_not_copied(self):
        for w in (water('2026-12-07T00:00:00Z'), water(notifications_enabled=True), water(notices=[{'category':'agua','notification_allowed':True}])):
            with self.subTest(w=w):
                d = self.run_collect({'water_services':w})
                self.assertNotIn('water_services', d)

    def test_route_success_in_feed_uses_actual_source(self):
        backup = collector.EnreDocument(document(), BACKUP, [{'url':BACKUP,'result':'accepted'}], '2026-12-06T23:50:00Z')
        d = self.run_collect(fetch=[backup, URLError('refused')])
        self.assertEqual(d['sources']['edenor']['url'], BACKUP)
        self.assertEqual(d['sources']['edenor']['publication_updated_at'], backup.updated_at)
        self.assertEqual(d['alerts'][0]['source_url'], BACKUP)
        self.assertEqual(d['sources']['edesur']['status'], 'error')

    def test_route_failure_attempts_in_feed(self):
        attempts = [{'url':PRIMARY,'result':'error','error':'Connection refused'}, {'url':BACKUP,'result':'error','error':'HTTP 404'}]
        d = self.run_collect(fetch=collector.EnreRoutesUnavailable(attempts))
        self.assertEqual(d['sources']['edenor']['attempts'], attempts)
        self.assertEqual(d['sources']['edenor']['status'], 'error')

if __name__ == '__main__':
    unittest.main()
