"""Extension behavior: no-key guard, failure caching, success caching.

Loads the real extension file and stubs its plugin-helper imports, so the
executed code path is the deployed one while the test stays hermetic.
Run with cwd=/a0 using /opt/venv-a0/bin/python (framework helpers required).
"""
import asyncio
import importlib.util
import os
import sys
import types
from pathlib import Path
from types import SimpleNamespace

# Framework root first: the extension imports `helpers.extension` (framework),
# and `usr.plugins.*` namespace packages live under /a0 too. The plugin's own
# helpers/ dir must NOT precede it or it would shadow the framework package.
if '/a0' not in sys.path:
    sys.path.insert(0, '/a0')

EXT_PATH = Path(__file__).resolve().parents[1] / 'extensions/python/chat_model_call_before/_10_jev_route.py'


def _load_ext():
    # seed fake plugin-helper modules BEFORE the extension imports them
    spec = importlib.util.spec_from_file_location(
        'usr.plugins.jev_router.helpers.messages',
        Path(__file__).resolve().parents[1] / 'helpers/messages.py')
    fake_messages = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fake_messages)

    fake_mentions = types.ModuleType('usr.plugins.jev_router.helpers.mentions')
    fake_mentions.parse = lambda text, providers: SimpleNamespace(
        exclude=[], prefer=[], free=False, ttl_hours=0)
    fake_mentions.session_excludes = lambda sid: []
    fake_mentions.remember = lambda *a, **k: None

    fake_pool = types.ModuleType('usr.plugins.jev_router.helpers.pool')
    pool_spec = importlib.util.spec_from_file_location(
        'jev_test_pool', Path(__file__).resolve().parents[1] / 'helpers/pool.py')
    pool = importlib.util.module_from_spec(pool_spec)
    pool_spec.loader.exec_module(pool)
    fake_pool._reply_limit = pool._reply_limit
    fake_pool.pool_fingerprint = lambda entries: 'fp1'

    state = {'result': None, 'kwargs': None, 'calls': 0}

    fake_router = types.ModuleType('usr.plugins.jev_router.helpers.router')

    async def fake_route(**kwargs):
        state['calls'] += 1
        state['kwargs'] = kwargs
        return state['result']

    fake_router.route = fake_route
    # These unit tests isolate instrumentation; b1_loop exercises real authorization.
    fake_router.live_revision = lambda entries, path: ('fixed', False)
    fake_router.authorized_result = lambda *args: True

    for name, mod in [
        ('usr.plugins.jev_router.helpers.messages', fake_messages),
        ('usr.plugins.jev_router.helpers.mentions', fake_mentions),
        ('usr.plugins.jev_router.helpers.pool', fake_pool),
        ('usr.plugins.jev_router.helpers.router', fake_router),
    ]:
        sys.modules[name] = mod

    spec = importlib.util.spec_from_file_location('jev_route_ext_test', EXT_PATH)
    ext_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ext_mod)
    return ext_mod, state


def _make_ext(ext_mod, cfg):
    ext = ext_mod.JevRouteChatCall.__new__(ext_mod.JevRouteChatCall)
    ext.agent = SimpleNamespace(context=SimpleNamespace(id='sess-test'))
    ext_mod._plugin_cfg = lambda agent: cfg
    ext_mod._pool_entries = lambda: [SimpleNamespace(role='chat')]
    ext_mod._make_model_factory = lambda e=None: (lambda entry: 'FAKE_MODEL')
    ext._jev_client = lambda: object()
    ext._jev_model = lambda: 'jev-latest'
    ext._telemetry_path = lambda: Path('/tmp/jev_test_telemetry.db')
    return ext


def _run(ext, model='ORIGINAL'):
    call_data = {'model': model, 'messages': [{'role': 'user', 'id': 'fixture-delivery', 'content': 'hi'}]}
    asyncio.run(ext.execute(call_data=call_data))
    return call_data


