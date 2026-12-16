# Observability features (calls usage/cost, fallback blame, percentiles,
# session aggregates, shadow comparison). Additive tests kept separate so the
# restored test_telemetry_calls.py contract stays untouched.
# Run: /opt/venv-a0/bin/python tests/test_observability.py
import asyncio
import importlib.util
import sqlite3
import sys
import tempfile
import types
from pathlib import Path
from types import SimpleNamespace
import pytest

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from helpers import telemetry


# --- Task A: pure usage/fallback field helpers in telemetry ---

def _usage_result(**kw):
    return SimpleNamespace(usage=kw)


def test_usage_fields_extracts_token_and_cost():
    fields = telemetry.usage_fields(_usage_result(
        input_tokens=500, output_tokens=200, cost=0.0123))
    assert fields['input_tokens'] == 500
    assert fields['output_tokens'] == 200
    assert abs(fields['cost_usd'] - 0.0123) < 1e-9


def test_usage_fields_reads_prompt_completion_aliases():
    # LiteLLM-style usage dicts
    fields = telemetry.usage_fields(_usage_result(
        prompt_tokens=42, completion_tokens=7, cost=0.001))
    assert fields['input_tokens'] == 42
    assert fields['output_tokens'] == 7
    assert abs(fields['cost_usd'] - 0.001) < 1e-12


def test_usage_fields_handles_missing_usage():
    assert telemetry.usage_fields(object()) == {
        'input_tokens': None, 'output_tokens': None, 'cost_usd': None}
    assert telemetry.usage_fields(None) == {
        'input_tokens': None, 'output_tokens': None, 'cost_usd': None}


def test_usage_fields_tolerates_malformed_types():
    fields = telemetry.usage_fields(_usage_result(
        input_tokens='bogus', cost='x'))
    assert fields['input_tokens'] is None
    assert fields['cost_usd'] is None


def test_resolve_fallback_uses_intended_then_called_preset():
    assert telemetry.resolve_fallback(
        intended='Power', called='Fast') == 'Power'
    assert telemetry.resolve_fallback(intended='Fast', called='Fast') is None
    assert telemetry.resolve_fallback(intended=None, called='Fast') is None


# --- Task B: call_tracker extracts usage on success, fallback on failure ---

def _tracker():
    from helpers import call_tracker
    return call_tracker


class _FakeTurn:
    def __init__(self, behave='ok'):
        self.behave = behave

    async def unified_turn(self, **kwargs):
        if self.behave == 'raise':
            raise RuntimeError('boom')
        return SimpleNamespace(usage={
            'input_tokens': 10, 'output_tokens': 5, 'cost': 0.001})


def test_tracker_reports_usage_and_fallback_to_wide_callback():
    ct = _tracker()
    m = _FakeTurn()
    seen = []

    def cb(provider, preset, ok, duration, error, usage, fallback,
           cold_start=False, cold_start_ms=None, context_pressure=False,
           ctx_length=None, estimated_tokens=None):
        seen.append((provider, preset, ok, usage, fallback))

    ct.instrument(m, 'prov', 'Fast', cb, fallback_from_preset='Power')
    resp = asyncio.run(m.unified_turn(messages=[]))
    assert resp is not None
    assert len(seen) == 1
    provider, preset, ok, usage, fallback = seen[0]
    assert provider == 'prov' and preset == 'Fast' and ok is True
    assert usage == {'input_tokens': 10, 'output_tokens': 5,
                     'cost_usd': 0.001}
    assert fallback == 'Power'


def test_tracker_legacy_varargs_callback_gets_original_5tuple():
    ct = _tracker()
    m = _FakeTurn()
    seen = []
    ct.instrument(m, 'prov', 'Fast', lambda *a: seen.append(a))
    asyncio.run(m.unified_turn(messages=[]))
    assert len(seen) == 1
    assert len(seen[0]) == 5, 'varargs callback must keep the legacy 5-tuple'


