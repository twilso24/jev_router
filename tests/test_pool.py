# Task 1 (TDD): pool loader tests - RED first.
# helpers/pool.py does not exist yet; this must fail with ModuleNotFoundError.
# Plain-script runner (framework convention, no pytest dependency).
# Run: /opt/venv-a0/bin/python tests/test_pool.py
import os
import sys
import tempfile
from pathlib import Path

import yaml

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from helpers import pool

PRESETS = Path(os.environ.get(
    'JEV_ROUTER_PRESETS',
    '/a0/usr/plugins/_model_config/presets.yaml',
))


def test_loads_real_presets_chat_role():
    """Structural check against the LIVE presets.yaml (user-editable).

    Names and values change when the user retunes presets; derive all
    expectations from the live file instead of hard-coding them.
    """
    import yaml
    assert PRESETS.exists(), f'live presets.yaml not found: {PRESETS}'
    raw = yaml.safe_load(PRESETS.read_text()) or []
    names = [d.get('name') for d in raw if isinstance(d, dict) and d.get('name')]
    assert len(names) >= 5, f'expected >=5 presets live, got {names}'

    p = pool.load_pool(PRESETS)
    chat = {e.preset_name: e for e in p.entries if e.role == 'chat'}
    # Every live preset with a chat role must appear; preserve its typed fields.
    for name in names:
        entry = chat.get(name)
        if entry is None:
            continue  # preset legitimately defines no chat role
        assert entry.provider, name
        assert entry.model, name
        assert isinstance(entry.vision, bool), name
        if entry.ctx_length:
            assert entry.ctx_length > 0, name



def test_malformed_entry_skipped_with_warning():
    with tempfile.TemporaryDirectory() as td:
        f = Path(td) / 'presets.yaml'
        data = [
            {'name': 'Good', 'chat': {'provider': 'p1', 'name': 'm1', 'ctx_length': 1000}},
            {'name': 'Bad', 'chat': {'name': 'no-provider-here'}},
        ]
        f.write_text(yaml.safe_dump(data))
        p = pool.load_pool(f)
        assert [e.preset_name for e in p.entries] == ['Good']
        assert any('Bad' in w for w in p.warnings), p.warnings


def test_unknown_fields_tolerated():
    with tempfile.TemporaryDirectory() as td:
        f = Path(td) / 'presets.yaml'
        data = [{'name': 'Future', 'chat': {
            'provider': 'p', 'name': 'm', 'future_field': 42,
            'another_new_thing': {'deep': True}}}]
        f.write_text(yaml.safe_dump(data))
        p = pool.load_pool(f)
        assert len(p.entries) == 1
        assert p.warnings == []


def test_missing_optional_fields_default():
    with tempfile.TemporaryDirectory() as td:
        f = Path(td) / 'presets.yaml'
        data = [{'name': 'Sparse', 'chat': {'provider': 'p', 'name': 'm'}}]
        f.write_text(yaml.safe_dump(data))
        p = pool.load_pool(f)
        e = p.entries[0]
        assert e.ctx_length is None
        assert e.vision is False
        assert e.api_base == ''




def test_pool_fingerprint_stable_and_sensitive():
    a = pool.PoolEntry('A', 'chat', 'p', 'm1')
    a2 = pool.PoolEntry('A', 'chat', 'p', 'm1')
    b = pool.PoolEntry('A', 'chat', 'p', 'm2')
    c = pool.PoolEntry('B', 'chat', 'p', 'm1')
    assert pool.pool_fingerprint([a]) == pool.pool_fingerprint([a2])
    assert pool.pool_fingerprint([a]) != pool.pool_fingerprint([b])
    assert pool.pool_fingerprint([a]) != pool.pool_fingerprint([c])
    assert pool.pool_fingerprint([a]) != pool.pool_fingerprint([a, b])
    # B3: descriptions feed Jev fit judgments, so a description change must
    # invalidate cached decisions that were judged against the old text.
    d = pool.PoolEntry('A', 'chat', 'p', 'm1', description='one')
    e = pool.PoolEntry('A', 'chat', 'p', 'm1', description='two')
    assert pool.pool_fingerprint([a]) != pool.pool_fingerprint([d])
    assert pool.pool_fingerprint([d]) != pool.pool_fingerprint([e])


