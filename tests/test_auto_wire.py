# TDD RED: auto-wire new presets into band orders + prune dead names.
# helpers/auto_wire.py does not exist yet.
# Run: /opt/venv-a0/bin/python tests/test_auto_wire.py
import json
import os
import sys
import tempfile
import time
from pathlib import Path

import yaml

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from helpers import auto_wire


def _policy(tmp: Path, orders=None, extra=None) -> Path:
    data = {'provider_rules': {'include': [], 'exclude': ['lm_studio']}}
    if orders:
        data['band_orders'] = orders
    if extra:
        data.update(extra)
    p = tmp / 'routing-policy.yaml'
    p.write_text(yaml.safe_dump(data, sort_keys=False))
    return p


def _read(p: Path) -> dict:
    return yaml.safe_load(p.read_text())


def test_append_new_preset_to_every_band_tail(tmp_path):
    p = _policy(tmp_path, orders={
        'light': ['Fast', 'Default'],
        'medium': ['Default', 'Fast'],
        'heavy': ['Power', 'Default'],
    })
    rep = auto_wire.sync_band_orders(
        p, ['Default', 'Fast', 'Power', 'Storyteller'], tmp_path / 'wire-state.json')
    out = _read(p)['band_orders']
    assert out['light'] == ['Fast', 'Default', 'Storyteller']
    assert out['medium'] == ['Default', 'Fast', 'Storyteller']
    assert out['heavy'] == ['Power', 'Default', 'Storyteller']
    assert rep.added == ['Storyteller']
    assert rep.pruned == []


def test_prune_dead_names_from_bands(tmp_path):
    p = _policy(tmp_path, orders={
        'light': ['Ghost', 'Fast', 'Default'],
        'medium': ['Default', 'Ghost'],
        'heavy': ['Power', 'Default', 'Phantom'],
    })
    rep = auto_wire.sync_band_orders(
        p, ['Default', 'Fast', 'Power'], tmp_path / 'wire-state.json')
    out = _read(p)['band_orders']
    assert out['light'] == ['Fast', 'Default']
    assert out['medium'] == ['Default']
    assert out['heavy'] == ['Power', 'Default']
    assert rep.added == []
    assert sorted(rep.pruned) == ['Ghost', 'Phantom']


def test_sync_idempotent_no_rewrite(tmp_path):
    p = _policy(tmp_path, orders={
        'light': ['Fast', 'Default'],
        'medium': ['Default', 'Fast'],
        'heavy': ['Power', 'Default'],
    })
    state = tmp_path / 'wire-state.json'
    auto_wire.sync_band_orders(p, ['Default', 'Fast', 'Power'], state)
    before = p.read_bytes()
    mtime = os.path.getmtime(p)
    time.sleep(0.05)
    rep = auto_wire.sync_band_orders(p, ['Default', 'Fast', 'Power'], state)
    assert p.read_bytes() == before
    assert os.path.getmtime(p) == mtime
    assert rep.added == [] and rep.pruned == []


def test_report_persisted_and_reloaded(tmp_path):
    p = _policy(tmp_path, orders={
        'light': ['Fast'], 'medium': ['Fast'], 'heavy': ['Fast'],
    })
    state = tmp_path / 'wire-state.json'
    rep = auto_wire.sync_band_orders(p, ['Fast', 'New1'], state)
    data = json.loads(state.read_text())
    assert data['added'] == ['New1']
    assert data['pruned'] == []
    assert isinstance(data['ts'], float)
    # no-op sync must not clobber the last real report
    auto_wire.sync_band_orders(p, ['Fast', 'New1'], state)
    assert json.loads(state.read_text())['added'] == ['New1']
    assert rep.added == ['New1']


def test_malformed_yaml_is_noop(tmp_path):
    p = tmp_path / 'routing-policy.yaml'
    p.write_text('band_orders: [unclosed')
    before = p.read_bytes()
    rep = auto_wire.sync_band_orders(
        p, ['A', 'B'], tmp_path / 'wire-state.json')
    assert p.read_bytes() == before
    assert rep.added == [] and rep.pruned == []


