"""Verify the checkout's hook and readers against one relocated SQLite DB."""
import asyncio
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _write_hook_db(tmp_path, monkeypatch):
    # Route plugin imports to this checkout, never the installed copy.
    for name in ('helpers', 'usr', 'usr.plugins'):
        pkg = ModuleType(name)
        pkg.__path__ = []
        monkeypatch.setitem(sys.modules, name, pkg)
    plugin = ModuleType('usr.plugins.jev_router')
    plugin.__path__ = [str(ROOT)]
    monkeypatch.setitem(sys.modules, plugin.__name__, plugin)
    monkeypatch.setitem(sys.modules, 'helpers.extension', SimpleNamespace(Extension=object))
    monkeypatch.setitem(sys.modules, 'helpers.api', SimpleNamespace(
        ApiHandler=object, Request=object, Response=object))
    monkeypatch.setitem(sys.modules, 'helpers.plugins', SimpleNamespace())
    from usr.plugins.jev_router.helpers import telemetry
    from usr.plugins.jev_router.helpers.policy import Decision
    from usr.plugins.jev_router.helpers.pool import PoolEntry
    from usr.plugins.jev_router.extensions.python.chat_model_call_before import _10_jev_route as hook

    base = tmp_path / 'relocated' / 'tmp'
    files = SimpleNamespace(get_abs_path=lambda key: str({'tmp': base}[key]))
    monkeypatch.setitem(sys.modules, 'helpers.files', files)
    ext = hook.JevRouteChatCall()
    db = base / 'jev_router_telemetry.db'
    assert ext._telemetry_path() == db
    connect = sqlite3.connect

    def open_test_db(path, *args, **kwargs):
        if Path(path) != db and str(path) != db.as_uri() + '?mode=ro':
            pytest.fail(f'unexpected telemetry path: {path}')
        return connect(path, *args, **kwargs)

    monkeypatch.setattr(sqlite3, 'connect', open_test_db)
    hook._on_call_outcome(ext, 'prov', 'Chosen', True, 0.25, None,
                          fallback_from_preset='Original', band='light')
    assert db.is_file()
    with closing(telemetry.init_db(db)) as conn:
        assert telemetry.preset_call_stats(conn)['Chosen']['ok'] == 1
        entry = PoolEntry('Chosen', 'chat', 'prov', 'model')
        telemetry.record_decision(conn, Decision(entry, 'light', 'marker'), None,
                                  'digest', session_id='test-session', shadow_target='Shadow')
    return db


def test_handlers_read_hook_db(tmp_path, monkeypatch):
    _write_hook_db(tmp_path, monkeypatch)
    from usr.plugins.jev_router.api import (routing_fallback, routing_policy,
                                            routing_session, routing_shadow, routing_stats)
    monkeypatch.setattr(routing_policy, 'POLICY_PATH', tmp_path / 'policy.yaml')
    monkeypatch.setattr(routing_policy, 'PRESETS_PATH', tmp_path / 'presets.yaml')

    agent = SimpleNamespace(context=SimpleNamespace(id='test-session'))
    sys.modules['helpers.plugins'].get_plugin_config = lambda *args: {'enabled': True}

    def read(handler, **payload):
        result = asyncio.run(handler().process(payload, SimpleNamespace(agent=agent)))
        assert result['ok'], result
        return result

    assert read(routing_fallback.RoutingFallback)['fallback_map']['Original->Chosen']['count'] == 1
    assert read(routing_policy.RoutingPolicy, action='tuning')['stats']['Chosen']['ok'] == 1
    assert read(routing_stats.RoutingStats)['recent'][0]['target'] == 'Chosen'
    assert read(routing_session.RoutingSession)['sessions'][0]['session_id'] == 'test-session'
    assert read(routing_shadow.RoutingShadow, historical=True)['shadow'][0]['predicted'] == 'Shadow'


@pytest.mark.parametrize('args', [[], ['dial'], ['percentile'], ['fallback'], ['session'], ['shadow']])
def test_report_reads_hook_db(tmp_path, monkeypatch, args, capsys):
    hook_db = _write_hook_db(tmp_path, monkeypatch)
    from usr.plugins.jev_router import report
    assert report.main(args) == 0
    assert str(hook_db) in capsys.readouterr().out