def test_tracker_failure_reports_none_usage_and_fallback():
    ct = _tracker()
    m = _FakeTurn('raise')
    seen = []

    def cb(provider, preset, ok, duration, error, usage, fallback,
           cold_start=False, cold_start_ms=None, context_pressure=False,
           ctx_length=None, estimated_tokens=None):
        seen.append((ok, usage, fallback))

    ct.instrument(m, 'prov', 'Fast', cb, fallback_from_preset='Power')
    try:
        asyncio.run(m.unified_turn(messages=[]))
        raise AssertionError('should have raised')
    except RuntimeError:
        pass
    ok, usage, fallback = seen[0]
    assert ok is False
    assert usage == {
        'input_tokens': None, 'output_tokens': None, 'cost_usd': None}
    assert fallback == 'Power'


# --- Task D: percentile helpers in telemetry ---

def test_preset_duration_percentiles_nearest_rank():
    with tempfile.TemporaryDirectory() as td:
        conn = telemetry.init_db(Path(td) / 't.db')
        for d in [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0]:
            telemetry.record_call(conn, 'p', 'Fast', True, d, None)
        telemetry.record_call(conn, 'p', 'Fast', False, 9.9, 'x')
        # failures excluded: percentiles are over successful durations only
        stats = telemetry.preset_duration_stats(conn, limit=100)
        conn.close()
        assert 'Fast' in stats
        st = stats['Fast']
        assert st['count'] == 10
        assert abs(st['avg'] - 0.55) < 1e-9
        # nearest-rank on [0.1..1.0]
        assert abs(st['p50'] - 0.5) < 1e-9
        assert abs(st['p95'] - 1.0) < 1e-9
        assert abs(st['p99'] - 1.0) < 1e-9


def test_preset_duration_percentiles_empty_and_single():
    with tempfile.TemporaryDirectory() as td:
        conn = telemetry.init_db(Path(td) / 't.db')
        stats = telemetry.preset_duration_stats(conn, limit=100)
        assert stats == {}
        telemetry.record_call(conn, 'p', 'Solo', True, 0.42, None)
        stats = telemetry.preset_duration_stats(conn, limit=100)
        conn.close()
        st = stats['Solo']
        assert st['count'] == 1
        assert abs(st['p50'] - 0.42) < 1e-9
        assert abs(st['p95'] - 0.42) < 1e-9
        assert abs(st['p99'] - 0.42) < 1e-9
        assert abs(st['avg'] - 0.42) < 1e-9


# --- Task E: session-level metrics ---

_VALID_POOL_ENTRY = {
    'preset_name': 'X', 'role': 'chat', 'provider': 'prov', 'model': 'model'
}

def test_session_decision_stats_counts_switches_and_bands():
    from helpers.policy import Decision
    from helpers.pool import PoolEntry
    with tempfile.TemporaryDirectory() as td:
        conn = telemetry.init_db(Path(td) / 't.db')
        def mk(name, pres):
            entry = PoolEntry(**dict(_VALID_POOL_ENTRY, preset_name=pres))
            return Decision(entry, 'light', name)
        telemetry.record_decision(
            conn, mk('r1', 'Fast'), None, 'd1', session_id='s1')
        telemetry.record_decision(
            conn, mk('r2', 'Fast'), None, 'd2', session_id='s1')
        telemetry.record_decision(
            conn, mk('r3', 'Power'), None, 'd3', session_id='s1')
        telemetry.record_decision(
            conn, Decision(None, 'light', 'keep'), None, 'd4',
            session_id='s1')
        st = telemetry.session_decision_stats(conn, 's1', limit=100)
        conn.close()
        assert st['decisions'] == 4
        assert st['model_switches'] == 1  # Fast -> Power
        assert st['band_dist'] == {'light': 4}


def test_session_decision_stats_missing_session_is_zeroes():
    with tempfile.TemporaryDirectory() as td:
        conn = telemetry.init_db(Path(td) / 't.db')
        st = telemetry.session_decision_stats(conn, 'nosuch', limit=100)
        conn.close()
        assert st == {
            'decisions': 0, 'model_switches': 0,
            'fallback_rate': 0.0, 'band_dist': {}}


# --- Task F: shadow_target column decisions ---