def _cache_keys(ext_mod):
    return set(ext_mod.DECISION_CACHE.keys())


def test_fresh_install_without_key_leaves_chat_working():
    ext_mod, state = _load_ext()
    saved = os.environ.pop('TYPESAFE_API_KEY', None)
    try:
        ext = _make_ext(ext_mod, {'enabled': True})
        call_data = _run(ext)
        assert state['calls'] == 0, 'route() must not be called without an API key'
        assert call_data['model'] == 'ORIGINAL', (
            'fresh install without a key must keep the framework model')
        assert not _cache_keys(ext_mod), 'no-key skip must not be cached'
    finally:
        if saved is not None:
            os.environ['TYPESAFE_API_KEY'] = saved


def test_configured_key_later_removed_still_blocks():
    ext_mod, state = _load_ext()
    saved = os.environ.pop('TYPESAFE_API_KEY', None)
    from usr.plugins.jev_router.helpers import key_state
    key_state.remember_key_configured()
    try:
        ext = _make_ext(ext_mod, {'enabled': True})
        call_data = _run(ext)
        assert state['calls'] == 0, 'route() must not be called without an API key'
        assert isinstance(call_data['model'], ext_mod._BlockedTurn), (
            'removed key after configuration must fail closed')
        assert not _cache_keys(ext_mod), 'no-key skip must not be cached'
    finally:
        if saved is not None:
            os.environ['TYPESAFE_API_KEY'] = saved


def test_failed_judgment_is_not_cached():
    ext_mod, state = _load_ext()
    ext = _make_ext(ext_mod, {'enabled': True, 'jev_api_key': 'k'})
    state['result'] = SimpleNamespace(
        model=None, reason='jev query failed; keeping active preset model',
        fallback=True, advice=None)
    call_data = _run(ext)
    assert state['calls'] == 1
    assert call_data['model'] == 'ORIGINAL', 'failed judgment must keep framework model'
    assert not _cache_keys(ext_mod), 'failed judgments must not be cached'


def test_successful_judgment_is_cached_and_applied():
    ext_mod, state = _load_ext()
    ext = _make_ext(ext_mod, {'enabled': True, 'jev_api_key': 'k'})
    state['result'] = SimpleNamespace(
        model='FAKE_MODEL', reason='task_class=chat band=light -> preset Fast',
        fallback=False, advice=None)
    call_data = _run(ext)
    assert call_data['model'] == 'FAKE_MODEL'
    assert len(_cache_keys(ext_mod)) == 1


def test_global_confirmation_prompt_uses_router_text():
    ext_mod, state = _load_ext()
    ext = _make_ext(ext_mod, {'enabled': True, 'jev_api_key': 'k'})
    prompt = ('Confirm this global routing preference:\nEffect: exclude\n'
              'Target: provider:zai_coding\nJEV-CONFIRM 0123456789abcdef0123456789abcdef')
    state['result'] = SimpleNamespace(
        disposition='blocked', rule='confirm_global', reason_human=prompt)
    model = _run(ext)['model']
    assert isinstance(model, ext_mod._BlockedTurn)
    assert model.text == prompt
    import json
    response = asyncio.run(model.unified_turn())
    assert json.loads(response.response)['tool_args']['text'] == prompt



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


def test_blocked_delivery_ends_framework_loop_without_provider(tmp_path):
    # Fresh interpreter: the plugin's own `helpers` package must not shadow the
    # framework's. Import the checkout, never the installed plugin copy, by
    # prepending a temporary namespace root (usr/plugins/jev_router -> checkout).
    import subprocess
    root = EXT_PATH.parents[3]
    ns = tmp_path / 'probe-ns'
    plugin = ns / 'usr' / 'plugins' / 'jev_router'
    plugin.parent.mkdir(parents=True)
    plugin.symlink_to(root, target_is_directory=True)
    probe = root / 'tests' / 'b1_loop.py'
    subprocess.run(
        [sys.executable, '-B', str(probe)], cwd='/a0', check=True,
        env={**os.environ,
             'PYTHONPATH': f"{ns}:/a0:" + os.getenv('PYTHONPATH', ''),
             'LITELLM_LOCAL_MODEL_COST_MAP': 'True',
             'JEV_ROUTER_DEBUG_LOG': str(tmp_path / 'probe-debug.log')},
        timeout=60)