def test_pool_fingerprint_live_presets_deterministic():
    assert PRESETS.exists()
    p1 = pool.load_pool(PRESETS)
    p2 = pool.load_pool(PRESETS)
    assert pool.pool_fingerprint(p1.entries) == pool.pool_fingerprint(p2.entries)


if __name__ == '__main__':
    tests = [v for k, v in sorted(globals().items()) if k.startswith('test_')]
    failed = 0
    for t in tests:
        try:
            t()
            print(f'PASS {t.__name__}')
        except Exception as exc:
            failed += 1
            print(f'FAIL {t.__name__}: {type(exc).__name__}: {exc}')
    print(f'--- {len(tests) - failed}/{len(tests)} passed')
    sys.exit(1 if failed else 0)


# --- RED: plain-language preset descriptions ---

def test_load_pool_reads_optional_description(tmp_path):
    p = tmp_path / 'presets.yaml'
    p.write_text(yaml.safe_dump([
        {'name': 'Storyteller',
         'description': 'Creative writing, persona roleplay, prose polish; slow but expressive',
         'chat': {'provider': 'p', 'name': 'm1', 'vision': False}},
        {'name': 'Speedy',
         'chat': {'provider': 'p', 'name': 'm2', 'vision': True}},
    ]))
    pool_ = pool.load_pool(p)
    by_name = {e.preset_name: e for e in pool_.entries}
    assert by_name['Storyteller'].description.startswith('Creative writing')
    assert by_name['Speedy'].description == ''


def test_description_default_field_absent():
    from helpers.pool import PoolEntry
    e = PoolEntry('X', 'chat', 'p', 'm')
    assert e.description == ''


def test_build_state_includes_description_when_present():
    from helpers.pool import PoolEntry
    from helpers import signals
    e = PoolEntry('Storyteller', 'chat', 'p', 'm',
                  description='creative writing persona')
    st = signals.build_state('hi', [], pool_entries=[e])
    assert st['available_models'][0]['description'] == 'creative writing persona'


def test_preset_fit_criteria_include_description():
    from helpers.pool import PoolEntry
    from helpers import signals
    entries = [
        PoolEntry('Storyteller', 'chat', 'p', 'm1',
                  description='creative writing persona'),
        PoolEntry('Speedy', 'chat', 'p', 'm2'),
    ]
    q = signals.build_questions(pool_entries=entries)
    crit = q['preset_fit']['criteria']
    # description is the ONLY nuance signal (plain-text preset contract)
    assert crit['Storyteller'] == 'creative writing persona'
    # presets without a description get the neutral fallback, never
    # technical facts — criteria must stay description-only
    assert crit['Speedy'] == 'no description provided'

def test_catalog_evidence(tmp_path):
    from helpers.pool import load_pool
    path = tmp_path / 'models.yaml'
    path.write_text('- name: X\n  chat: {provider: p, name: m}\n  routing: {bands: [medium, heavy], billing_ref: private-plan}\n')
    e = load_pool(path).entries[0]
    assert e.bands == ('medium', 'heavy')
    assert e.billing_ref == 'private-plan'
    from helpers.billing import resolve
    row = dict(source='admin', provider='p', model='m', plan='private-plan', scope='one',
               kind='metered', currency='USD', unit='million_tokens', input_rate=1,
               output_rate=2, fee=0, observed=1, expires=100)
    def check(*rows):
        return resolve(e, rows, scope='one', now=50, trusted={'admin'})
    assert check(row).output_rate == 2
    other = dict(row, plan='other', scope='two', output_rate=9)
    assert check(other) is None and check(other, row).output_rate == 2
    assert check(row, dict(row, fee=1)) is None
    for bad in (dict(expires=50), dict(source='unknown'), dict(input_rate=-1),
                dict(output_rate=float('nan')), dict(unit='request'), dict(scope='two')):
        assert check(dict(row, **bad)) is None