def test_preserves_other_policy_keys(tmp_path):
    p = _policy(tmp_path, orders={
        'light': ['Fast'], 'medium': ['Fast'], 'heavy': ['Fast'],
    }, extra={'auto_tune': True,
              'schedules': [{'name': 'night', 'window': '22:00-06:00'}]})
    auto_wire.sync_band_orders(
        p, ['Fast', 'X'], tmp_path / 'wire-state.json')
    data = _read(p)
    assert data['auto_tune'] is True
    assert data['schedules'] == [{'name': 'night', 'window': '22:00-06:00'}]
    assert data['provider_rules']['exclude'] == ['lm_studio']
    assert data['band_orders']['light'] == ['Fast', 'X']


if __name__ == '__main__':
    import pytest
    raise SystemExit(pytest.main([__file__, '-q']))


# --- S4 (TDD) RED: pinned bands are frozen against auto-wire ---

def test_pinned_band_freezes_against_sync(tmp_path):
    p = _policy(tmp_path, orders={
        'light': ['Fast', 'Default'],
        'medium': ['Default', 'Fast'],
        'heavy': ['Power', 'Ghost'],
    }, extra={'pinned_bands': {'heavy': True}})
    rep = auto_wire.sync_band_orders(
        p, ['Default', 'Fast', 'Power', 'Storyteller'],
        tmp_path / 'wire-state.json')
    out = _read(p)['band_orders']
    # pinned heavy keeps its order verbatim (add and prune both skipped)
    assert out['heavy'] == ['Power', 'Ghost']
    # unpinned bands still sync
    assert out['light'] == ['Fast', 'Default', 'Storyteller']
    assert out['medium'] == ['Default', 'Fast', 'Storyteller']
    assert rep.pinned == ['heavy']

def test_catalog_sync_owns_only_automatic_entries(tmp_path):
    path = _policy(tmp_path, {b: ['Manual'] for b in ('light','medium','heavy')})
    state = tmp_path / 'wire-state.json'
    catalog = tmp_path / 'catalog.yaml'
    sparse = {'name':'Unknown','chat':{'provider':'a','name':'m'}}
    entry = {'name':'X','chat':{'provider':'a','name':'x'},'routing':{'bands':['medium','heavy']}}
    catalog.write_text(yaml.safe_dump([entry, sparse]))
    def sync():
        return auto_wire.sync_band_orders(path, [], state, catalog_path=catalog, strict=True)
    rep = sync()
    assert rep.unassigned['Unknown'] and 'Manual' in rep.stale
    expected = {'light':['Manual'], 'medium':['Manual','X'], 'heavy':['Manual','X']}
    assert _read(path)['band_orders'] == expected
    before = [f.stat().st_mtime_ns for f in (path,state)]
    sync()
    assert before == [f.stat().st_mtime_ns for f in (path,state)]
    data = _read(path)
    data['band_orders']['medium'].remove('X')
    data['pinned_bands'] = {'heavy': True}
    path.write_text(yaml.safe_dump(data))
    entry['description'] = 'new'
    catalog.write_text(yaml.safe_dump([entry,sparse]))
    sync()
    assert _read(path) == data
    catalog.write_text(yaml.safe_dump([sparse]))
    assert 'X' in sync().stale and _read(path) == data
    data['pinned_bands'] = {}
    path.write_text(yaml.safe_dump(data))
    sync()
    assert _read(path)['band_orders']['heavy'] == ['Manual']


