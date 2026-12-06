"""Compact read-only summary of the validated production water snapshot.

One line per source, no full HTML, no account data, and no Artifacts needed.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from collections import Counter

from water_notices import SOURCES

REVISION='WATER-SUMMARY-v5.94'
VERSION='v5.94'


def summary_lines(report):
    if (not isinstance(report,dict) or report.get('category')!='agua'
            or report.get('schema_version')!=1 or report.get('country')!='Argentina'
            or report.get('notifications_enabled') is not False
            or report.get('android_display_enabled') is not False):
        raise ValueError('Informe de agua invalido o indicadores de seguridad inesperados')
    sources=report.get('sources')
    notices=report.get('notices')
    health=report.get('source_health')
    if (not isinstance(sources,dict) or set(sources)!=set(SOURCES)
            or not isinstance(notices,list) or not isinstance(health,dict)):
        raise ValueError('Faltan fuentes, avisos o diagnostico de agua')
    flags={
        'possible_client_rendered_or_interstitial_sources':'posible_pagina_dinamica_o_intermediaria',
        'rate_limited_sources':'limite_http_429',
        'all_index_requests_rejected_http_403':'acceso_http_403',
        'all_index_requests_failed_url_error':'error_conexion',
        'account_only_sources_without_public_status':'consulta_por_cuenta',
        'source_query_budget_exhausted':'limite_consultas',
        'readable_sources_without_accepted_bulletins':'pagina_leida_sin_avisos_aceptados',
        'unverified_without_readable_index':'sin_indice_verificado',
        'official_public_press_fallback_readable':'respaldo_prensa_legible',
    }
    counts={'ok':0,'stale':0,'unverified':0}
    rows=[]
    for key in SOURCES:
        src=sources[key]
        if (not isinstance(src,dict) or src.get('notifications_enabled') is not False
                or src.get('status') not in counts or not isinstance(src.get('notices'),list)):
            raise ValueError('Fuente invalida: '+key)
        counts[src['status']]+=1
        row={'fuente':key,'estado':src['status'],'avisos':len(src['notices'])}
        for field,alias in (('article_links_seen','enlaces'),('articles_checked','articulos'),
                            ('records_checked','registros'),('latest_published_date','ultima_publicacion'),
                            ('latest_scheduled_date','ultima_fecha_programada'),
                            ('notices_rejected_by_contract','rechazos_contrato'),
                            ('parser_revision','revision_fuente')):
            if field in src:row[alias]=src[field]
        row['acceso_primario']=(health.get('primary_technical_access') or {}).get(key,'no_identificado')
        if src.get('municipal_fallback_used'):row['respaldo_municipal']=True
        if src.get('date_metadata_revision'):row['revision_fechas']=src['date_metadata_revision']
        reasons=Counter(a['result'] for a in src.get('source_attempts',[]) if isinstance(a,dict) and isinstance(a.get('result'),str) and a['result']!='parsed')
        if reasons:row['motivos_no_aceptados']=dict(sorted(reasons.items()))
        marks=[label for field,label in flags.items() if key in (health.get(field) or [])]
        # Compact structured access errors, without response bodies or query strings.
        errors=sorted({str(a.get('error_type')) for name in ('index_attempts','fallback_index_attempts','source_attempts')
                       for a in (src.get(name) or []) if isinstance(a,dict) and a.get('error_type')})
        http=sorted({a['http_status'] for name in ('index_attempts','fallback_index_attempts','source_attempts')
                     for a in (src.get(name) or []) if isinstance(a,dict) and type(a.get('http_status')) is int})
        if errors:row['errores_fuente']=errors
        if http:row['http_fuente']=http
        if src.get('account_lookup_required_for_address'):
            row['consulta_domicilio_por_cuenta']=True
        backup=src.get('public_press_fallback')
        if isinstance(backup,dict):
            row['respaldo_prensa']={k:backup[k] for k in ('result','article_links_seen','articles_checked','accepted_bulletins','http_status','error_type','latest_published_date','channel','impact_candidates','articles_deferred_by_budget','trigger','primary_status','primary_latest_published_date') if k in backup}
            reasons=Counter(a['result'] for a in backup.get('article_attempts',[]) if isinstance(a,dict) and isinstance(a.get('result'),str) and a['result']!='parsed')
            if reasons:row['respaldo_prensa']['motivos_no_aceptados']=dict(sorted(reasons.items()))
        if marks:row['diagnostico']=marks
        if src['notices']:
            row['localidades']=[{'lugar':n.get('locality_hint'), 'publicado':n.get('published_on'),
                                'programado':n.get('scheduled_date'), 'estado':n.get('status'),
                                **({'canal':n['publication_channel']} if n.get('publication_channel') else {}),
                                **({'calendario_inconsistente':True} if n.get('reported_calendar_conflict') is True else {})}
                               for n in src['notices']]
        if any(n.get('notification_allowed') is not False for n in src['notices']):
            raise ValueError('Aviso de fuente con notificaciones habilitadas: '+key)
        rows.append(row)
    if any(n.get('notification_allowed') is not False for n in notices):
        raise ValueError('Aviso agregado con notificaciones habilitadas')
    if sum(row['avisos'] for row in rows)!=len(notices):
        raise ValueError('Cantidad de avisos agregados inconsistente')
    header={'revision':REVISION,'revision_recolector':report.get('collector_revision','no_identificada'),'generado':report.get('generated_at'),
            'fuentes':len(rows),'estados':counts,'avisos':len(notices),
            'notificaciones_agua':False,'solo_comunicados_no_estado_en_vivo':True,
            'accesos_primarios':dict(sorted(Counter(row['acceso_primario'] for row in rows).items()))}
    return [f'HMA AGUA {VERSION} - INICIO RESUMEN',
            json.dumps(header,ensure_ascii=False,separators=(',',':')),
            *[json.dumps(row,ensure_ascii=False,separators=(',',':')) for row in rows],
            f'HMA AGUA {VERSION} - FIN RESUMEN']


def main(argv=None):
    parser=argparse.ArgumentParser(description='Resumen breve de agua; no modifica archivos')
    parser.add_argument('--feed',default='docs/water_feed.json')
    args=parser.parse_args(argv)
    data=json.loads(Path(args.feed).read_text(encoding='utf-8'))
    print('\n'.join(summary_lines(data)))


if __name__=='__main__':
    main()