def test_decisions_shadow_column_exists_and_records():
    from helpers.policy import Decision
    from helpers.pool import PoolEntry
    with tempfile.TemporaryDirectory() as td:
        conn = telemetry.init_db(Path(td) / 't.db')
        cols = {r['name'] for r in conn.execute('PRAGMA table_info(decisions)')}
        assert 'shadow_target' in cols, cols
        entry = PoolEntry(**dict(_VALID_POOL_ENTRY, preset_name='Power'))
        telemetry.record_decision(
            conn, Decision(entry, 'heavy', 'route'), None, 'd1',
            session_id='s', shadow_target='Efficiency')
        row = telemetry.last_decisions(conn, 1)[0]
        conn.close()
        assert row['shadow_target'] == 'Efficiency'
        assert row['target'] == 'Power'


def test_shadow_target_defaults_to_none_on_old_calls():
    from helpers.policy import Decision
    from helpers.pool import PoolEntry
    with tempfile.TemporaryDirectory() as td:
        conn = telemetry.init_db(Path(td) / 't.db')
        entry = PoolEntry(**dict(_VALID_POOL_ENTRY, preset_name='Fast'))
        telemetry.record_decision(
            conn, Decision(entry, 'light', 'r'), None, 'd1')
        row = telemetry.last_decisions(conn, 1)[0]
        conn.close()
        assert row['shadow_target'] is None


def test_legacy_db_gains_shadow_column():
    with tempfile.TemporaryDirectory() as td:
        db = Path(td) / 'old.db'
        raw = sqlite3.connect(db)
        raw.executescript('''
            CREATE TABLE decisions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL,
                msg_digest TEXT NOT NULL,
                task_class TEXT,
                complexity REAL,
                band TEXT,
                vision REAL,
                delegate REAL,
                target TEXT,
                reason TEXT,
                compromise INTEGER NOT NULL DEFAULT 0
            );
        ''')
        raw.commit()
        raw.close()
        conn = telemetry.init_db(db)
        cols = {r['name'] for r in conn.execute('PRAGMA table_info(decisions)')}
        conn.close()
        assert 'shadow_target' in cols


def _main():
    fns = [(k, v) for k, v in sorted(globals().items())
           if k.startswith('test_') and callable(v)]
    passed = 0
    failed = []
    for name, fn in fns:
        try:
            fn()
            passed += 1
            print(f'PASS {name}')
        except Exception as exc:
            failed.append(name)
            print(f'FAIL {name}: {exc.__class__.__name__}: {exc}')
    print(f'--- {passed}/{len(fns)} passed ---')
    if failed:
        raise SystemExit(1)


if __name__ == '__main__':
    _main()


@pytest.mark.parametrize('legacy', [False, True], ids=['fresh', 'legacy'])
def test_fallback_switch_only_affects_new_attribution(tmp_path, monkeypatch, legacy):
    from helpers import circuit_breaker
    tracker = _tracker()
    ext_mod = _load_route_hook(monkeypatch, tracker, circuit_breaker)
    db = tmp_path / 'telemetry.db'
    if legacy:
        with sqlite3.connect(db) as raw:
            raw.executescript('''CREATE TABLE calls (
                id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL,
                provider TEXT NOT NULL, preset TEXT NOT NULL, ok INTEGER NOT NULL,
                duration REAL NOT NULL DEFAULT 0, error TEXT, input_tokens INTEGER,
                output_tokens INTEGER, cost_usd REAL, fallback_from_preset TEXT);
                INSERT INTO calls (ts, provider, preset, ok, fallback_from_preset)
                VALUES (1, 'old', 'History', 1, 'OldIntent');''')
    cfg = {'obs_fallback_enabled': True}
    ext = SimpleNamespace(_jev_config=lambda: cfg, _telemetry_path=lambda: db)
    feedback = []
    monkeypatch.setattr(circuit_breaker, 'record_success',
                        lambda p: feedback.append((p, True)))
    monkeypatch.setattr(circuit_breaker, 'record_fail',
                        lambda p, **kw: feedback.append((p, False)))
    model = _FakeTurn()
    model.a0_model_conf = SimpleNamespace(provider='prov', name='Kept')
    ext_mod._instrument_kept_model(ext, model, 'FirstIntent')
    wrapper = model.unified_turn
    asyncio.run(model.unified_turn())
    cfg['obs_fallback_enabled'] = False
    ext_mod._instrument_kept_model(ext, model, 'SecondIntent')
    assert model.unified_turn is wrapper
    model.behave = 'raise'
    with pytest.raises(RuntimeError, match='boom'):
        asyncio.run(model.unified_turn())
    cfg['obs_fallback_enabled'] = 0  # invalid, not boolean false
    ext_mod._instrument_kept_model(ext, model, 'ThirdIntent')
    with pytest.raises(RuntimeError, match='boom'):
        asyncio.run(model.unified_turn())
    with sqlite3.connect(db) as conn:
        rows = conn.execute('SELECT provider, preset, ok, error, fallback_from_preset '
                            'FROM calls ORDER BY id').fetchall()
    history = [('old', 'History', 1, None, 'OldIntent')] if legacy else []
    assert feedback == [('prov', True), ('prov', False), ('prov', False)]
    assert rows == history + [('prov', 'Kept', 1, None, 'FirstIntent'),
                              ('prov', 'Kept', 0, 'boom', None),
                              ('prov', 'Kept', 0, 'boom', 'ThirdIntent')]