def test_clarification_is_local_and_does_not_echo_policy(monkeypatch):
    import json
    ext_mod, state = _load_ext()
    ext = _make_ext(ext_mod, {'enabled': True, 'jev_api_key': 'k'})
    llm = types.ModuleType('helpers.llm_result')
    llm.LLMResult = SimpleNamespace(non_llm=SimpleNamespace)
    monkeypatch.setitem(sys.modules, 'helpers.llm_result', llm)
    for rule, expected in [('clarify_project', 'project'), ('clarify_task', 'task'),
                           ('clarify_time','time zone'), ('clarify_target','provider'), ('clarify','billing')]:
        state['result'] = SimpleNamespace(model=None, disposition='blocked', rule=rule, reason_human='PRIVATE')
        model = _run(ext)['model']
        assert isinstance(model, ext_mod._BlockedTurn)
        answer = json.loads(asyncio.run(model.unified_turn()).response)
        assert expected in answer['tool_args']['text'] and 'PRIVATE' not in str(answer)
        assert not _cache_keys(ext_mod)


def test_alias_remap_invalidates_same_delivery():
    ext_mod, state = _load_ext()
    cfg = {'enabled': True, 'jev_api_key': 'k', 'provider_aliases': {'Sky':'alpha'}}
    ext = _make_ext(ext_mod, cfg)
    state['result'] = SimpleNamespace(model='alpha', reason='route', fallback=False, advice=None)
    assert _run(ext)['model'] == 'alpha'
    assert _run(ext)['model'] == 'alpha' and state['calls'] == 1
    cfg['provider_aliases']['Sky'] = 'beta'
    state['result'].model = 'beta'
    assert _run(ext)['model'] == 'beta' and state['calls'] == 2


def test_timed_result_never_cached_and_expiry_blocks():
    from datetime import UTC, datetime, timedelta
    ext_mod, state = _load_ext()
    ext = _make_ext(ext_mod, {'enabled': True, 'jev_api_key': 'k'})
    state['result'] = SimpleNamespace(model='alpha', reason='route', fallback=False, advice=None,
                                     expires_at=datetime.now(UTC) + timedelta(hours=1))
    assert _run(ext)['model'] == 'alpha' and not _cache_keys(ext_mod)
    state['result'].expires_at = datetime.now(UTC) - timedelta(seconds=1)
    assert isinstance(_run(ext)['model'], ext_mod._BlockedTurn)
    assert not _cache_keys(ext_mod)

def test_expiry_during_preparation_blocks(monkeypatch):
    from datetime import datetime, UTC, timedelta
    import datetime as module
    ext_mod, state = _load_ext()
    ext = _make_ext(ext_mod, {'enabled': True, 'jev_api_key': 'k'})
    now = datetime.now(UTC)
    deadline = now + timedelta(seconds=1)
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now
    def prepare(*args, **kwargs):
        nonlocal now
        now = deadline
        return 'alpha'
    monkeypatch.setattr(module, 'datetime', Clock)
    monkeypatch.setattr(ext_mod, '_prepare_routed_model', prepare)
    state['result'] = SimpleNamespace(model='alpha', reason='route', fallback=False, advice=None, expires_at=deadline)
    assert isinstance(_run(ext)['model'], ext_mod._BlockedTurn)
    assert not _cache_keys(ext_mod)