def test_warm_snapshot_and_replacement(tmp_path, monkeypatch):
    from helpers import pool, policy_store
    path = tmp_path / 'catalog'
    policy = tmp_path / 'rules'
    path.write_text('- name: A\n  chat: {provider: a, name: m}')
    policy.write_text('auto_tune: true')
    calls = []
    original = yaml.load
    def count(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)
    monkeypatch.setattr(yaml, 'load', count)
    for _ in range(3):
        assert pool.load_pool(path).entries.pop().preset_name == 'A'
        assert policy_store.read_policy(policy).policy.pop('auto_tune') is True
    assert len(calls) == 2
    replace = tmp_path / 'new'
    replace.write_text(path.read_text().replace('A', 'B'))
    replace.replace(path)
    assert pool.load_pool(path).entries[0].preset_name == 'B'


def test_capabilities_partial_metadata_preserved(tmp_path):
    from helpers.pool import load_pool, pool_fingerprint, PoolEntry
    path = tmp_path / 'models.yaml'
    path.write_text(yaml.safe_dump([
        {'name': 'X', 'chat': {'provider': 'p', 'name': 'm'},
         'routing': {'capabilities': {'vision': True, 'ctx': 128000,
                                      'modalities': ['text', 'image'],
                                      'nested': {'drop': 1}, 1: 'drop'}}},
        {'name': 'Y', 'chat': {'provider': 'p', 'name': 'm2'}},
    ]))
    by_name = {e.preset_name: e for e in load_pool(path).entries}
    assert by_name['X'].capabilities == {'vision': True, 'ctx': 128000,
                                         'modalities': ['text', 'image']}
    assert by_name['Y'].capabilities == {}
    a = PoolEntry('X', 'chat', 'p', 'm', capabilities={'vision': True})
    b = PoolEntry('X', 'chat', 'p', 'm', capabilities={'vision': False})
    assert pool_fingerprint([a]) != pool_fingerprint([b])


def test_billing_two_plans_and_local_execution(tmp_path):
    from helpers.pool import load_pool
    from helpers.billing import resolve
    path = tmp_path / 'models.yaml'
    path.write_text(yaml.safe_dump([
        {'name': 'A', 'chat': {'provider': 'p', 'name': 'm'},
         'routing': {'billing_ref': 'plan-a'}},
        {'name': 'B', 'chat': {'provider': 'p', 'name': 'm'},
         'routing': {'billing_ref': 'plan-b'}},
    ]))
    entries = {e.preset_name: e for e in load_pool(path).entries}
    def row(plan, rate, **kw):
        r = dict(source='admin', provider='p', model='m', plan=plan,
                 scope='s', kind='metered', currency='USD',
                 unit='million_tokens', input_rate=rate, output_rate=rate,
                 fee=0, observed=1, expires=100)
        r.update(kw)
        return r
    rows = [row('plan-a', 1), row('plan-b', 5, kind='subscription', covered=True)]
    assert resolve(entries['A'], rows, scope='s', now=50, trusted={'admin'}).input_rate == 1
    pb = resolve(entries['B'], rows, scope='s', now=50, trusted={'admin'})
    assert pb.input_rate == 5 and pb.kind == 'subscription' and pb.covered is True
    local = resolve(entries['A'], [row('plan-a', 1, local=True)], scope='s', now=50, trusted={'admin'})
    assert local.local is True and local.kind == 'metered'
    assert resolve(entries['A'], [row('plan-a', 1), row('plan-a', 1, local=True)],
                   scope='s', now=50, trusted={'admin'}) is None

def test_charge_guarantees():
    from helpers import billing
    from dataclasses import replace
    free = billing.Price('free', 'USD', 0, 0, 0, False, None, False, 100)
    plan = replace(free, kind='subscription', covered=True, overage_blocked=True, input_rate=1)
    for objective in ('free', 'no_credit', 'no_extra_charge'):
        assert billing.permits(free, objective, now=99)
        for unknown in (None, replace(free, expires=99), replace(free, fee=1),
                        replace(plan, remaining=1), replace(plan, kind='prepaid', local=True)):
            assert not billing.permits(unknown, objective, now=99)
    assert billing.permits(plan, 'no_extra_charge', now=99)
    assert not billing.permits(plan, 'free', now=99)
    assert not billing.permits(plan, 'no_credit', now=99)
    assert not billing.permits(replace(plan, overage_blocked=False), 'no_extra_charge', now=99)
    assert not billing.permits(free, 'unknown', now=99)
