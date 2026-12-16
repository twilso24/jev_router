"""Pre-selection extension wrapper: kwargs mutation and skip paths.

Loads the real extension file with stubbed flask/plugins/SDK/jev modules.
Run: cd /a0 && /opt/venv-a0/bin/python <this file>
"""
import asyncio
import importlib.util
import sys
import types
from pathlib import Path
from types import SimpleNamespace

if '/a0' not in sys.path:
    sys.path.insert(0, '/a0')

EXT_PATH = Path(__file__).resolve().parents[1] / 'extensions/python/_functions/initialize/initialize_agent/start/_10_jev_preselect.py'

CFG = {'enabled': True, 'chat_preselect': True, 'delegation_mode': 'auto',
       'jev_api_key': 'k', 'jev_model': 'jev-latest', 'jev_timeout_s': 2.0}


import pytest


@pytest.fixture(autouse=True)
def _restore_flask(monkeypatch):
    # Restore the real module (or its absence) after each initialization test.
    monkeypatch.delitem(sys.modules, 'flask', raising=False)
    yield
    sys.modules.pop('flask', None)


def _install_stubs(request_json):
    state = {'query_calls': 0}

    fake_flask = types.ModuleType('flask')
    fake_flask.request = SimpleNamespace(
        get_json=lambda silent=False: request_json)
    sys.modules['flask'] = fake_flask

    fake_plugins = types.ModuleType('helpers.plugins')
    fake_plugins.get_plugin_config = lambda name, agent=None, **kw: dict(CFG) if name == 'jev_router' else {}
    sys.modules['helpers.plugins'] = fake_plugins

    fake_subagents = types.ModuleType('helpers.subagents')
    fake_subagents.get_agents_list = lambda project_name=None: [
        SimpleNamespace(name=n, enabled=True, description=n) for n in ('default', 'developer', 'researcher', 'hacker', 'agent0')]
    sys.modules['helpers.subagents'] = fake_subagents

    sys.modules['helpers.settings'] = SimpleNamespace(get_settings=lambda: {'agent_profile': 'default'})
    fake_sdk = types.ModuleType('typesafe_sdk')
    import asyncio
    fake_sdk.RetryPolicy = SimpleNamespace
    class Client:
        def __init__(self, **kw):
            self.owner = asyncio.get_running_loop()
            state['retries'] = kw['retry'].max_retries

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            assert asyncio.get_running_loop() is self.owner
            state['closed'] = state.get('closed', 0) + 1

    fake_sdk.AsyncTypeSafeClient = Client
    sys.modules['typesafe_sdk'] = fake_sdk

    fake_jev = types.ModuleType('usr.plugins.jev_router.helpers.jev')
    async def fake_query(client, msg_state, questions, model, **kw):
        state['query_calls'] += 1
        state['offer'] = msg_state
        if 'after' in state:
            state['after']()
        return {'answers': {'profile': {'choice': state.get('choice', 'developer'), 'confidence': 0.9},
                            'task_class': {'choice': 'coding', 'confidence': 0.9}},
                'model': 'jev-latest', 'usage': {}}
    fake_jev.query = fake_query
    fake_jev.resolve_api_key = lambda cfg, env=None: str((cfg or {}).get('jev_api_key') or '')
    sys.modules['usr.plugins.jev_router.helpers.jev'] = fake_jev

    # Canonical preselect module: the extension imports the deployed path
    # (usr.plugins...), so pre-register the canonical file under that name.
    pspec = importlib.util.spec_from_file_location(
        'usr.plugins.jev_router.helpers.preselect',
        Path(__file__).resolve().parents[1] / 'helpers/preselect.py')
    pmod = importlib.util.module_from_spec(pspec)
    pspec.loader.exec_module(pmod)
    sys.modules['usr.plugins.jev_router.helpers.preselect'] = pmod
    return state