def test_preference_handoff_rechecks_scope_and_revision(monkeypatch, tmp_path):
    from usr.plugins.jev_router.helpers import preference_store as storage
    monkeypatch.setattr(storage, 'DATA_DIR', tmp_path / 'preferences')
    store = storage.provision()
    mod, state = _load_ext()
    ext = _make_ext(mod, {'enabled': True, 'jev_api_key': 'k', 'single_owner_preferences': True})
    state['result'] = SimpleNamespace(model='alpha', reason='route', fallback=False,
                                      advice=None, preference_version=(store.owner, 0))
    monkeypatch.setattr(mod, '_prepare_routed_model', lambda *a, **kw: 'alpha')
    assert _run(ext)['model'] == 'alpha'

    def change_rule(*args, **kwargs):
        rule = storage.Rule('conversation', 'sess-test', 'exclude', 'provider:alpha', None)
        store.apply('change', 0, [rule], now=1)
        return 'alpha'

    monkeypatch.setattr(mod, '_prepare_routed_model', change_rule)
    assert isinstance(_run(ext)['model'], mod._BlockedTurn)
    assert store.snapshot({'conversation': 'sess-test'}, now=2)[0] == 1

    def switch_context(*args, **kwargs):
        ext.agent.context.id = 'different-conversation'
        return 'beta'

    state['result'].preference_version = (store.owner, 1)
    state['result'].model = 'beta'
    monkeypatch.setattr(mod, '_prepare_routed_model', switch_context)
    assert isinstance(_run(ext)['model'], mod._BlockedTurn)
    assert not _cache_keys(mod)


def test_financial_handoff_denied(monkeypatch):
    mod, state = _load_ext()
    ext = _make_ext(mod, {'enabled': True, 'jev_api_key': 'k'})
    events = []
    monkeypatch.setattr(mod, '_prepare_routed_model', lambda *a, **kw: events.append('prepare') or 'alpha')
    state['result'] = SimpleNamespace(model='alpha', reason='route', fallback=False, advice=None,
        billing_check=lambda entry: events.append('check') or False)
    assert isinstance(_run(ext)['model'], mod._BlockedTurn)
    assert events == ['prepare', 'check'] and not _cache_keys(mod)


def test_free_endpoint_handoff(monkeypatch):
    mod, state = _load_ext()
    ext = _make_ext(mod, {'enabled': True, 'jev_api_key': 'k'})
    entry = SimpleNamespace(provider='p', model='m:free', api_base='https://example.invalid/v1')
    prepared = SimpleNamespace(model_name='p/m:free', kwargs={'api_base': entry.api_base},
        a0_model_conf=SimpleNamespace(provider='p', name='m:free', api_base=entry.api_base))
    monkeypatch.setattr(mod, '_prepare_routed_model', lambda *a, **kw: prepared)
    state['result'] = SimpleNamespace(model=prepared, entry=entry, reason='route', fallback=False,
        advice=None, billing_check=lambda e: True)
    assert _run(ext)['model'] is prepared
    for key in ('model', 'models', 'model_list', 'fallback', 'fallbacks'):
        prepared.kwargs[key] = 'm'
        assert isinstance(_run(ext)['model'], mod._BlockedTurn)
        del prepared.kwargs[key]
    for override in ({'model': 'm'}, {'models': ['m']}, {'fallbacks': ['m']}, 'invalid'):
        prepared.kwargs['extra_body'] = override
        assert isinstance(_run(ext)['model'], mod._BlockedTurn)
    prepared.kwargs['extra_body'] = {'reasoning': {'effort': 'low'}}
    assert _run(ext)['model'] is prepared
    prepared.kwargs['api_base'] = 'https://elsewhere.invalid'
    assert isinstance(_run(ext)['model'], mod._BlockedTurn)
    prepared.kwargs['api_base'] = entry.api_base
    prepared.model_name = 'p/m'
    assert isinstance(_run(ext)['model'], mod._BlockedTurn)