def _load_route_hook(monkeypatch, tracker, breaker):
    from helpers import gate, mentions, messages, pool, router, auto_wire
    name = 'usr.plugins.jev_router.helpers'
    package = types.ModuleType(name)
    for key, module in dict(call_tracker=tracker, circuit_breaker=breaker,
                            telemetry=telemetry, gate=gate, mentions=mentions,
                            messages=messages, pool=pool, router=router,
                            auto_wire=auto_wire).items():
        setattr(package, key, module)
        monkeypatch.setitem(sys.modules, f'{name}.{key}', module)
    monkeypatch.setitem(sys.modules, name, package)
    framework_ext = types.ModuleType('helpers.extension')
    framework_ext.Extension = object
    monkeypatch.setitem(sys.modules, 'helpers.extension', framework_ext)
    path = PLUGIN_ROOT / 'extensions/python/chat_model_call_before/_10_jev_route.py'
    spec = importlib.util.spec_from_file_location('t6_route_hook', path)
    ext_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ext_mod)
    return ext_mod


def test_callback_checks_switch_at_outcome_boundary(tmp_path, monkeypatch):
    from helpers import circuit_breaker
    hook = _load_route_hook(monkeypatch, _tracker(), circuit_breaker)
    db = tmp_path / 'telemetry.db'
    cfg = {'obs_fallback_enabled': True}
    ext = SimpleNamespace(_jev_config=lambda: cfg, _telemetry_path=lambda: db)
    model = _FakeTurn('raise')
    entry = SimpleNamespace(provider='prov', preset_name='Fast')
    trace = []
    monkeypatch.setattr(hook, '_dbg', lambda m: trace.append(m() if callable(m) else m))
    monkeypatch.setattr(circuit_breaker, 'record_fail', lambda *a, **k: True)
    hook._instrument(ext, model, entry, 'Power', band='light')
    cfg['obs_fallback_enabled'] = False
    with pytest.raises(RuntimeError, match='boom'):
        asyncio.run(model.unified_turn())
    with sqlite3.connect(db) as conn:
        assert conn.execute('SELECT ok,error,band,fallback_from_preset FROM calls'
                            ).fetchall() == [(0, 'boom', 'light', None)]
    assert any('call_observability' in line and 'suppressed' in line for line in trace)


@pytest.mark.parametrize('shadow_switch,expected', [(False, None), (True, 'Independent'),
                                                    (0, 'Independent')])
def test_only_boolean_false_suppresses_supplied_shadow_target(tmp_path, shadow_switch, expected):
    from helpers.policy import Decision
    db = tmp_path / 'telemetry.db'
    conn = telemetry.init_db(db)
    try:
        telemetry.record_decision(conn, Decision(None, 'light', 'fallback'),
                                  None, 'digest', session_id='session',
                                  shadow_target='Independent', obs_shadow=shadow_switch)
        row = telemetry.last_decisions(conn)[0]
        assert (row['session_id'], row['reason'], row['shadow_target']) == (
            'session', 'fallback', expected)
    finally:
        conn.close()