def _load():
    spec = importlib.util.spec_from_file_location('jev_preselect_ext_test', EXT_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _data():
    return {'args': (), 'kwargs': {'override_settings': {}}, 'result': None, 'exception': None}


def test_new_chat_sets_profile_in_override_settings():
    state = _install_stubs({'message': 'fix this python bug fast'})
    mod = _load()
    data = _data()
    mod.JevPreselectProfile.__new__(mod.JevPreselectProfile).execute(data=data)
    assert state.get('closed') == 1 and state.get('retries') == 0
    assert data['kwargs']['override_settings'].get('agent_profile') == 'developer', data


def test_explicit_profile_never_overridden():
    _install_stubs({'message': 'fix bug', 'agent_profile': 'researcher'})
    mod = _load()
    data = _data()
    mod.JevPreselectProfile.__new__(mod.JevPreselectProfile).execute(data=data)
    assert 'agent_profile' not in data['kwargs']['override_settings']


def test_empty_first_message_not_judged_by_start_hook():
    # WebUI chat creation sends no first message; the UI hook owns message 1.
    calls = _install_stubs({'message': ''})
    mod = _load()
    data = _data()
    mod.JevPreselectProfile.__new__(mod.JevPreselectProfile).execute(data=data)
    assert calls['query_calls'] == 0
    assert 'agent_profile' not in data['kwargs']['override_settings']


def test_existing_context_skipped():
    _install_stubs({'message': 'fix bug', 'context_id': 'abc'})
    mod = _load()
    data = _data()
    mod.JevPreselectProfile.__new__(mod.JevPreselectProfile).execute(data=data)
    assert 'agent_profile' not in data['kwargs']['override_settings']


def test_advise_mode_still_preselects():
    # chat_preselect owns profile selection; delegation_mode does not gate it.
    _install_stubs({'message': 'fix bug'})
    sys.modules['helpers.plugins'].get_plugin_config = lambda name, agent=None, **kw: dict(CFG, delegation_mode='advise')
    mod = _load()
    data = _data()
    mod.JevPreselectProfile.__new__(mod.JevPreselectProfile).execute(data=data)
    assert data['kwargs']['override_settings'].get('agent_profile') == 'developer', data


def test_no_api_key_skips_without_query():
    _install_stubs({'message': 'fix bug'})
    sys.modules['helpers.plugins'].get_plugin_config = lambda name, agent=None, **kw: dict(CFG, jev_api_key='')
    mod = _load()
    data = _data()
    mod.JevPreselectProfile.__new__(mod.JevPreselectProfile).execute(data=data)
    assert 'agent_profile' not in data['kwargs']['override_settings']


def test_none_override_settings_replaced_not_crashed():
    _install_stubs({'message': 'fix bug'})
    mod = _load()
    data = {'args': (), 'kwargs': {'override_settings': None}, 'result': None, 'exception': None}
    mod.JevPreselectProfile.__new__(mod.JevPreselectProfile).execute(data=data)
    assert data['kwargs']['override_settings'].get('agent_profile') == 'developer'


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


def test_init_catalog_rechecked():
    for revoked in (False, True):
        state = _install_stubs({'message': 'map the coast'})
        atlas = SimpleNamespace(name='atlas', description='Maps', enabled=True)
        registry = sys.modules['helpers.subagents']
        rows = registry.get_agents_list() + [atlas]
        registry.get_agents_list = lambda project_name=None: rows
        state.update(choice='atlas', after=lambda: setattr(atlas, 'enabled', not revoked))
        data = _data()
        cls = _load().JevPreselectProfile
        cls.__new__(cls).execute(data=data)
        assert data['kwargs']['override_settings'] == ({} if revoked else {'agent_profile': 'atlas'})
        assert any(row['description'] == 'Maps' for row in state['offer']['profiles'])


def test_init_preserves_caller_profile():
    state = _install_stubs({'message': 'fix bug'})
    data = _data()
    data['kwargs']['override_settings']['agent_profile'] = 'researcher'
    cls = _load().JevPreselectProfile
    cls.__new__(cls).execute(data=data)
    assert data['kwargs']['override_settings']['agent_profile'] == 'researcher'
    assert not state['query_calls']


def test_new_chat_stages_selection_provenance():
    _install_stubs({'message': 'fix this python bug fast'})
    mod = _load()
    data = _data()
    mod.JevPreselectProfile.__new__(mod.JevPreselectProfile).execute(data=data)
    pending = data.get('jev_pending_profile_selection')
    assert pending['origin'] == 'preselected', data
    assert pending['profile'] == 'developer', data
    assert pending['delivery'] and pending['delivery_source'], data
    assert pending['revision'], data


def test_execute_inside_running_event_loop_preselects():
    """API requests run handlers in an event loop; sync init must still judge."""
    import asyncio as _asyncio
    calls = _install_stubs({'message': 'fix this python bug fast'})
    mod = _load()
    data = _data()

    async def _drive():
        mod.JevPreselectProfile.__new__(mod.JevPreselectProfile).execute(data=data)

    _asyncio.run(_drive())
    assert calls['query_calls'] == 1, calls
    assert data['kwargs']['override_settings'].get('agent_profile') == 'developer', data
    pending = data.get('jev_pending_profile_selection')
    assert pending and pending['origin'] == 'preselected' and pending['profile'] == 'developer'

@pytest.mark.parametrize('choice', ['developer', 'default'])
@pytest.mark.parametrize('anonymous', [True, False])
def test_init_budget_survives_profile_outcome(monkeypatch, choice, anonymous):
    from usr.plugins.jev_router.helpers import signals
    now = [10.0]
    monkeypatch.setattr(signals, 'time', SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setitem(CFG, 'jev_total_budget_s', .5)
    body = {'message': 'fix the python bug'}
    if not anonymous:
        body['message_id'] = 'first'
    state = _install_stubs(body)
    state.update(choice=choice, after=lambda: now.__setitem__(0, 10.35))
    data = _data()
    cls = _load().JevPreselectProfile
    cls.__new__(cls).execute(data=data)
    assert state['query_calls'] == 1
    data['result'] = SimpleNamespace(profile=choice, additional={})
    ctx = SimpleNamespace(get_data=lambda key: None, set_data=lambda *args: None)
    ctx.log = SimpleNamespace(logs=[])
    for path, name in [(EXT_PATH.parents[1] / 'end' / EXT_PATH.name, 'JevPreselectProvenance'),
                       (EXT_PATH.parents[4] / 'agent_init/_05_jev_selection.py', 'JevSelectionOrigin')]:
        spec = importlib.util.spec_from_file_location(name, path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        cls = getattr(mod, name)
        hook = cls.__new__(cls)
        hook.agent = SimpleNamespace(config=data['result'], context=ctx, number=0)
        hook.execute(data=data)
    ctx.log.logs.append(SimpleNamespace(type='user', content=body['message']))
    assert signals.classification_deadline(CFG, ctx, 'first') == 10.5
    ctx.log.logs.append(SimpleNamespace(type='user', content=body['message']))
    assert signals.classification_deadline(CFG, ctx, 'first') == 10.5
    assert signals.classification_deadline(CFG, ctx, 'second') == pytest.approx(10.85)
    assert not data['result'].additional