def test_session_changes_during_preparation(monkeypatch):
    for warm in (False, True):
        mod, state = _load_ext()
        ext = _make_ext(mod, {'enabled': True, 'jev_api_key': 'k'})
        state['result'] = SimpleNamespace(model='alpha', reason='route', fallback=False, advice=None)
        if warm:
            assert _run(ext)['model'] == 'alpha' and _cache_keys(mod)
        def prepare(*args, **kwargs):
            ext.agent.context.id = 'different-chat'
            return 'alpha'
        monkeypatch.setattr(mod, '_prepare_routed_model', prepare)
        assert isinstance(_run(ext)['model'], mod._BlockedTurn)
        assert state['calls'] == 1 and not _cache_keys(mod)


def test_delegation_catalog_handoff(monkeypatch):
    import helpers
    for revoke in (False, True):
        mod, state = _load_ext()
        ext = _make_ext(mod, {'enabled': True, 'jev_api_key': 'k',
                              'profile_capabilities': {'atlas': ['coding']}})
        reads = []
        def registry(project_name):
            reads.append(project_name)
            return [SimpleNamespace(name='atlas', description='GIS', enabled=not revoke or len(reads) == 1)]
        monkeypatch.setattr(helpers, 'projects', SimpleNamespace(get_context_project_name=lambda ctx: 'maps'), raising=False)
        monkeypatch.setattr(helpers, 'settings', SimpleNamespace(get_settings=lambda: {}), raising=False)
        monkeypatch.setattr(helpers, 'subagents', SimpleNamespace(get_agents_list=registry), raising=False)
        state['result'] = SimpleNamespace(model='alpha', reason='route', fallback=False, advice='Recommend atlas')
        messages = _run(ext)['messages']
        assert state['kwargs']['delegation_catalog'].match('coding') == 'atlas'
        assert reads == ['maps', 'maps']
        assert len(messages) == (1 if revoke else 2)
        if not revoke:
            assert messages[-1].content == 'Recommend atlas'


def test_capacity_cache_rechecks_prepared_request():
    mod, state = _load_ext()
    ext = _make_ext(mod, {'enabled': True, 'jev_api_key': 'k'})
    entry = SimpleNamespace(provider='local', model='model', preset_name='Fast',
                            role='chat', ctx_length=8192)
    mod._pool_entries = lambda: [entry]
    state['result'] = SimpleNamespace(model='FAKE_MODEL', entry=entry,
                                     reason='ok', fallback=False, advice=None)

    def run(count):
        data = {'model': 'ORIGINAL', 'prepared_input_tokens': count,
                'output_reserve': 1024, 'messages': [
                    {'role': 'user', 'id': 'same', 'content': 'hi'}]}
        asyncio.run(ext.execute(call_data=data))
        return data['model']

    assert run(7168) == 'FAKE_MODEL'
    assert state['kwargs']['prepared_input_tokens'] == 7168
    assert state['kwargs']['output_reserve'] == 1024
    assert run(7168) == 'FAKE_MODEL' and state['calls'] == 1
    state['result'] = SimpleNamespace(disposition='blocked', rule='capacity')
    denied = run(7169)
    assert state['calls'] == 2
    assert isinstance(denied, mod._BlockedTurn) and 'context' in denied.text.lower()


def test_capacity_estimates_full_input_once(monkeypatch):
    mod, state = _load_ext()
    ext = _make_ext(mod, {'enabled': True, 'jev_api_key': 'k'})
    seen = []
    monkeypatch.setitem(sys.modules, 'helpers.tokens', SimpleNamespace(
        approximate_tokens=lambda text: seen.append(text) or 7168))
    state['result'] = SimpleNamespace(disposition='blocked', rule='capacity')
    data = {'model': SimpleNamespace(kwargs={'max_completion_tokens': 1024}),
            'messages': [{'role': 'system', 'content': 'sys_marker'},
                         {'role': 'assistant', 'content': 'history_marker'},
                         {'role': 'user', 'content': 'hi'}],
            'responses_local_input_items': [{'content': 'history_marker'}],
            'a0_responses_function_tools': [{'name': 'tool_marker'}]}
    asyncio.run(ext.execute(call_data=data))
    assert state['kwargs']['prepared_input_tokens'] == 7168
    assert state['kwargs']['output_reserve'] == 1024
    assert len(seen) == 1
    for marker in ('sys_marker', 'history_marker', 'tool_marker'):
        assert seen[0].count(marker) == 1


