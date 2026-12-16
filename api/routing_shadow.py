"""Read-only reports for one authenticated Agent Zero chat."""
import asyncio
from contextlib import closing
import hashlib
import re
import sqlite3

from helpers.api import ApiHandler, Request, Response


def _rows(path, sql, params):
    if not path.is_file():
        return []
    if path.is_symlink():
        raise ValueError('unexpected history link')
    with closing(sqlite3.connect(path.absolute().as_uri() + '?mode=ro', uri=True, timeout=.2)) as db:
        return db.execute(sql, params).fetchall()


def _report(session, limit, historical, enabled):
    from usr.plugins.jev_router.helpers import telemetry, shadow_worker
    summary = dict(valid_pairs=0, disagreements=0, disagreement_rate=None, skipped=0)
    out = dict(ok=True, disabled=not enabled, historical=historical, summary=summary,
               shadow=[], total=0, matches=0, match_rate=0)
    if not enabled and not historical:
        return out
    primary = telemetry.default_db_path()
    worker = shadow_worker._worker
    if enabled and worker and worker.path == shadow_worker.history_path(primary) and worker.thread.is_alive():
        out['worker'] = dict(unsampled=worker.unsampled, dropped=worker.dropped, errors=worker.errors)
    if historical:
        legacy = _rows(primary, '''SELECT ts,target,shadow_target,band FROM decisions
            WHERE session_id=? AND shadow_target IS NOT NULL ORDER BY id DESC LIMIT ?''', (session, limit))
        for ts, actual, predicted, band in legacy:
            actual = actual or 'KEEP-MODEL'
            out['shadow'].append(dict(ts=ts, actual=actual, predicted=predicted,
                                      match=actual == predicted, band=band, reason='legacy'))
        matches = sum(row['match'] for row in out['shadow'])
        out.update(total=len(legacy), matches=matches, match_rate=matches / max(1, len(legacy)))
    scope = hashlib.sha256(('session:' + session).encode()).hexdigest()
    rows = _rows(shadow_worker.history_path(primary), '''SELECT active_revision,alternative_revision,
        method,actual,predicted,status,band FROM comparisons WHERE scope=? ORDER BY rowid DESC LIMIT ?''',
        (scope, limit))
    for active, alternative, method, actual, predicted, status, band in rows:
        if (active, alternative, method) != rows[0][:3]:
            continue
        if (method != 'band_order' or not all(re.fullmatch('[0-9a-f]{64}', x or '') for x in (active, alternative))
                or not all(re.fullmatch(r'id:[a-zA-Z0-9_.-]{1,128}', x or '') for x in (actual, predicted))
                or status != ('match' if actual == predicted else 'disagreement')):
            summary['skipped'] += 1
            continue
        summary['valid_pairs'] += 1
        summary['disagreements'] += int(actual != predicted)
        out.setdefault('latest', dict(actual=actual, predicted=predicted, band=band))
    if summary['valid_pairs']:
        summary['disagreement_rate'] = summary['disagreements'] / summary['valid_pairs']
    return out


class RoutingShadow(ApiHandler):
    async def handle_request(self, request: Request) -> Response:
        if request.method != 'POST':
            return Response(status=405, headers={'Allow': 'POST'})
        return await super().handle_request(request)

    async def process(self, input: dict, request: Request) -> dict:
        if not isinstance(input, dict):
            return dict(ok=False, error='invalid_request')
        limit = input.get('limit', 200)
        if type(limit) is not int or not 1 <= limit <= 1000:
            return dict(ok=False, error='invalid_limit')
        historical = input.get('historical', False)
        if type(historical) is not bool or set(input) - {'context','limit','historical'}:
            return dict(ok=False, error='invalid_request')
        try:
            from helpers import plugins
            from usr.plugins.jev_router.helpers import shadow_worker
            agent = getattr(request, 'agent', None)
            key = input.get('context')
            if agent is None and isinstance(key, str) and key:
                from agent import AgentContext
                agent = getattr(AgentContext.get(key), 'agent0', None)
            session = getattr(getattr(agent, 'context', None), 'id', None)
            if not isinstance(session, str) or not session or key not in (None, session):
                return dict(ok=False, error='scope_unavailable')
            cfg = plugins.get_plugin_config('jev_router', agent)
            if not isinstance(cfg, dict):
                return dict(ok=False, error='scope_unavailable')
            enabled = cfg.get('enabled') is True and bool(shadow_worker.settings(cfg))
            return await asyncio.to_thread(_report, session, limit, historical, enabled)
        except Exception:
            return dict(ok=False, error='report_unavailable')
