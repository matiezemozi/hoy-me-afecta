"""Collect ENRE electricity outages and optional documented bus notices.

Important: data_EDN.js/data_EDS.js are *undocumented* sources. Their schema and
availability can change; the program records errors instead of guessing.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import hashlib
import json
from pathlib import Path
import re
import unicodedata
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import json5

from bank_calendar import banking_calendar, refresh_official_calendar
from public_notices import import_public_notices
from subte_status import collect_subte
from change_tracking import compare_feeds
from notification_events import journal
from rail_notices import collect_rail_notices
from salta_outages import collect_edesa_salta
from provincial_outages import collect_provincial, PROVIDERS
from epen_neuquen import collect_epen
from dpec_corrientes import collect_dpec
from enersa_entre_rios import collect_enersa
from buenos_aires_work import collect_buenos_aires, SOURCES as BUENOS_AIRES_WORK_SOURCES

BASE = 'https://www.enre.gov.ar/paginacorte/js/'
FEEDS = {'edenor': BASE + 'data_EDN.js', 'edesur': BASE + 'data_EDS.js'}
MAX_BYTES = 4_000_000
ENRE_ALTERNATE = 'https://cortes.enre.gov.ar/paginacorte/js/'
ENRE_MAX_FALLBACK_AGE = timedelta(minutes=45)
ENRE_LOCAL_TIME = ZoneInfo('America/Argentina/Buenos_Aires')
ENRE_ROUTE_REVISION = 'ENRE-HTTPS-ROUTES-v5.95'


def now_utc():
    return datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00','Z')


def unpack_js(js):
    """Reject executable JS; only accept a single assignment to data."""
    text = js.lstrip('\ufeff').strip()
    match = re.match(r'^(?:var|let|const)\s+data\s*=\s*', text)
    if not match:
        raise ValueError('Se esperaba una asignación var data = …')
    payload = text[match.end():].strip().rstrip(';').strip()
    parsed = json5.loads(payload)
    if not isinstance(parsed, dict):
        raise ValueError('El contenido del ENRE no es un objeto')
    return parsed


class EnreDocument(dict):
    """Keep routing diagnostics out of the original JSON schema."""
    def __init__(self, document, url, attempts, updated_at=None):
        super().__init__(document)
        self.actual_url = url
        self.attempts = attempts
        self.updated_at = updated_at


class EnreRoutesUnavailable(ValueError):
    def __init__(self, attempts):
        self.attempts = attempts
        super().__init__('; '.join(f"{urlsplit(a['url']).hostname}: {a.get('error', a['result'])}"
                                   for a in attempts))


def _enre_count(value):
    if isinstance(value, bool):
        raise ValueError('Cantidad ENRE invalida')
    text = str(value).strip()
    if re.fullmatch(r'[0-9]{1,3}(?:\.[0-9]{3})+', text):
        text = text.replace('.', '')
    if not re.fullmatch(r'[0-9]+', text):
        raise ValueError('Cantidad ENRE no numerica')
    return int(text)


def _enre_fresh_timestamp(document, headers, now):
    """Never date a backup snapshot from its download time or restoration estimates.

    A time-only label needs a fresh Last-Modified date and agreement with it.
    Full publication timestamps may instead establish the date directly.
    """
    fields = {re.sub(r'[^a-z0-9]', '', normal(k)): v for k, v in document.items()}
    raw = fields.get('ultimaactualizacion') or fields.get('fechaactualizacion')
    if not isinstance(raw, str):
        raise ValueError('Respaldo sin fecha/hora de actualizacion explicita')
    raw = re.sub(r'\s*(?:hs\.?|h)\s*$', '', raw.strip(), flags=re.I)
    date_field = fields.get('fechaactualizacion')
    time_only = re.fullmatch(r'\d{1,2}:\d{2}(?::\d{2})?', raw)
    if time_only and isinstance(date_field, str) and re.fullmatch(r'\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}/\d{1,2}/\d{4}', date_field.strip()):
        raw = date_field.strip() + ' ' + raw
        time_only = None
    stamp = None
    if time_only:
        modified = headers.get('Last-Modified')
        if not modified:
            raise ValueError('Respaldo con hora sin fecha verificable (Last-Modified ausente)')
        modified = parsedate_to_datetime(modified)
        if modified.tzinfo is None:
            raise ValueError('Last-Modified sin zona horaria')
        modified = modified.astimezone(timezone.utc)
        if not -timedelta(minutes=2) <= now - modified <= ENRE_MAX_FALLBACK_AGE:
            raise ValueError('Last-Modified antiguo o futuro')
        local_date = modified.astimezone(ENRE_LOCAL_TIME).date()
        clock = datetime.strptime(raw, '%H:%M:%S' if raw.count(':') == 2 else '%H:%M').time()
        candidates = [datetime.combine(local_date + timedelta(days=d), clock, ENRE_LOCAL_TIME).astimezone(timezone.utc)
                      for d in (-1, 0, 1)]
        stamp = min(candidates, key=lambda value: abs(value - modified))
        if abs(stamp - modified) > timedelta(minutes=15):
            raise ValueError('Hora publicada no coincide con Last-Modified')
    else:
        try:
            stamp = datetime.fromisoformat(raw.replace('Z', '+00:00')) if re.search(r'\d:\d{2}', raw) else None
        except ValueError:
            stamp = None
        if stamp is None:
            for fmt in ('%Y/%m/%d %H:%M', '%Y/%m/%d %H:%M:%S', '%d/%m/%Y %H:%M', '%d/%m/%Y %H:%M:%S'):
                try:
                    stamp = datetime.strptime(raw, fmt)
                    break
                except ValueError:
                    continue
        if stamp is None:
            raise ValueError('Fecha de actualizacion del respaldo no reconocida')
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=ENRE_LOCAL_TIME)
        stamp = stamp.astimezone(timezone.utc)
    if not -timedelta(minutes=2) <= now - stamp <= ENRE_MAX_FALLBACK_AGE:
        raise ValueError('Publicacion del respaldo antigua o futura')
    return stamp.isoformat(timespec='seconds').replace('+00:00', 'Z')


def _validate_enre_backup(document, company, headers, now):
    """New host is a candidate, not an assumed equivalent live API."""
    fields = {re.sub(r'[^a-z0-9]', '', normal(k)): v for k, v in document.items()}
    name = fields.get('empresa')
    if name is not None and not re.match(r'^' + company + r'(?:\b|$)', normal(name).strip()):
        raise ValueError('Empresa del respaldo no coincide')
    lists = [(path, rows) for path, rows in incident_lists(document)
             if any(word in normal(path.split()[-1]) for word in ('corte', 'interrup', 'preventiv'))]
    if not (any('media' in normal(path) for path, _ in lists) and
            any('baja' in normal(path) for path, _ in lists)):
        raise ValueError('Respaldo sin listas de media y baja tension verificables')
    for _, rows in lists:
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError('Registro ENRE invalido en respaldo')
            record = {normal(k): v for k, v in row.items()}
            if not (str(record.get('partido') or '').strip() or
                    str(record.get('localidad') or record.get('barrio') or '').strip()):
                raise ValueError('Registro ENRE sin localidad en respaldo')
            _enre_count(record.get('usuarios', record.get('usuariosafectados')))
    if not any(rows for _, rows in lists):
        if _enre_count(fields.get('totalusuariossinsuministro')) != 0:
            raise ValueError('Respaldo vacio sin total cero confirmado')
    return _enre_fresh_timestamp(document, headers, now)


def fetch_js(url):
    """Try the known ENRE route then the candidate official cuts host.

    A refusal, missing file or invalid schema can trigger the backup. Respect
    401/403/429; never disable TLS, execute JS, or use unofficial mirrors.
    """
    company = next((key for key, known in FEEDS.items() if known == url), None)
    if company is None:
        raise ValueError('Ruta ENRE desconocida')
    backup = ENRE_ALTERNATE + url.rsplit('/', 1)[-1]
    allowed = (url, backup)
    attempts = []
    for candidate in allowed:
        info = {'url': candidate, 'result': 'error'}
        try:
            request = Request(candidate, headers={'User-Agent': 'HoyMeAfecta/0.1 (pilot; source citation)',
                                                  'Cache-Control': 'no-cache', 'Pragma': 'no-cache'})
            with urlopen(request, timeout=18) as response:
                actual = response.geturl()
                info['http_status'] = response.status
                if actual not in allowed:
                    raise ValueError('Redireccion ENRE fuera de rutas oficiales previstas')
                if actual != candidate:
                    info['resolved_url'] = actual
                if response.status != 200:
                    raise ValueError('Respuesta ENRE no es HTTP 200')
                raw = response.read(MAX_BYTES + 1)
                headers = response.headers
            if len(raw) > MAX_BYTES:
                raise ValueError('Fuente demasiado grande')
            doc = unpack_js(raw.decode('utf-8-sig', errors='strict'))
            if not incident_lists(doc):
                raise ValueError('No se reconocieron listas de cortes; revisar formato ENRE')
            info['schema_keys'] = [str(key)[:60] for key in list(doc)[:20]]
            updated_at = None
            if candidate == backup or actual == backup:
                updated_at = _validate_enre_backup(doc, company, headers, checked_datetime(now_utc()))
                info['publication_updated_at'] = updated_at
            info['result'] = 'accepted'
            attempts.append(info)
            return EnreDocument(doc, actual, attempts, updated_at)
        except Exception as exc:
            info['error'] = f'{type(exc).__name__}: {str(exc)[:180]}'
            if isinstance(exc, HTTPError):
                info['http_status'] = exc.code
            attempts.append(info)
            if isinstance(exc, HTTPError) and exc.code in (401, 403, 429):
                break
    raise EnreRoutesUnavailable(attempts)


def normal(value):
    return ''.join(c for c in unicodedata.normalize('NFKD', str(value or '').lower())
                   if not unicodedata.combining(c))


def label_for(path):
    p = normal(path)
    if 'programad' in p: return 'Corte programado'
    if 'preventiv' in p: return 'Corte preventivo'
    if 'baja' in p: return 'Interrupción de baja tensión'
    if 'media' in p: return 'Interrupción de media tensión'
    return 'Corte informado'


def incident_lists(document):
    """Discover incident arrays conservatively, tolerating minor key variations."""
    def walk(value, trail=()):
        if isinstance(value, dict):
            for key, item in value.items():
                yield from walk(item, trail + (str(key),))
        elif isinstance(value, list):
            path = ' '.join(trail)
            if any(word in normal(path) for word in ('cortes', 'interrup', 'preventiv')):
                yield path, value
            # Nested arrays can be present; only inspect nested dictionaries.
            for item in value:
                if isinstance(item, dict):
                    yield from walk(item, trail)
    return list(walk(document))


def parse_enre(document, company, fetched_at):
    lists = incident_lists(document)
    if not lists:
        raise ValueError('No se reconocieron listas de cortes; revisar formato ENRE')
    seen = set()
    alerts = []
    for path, items in lists:
        for item in items:
            if not isinstance(item, dict):
                continue
            lower = {normal(k): v for k, v in item.items()}
            partido = lower.get('partido', '')
            localidad = lower.get('localidad') or lower.get('barrio', '')
            if not partido and not localidad:
                continue
            title = label_for(path)
            normalizacion = lower.get('normalizacion') or lower.get('horaestimadadenormalizacion') or ''
            users = lower.get('usuarios') or lower.get('usuariosafectados') or ''
            zone = lower.get('calles') or ''
            if isinstance(zone, (list, dict)):
                zone = json.dumps(zone, ensure_ascii=False)
            entry = {
                'category': 'electricidad',
                'title': title,
                'company': company.title(),
                'partido': str(partido).strip(),
                'localidad': str(localidad).strip(),
                'users_affected': str(users).strip() if users != '' else None,
                'expected_restoration': (str(normalizacion).strip() if normalizacion and
                                     normal(normalizacion).strip() not in
                                     ('sin datos', 'sin dato', 's/d', 'n/d',
                                      'no informado', 'no informada', 'null', 'none', '-')
                                     else None),
                'zone_detail': str(zone).strip() if zone else None,
                'source_url': f'https://www.enre.gov.ar/paginacorte/tabla_cortes_{company}.html',
                'observed_at': fetched_at,
                'confirmation': 'Publicado por ENRE',
            }
            compact = json.dumps([company, title, partido, localidad, normalizacion, users, zone],
                                 ensure_ascii=False, sort_keys=True)
            entry['id'] = hashlib.sha256(compact.encode('utf-8')).hexdigest()[:16]
            if entry['id'] not in seen:
                seen.add(entry['id'])
                alerts.append(entry)
    return alerts


def checked_datetime(value):
    if not isinstance(value, str):
        raise ValueError('Fecha inexistente')
    date = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if date.tzinfo is None:
        raise ValueError('Se requiere zona horaria')
    return date.astimezone(timezone.utc)


def load_bus_alerts(path, generated_at):
    if not path.exists():
        return []
    notices = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(notices, list):
        raise ValueError('El archivo manual de colectivos debe ser una lista')
    output = []
    current = checked_datetime(generated_at)
    for item in notices:
        try:
            line = str(item['line']).strip()
            if not re.fullmatch(r'[0-9A-Za-z-]{1,12}', line):
                continue
            if item.get('country', 'Argentina') != 'Argentina':
                continue
            date = checked_datetime(item['verified_at'])
            end = checked_datetime(item['ends_at'])
            source = item['source_url']
            if not isinstance(source, str) or not source.startswith('https://'):
                continue
            if not (date <= current and (current - date).total_seconds() <= 86400 and end > current):
                continue
            if not item.get('title') or not item.get('description'):
                continue
            entry = {
                'id': 'bus-' + hashlib.sha256(json.dumps(item,sort_keys=True).encode()).hexdigest()[:14],
                'category': 'colectivo', 'country': 'Argentina', 'line': line,
                'branch': str(item.get('branch','')).strip(),
                'title': str(item['title']), 'description': str(item['description']),
                'observed_at': item['verified_at'], 'valid_until': item['ends_at'],
                'source_url': source, 'confirmation': 'Aviso documental cargado manualmente; verificar en la fuente',
            }
            output.append(entry)
        except (KeyError, ValueError, TypeError):
            continue
    return output


def _previous_water_snapshot(previous, dest, timestamp):
    """A general feed refresh must not erase a separately published water pilot."""
    candidates = []
    if isinstance(previous, dict):
        candidates.append(previous.get('water_services'))
    try:
        candidates.append(json.loads(dest.with_name('water_feed.json').read_text(encoding='utf-8')))
    except (OSError, ValueError, UnicodeError):
        pass
    valid = []
    now = checked_datetime(timestamp)
    for water in candidates:
        if not (isinstance(water, dict) and water.get('schema_version') == 1 and
                water.get('category') == 'agua' and water.get('country') == 'Argentina' and
                water.get('coverage_kind') == 'public_official_notices_not_live_state' and
                water.get('notifications_enabled') is False and
                isinstance(water.get('sources'), dict) and isinstance(water.get('notices'), list) and
                all(isinstance(n, dict) and n.get('category') == 'agua' and
                    n.get('notification_allowed') is False for n in water['notices'])):
            continue
        try:
            stamp = checked_datetime(water.get('generated_at'))
        except (TypeError, ValueError):
            continue
        if stamp <= now:
            valid.append((stamp, water))
    return max(valid, key=lambda pair: pair[0])[1] if valid else None


def collect(dest, manual, public_manual=None, *, fetch_subte=None, fetch_banking=None, fetch_rail=None, fetch_salta=None, fetch_provincial=None, fetch_epen=None, fetch_dpec=None, fetch_enersa=None, fetch_buenos_aires_work=None):
    previous = None
    if dest.exists():
        try:
            prior = json.loads(dest.read_text(encoding="utf-8"))
            if isinstance(prior, dict):
                previous = prior
        except (OSError, ValueError, UnicodeError):
            pass  # A damaged earlier report must not stop the new collection.
    timestamp = now_utc()
    output = {
        'schema_version': 1, 'generated_at': timestamp, 'alerts': [],
        'sources': {},
        'banking': fetch_banking(timestamp) if fetch_banking is not None else banking_calendar(),
        'coverage': {
            'trains': 'manual_notices_only',
            'train_publications': 'dated_official_news_only', 'bank_holidays': 'published_reference_2026',
            'bank_incidents': 'manual_notices_only', 'water': 'manual_notices_only',
            'traffic': 'manual_notices_only', 'public_operations': 'manual_public_impacts_only',
        },
        'transport': {'57': {
            'status': 'not_connected',
            'message': 'No hay conexión verificada con una fuente automática de estado de la línea 57.',
            'reference_url': 'https://www.argentina.gob.ar/sube/cuandosubo',
            'checked_at': timestamp,
        }},
    }
    water_snapshot = _previous_water_snapshot(previous, dest, timestamp)
    if water_snapshot is not None:
        output['water_services'] = water_snapshot
    # Salta: EDESA publishes scheduled maintenance, NOT live/unscheduled outages.
    # Kept separate from ENRE alerts so notifications cannot present plans as cuts.
    if fetch_salta is not None:
        try:
            output['edesa_salta'] = fetch_salta(timestamp)
        except Exception as exc:
            output['edesa_salta'] = {
                'status': 'unverified', 'province': 'Salta', 'notices': [],
                'checked_at': timestamp,
                'message': 'No se verificó EDESA: ' + type(exc).__name__}
    else:
        output['edesa_salta'] = {
            'status': 'not_checked', 'province': 'Salta', 'notices': [],
            'checked_at': timestamp}
    # New regional sources: scheduled work only, never enter live alerts/push.
    if fetch_provincial is not None:
        try:
            output['provincial_electricity'] = fetch_provincial(timestamp)
        except Exception as exc:
            output['provincial_electricity'] = {
                key: {'status': 'unverified', 'province': info[1],
                      'source_url': info[2], 'checked_at': timestamp, 'notices': [],
                      'message': 'No se pudo consultar: ' + type(exc).__name__}
                for key, info in PROVIDERS.items()}
    else:
        output['provincial_electricity'] = {
            key: {'status': 'not_checked', 'province': info[1],
                  'source_url': info[2], 'checked_at': timestamp, 'notices': []}
            for key, info in PROVIDERS.items()}
    # Neuquén: dated official EPEN bulletins, not reports of active outages.
    if fetch_epen is not None:
        try:
            output['epen_neuquen'] = fetch_epen(timestamp)
        except Exception as exc:
            output['epen_neuquen'] = {
                'status': 'unverified', 'province': 'Neuquén', 'company': 'EPEN',
                'checked_at': timestamp, 'notices': [],
                'message': 'No se verificó EPEN: ' + type(exc).__name__}
    else:
        output['epen_neuquen'] = {
            'status': 'not_checked', 'province': 'Neuquén', 'company': 'EPEN',
            'checked_at': timestamp, 'notices': []}
    # Corrientes: linked dated public DPEC bulletins, never live outages.
    if fetch_dpec is not None:
        try:
            output['dpec_corrientes'] = fetch_dpec(timestamp)
        except Exception as exc:
            output['dpec_corrientes'] = {
                'status': 'unverified', 'province': 'Corrientes', 'company': 'DPEC',
                'checked_at': timestamp, 'notices': [],
                'message': 'No se verifico DPEC: ' + type(exc).__name__}
    else:
        output['dpec_corrientes'] = {
            'status': 'not_checked', 'province': 'Corrientes', 'company': 'DPEC',
            'checked_at': timestamp, 'notices': []}
    # Entre Rios: dated public ENERSA bulletins only; not live outages.
    if fetch_enersa is not None:
        try:
            output['enersa_entre_rios'] = fetch_enersa(timestamp)
        except Exception as exc:
            output['enersa_entre_rios'] = {
                'status': 'unverified', 'province': 'Entre Rios', 'company': 'ENERSA',
                'checked_at': timestamp, 'notices': [],
                'message': 'No se verifico ENERSA: ' + type(exc).__name__}
    else:
        output['enersa_entre_rios'] = {
            'status': 'not_checked', 'province': 'Entre Rios', 'company': 'ENERSA',
            'checked_at': timestamp, 'notices': []}
    # Buenos Aires Province: EDEN/EDEA public works schedule only.
    # Never merge into ENRE live incidents or notification events.
    if fetch_buenos_aires_work is not None:
        try:
            output['buenos_aires_work'] = fetch_buenos_aires_work(timestamp)
        except Exception as exc:
            output['buenos_aires_work'] = {
                key: {'status': 'unverified', 'company': company,
                      'province': 'Buenos Aires', 'source_url': url,
                      'checked_at': timestamp, 'notices': [],
                      'message': 'No se verificó la fuente: ' + type(exc).__name__}
                for key, (company, url) in BUENOS_AIRES_WORK_SOURCES.items()}
    else:
        output['buenos_aires_work'] = {
            key: {'status': 'not_checked', 'company': company,
                  'province': 'Buenos Aires', 'source_url': url,
                  'checked_at': timestamp, 'notices': []}
            for key, (company, url) in BUENOS_AIRES_WORK_SOURCES.items()}
    output['coverage_argentina'] = {
        'country': 'Argentina', 'national_electricity_coverage': False,
        'electricity': [
            {'provider': 'Edenor', 'area': 'Concesión Edenor, AMBA', 'kind': 'published_outages'},
            {'provider': 'Edesur', 'area': 'Concesión Edesur, AMBA', 'kind': 'published_outages'},
            {'provider': 'EDESA', 'area': 'Provincia de Salta', 'kind': 'scheduled_only'},
            *[{'provider': info[0], 'area': 'Provincia de Buenos Aires',
               'kind': 'planned_network_work_may_interrupt_if_verified',
               'source_status': output['buenos_aires_work'][key]['status']}
              for key, info in BUENOS_AIRES_WORK_SOURCES.items()],
            {'provider': 'ENERSA', 'area': 'Provincia de Entre Rios',
             'kind': 'dated_planned_work_bulletins_if_verified',
             'source_status': output['enersa_entre_rios']['status']},
            {'provider': 'DPEC', 'area': 'Provincia de Corrientes',
             'kind': 'dated_planned_work_bulletins_if_verified',
             'source_status': output['dpec_corrientes']['status']},
            {'provider': 'EPEN', 'area': 'Provincia de Neuquén',
             'kind': 'dated_planned_work_bulletins_if_verified',
             'source_status': output['epen_neuquen']['status']},
            *[{'provider': info[0], 'area': 'Provincia de ' + info[1],
                'kind': 'scheduled_only_if_verified',
                'source_status': output['provincial_electricity'][key]['status']}
              for key, info in PROVIDERS.items()],
        ],
        'message': 'Fuera de las zonas y tipos indicados no hay cobertura eléctrica verificada.',
    }
    # Dated official railway publications are NOT live service statuses.
    # CLI explicitly opts into a network fetch; direct tests stay offline.
    if fetch_rail is not None:
        try:
            output['rail_official'] = fetch_rail(timestamp)
        except Exception as exc:
            output['rail_official'] = {
                'status': 'error', 'notices': [], 'checked_at': timestamp,
                'message': 'Error al consultar comunicados: ' + type(exc).__name__}
    else:
        output['rail_official'] = {'status': 'not_checked', 'notices': [],
                                   'checked_at': timestamp}
    # Existing tests do not perform network calls to the experimental subte source.
    # The CLI explicitly passes a fetcher; failures never become 'normal'.
    try:
        output['subte'] = (fetch_subte(timestamp) if fetch_subte is not None else {
            'status': 'not_checked', 'lines': [], 'checked_at': timestamp})
    except Exception as exc:
        output['subte'] = {'status': 'error', 'lines': [], 'checked_at': timestamp,
                           'message': f'{type(exc).__name__}: {str(exc)[:170]}'}
    for company, url in FEEDS.items():
        try:
            doc = fetch_js(url)
            items = parse_enre(doc, company, timestamp)
            actual_url = getattr(doc, 'actual_url', url)
            if actual_url != url:
                for item in items:
                    item['source_url'] = actual_url
            output['alerts'].extend(items)
            source = {'status': 'ok', 'url': actual_url, 'checked_at': timestamp, 'event_count': len(items)}
            if isinstance(doc, EnreDocument):
                source['route_revision'] = ENRE_ROUTE_REVISION
                source['attempts'] = doc.attempts
                if doc.updated_at:
                    source['publication_updated_at'] = doc.updated_at
            output['sources'][company] = source
        except Exception as exc:
            source = {'status': 'error', 'url': url, 'checked_at': timestamp,
                      'message': f'{type(exc).__name__}: {str(exc)[:350]}'}
            if isinstance(exc, EnreRoutesUnavailable):
                source['route_revision'] = ENRE_ROUTE_REVISION
                source['attempts'] = exc.attempts
            output['sources'][company] = source
    try:
        manual_alerts = load_bus_alerts(manual, timestamp)
        output['alerts'].extend(manual_alerts)
        for notice in manual_alerts:
            line = notice['line']
            if line not in output['transport']:
                output['transport'][line] = {
                    'status': 'not_connected',
                    'message': 'Sin conexión automática verificada con este operador.',
                    'checked_at': timestamp,
                }
            output['transport'][line]['documented_notices'] = (
                output['transport'][line].get('documented_notices', 0) + 1
            )
            # 'documented_notices' does not imply live vehicle data.
    except (ValueError, OSError) as exc:
        output['transport']['57']['manual_error'] = str(exc)[:150]
    try:
        notices = import_public_notices(
            public_manual or Path('manual/avisos_publicos.json'), timestamp)
        output['alerts'].extend(notices)
        output['public_notice_count'] = len(notices)
    except (ValueError, OSError) as exc:
        output['public_notice_error'] = str(exc)[:180]
        output['public_notice_count'] = 0
    output['change_tracking'] = compare_feeds(previous, output)
    output['notification_events'] = journal(previous, output)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(output, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f'Feed written to {dest}: {len(output["alerts"])} alerts')
    print('HMA ENRE v5.95 - INICIO RESUMEN')
    for company, source in output['sources'].items():
        print(json.dumps({'fuente': company, **source}, ensure_ascii=False))
    print('HMA ENRE v5.95 - FIN RESUMEN')
    edesa = output['edesa_salta']
    print(f'EDESA Salta (solo programados): {edesa["status"]}; futuros: {len(edesa.get("notices", []))}; examinados: {edesa.get("records_checked", "no verificado")}')
    for key, item in output['provincial_electricity'].items():
        print(f'{key}: {item["status"]}; futuros: {len(item.get("notices", []))}; examinados: {item.get("records_checked", "no verificado")}')
    for key, entry in output['buenos_aires_work'].items():
        print(f'{key}: {entry["status"]}; obras futuras: {len(entry.get("notices", []))}')
    dpec = output['dpec_corrientes']
    print(f'DPEC Corrientes (comunicados fechados): {dpec["status"]}; comunicados: {len(dpec.get("notices", []))}')
    enersa = output['enersa_entre_rios']
    print(f'ENERSA Entre Rios (comunicados fechados): {enersa["status"]}; comunicados: {len(enersa.get("notices", []))}')
    epen = output['epen_neuquen']
    print(f'EPEN Neuquén (comunicados fechados): {epen["status"]}; comunicados: {len(epen.get("notices", []))}')
    status = output['subte']
    print(f'subte CABA: {status["status"]}; {status.get("message", status.get("event_count", 0))}')
    print(f'Cambios ENRE: {output["change_tracking"]["status"]}; nuevos en publicación: {output["change_tracking"]["new_in_publication_count"]}')
    # Workflow remains successful when a provider is down so that the last
    # attempt is visible. No failure is converted to "no incidents".


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', default='docs/feed.json')
    parser.add_argument('--manual', default='manual/linea57_alertas.json')
    parser.add_argument('--public-manual', default='manual/avisos_publicos.json')
    args = parser.parse_args()
    collect(Path(args.output), Path(args.manual), Path(args.public_manual),
            fetch_subte=collect_subte, fetch_banking=refresh_official_calendar,
            fetch_rail=collect_rail_notices, fetch_salta=collect_edesa_salta,
            fetch_provincial=collect_provincial, fetch_epen=collect_epen,
            fetch_dpec=collect_dpec, fetch_enersa=collect_enersa,
            fetch_buenos_aires_work=collect_buenos_aires)