def test_final_reply_budget_fresh_and_cached():
    mod, state = _load_ext()
    ext = _make_ext(mod, {'enabled': True, 'jev_api_key': 'k'})
    entry = SimpleNamespace(provider='local', model='model', preset_name='Fast',
                            role='chat', ctx_length=8192, output_reserve=512)
    mod._pool_entries = lambda: [entry]
    state['result'] = SimpleNamespace(model='FAKE_MODEL', entry=entry,
                                      reason='ok', fallback=False, advice=None)
    final = SimpleNamespace(kwargs={'max_tokens': 512})
    mod._prepare_routed_model = lambda *args, **kwargs: final

    def run():
        data = {'model': 'ORIGINAL', 'prepared_input_tokens': 7680,
                'messages': [{'role': 'user', 'id': 'same', 'content': 'hi'}]}
        asyncio.run(ext.execute(call_data=data))
        return data['model']

    assert run() is final
    final.kwargs = {'extra_body': {'max_output_tokens': 513}}
    denied = run()
    assert state['calls'] == 1
    assert isinstance(denied, mod._BlockedTurn) and 'context' in denied.text.lower()
    assert not mod.DECISION_CACHE
    for kwargs in ({'max_tokens': 513}, {'max_tokens': 512, 'extra_body': {'max_tokens': 511}},
                   {'max_completion_tokens': False}):
        final.kwargs = kwargs
        assert isinstance(run(), mod._BlockedTurn)
        assert not mod.DECISION_CACHE


def test_advice_respects_final_headroom(monkeypatch):
    import helpers
    row = SimpleNamespace(name='atlas', description='GIS', enabled=True)
    monkeypatch.setattr(helpers, 'projects', SimpleNamespace(get_context_project_name=lambda ctx: None), raising=False)
    monkeypatch.setattr(helpers, 'settings', SimpleNamespace(get_settings=lambda: {}), raising=False)
    monkeypatch.setattr(helpers, 'subagents', SimpleNamespace(get_agents_list=lambda project_name: [row]), raising=False)
    from usr.plugins.jev_router.helpers import local_model_tracker as tracker
    totals = []
    monkeypatch.setattr(tracker, 'record_context_pressure',
                        lambda provider, limit, total, **kw: totals.append(total))
    for count, expected in ((7671, 1), (7670, 2)):
        mod, state = _load_ext()
        ext = _make_ext(mod, {'enabled': True, 'jev_api_key': 'k',
                              'profile_capabilities': {'atlas': ['coding']}})
        entry = SimpleNamespace(provider='local', model='model', preset_name='Fast',
                                role='chat', ctx_length=8192, output_reserve=256)
        mod._pool_entries = lambda: [entry]
        final = SimpleNamespace(kwargs={'max_tokens': 512})
        mod._prepare_routed_model = lambda *args, **kwargs: final
        state['result'] = SimpleNamespace(model='alpha', entry=entry, reason='route',
                                          fallback=False, advice='Recommend atlas')
        seen = []
        mod._estimate_prepared_input_tokens = lambda payload: seen.append(payload) or 10
        data = {'model': 'ORIGINAL', 'prepared_input_tokens': count,
                'messages': [{'role': 'user', 'id': 'msg', 'content': 'hi'}]}
        asyncio.run(ext.execute(call_data=data))
        assert data['model'] is final
        assert len(data['messages']) == expected
        assert len(seen) == 1 and len(seen[0]['messages']) == 1
        assert seen[0]['messages'][0].content == 'Recommend atlas'
    assert totals == [8183, 8192]