def test_catalog_sync_manual_is_per_band(tmp_path):
    path = _policy(tmp_path, {b: ['Manual'] for b in ('light', 'medium', 'heavy')})
    state = tmp_path / 'wire-state.json'
    catalog = tmp_path / 'catalog.yaml'
    entry = {'name': 'X', 'chat': {'provider': 'a', 'name': 'x'},
             'routing': {'bands': ['medium', 'heavy']}}
    catalog.write_text(yaml.safe_dump([entry]))
    def sync():
        return auto_wire.sync_band_orders(path, [], state, catalog_path=catalog, strict=True)
    sync()
    out = _read(path)['band_orders']
    assert 'X' in out['medium'] and 'X' in out['heavy'] and 'X' not in out['light']
    data = _read(path)
    data['band_orders']['light'].append('X')
    data['band_orders']['medium'].remove('X')
    path.write_text(yaml.safe_dump(data))
    entry['description'] = 'changed'
    catalog.write_text(yaml.safe_dump([entry]))
    sync()
    out = _read(path)['band_orders']
    assert 'X' in out['light'], out
    assert 'X' not in out['medium'], out
    assert 'X' in out['heavy'], out


def test_catalog_sync_sparse_reason_and_default_state(tmp_path):
    path = _policy(tmp_path, {b: ['Manual'] for b in ('light', 'medium', 'heavy')})
    catalog = tmp_path / 'catalog.yaml'
    sparse = {'name': 'Unknown', 'chat': {'provider': 'a', 'name': 'm'}}
    entry = {'name': 'X', 'chat': {'provider': 'a', 'name': 'x'},
             'routing': {'bands': ['medium']}}
    catalog.write_text(yaml.safe_dump([entry, sparse]))
    rep = auto_wire.sync_band_orders(path, [], None, catalog_path=catalog, strict=True)
    assert (tmp_path / 'wire-state.json').exists()
    assert 'evidence' in rep.unassigned['Unknown'].lower()
    out = _read(path)['band_orders']
    assert out['light'] == ['Manual'] and out['medium'] == ['Manual', 'X']
    assert out['heavy'] == ['Manual']


def test_catalog_sync_sidecar_failure_rolls_back_policy(tmp_path, monkeypatch):
    import pytest
    from helpers import policy_store
    path = _policy(tmp_path, {b: ['Manual'] for b in ('light', 'medium', 'heavy')})
    state = tmp_path / 'wire-state.json'
    catalog = tmp_path / 'catalog.yaml'
    entry = {'name': 'X', 'chat': {'provider': 'a', 'name': 'x'},
             'routing': {'bands': ['medium']}}
    catalog.write_text(yaml.safe_dump([entry]))
    before = path.read_bytes()
    real_replace = os.replace
    def fail_state(src, dst):
        if Path(dst) == state:
            raise OSError('blocked')
        return real_replace(src, dst)
    monkeypatch.setattr(os, 'replace', fail_state)
    with pytest.raises(policy_store.PolicyError):
        auto_wire.sync_band_orders(path, [], state, catalog_path=catalog, strict=True)
    assert path.read_bytes() == before
    assert not state.exists()
    assert sorted(p.name for p in tmp_path.iterdir()) == ['catalog.yaml', 'routing-policy.yaml']


def test_catalog_sync_stable_ids_survive_rename_and_name_reuse(tmp_path):
    path = _policy(tmp_path, {b: ['Manual'] for b in ('light', 'medium', 'heavy')})
    state = tmp_path / 'wire-state.json'
    catalog = tmp_path / 'catalog.yaml'
    entry = {'name': 'Original', 'chat': {'provider': 'a', 'name': 'x'},
             'routing': {'preset_id': 'alpha', 'bands': ['medium']}}
    catalog.write_text(yaml.safe_dump([entry]))

    def sync():
        return auto_wire.sync_band_orders(
            path, [], state, catalog_path=catalog, strict=True)

    sync()
    assert _read(path)['band_orders']['medium'] == ['Manual', 'id:alpha']

    entry['name'] = 'Renamed'
    reused = {'name': 'Original', 'chat': {'provider': 'a', 'name': 'y'},
              'routing': {'preset_id': 'beta', 'bands': ['heavy']}}
    catalog.write_text(yaml.safe_dump([entry, reused]))
    report = sync()
    orders = _read(path)['band_orders']
    assert orders['medium'] == ['Manual', 'id:alpha']
    assert orders['heavy'] == ['Manual', 'id:beta']
    assert 'id:alpha' not in report.stale
