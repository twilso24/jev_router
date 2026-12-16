import asyncio
import hashlib
import sqlite3
import sys
from types import SimpleNamespace as NS


def test_scoped_shadow(tmp_path, monkeypatch):
    from test_telemetry_db_path import _write_hook_db
    real = sqlite3.connect
    db = _write_hook_db(tmp_path, monkeypatch)
    monkeypatch.setattr(sqlite3, 'connect', real)
    from usr.plugins.jev_router.api.routing_shadow import RoutingShadow
    from usr.plugins.jev_router.helpers import shadow_worker as sw
    cfg = dict(enabled=True)
    sys.modules['helpers.plugins'].get_plugin_config = lambda *args: cfg
    agent = NS(context=NS(id='test-session'))
    monkeypatch.setitem(sys.modules, 'agent', NS(AgentContext=NS(get=lambda key: NS(agent0=agent) if key=='test-session' else None)))
    def report(**kw):
        return asyncio.run(RoutingShadow().process(kw, NS()))
    for limit in (True, 0, 1001, '10', 1.0):
        assert report(limit=limit)==dict(ok=False,error='invalid_limit')
    assert not report()['ok'] and not report(context='wrong')['ok']
    def read(**kw):
        return report(context='test-session', **kw)
    assert read()['disabled'] and not read()['shadow']
    assert not sw.history_path(db).exists()
    worker = sw.Worker(sw.history_path(db), 1, 64)
    scope = hashlib.sha256(b'session:test-session').hexdigest()
    try:
        for i in range(14):
            snap = sw.shadow.Snapshot(f'{i:032x}', ('a' if i else 'b')*64, 'c'*64,
                ('id:a','id:b'), () if i in (11,12) else ('id:b' if i<=3 else 'id:a',), 'id:a','light')
            assert worker.offer('f'*64 if i==13 else scope,snap)
        worker.queue.join()
        assert not worker.errors
        result = read(historical=True)
        assert result['total']==1
        summary = result['summary']
        assert (summary['valid_pairs'],summary['disagreements'],summary['skipped'])==(10,3,2)
        assert summary['disagreement_rate']==.3
        assert read(historical=True,limit=1)['summary']['disagreement_rate'] is None
        cfg.update(shadow_collection=True, shadow_fraction=1)
        monkeypatch.setattr(sw, '_worker', worker)
        worker.unsampled, worker.dropped, worker.errors = 7, 2, 1
        live = read()
        assert not live['disabled'] and not live['shadow']
        assert live['worker'] == dict(unsampled=7, dropped=2, errors=1)
        assert live['summary'] == summary
    finally:
        worker.stop()
        worker.thread.join(2)