def test_media_budget_requires_evidence_and_preserves_text(monkeypatch):
    mod, _ = _load_ext()
    seen = []
    monkeypatch.setitem(sys.modules, 'helpers.tokens', SimpleNamespace(
        approximate_tokens=lambda text: seen.append(text) or 40))
    for source, image in (
        ('messages', {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,SECRET'}}),
        ('responses_local_input_items', {'type': 'input_image', 'image_url': 'https://example.org/SECRET'}),
    ):
        payload = {source: [{'role': 'user', 'content': [
            {'type': 'input_text', 'text': 'read https://example.org/plain'}, image]}],
            'a0_responses_function_tools': [{'name': 'tool_marker'}]}
        assert mod._estimate_prepared_input_tokens(payload) is None
        payload['prepared_media_tokens'] = 350
        assert mod._estimate_prepared_input_tokens(payload) == 390
        assert 'SECRET' not in seen[-1]
        assert seen[-1].count('https://example.org/plain') == 1
        assert seen[-1].count('tool_marker') == 1
        payload['prepared_media_tokens'] = True
        assert mod._estimate_prepared_input_tokens(payload) is None


def test_candidate_image_allowance():
    mod, _ = _load_ext()
    image = {'type': 'input_image', 'file_id': 'opaque'}
    data = {'prepared_input_tokens': 40, 'responses_local_input_items': [image, image]}
    entry = SimpleNamespace(vision=True, capabilities={})
    for bad in (None, True, 0, -1, '200'):
        entry.capabilities['image_tokens_per_image'] = bad
        assert mod._estimate_prepared_input_tokens(data, entry) is None
    entry.capabilities['image_tokens_per_image'] = 200
    assert mod._estimate_prepared_input_tokens(data, entry) == 440
    data['prepared_media_tokens'] = 350
    assert mod._estimate_prepared_input_tokens(data, entry) == 390
    entry.vision = False
    assert mod._estimate_prepared_input_tokens(data, entry) is None


def test_image_dispatch_budget():
    mod, state = _load_ext()
    ext = _make_ext(mod, {'enabled': True, 'jev_api_key': 'k'})
    entry = SimpleNamespace(provider='local', model='model', preset_name='Fast',
                            role='chat', ctx_length=1000, output_reserve=100,
                            vision=True, capabilities={'image_tokens_per_image': 200})
    mod._pool_entries = lambda: [entry]
    state['result'] = SimpleNamespace(model='OK', entry=entry, reason='ok', fallback=False, advice=None)
    mod._prepare_routed_model = lambda *a, **kw: 'OK'
    def run(total=None):
        data = {'model': 'original', 'prepared_input_tokens': 500, 'prepared_media_tokens': total,
                'messages': [{'role': 'user', 'id': 'same', 'content': 'hi'}],
                'responses_local_input_items': [{'type': 'input_image'}] * 2}
        asyncio.run(ext.execute(call_data=data))
        return data['model']
    assert run() == 'OK'
    assert isinstance(run(401), mod._BlockedTurn)
    assert run(400) == 'OK'
    entry.capabilities.clear()
    mod.DECISION_CACHE.clear()
    assert isinstance(run(), mod._BlockedTurn)


def test_native_projection_budget(monkeypatch):
    mod, _ = _load_ext()
    monkeypatch.setattr(mod, '_text_tokens', len)
    chat = [{'role': 'user', 'content': 'short'}]
    native = [{'type': 'function_call_output', 'call_id': 'call_1', 'output': 'large' * 100}]
    tools = [{'name': 'lookup'}]
    for key in ('responses_local_input_items', 'responses_input_items'):
        data = {'messages': chat, key: native, 'previous_response_id': 'prev',
                'a0_responses_function_tools': tools}
        expected = len(mod._flatten_text(native[0]) + '\n' + mod._flatten_text(tools))
        assert mod._estimate_prepared_input_tokens(data) == expected
        data['prepared_input_tokens'] = 741
        assert mod._estimate_prepared_input_tokens(data) == 741
