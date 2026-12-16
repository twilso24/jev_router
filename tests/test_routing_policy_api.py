# TDD RED: api wire_sync action for auto-wire (spec: auto-wire-presets.md).
# Run: /opt/venv-a0/bin/python tests/test_routing_policy_api.py
import asyncio
import importlib.util
import multiprocessing
import os
import sys
import types
from pathlib import Path

import pytest
import yaml

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from helpers import auto_wire, policy_store, webui_data

# --- framework stub -------------------------------------------------------
helpers_pkg = types.ModuleType('helpers')
api_mod = types.ModuleType('helpers.api')


class Request:  # minimal stand-in
    pass


class Response:  # minimal stand-in
    pass


class ApiHandler:
    pass


api_mod.ApiHandler = ApiHandler
api_mod.Request = Request
api_mod.Response = Response
sys.modules.setdefault('helpers', helpers_pkg)
sys.modules['helpers.api'] = api_mod

# --- plugin helper stubs --------------------------------------------------
pkg = types.ModuleType('usr.plugins.jev_router.helpers')
pkg.__path__ = []
pkg.policy_store = policy_store
sys.modules.setdefault('usr.plugins', types.ModuleType('usr.plugins'))
sys.modules.setdefault('usr.plugins.jev_router',
                       types.ModuleType('usr.plugins.jev_router'))
sys.modules['usr.plugins.jev_router.helpers'] = pkg

webui_stub = types.SimpleNamespace(
    pool_preset_names=lambda p: ['Default', 'Fast', 'Storyteller'],
    pool_providers=lambda p: ['prov_a'],
)
sys.modules['usr.plugins.jev_router.helpers.webui_data'] = webui_stub
pkg.webui_data = webui_stub

calls = {}


def _sync(policy_path, pool, state_path=None, **kwargs):
    calls['sync'] = (policy_path, list(pool), state_path)
    return types.SimpleNamespace(added=['Storyteller'], pruned=[], ts=1.5, revision='r1')


auto_wire_stub = types.SimpleNamespace(
    sync_band_orders=_sync,
    unwired_presets=lambda policy_path, pool: [],
)
sys.modules['usr.plugins.jev_router.helpers.auto_wire'] = auto_wire_stub
pkg.auto_wire = auto_wire_stub

# --- load handler module --------------------------------------------------
spec = importlib.util.spec_from_file_location(
    'jev_routing_policy_test', PLUGIN_ROOT / 'api' / 'routing_policy.py')
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def _run(input):
    return asyncio.run(mod.RoutingPolicy().process(input, Request()))


def test_wire_sync_runs_and_returns_report(tmp_path):
    out = _run({'action': 'wire_sync'})
    assert out['ok'] is True
    assert out['report'] == {'added': ['Storyteller'], 'pruned': [],
                             'pinned': [], 'ts': 1.5, 'unassigned': {}, 'stale': []}
    assert out['unwired'] == []
    policy_path, pool, state_path = calls['sync']
    assert policy_path == mod.POLICY_PATH
    assert pool == ['Default', 'Fast', 'Storyteller']
    assert state_path == mod.POLICY_PATH.parent / 'wire-state.json'


def test_unknown_action_still_rejected():
    out = _run({'action': 'bogus'})
    assert out['ok'] is False


if __name__ == '__main__':
    import pytest
    raise SystemExit(pytest.main([__file__, '-q']))


# --- S4 (TDD) RED: set_pin api action ---
def test_set_pin_action_persists_pin(policy):
    out = _run({'action': 'set_pin', 'band': 'heavy', 'pinned': True})
    assert out['ok'] is True
    assert yaml.safe_load(policy.read_bytes())['pinned_bands'] == {'heavy': True}
    assert out['revision'] == _run({})['revision']


# --- Audit round 2: API errors must not leak internals ---


