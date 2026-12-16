"""WebUI-path pre-selection extension (user_message_ui hook).

Loads the real extension file with stubbed framework modules.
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

EXT_PATH = Path(__file__).resolve().parents[1] / 'extensions/python/user_message_ui/_10_jev_preselect.py'

CFG = {'enabled': True, 'chat_preselect': True, 'delegation_mode': 'auto',
       'jev_api_key': 'k', 'jev_model': 'jev-latest', 'jev_timeout_s': 2.0}


class _FakeLog:
    def __init__(self):
        self.logs = []


class _FakeContext:
    def __init__(self, agent):
        self.id = 'ctx-test'
        self.log = _FakeLog()
        self.config = None
        self.agent0 = agent
        self._task = None
        self.saved = 0
        self.data = {}

    def is_running(self):
        return False

    def get_data(self, key, recursive=True):
        return self.data.get(key)

    def set_data(self, key, value, recursive=True):
        self.data[key] = value


class _FakeAgent:
    def __init__(self, profile='agent0'):
        self.number = 0
        self.config = SimpleNamespace(profile=profile)
        self.context = None
        self.data = {}


def _install_stubs():
    calls = {'initialize': [], 'query': 0, 'saved': 0, 'dirty': []}

    fake_plugins = types.ModuleType('helpers.plugins')
    fake_plugins.get_plugin_config = (
        lambda name, agent=None, **kw: dict(CFG) if name == 'jev_router' else {})
    sys.modules['helpers.plugins'] = fake_plugins

    fake_settings = types.ModuleType('helpers.settings')
    fake_settings.get_settings = lambda: {'agent_profile': 'agent0'}
    sys.modules['helpers.settings'] = fake_settings

    fake_projects = types.ModuleType('helpers.projects')
    fake_projects.get_context_project_name = lambda context: 'alpha'
    sys.modules['helpers.projects'] = fake_projects
    fake_subagents = types.ModuleType('helpers.subagents')
    fake_subagents.get_agents_list = lambda project_name=None: [
        SimpleNamespace(name=n, enabled=True, description=n) for n in ('default', 'developer', 'researcher', 'hacker', 'agent0')]
    sys.modules['helpers.subagents'] = fake_subagents

    fake_init = types.ModuleType('initialize')
    def fake_initialize_agent(override_settings=None):
        calls['initialize'].append(dict(override_settings or {}))
        return SimpleNamespace(profile=(override_settings or {}).get('agent_profile', 'agent0'))
    fake_init.initialize_agent = fake_initialize_agent
    sys.modules['initialize'] = fake_init

    fake_persist = types.ModuleType('helpers.persist_chat')
    fake_persist.save_tmp_chat = lambda ctx: calls.__setitem__('saved', calls['saved'] + 1)
    sys.modules['helpers.persist_chat'] = fake_persist

    fake_smi = types.ModuleType('helpers.state_monitor_integration')
    fake_smi.mark_dirty_for_context = (
        lambda cid, reason='': calls['dirty'].append((cid, reason)))
    sys.modules['helpers.state_monitor_integration'] = fake_smi

    fake_sdk = types.ModuleType('typesafe_sdk')
    import asyncio
    fake_sdk.RetryPolicy = SimpleNamespace
    class Client:
        def __init__(self, **kw):
            self.owner = asyncio.get_running_loop()
            calls['retries'] = kw['retry'].max_retries

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            assert asyncio.get_running_loop() is self.owner
            calls['closed'] = calls.get('closed', 0) + 1

    fake_sdk.AsyncTypeSafeClient = Client
    sys.modules['typesafe_sdk'] = fake_sdk

    fake_jev = types.ModuleType('usr.plugins.jev_router.helpers.jev')
    async def fake_query(client, msg_state, questions, model, **kw):
        calls['query'] += 1
        return {'answers': {'profile': {'choice': 'developer', 'confidence': 0.9}, 'task_class': {'choice': 'coding', 'confidence': 0.9}},
                'model': 'jev-latest', 'usage': {}}
    fake_jev.query = fake_query
    fake_jev.resolve_api_key = lambda cfg, env=None: str((cfg or {}).get('jev_api_key') or '')
    sys.modules['usr.plugins.jev_router.helpers.jev'] = fake_jev

    pspec = importlib.util.spec_from_file_location(
        'usr.plugins.jev_router.helpers.preselect',
        Path(__file__).resolve().parents[1] / 'helpers/preselect.py')
    pmod = importlib.util.module_from_spec(pspec)
    pspec.loader.exec_module(pmod)
    sys.modules['usr.plugins.jev_router.helpers.preselect'] = pmod
    return calls


def _load():
    spec = importlib.util.spec_from_file_location('jev_preselect_ui_test', EXT_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _make(mod, profile='agent0'):
    agent = _FakeAgent(profile)
    ctx = _FakeContext(agent)
    agent.context = ctx
    ext = mod.JevPreselectUi.__new__(mod.JevPreselectUi)
    ext.agent = agent
    return agent, ctx


def _run(ext, message='fix this python bug'):
    asyncio.run(ext.execute(agent=ext.agent, data={'message': message, 'message_id': 'message-1', 'attachment_paths': []}))


def test_fresh_chat_swaps_profile():
    calls = _install_stubs()
    mod = _load()
    agent, ctx = _make(mod)
    ext = mod.JevPreselectUi.__new__(mod.JevPreselectUi)
    ext.agent = agent
    _run(ext)
    assert calls.get('closed') == 1 and calls.get('retries') == 0
    assert calls['query'] == 1, calls
    assert calls['initialize'] and calls['initialize'][0].get('agent_profile') == 'developer', calls
    assert ctx.config is not None and ctx.agent0.config.profile == 'developer'
    selection = ctx.get_data('jev_profile_selection')
    assert selection['origin'] == 'preselected' and selection['profile'] == 'developer'
    assert selection['revision'] and selection['delivery']
    assert calls['saved'] == 1 and calls['dirty'], calls


def test_busy_chat_skipped():
    calls = _install_stubs()
    mod = _load()
    agent, ctx = _make(mod)
    ctx.is_running = lambda: True
    ext = mod.JevPreselectUi.__new__(mod.JevPreselectUi)
    ext.agent = agent
    _run(ext)
    assert calls['query'] == 0 and not calls['initialize']


def test_chat_with_history_skipped():
    calls = _install_stubs()
    mod = _load()
    agent, ctx = _make(mod)
    ctx.log.logs = [SimpleNamespace(type='user')]
    ext = mod.JevPreselectUi.__new__(mod.JevPreselectUi)
    ext.agent = agent
    _run(ext)
    assert calls['query'] == 0 and not calls['initialize']


def test_explicit_profile_wins():
    calls = _install_stubs()
    mod = _load()
    agent, ctx = _make(mod, profile='researcher')
    ext = mod.JevPreselectUi.__new__(mod.JevPreselectUi)
    ext.agent = agent
    _run(ext)
    assert calls['query'] == 0 and not calls['initialize']


def test_advise_mode_still_preselects():
    # chat_preselect owns profile selection; delegation_mode does not gate it.
    calls = _install_stubs()
    sys.modules['helpers.plugins'].get_plugin_config = (
        lambda name, agent=None, **kw: dict(CFG, delegation_mode='advise') if name == 'jev_router' else {})
    mod = _load()
    agent, ctx = _make(mod)
    ext = mod.JevPreselectUi.__new__(mod.JevPreselectUi)
    ext.agent = agent
    _run(ext)
    assert calls['query'] == 1


def test_no_key_skipped():
    calls = _install_stubs()
    sys.modules['helpers.plugins'].get_plugin_config = (
        lambda name, agent=None, **kw: dict(CFG, jev_api_key='') if name == 'jev_router' else {})
    mod = _load()
    agent, ctx = _make(mod)
    ext = mod.JevPreselectUi.__new__(mod.JevPreselectUi)
    ext.agent = agent
    _run(ext)
    assert calls['query'] == 0 and not calls['initialize']


def test_subordinate_agent_skipped():
    calls = _install_stubs()
    mod = _load()
    agent, ctx = _make(mod)
    agent.number = 1
    ext = mod.JevPreselectUi.__new__(mod.JevPreselectUi)
    ext.agent = agent
    _run(ext)
    assert calls['query'] == 0


def test_never_raises_on_init_failure():
    calls = _install_stubs()
    mod = _load()
    agent, ctx = _make(mod)
    sys.modules['initialize'].initialize_agent = (
        lambda override_settings=None: (_ for _ in ()).throw(RuntimeError('boom')))
    ext = mod.JevPreselectUi.__new__(mod.JevPreselectUi)
    ext.agent = agent
    _run(ext)  # must not raise
    assert ctx.agent0.config.profile == 'agent0'


def test_failed_swap_still_judges_once():
    calls = _install_stubs()
    sys.modules['initialize'].initialize_agent = (
        lambda override_settings=None: (_ for _ in ()).throw(RuntimeError('boom')))
    mod = _load()
    agent, ctx = _make(mod)
    ext = mod.JevPreselectUi.__new__(mod.JevPreselectUi)
    ext.agent = agent
    _run(ext)
    _run(ext)  # second hook call on the same chat must not re-judge
    assert calls['query'] == 1, calls


def test_swap_error_log_keeps_exception_line():
    _install_stubs()
    sys.modules['initialize'].initialize_agent = (
        lambda override_settings=None: (_ for _ in ()).throw(RuntimeError('boom')))
    mod = _load()
    msgs = []
    mod._dbg = lambda msg: msgs.append(msg() if callable(msg) else msg)
    agent, ctx = _make(mod)
    ext = mod.JevPreselectUi.__new__(mod.JevPreselectUi)
    ext.agent = agent
    _run(ext)
    assert any('RuntimeError: boom' in m for m in msgs), msgs


def test_greeting_only_chat_still_preselects():
    calls = _install_stubs()
    mod = _load()
    agent, ctx = _make(mod)
    ctx.log.logs = [SimpleNamespace(type='response')]  # framework greeting only
    ext = mod.JevPreselectUi.__new__(mod.JevPreselectUi)
    ext.agent = agent
    _run(ext)
    assert calls['query'] == 1, calls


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


def test_profile_decision_record_observes_verified_application():
    calls = _install_stubs()
    mod = _load()
    msgs = []
    mod._dbg = lambda m: msgs.append(m() if callable(m) else m)
    agent, ctx, = _make(mod)
    ext = mod.JevPreselectUi.__new__(mod.JevPreselectUi)
    ext.agent = agent
    _run(ext, message='fix this python bug')
    import json
    events = [json.loads(m[len('profile_decision '):]) for m in msgs
              if m.startswith('profile_decision ')]
    assert len(events) == 1, msgs
    event = events[0]
    assert event['kind'] == 'preselect'
    assert event['outcome'] == 'applied'
    assert event['application_result'] == 'applied'
    assert event['reason_code'] == 'task_profile_match'
    assert event['decision_id'] == 'preselect:ctx-test:message-1'
    assert event['previous_profile'] == 'agent0'
    assert event['suggested_profile'] == 'developer'
    assert event['current_profile'] == 'developer'
    assert event['effective_profile'] == 'developer'
    assert event['confidence'] == 0.9
    assert event['flags']['chat_preselect'] is True
    assert event['prerequisites']['plugin_enabled'] is True
    assert event['delivery_identity_source'] == 'message_id'
    assert 'executed' not in event
    assert ctx.get_data('jev_preselect_ui_decision') == event['decision_id']


def test_preselect_replay_same_message_id_does_not_requery_or_reapply():
    calls = _install_stubs()
    mod = _load()
    agent, ctx = _make(mod)
    ext = mod.JevPreselectUi.__new__(mod.JevPreselectUi)
    ext.agent = agent
    for _ in range(2):
        asyncio.run(ext.execute(agent=agent, data={
            'message': 'fix this python bug', 'message_id': 'message-1'}))
    assert calls['query'] == 1, calls
    assert len(calls['initialize']) == 1, calls
    assert calls['saved'] == 1 and len(calls['dirty']) == 1, calls
    assert ctx.get_data('jev_preselect_ui_decision') == 'preselect:ctx-test:message-1'


def test_preselect_distinct_id_does_not_override_nondefault_profile():
    calls = _install_stubs()
    mod = _load()
    agent, ctx = _make(mod)
    ext = mod.JevPreselectUi.__new__(mod.JevPreselectUi)
    ext.agent = agent
    for message_id in ('message-1', 'message-2'):
        asyncio.run(ext.execute(agent=agent, data={
            'message': 'fix this python bug', 'message_id': message_id}))
    assert calls['query'] == 1, calls
    assert calls['initialize'] == [{'agent_profile': 'developer'}], calls
    assert ctx.agent0.config.profile == 'developer'
    # The second delivery is independent, but cannot bypass profile precedence.
    assert ctx.get_data('jev_preselect_ui_decision') == 'preselect:ctx-test:message-2'


def test_preselect_init_failure_records_failed_and_actual_profile():
    _install_stubs()
    mod = _load()
    msgs = []
    mod._dbg = lambda m: msgs.append(m() if callable(m) else m)
    agent, ctx = _make(mod)
    sys.modules['initialize'].initialize_agent = (
        lambda override_settings=None: (_ for _ in ()).throw(RuntimeError('boom')))
    ext = mod.JevPreselectUi.__new__(mod.JevPreselectUi)
    ext.agent = agent
    _run(ext)
    import json
    events = [json.loads(m[len('profile_decision '):]) for m in msgs
              if m.startswith('profile_decision ')]
    assert len(events) == 1, msgs
    event = events[0]
    assert event['outcome'] == event['application_result'] == 'failed'
    assert event['reason_code'] == 'profile_apply_error'
    assert event['previous_profile'] == event['current_profile'] == 'agent0'
    assert event['effective_profile'] == 'agent0'
    assert event['suggested_profile'] == 'developer'
    assert event['decision_id'] == 'preselect:ctx-test:message-1'
    assert 'executed' not in event


def test_preselect_agent0_fallback_records_retained_with_error_reason():
    calls = _install_stubs()
    async def fail(*args, **kwargs):
        calls['query'] += 1
        raise RuntimeError('offline')
    sys.modules['usr.plugins.jev_router.helpers.jev'].query = fail
    mod = _load()
    msgs = []
    mod._dbg = lambda m: msgs.append(m() if callable(m) else m)
    agent, ctx = _make(mod)
    ext = mod.JevPreselectUi.__new__(mod.JevPreselectUi)
    ext.agent = agent
    _run(ext)
    import json
    events = [json.loads(m[len('profile_decision '):]) for m in msgs
              if m.startswith('profile_decision ')]
    assert len(events) == 1, msgs
    event = events[0]
    assert event['outcome'] == event['application_result'] == 'retained'
    assert event['reason_code'] == 'query_error'
    assert event['confidence'] is None
    assert event['suggested_profile'] == 'agent0'
    assert event['current_profile'] == event['effective_profile'] == 'agent0'
    assert not calls['initialize']


def test_preselect_manual_and_disabled_controls_emit_noop():
    for profile, cfg, reason in (
            ('researcher', CFG, 'manual_profile_lock'),
            ('agent0', dict(CFG, chat_preselect=False), 'chat_preselect_disabled'),
            ('agent0', dict(CFG, enabled=False), 'routing_disabled')):
        _install_stubs()
        sys.modules['helpers.plugins'].get_plugin_config = (
            lambda name, agent=None, _cfg=cfg, **kw: dict(_cfg) if name == 'jev_router' else {})
        mod = _load()
        msgs = []
        mod._dbg = lambda m: msgs.append(m() if callable(m) else m)
        agent, ctx = _make(mod, profile=profile)
        ext = mod.JevPreselectUi.__new__(mod.JevPreselectUi)
        ext.agent = agent
        _run(ext)
        import json
        events = [json.loads(m[len('profile_decision '):]) for m in msgs
                  if m.startswith('profile_decision ')]
        assert len(events) == 1, (reason, msgs)
        assert events[0]['outcome'] == events[0]['application_result'] == 'no-op'
        assert events[0]['reason_code'] == reason
        assert events[0]['current_profile'] == profile
        assert events[0]['confidence'] is None
        assert events[0]['decision_id'] == 'preselect:ctx-test:message-1'


def test_preselect_no_id_fallback_is_explicitly_best_effort():
    _install_stubs()
    mod = _load()
    msgs = []
    mod._dbg = lambda m: msgs.append(m() if callable(m) else m)
    agent, ctx = _make(mod)
    ext = mod.JevPreselectUi.__new__(mod.JevPreselectUi)
    ext.agent = agent
    asyncio.run(ext.execute(agent=agent, data={'message': 'fix this python bug'}))
    import json
    events = [json.loads(m[len('profile_decision '):]) for m in msgs
              if m.startswith('profile_decision ')]
    assert len(events) == 1, msgs
    assert events[0]['delivery_identity_source'] == 'context_text_fallback'
    assert events[0]['deduplication_scope'] == 'best_effort_context_text'


def test_project_specialist_offer_and_revocation():
    for revoke in (False, True):
        calls = _install_stubs()
        mod = _load()
        agent, ctx = _make(mod)
        ext = mod.JevPreselectUi.__new__(mod.JevPreselectUi)
        ext.agent = agent
        rows = [SimpleNamespace(name=n, description=d, enabled=e) for n,d,e in (
            ('agent0', 'General', True), ('atlas', 'Maps and geography', True),
            ('developer', 'Private', False))]
        scopes = []
        def registry(project_name=None):
            scopes.append(project_name)
            return rows
        sys.modules['helpers.subagents'].get_agents_list = registry
        offers = []
        async def query(client, state, questions, model):
            offers.append((state, questions))
            rows[1].enabled = not revoke
            return {'answers': {'profile': {'choice': 'atlas', 'confidence': 0.95}}}
        sys.modules['usr.plugins.jev_router.helpers.jev'].query = query
        _run(ext, 'Map the coast')
        assert scopes == ['alpha', 'alpha']
        assert len(offers) == 1 and 'Maps and geography' in str(offers[0][0])
        assert 'Private' not in str(offers) and 'developer' not in offers[0][1]['profile']['criteria']
        assert agent.config.profile == ('agent0' if revoke else 'atlas')
        assert len(calls['initialize']) == int(not revoke)


def test_request_message_id_recovers_delivery(monkeypatch):
    from flask import Flask
    calls = _install_stubs()
    mod = _load()
    agent, ctx = _make(mod)
    ext = mod.JevPreselectUi(agent=agent)
    ctx.data[mod._SEEN_KEY] = {'first': True}
    app = Flask(__name__)
    calls['query'] = 0
    with app.test_request_context('/api/message', method='POST',
                                   json={'text': 'Map the coast please',
                                         'context': ctx.id,
                                         'message_id': 'first'}):
        asyncio.run(ext.execute(data={'message': 'Map the coast please',
                                      'attachment_paths': []}))
    assert calls['query'] == 0