def test_session_switch_hides_derived_view_without_touching_primary_rows(tmp_path):
    from helpers.policy import Decision
    conn = telemetry.init_db(tmp_path / 'telemetry.db')
    try:
        telemetry.record_decision(conn, Decision(None, 'light', 'keep'),
                                  None, 'digest', session_id='session', obs_session=False)
        before = [tuple(row) for row in telemetry.last_decisions(conn)]
        disabled = telemetry.session_decision_stats(conn, 'session', obs_session=False)
        assert disabled['decisions'] == 0
        for enabled in (True, 0, None):
            stats = telemetry.session_decision_stats(conn, 'session', obs_session=enabled)
            assert stats['decisions'] == 1 and stats['fallback_rate'] == 1
        assert [tuple(row) for row in telemetry.last_decisions(conn)] == before
    finally:
        conn.close()


@pytest.mark.parametrize('shadow_switch', [True, False, 'false'])
def test_route_reports_unavailable_shadow_without_inventing_comparison(
        tmp_path, monkeypatch, shadow_switch):
    from helpers import router
    from helpers.pool import PoolEntry
    trace = []
    monkeypatch.setattr(router.signals_mod, '_dbg', lambda m: trace.append(m() if callable(m) else m))
    db = tmp_path / 'telemetry.db'
    entry = PoolEntry(**_VALID_POOL_ENTRY)
    result = asyncio.run(router.route(
        cfg={'enabled': True}, entries=[entry], policy_path=tmp_path / 'policy.yaml',
        message='hello', attachments=[], query_fn=None, client=None,
        jev_model='test', model_factory=lambda _: object(), telemetry_path=db,
        session_id='one', obs_shadow=shadow_switch, obs_session=False))
    assert result.model is not None
    with sqlite3.connect(db) as conn:
        assert conn.execute('SELECT session_id,target,shadow_target FROM decisions'
                            ).fetchall() == [('one', 'X', None)]
    assert any('decision_observability' in line and 'shadow=unavailable' in line
               and 'session_view=disabled' in line for line in trace), trace
    if not isinstance(shadow_switch, bool):
        assert any('invalid' in line and 'obs_shadow' in line for line in trace)


def test_inflight_call_keeps_attribution_when_instrumentation_is_refreshed():
    async def run():
        started, release = asyncio.Event(), asyncio.Event()

        class Model:
            async def unified_turn(self):
                started.set()
                await release.wait()
                return 'ok'

        model = Model()
        seen = []
        ct = _tracker()
        ct.instrument(model, 'p', 'First', lambda *args: seen.append(('old', args[1])))
        call = asyncio.create_task(model.unified_turn())
        await started.wait()
        ct.instrument(model, 'p', 'Second', lambda *args: seen.append(('new', args[1])))
        release.set()
        await call
        await model.unified_turn()
        assert seen == [('old', 'First'), ('new', 'Second')]

    asyncio.run(run())


def test_decision_db_failure_stays_diagnosable_with_optional_switches_off(tmp_path, monkeypatch):
    from helpers import router
    from helpers.pool import PoolEntry

    def fail_open(path):
        raise sqlite3.OperationalError('private fixture path')

    trace = []
    monkeypatch.setattr(telemetry, 'init_db', fail_open)
    monkeypatch.setattr(router.signals_mod, '_dbg', lambda m: trace.append(m() if callable(m) else m))
    model = object()
    result = asyncio.run(router.route(
        cfg={'enabled': True}, entries=[PoolEntry(**_VALID_POOL_ENTRY)],
        policy_path=tmp_path / 'policy.yaml', message='hello', attachments=[],
        query_fn=None, client=None, jev_model='test', model_factory=lambda _: model,
        telemetry_path=tmp_path / 'telemetry.db', obs_fallback=False,
        obs_session=False, obs_shadow=False))
    assert result.model is model
    assert any('decision_observability write=failed error_type=OperationalError'
               in line for line in trace), trace
    assert not any('private fixture path' in line for line in trace)