def test_api_error_is_generic(policy, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError('secret detail /a0/tmp/x')

    monkeypatch.setattr(policy_store, 'edit_policy', boom)
    out = _run({'action': 'set_pin', 'band': 'heavy', 'pinned': True})
    assert out['ok'] is False
    assert 'secret' not in str(out.get('error'))
    assert '/a0' not in str(out.get('error'))


@pytest.fixture
def policy(tmp_path, monkeypatch):
    # Keep the framework stub but run the real plugin helpers against tmp_path.
    monkeypatch.setattr(pkg, 'webui_data', webui_data)
    monkeypatch.setattr(pkg, 'auto_wire', auto_wire)
    monkeypatch.setattr(webui_data, 'pool_preset_names', lambda _: ['A', 'B'])
    path = tmp_path / 'policy.yaml'
    path.write_text('provider_rules: {include: [p], exclude: [old]}\ncustom: keep\n')
    monkeypatch.setattr(mod, 'POLICY_PATH', path)
    return path


@pytest.mark.parametrize('edit', [
    {'action': 'write'}, {'action': 'write', 'exclude': 'all'},
    {'action': 'write', 'exclude': [None]}, {'action': 'write', 'exclude': [' ']},
    {'action': 'write', 'exclude': [], 'revision': None},
    {'action': 'set_pin', 'band': 'light', 'pinned': 'false'},
    {'action': 'set_pin', 'band': 'unknown', 'pinned': True},
    {'action': 'set_auto_tune', 'enabled': 'false'},
    {'action': 'set_auto_tune', 'enabled': 1},
    {'action': 'write_band_orders', 'band_orders': {'light': [3]}},
    {'action': 'write_band_orders', 'band_orders': {'light': ['A'], 'bad': ['B']}},
    {'action': 'write_band_orders', 'band_orders': {'light': []}},
])
def test_invalid_edit_never_publishes(policy, edit):
    before = policy.read_bytes(), policy.stat().st_ino
    result = _run(edit)
    assert (policy.read_bytes(), policy.stat().st_ino) == before
    assert result == {'ok': False, 'error': 'invalid_input'}


@pytest.mark.parametrize('bad', ['[', '', 'null', '- bad', 'provider_rules: []',
                                 'provider_rules: {exclude: wrong}',
                                 'pinned_bands: {heavy: "false"}',
                                 'auto_tune: false\nauto_tune: true'])
def test_corrupt_policy_is_not_repaired(policy, bad):
    policy.write_text(bad)
    for edit in ({'action': 'write', 'exclude': ['new']},
                 {'action': 'set_pin', 'band': 'light', 'pinned': True},
                 {'action': 'wire_sync'}, {'action': 'read'}):
        result = _run(edit)
        assert policy.read_text() == bad
        assert result == {'ok': False, 'error': 'invalid_policy'}


def test_partial_merge_and_revision(policy):
    policy.write_text('custom: keep\nband_orders: {heavy: [B]}\n')
    policy.chmod(0o640)
    initial = _run({'action': 'read'})
    changed = _run({'action': 'write', 'exclude': [' p ', 'p'],
                    'revision': initial['revision']})
    assert changed['ok'] and changed['revision'] != initial['revision']
    assert policy.stat().st_mode & 0o777 == 0o640
    assert _run({})['revision'] == changed['revision']
    assert _run({})['policy'] == {'custom': 'keep', 'band_orders': {'heavy': ['B']},
                                   'provider_rules': {'exclude': ['p']}}
    assert _run({'action': 'write', 'exclude': []})['ok']
    assert _run({})['policy']['provider_rules']['exclude'] == []


def test_external_edit_invalidates_every_action(policy):
    before = _run({})['revision']
    stamp = policy.stat().st_mtime_ns
    policy.write_bytes(policy.read_bytes().replace(b'old', b'new'))
    os.utime(policy, ns=(stamp, stamp))
    assert _run({})['revision'] != before
    original = policy.read_bytes()
    for edit in ({'action': 'write', 'exclude': []},
                 {'action': 'set_auto_tune', 'enabled': True},
                 {'action': 'set_pin', 'band': 'medium', 'pinned': True},
                 {'action': 'wire_sync'},
                 {'action': 'write_band_orders', 'band_orders': {'heavy': ['B']}}):
        assert _run(dict(edit, revision=before)) == {'ok': False, 'error': 'stale_revision'}
        assert policy.read_bytes() == original


def test_interrupted_replace(policy, monkeypatch):
    def fail(src, dst):
        assert Path(src).parent == policy.parent
        raise OSError('private details')

    before = _run({})
    monkeypatch.setattr(os, 'replace', fail)
    for edit in ({'action': 'write', 'exclude': []}, {'action': 'wire_sync'}):
        assert _run(edit) == {'ok': False, 'error': 'write_failed'}
        assert _run({}) == before
        assert list(policy.parent.iterdir()) == [policy]


def test_incomplete_serialization_never_replaces_policy(policy, monkeypatch):
    before = policy.read_bytes()
    monkeypatch.setattr(yaml, 'safe_dump', lambda data, stream, **kw: stream.write('{}'))
    assert _run({'action': 'set_auto_tune', 'enabled': True}) == {
        'ok': False, 'error': 'write_failed'}
    assert policy.read_bytes() == before


def _pin_worker(path, staged, release):
    mod.POLICY_PATH = path
    replace = os.replace

    def pause(src, dst):
        staged.set()
        assert release.wait(10)
        replace(src, dst)

    os.replace = pause
    assert _run({'action': 'set_pin', 'band': 'heavy', 'pinned': True})['ok']


def _exclude_worker(path, started, done):
    mod.POLICY_PATH = path
    started.set()
    assert _run({'action': 'write', 'exclude': ['blocked']})['ok']
    done.set()


def test_pin_and_exclusion_survive_overlapping_processes(policy):
    # Pause one writer just before publication, while the other tries to edit.
    ctx = multiprocessing.get_context('spawn')
    staged, release, started, done = [ctx.Event() for _ in range(4)]
    first = ctx.Process(target=_pin_worker, args=(policy, staged, release))
    second = ctx.Process(target=_exclude_worker, args=(policy, started, done))
    first.start()
    try:
        assert staged.wait(5)
        second.start()
        assert started.wait(5)
        overlapped = done.wait(0.3)
    finally:
        release.set()
        first.join(5)
        if second.pid:
            second.join(5)
    assert first.exitcode == second.exitcode == 0
    saved = yaml.safe_load(policy.read_bytes())
    assert saved['pinned_bands'] == {'heavy': True}
    assert saved['provider_rules'] == {'include': ['p'], 'exclude': ['blocked']}
    assert not overlapped


def test_two_tuning_editors_one_winner(policy, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    monkeypatch.setattr(pkg, 'webui_data', webui_data)
    monkeypatch.setattr(pkg, 'telemetry', types.SimpleNamespace(
        default_db_path=lambda: policy.parent / 'stats.db'), raising=False)
    monkeypatch.setattr(mod, 'PRESETS_PATH', policy.parent / 'presets.yaml')
    policy.write_text('custom: keep\nauto_tune: false\nband_orders: {light: [A, B, C]}\n')
    views = [_run({'action': 'tuning'}) for _ in range(2)]
    assert all(v['ok'] and v['current']['light'] == ['A', 'B', 'C'] for v in views)
    assert views[0]['revision'] == views[1]['revision'] == _run({})['revision']
    barrier = Barrier(2, timeout=5)
    orders = [['B', 'A', 'C'], ['C', 'A', 'B']]

    def submit(i):
        barrier.wait()
        return _run({'action': 'write_band_orders', 'revision': views[i]['revision'],
                     'band_orders': {'light': orders[i]}})

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(submit, range(2)))
    assert sum(r['ok'] for r in results) == 1, results
    winner = next(i for i, r in enumerate(results) if r['ok'])
    assert results[1-winner] == {'ok': False, 'error': 'stale_revision'}
    current = _run({'action': 'tuning'})
    assert current['revision'] == results[winner]['revision'] != views[0]['revision']
    assert current['current']['light'] == orders[winner]
    assert yaml.safe_load(policy.read_bytes())['custom'] == 'keep'
