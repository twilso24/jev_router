# TDD RED: route extension triggers auto-wire sync on pool fingerprint
# change (spec: auto-wire-presets.md, decision 1A).
# Run: /opt/venv-a0/bin/python tests/test_route_wiring.py
import asyncio
import json
import importlib.util
import sys
import types
from pathlib import Path
from types import SimpleNamespace
import pytest

if '/a0' not in sys.path:
    sys.path.insert(0, '/a0')

EXT_PATH = Path(__file__).resolve().parents[1] / 'extensions/python/chat_model_call_before/_10_jev_route.py'


def _load_ext(fingerprint, sync_calls):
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
    fake_pool.pool_fingerprint = lambda entries: fingerprint

    def _sync(policy_path, pool, state_path=None):
        sync_calls.append((policy_path, list(pool), state_path))
        return SimpleNamespace(added=['X'], pruned=[], ts=1.0)

    fake_auto_wire = types.ModuleType('usr.plugins.jev_router.helpers.auto_wire')
    fake_auto_wire.sync_band_orders = _sync

    fake_jev = types.ModuleType('usr.plugins.jev_router.helpers.jev')
    fake_jev.resolve_api_key = lambda cfg, env: 'test-key'
    fake_jev.get_client = lambda key, model, timeout: object()

    fake_router = types.ModuleType('usr.plugins.jev_router.helpers.router')

    async def fake_route(**kwargs):
        return SimpleNamespace(
            model='FAKE_MODEL',
            reason='task_class=chat band=light -> preset Fast',
            fallback=False, advice=None)

    fake_router.route = fake_route
    # These unit tests isolate instrumentation; b1_loop exercises real authorization.
    fake_router.live_revision = lambda entries, path: ('fixed', False)
    fake_router.authorized_result = lambda *args: True

    for name, mod in [
        ('usr.plugins.jev_router.helpers.messages', fake_messages),
        ('usr.plugins.jev_router.helpers.mentions', fake_mentions),
        ('usr.plugins.jev_router.helpers.pool', fake_pool),
        ('usr.plugins.jev_router.helpers.auto_wire', fake_auto_wire),
        ('usr.plugins.jev_router.helpers.jev', fake_jev),
        ('usr.plugins.jev_router.helpers.router', fake_router),
    ]:
        sys.modules[name] = mod

    # Order independence: other test files may have cached the PLUGIN's
    # `helpers` package (same name as the framework's). Pop `helpers*` so
    # `from helpers.extension import Extension` resolves to /a0 framework
    # code, then restore the previous cache state after loading.
    saved_helpers = {k: v for k, v in sys.modules.items()
                     if k == 'helpers' or k.startswith('helpers.')}
    for k in list(saved_helpers):
        del sys.modules[k]
    if '/a0' not in sys.path:
        sys.path.insert(0, '/a0')

    spec = importlib.util.spec_from_file_location(
        'jev_route_ext_wiring_test', EXT_PATH)
    ext_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ext_mod)

    # Restore cache state so this file leaves no helpers pollution behind.
    for k in [k for k in sys.modules if k == 'helpers' or k.startswith('helpers.')]:
        if k not in saved_helpers:
            del sys.modules[k]
    sys.modules.update(saved_helpers)
    return ext_mod


def _load_framework_transport():
    """Load the exact framework transport despite plugin helpers isolation."""
    saved_helpers = {k: v for k, v in sys.modules.items()
                     if k == 'helpers' or k.startswith('helpers.')}
    for key in list(saved_helpers):
        del sys.modules[key]
    package = types.ModuleType('helpers')
    package.__path__ = ['/a0/helpers']
    sys.modules['helpers'] = package
    try:
        return importlib.import_module('helpers.litellm_transport')
    finally:
        for key in [k for k in sys.modules
                    if k == 'helpers' or k.startswith('helpers.')]:
            if key not in saved_helpers:
                del sys.modules[key]
        sys.modules.update(saved_helpers)


def _make_ext(ext_mod, cfg):
    ext = ext_mod.JevRouteChatCall.__new__(ext_mod.JevRouteChatCall)
    ext.agent = SimpleNamespace(context=SimpleNamespace(id='sess-wire'))
    ext_mod._plugin_cfg = lambda agent: cfg
    ext_mod._pool_entries = lambda: [SimpleNamespace(preset_name='P', role='chat')]
    ext_mod._make_model_factory = lambda e=None: (lambda entry: 'FAKE_MODEL')
    ext._jev_client = lambda: object()
    ext._jev_model = lambda: 'jev-latest'
    ext._telemetry_path = lambda: Path('/tmp/jev_wire_test_telemetry.db')
    return ext


def _run(ext):
    call_data = {'model': 'ORIGINAL',
                 'messages': [{'role': 'user', 'id': 'fixture-delivery', 'content': 'hi'}]}
    asyncio.run(ext.execute(call_data=call_data))
    return call_data


def test_dispatch_never_runs_maintenance():
    calls = []
    mod = _load_ext('fp1', calls)
    ext = _make_ext(mod, {'enabled': True, 'jev_api_key': 'k'})
    for fp in ('fp1', 'fp1', 'fp2'):
        sys.modules['usr.plugins.jev_router.helpers.pool'].pool_fingerprint = lambda entries: fp
        assert _run(ext)['model'] == 'FAKE_MODEL'
        assert not calls


def test_sync_failure_never_breaks_routing():
    sync_calls = []
    ext_mod = _load_ext('fp1', sync_calls)

    def _boom(*a, **k):
        raise RuntimeError('sync exploded')

    sys.modules['usr.plugins.jev_router.helpers.auto_wire'].sync_band_orders = _boom
    ext = _make_ext(ext_mod, {'enabled': True, 'jev_api_key': 'k'})
    call_data = _run(ext)
    assert call_data['model'] == 'FAKE_MODEL', 'routing must survive sync failure'




# --- T5: agent profile read, cache-key segment, route passthrough ---


def test_extension_reads_profile_and_passes_to_route():
    sync_calls = []
    ext_mod = _load_ext('fp1', sync_calls)
    captured = {}

    async def fake_route2(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(model='FAKE_MODEL', reason='r',
                               fallback=False, advice=None)

    sys.modules['usr.plugins.jev_router.helpers.router'].route = fake_route2
    ext = _make_ext(ext_mod, {'enabled': True, 'jev_api_key': 'k'})
    ext.agent = SimpleNamespace(
        config=SimpleNamespace(profile='developer'),
        context=SimpleNamespace(id='sess-wire'))
    _run(ext)
    assert captured.get('agent_profile') == 'developer', captured.get('agent_profile')


def test_extension_defaults_profile_when_missing():
    sync_calls = []
    ext_mod = _load_ext('fp1', sync_calls)
    captured = {}

    async def fake_route3(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(model='FAKE_MODEL', reason='r',
                               fallback=False, advice=None)

    sys.modules['usr.plugins.jev_router.helpers.router'].route = fake_route3
    ext = _make_ext(ext_mod, {'enabled': True, 'jev_api_key': 'k'})
    _run(ext)
    assert captured.get('agent_profile', '') == ''


# --- FIX F1 (review fan-out): route advice must reach the LLM context ---

def test_route_advice_appended_as_system_message(monkeypatch):
    import helpers
    from langchain_core.messages import SystemMessage
    ext_mod = _load_ext('fp1', [])
    row = SimpleNamespace(name='developer', description='Code', enabled=True)
    monkeypatch.setattr(helpers, 'projects', SimpleNamespace(get_context_project_name=lambda ctx: None), raising=False)
    monkeypatch.setattr(helpers, 'settings', SimpleNamespace(get_settings=lambda: {}), raising=False)
    monkeypatch.setattr(helpers, 'subagents', SimpleNamespace(get_agents_list=lambda project_name: [row]), raising=False)

    async def fake_route_advise(**kwargs):
        assert kwargs['delegation_catalog'].match('coding') == 'developer'
        return SimpleNamespace(model='FAKE_MODEL', reason='r', fallback=False,
                               advice='ROUTER: test. JEVDIALOG {"profile": "developer"}')

    sys.modules['usr.plugins.jev_router.helpers.router'].route = fake_route_advise
    ext = _make_ext(ext_mod, {'enabled': True, 'jev_api_key': 'k',
                              'profile_capabilities': {'developer': ['coding']}})
    call_data = _run(ext)
    sys_msgs = [m for m in call_data['messages'] if isinstance(m, SystemMessage)]
    assert len(sys_msgs) == 1, 'advice must be injected as a SystemMessage'
    assert 'JEVDIALOG' in sys_msgs[0].content


def test_route_advice_none_appends_nothing():
    sync_calls = []
    ext_mod = _load_ext('fp1', sync_calls)
    ext = _make_ext(ext_mod, {'enabled': True, 'jev_api_key': 'k'})
    call_data = _run(ext)
    assert len(call_data['messages']) == 1, 'no advice -> no injection'


# --- T3: actual routed model identity, per-turn kwargs, transport captures ---

class _EffortContext:
    def __init__(self, session, override=None):
        self.id = session
        self.override = override

    def get_data(self, key):
        return self.override if key == 'a0_reasoning_effort_override' else None


class _EffortModel:
    def __init__(self, provider, name, kwargs, preset_kwargs=None):
        import copy
        self.model_name = f'{provider}/{name}'
        self.kwargs = copy.deepcopy(kwargs)
        self.a0_model_conf = SimpleNamespace(
            provider=provider, name=name,
            kwargs=copy.deepcopy(kwargs if preset_kwargs is None else preset_kwargs))


def _effort_entry(provider='a0_venice', name='m'):
    return SimpleNamespace(
        preset_name='P', role='chat', provider=provider, model=name,
        api_base='', ctx_length=8192, vision=False)


def _supported(p, m, **kwargs):
    return {'support': 'supported', 'source': 'litellm',
            'efforts': ('none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max')}


def _unknown(p, m, **kwargs):
    return {'support': 'unknown', 'source': 'none', 'efforts': ()}


def _effort_case(monkeypatch, *, provider='a0_venice', name='m',
                 model_kwargs=None, preset_kwargs=None, override=None,
                 capability=_supported):
    from usr.plugins.jev_router.helpers import reasoning
    monkeypatch.setattr(reasoning, 'capability', capability)
    ext_mod = _load_ext('fp-effort', [])
    entry = _effort_entry(provider, name)
    created = []
    calls = []

    def factory(actual_entry):
        # A cache hit rebuilds from an equal cached entry, not the same object.
        assert (actual_entry.provider, actual_entry.model) == (provider, name)
        model = _EffortModel(provider, name, model_kwargs or {}, preset_kwargs)
        created.append(model)
        return model

    async def route(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(
            model=kwargs['model_factory'](entry), entry=entry, band='heavy',
            reason='r', fallback=False, advice=None, intended_preset=None)

    sys.modules['usr.plugins.jev_router.helpers.router'].route = route
    ext = _make_ext(ext_mod, {'enabled': True, 'jev_api_key': 'test-only'})
    ext_mod._make_model_factory = lambda _ext=None: factory
    ext_mod._pool_entries = lambda: [entry]
    ext_mod._instrument = lambda *a, **k: None
    ext_mod._instrument_kept_model = lambda *a, **k: None
    ext.agent = SimpleNamespace(
        context=_EffortContext('chat-a', override),
        config=SimpleNamespace(profile='agent0'))
    return ext_mod, ext, entry, created, calls


def _transport_requests(model, mode):
    litellm_transport = _load_framework_transport()
    transport = litellm_transport.LiteLLMTransport(
        model=model.model_name,
        messages=[{'role': 'user', 'id': 'fixture-delivery', 'content': 'fixture only'}],
        kwargs={**model.kwargs, 'a0_api_mode': mode})
    return (transport._chat_request(stream=False)
            if mode == 'chat_completions'
            else transport._responses_request(stream=False))


def _effort_events(messages):
    prefix = 'effort_request '
    return [json.loads(message[len(prefix):]) for message in messages
            if message.startswith(prefix)]


def test_fresh_cache_and_next_turn_use_current_model_scoped_effort(monkeypatch):
    override = {'model': 'a0_venice/m', 'effort': 'medium'}
    ext_mod, ext, entry, created, calls = _effort_case(
        monkeypatch, model_kwargs={
            'reasoning_effort': 'low', 'temperature': 0.2,
            'extra_body': {'vendor': {'keep': True}}},
        preset_kwargs={'reasoning_effort': 'low'}, override=override)

    first = _run(ext)['model']
    assert first is not created[0], 'request model must be a per-turn snapshot'
    assert first.kwargs['reasoning_effort'] == 'medium'
    assert created[0].kwargs['reasoning_effort'] == 'low', 'factory model is not mutated'

    override['effort'] = 'high'
    second = _run(ext)['model']
    assert len(calls) == 1, 'second turn exercises the decision-cache path'
    assert len(created) == 2, 'cache stores a decision, not a shared mutable wrapper'
    assert second is not first and second is not created[0]
    assert second.kwargs['reasoning_effort'] == 'high'
    assert first.kwargs['reasoning_effort'] == 'medium', 'in-flight snapshot is stable'

    override['model'] = 'other/model'
    third = _run(ext)['model']
    assert len(calls) == 1 and len(created) == 3
    assert third.kwargs['reasoning_effort'] == 'low', 'explicit preset remains effective'
    assert third.kwargs['reasoning_effort'] != 'high', 'band/heavy cannot become implicit effort'
    assert third.kwargs['extra_body']['vendor'] == {'keep': True}
    assert all(m.kwargs['reasoning_effort'] == 'low' for m in created)


def test_decision_cache_isolated_by_chat_and_manual_override(monkeypatch):
    ext_mod, ext, entry, created, calls = _effort_case(
        monkeypatch, model_kwargs={'reasoning_effort': 'low'},
        preset_kwargs={'reasoning_effort': 'low'},
        override={'model': 'a0_venice/m', 'effort': 'medium'})
    first = _run(ext)['model']
    factory = ext_mod._make_model_factory
    other = _make_ext(ext_mod, {'enabled': True, 'jev_api_key': 'test-only'})
    ext_mod._make_model_factory = factory
    other.agent = SimpleNamespace(
        context=_EffortContext(
            'chat-b', {'model': 'a0_venice/m', 'effort': 'high'}),
        config=SimpleNamespace(profile='agent0'))
    second = _run(other)['model']
    assert len(calls) == 2, 'a different chat must not reuse chat-a decision state'
    assert first.kwargs['reasoning_effort'] == 'medium'
    assert second.kwargs['reasoning_effort'] == 'high'


def test_no_effort_owner_preserves_provider_default_and_disables_band(monkeypatch):
    ext_mod, ext, entry, created, calls = _effort_case(
        monkeypatch, model_kwargs={'reasoning_effort': 'low', 'timeout': 9},
        preset_kwargs={})
    model = _run(ext)['model']
    assert model.kwargs == {'reasoning_effort': 'low', 'timeout': 9}
    assert created[0].kwargs == model.kwargs


def test_fallback_and_skipped_route_preserve_framework_effort(monkeypatch):
    ext_mod, ext, entry, created, calls = _effort_case(monkeypatch)
    from usr.plugins.jev_router.helpers import reasoning

    def unexpected_apply(*a, **k):
        raise AssertionError('retained/skipped model must not use routed effort cleanup')

    monkeypatch.setattr(reasoning, 'apply_for_route', unexpected_apply)
    kept = _EffortModel('kept', 'actual', {
        'reasoning_effort': 'high',
        'extra_body': {'reasoning_effort': 'medium', 'thinking': {'type': 'enabled'}}})
    before = {'reasoning_effort': 'high',
              'extra_body': {'reasoning_effort': 'medium', 'thinking': {'type': 'enabled'}}}

    async def shadow(**kwargs):
        return SimpleNamespace(model=None, entry=None, band='heavy', reason='shadow',
                               fallback=True, advice=None, intended_preset=None)

    sys.modules['usr.plugins.jev_router.helpers.router'].route = shadow
    data = {'model': kept, 'messages': [{'role': 'user', 'id': 'fixture-delivery', 'content': 'hi'}]}
    asyncio.run(ext.execute(call_data=data))
    assert data['model'] is kept and kept.kwargs == before

    ext_mod._plugin_cfg = lambda agent: {'enabled': False, 'jev_api_key': 'test-only'}
    skipped = {'model': kept, 'messages': [{'role': 'user', 'id': 'fixture-delivery', 'content': 'hi'}]}
    asyncio.run(ext.execute(call_data=skipped))
    assert skipped['model'] is kept and kept.kwargs == before


def test_routed_actual_identity_wins_over_stale_result_entry(monkeypatch):
    ext_mod, ext, entry, created, calls = _effort_case(
        monkeypatch, model_kwargs={'reasoning_effort': 'low'},
        preset_kwargs={'reasoning_effort': 'low'},
        override={'model': 'a0_venice/m', 'effort': 'high'})

    async def mismatched(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(
            model=kwargs['model_factory'](entry),
            entry=_effort_entry('other', 'model'), band='heavy', reason='r',
            fallback=False, advice=None, intended_preset=None)

    sys.modules['usr.plugins.jev_router.helpers.router'].route = mismatched
    model = _run(ext)['model']
    assert model.model_name == 'a0_venice/m'
    assert model.kwargs['reasoning_effort'] == 'high'

    # Review item 1: the stale entry must not become authoritative on a cache
    # hit. Turn 2 rebuilds from cache and must still resolve the real identity.
    second = _run(ext)['model']
    assert len(calls) == 1, 'turn 2 must exercise the decision cache'
    assert second.model_name == 'a0_venice/m'
    assert second.kwargs['reasoning_effort'] == 'high'


def test_unknown_capability_keeps_explicit_preset_effort(monkeypatch):
    """Review item 2: catalog-only provider, registry miss, explicit preset.

    Unknown capability must not let cleanup delete a legitimate preset value
    the reference plugin honors through provider metadata.
    """
    ext_mod, ext, entry, created, calls = _effort_case(
        monkeypatch, provider='venice', name='m',
        model_kwargs={'reasoning_effort': 'high', 'timeout': 7},
        preset_kwargs={'reasoning_effort': 'high'}, capability=_unknown)
    model = _run(ext)['model']
    assert model.kwargs['reasoning_effort'] == 'high', 'explicit preset was deleted'
    assert model.kwargs['timeout'] == 7
    assert created[0].kwargs['reasoning_effort'] == 'high'


def test_hook_supplies_bounded_provider_catalog_callback(monkeypatch):
    """Review item 2: the hook, not the caller, supplies catalog evidence."""
    calls = []
    ext_mod, ext, entry, created, _ = _effort_case(
        monkeypatch, preset_kwargs={'reasoning_effort': 'low'})
    from usr.plugins.jev_router.helpers import reasoning
    real = reasoning.capability

    def spy(provider, model, **kwargs):
        calls.append(('catalog_arg', 'provider_catalog' in kwargs,
                      callable(kwargs.get('provider_catalog'))))
        return real(provider, model, **kwargs)

    monkeypatch.setattr(reasoning, 'capability', spy)
    _run(ext)
    assert calls, 'capability was never consulted'
    assert calls[0][1] is True, 'hook must pass a provider_catalog callback'
    assert calls[0][2] is True, 'callback must be callable'


def test_provider_catalog_peek_uses_reference_cache_without_network(monkeypatch):
    """Review item 2: bounded, no-network catalog read from existing runtime state."""
    ext_mod = _load_ext('fp-catalog', [])
    reference = types.ModuleType('a0_reasoning_effort_helpers')
    reference.PROVIDER_METADATA_IDS = frozenset({'venice'})
    from time import monotonic
    data = {'data': [{'id': 'm', 'model_spec': {'capabilities': {
        'reasoningEffortOptions': ['low', 'high']}}}]}
    reference._provider_models_cache = {('venice', 'https://x/models'): (
        monotonic() + 60, data)}
    providers = types.ModuleType('providers')
    providers.get_provider_config = lambda kind, provider: {
        'models_list': {'endpoint_url': 'https://x/models'}}
    monkeypatch.setitem(sys.modules, 'helpers.providers', providers)
    monkeypatch.setitem(
        sys.modules, 'usr.plugins.a0_reasoning_effort.helpers.reasoning_effort',
        reference)
    peek = ext_mod._provider_catalog_peek()
    assert peek('venice') == data, 'cached catalog data must be returned verbatim'
    assert peek('openrouter') is None or isinstance(peek('openrouter'), (dict, type(None)))


def test_provider_catalog_peek_is_none_when_reference_absent(monkeypatch):
    ext_mod = _load_ext('fp-catalog2', [])
    monkeypatch.setitem(
        sys.modules, 'usr.plugins.a0_reasoning_effort.helpers.reasoning_effort',
        None)
    assert ext_mod._provider_catalog_peek()('venice') is None


_KEFFORT = {'reasoning_effort': 'high',
            'reasoning': {'effort': 'low', 'summary': 'auto'},
            'extra_body': {'reasoning_effort': 'medium',
                           'thinking': {'type': 'enabled'}}}


def _retained_case(monkeypatch, result_kwargs):
    ext_mod, ext, entry, created, calls = _effort_case(monkeypatch)
    kept = _EffortModel('kept', 'actual', _KEFFORT)

    async def route(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(**result_kwargs)

    sys.modules['usr.plugins.jev_router.helpers.router'].route = route
    return ext_mod, ext, kept


@pytest.mark.parametrize('kind,result', [
    ('fallback', dict(model=None, entry=None, band='', reason='jev failed',
                      fallback=True, advice=None, intended_preset='Fast')),
    ('shadow', dict(model=None, entry=None, band='heavy', reason='shadow',
                    fallback=True, advice=None, intended_preset=None)),
])
def test_retained_requests_keep_framework_effort(monkeypatch, kind, result):
    """Review item 3: real captures over a retained model, both builders."""
    ext_mod, ext, kept = _retained_case(monkeypatch, result)
    data = {'model': kept, 'messages': [{'role': 'user', 'id': 'fixture-delivery', 'content': 'hi'}]}
    asyncio.run(ext.execute(call_data=data))
    assert data['model'] is kept, 'retained model must survive untouched'
    assert kept.model_name == 'kept/actual'

    chat = _transport_requests(kept, 'chat_completions')
    responses = _transport_requests(kept, 'responses')
    assert chat['reasoning_effort'] == 'high'
    assert chat['extra_body']['reasoning_effort'] == 'medium'
    assert responses['reasoning'] == {'effort': 'low', 'summary': 'auto'}
    assert 'reasoning_effort' not in responses
    assert responses['extra_body']['reasoning_effort'] == 'medium'
    assert chat['extra_body']['thinking'] == {'type': 'enabled'}
    assert responses['extra_body']['thinking'] == {'type': 'enabled'}
    assert kept.kwargs == _KEFFORT
    del ext_mod


@pytest.mark.parametrize('kind,result', [
    ('fallback', dict(model=None, entry=None, band='', reason='jev failed',
                      fallback=True, advice=None, intended_preset='Fast')),
    ('shadow', dict(model=None, entry=None, band='heavy', reason='shadow',
                    fallback=True, advice=None, intended_preset=None)),
])
def test_retained_outcome_reports_effort_source(monkeypatch, kind, result):
    """Review item 3: retained handling must be explicit, not implied."""
    seen = {}
    debug = []
    ext_mod, ext, kept = _retained_case(monkeypatch, result)
    monkeypatch.setattr(ext_mod, '_dbg', lambda m: debug.append(m() if callable(m) else m))

    def kept_instrument(ext_, model, fallback_from_preset=None):
        seen['called'] = True
        seen['model'] = model
        seen['fallback_from_preset'] = fallback_from_preset

    ext_mod._instrument_kept_model = kept_instrument
    data = {'model': kept, 'messages': [{'role': 'user', 'id': 'fixture-delivery', 'content': 'hi'}]}
    asyncio.run(ext.execute(call_data=data))
    assert seen.get('called') is True
    assert seen.get('model') is kept
    assert seen.get('fallback_from_preset') == result['intended_preset']
    assert _effort_events(debug) == [{
        'model': 'kept/actual',
        'disposition': 'retained',
        'origin': 'retained',
        'outcome': 'unchanged',
        'route_reason': result['reason'],
        'chat': {'reasoning_effort': 'high',
                 'extra_body.reasoning_effort': 'medium'},
        'responses': {'field': 'reasoning.effort', 'effort': 'low'},
    }]


def test_fastpath_result_without_entry_uses_cache_safely(monkeypatch):
    """Review item 4: fast-path results carry no entry; hit must not crash."""
    ext_mod, ext, entry, created, calls = _effort_case(
        monkeypatch, override={'model': 'a0_venice/m', 'effort': 'high'})

    async def fast(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(model=kwargs['model_factory'](entry), entry=None,
                               band='', reason='fast-path', fallback=False,
                               advice=None, intended_preset=None)

    sys.modules['usr.plugins.jev_router.helpers.router'].route = fast
    first = _run(ext)['model']
    assert first.kwargs['reasoning_effort'] == 'high'
    second = _run(ext)['model']
    assert len(calls) == 1, 'second turn must hit the cache'
    assert second.model_name == 'a0_venice/m'
    assert second.kwargs['reasoning_effort'] == 'high'
    assert first.kwargs['reasoning_effort'] == 'high'


@pytest.mark.parametrize('provider,name,preset,override,nested', [
    ('a0_venice', 'm', 'low', 'medium', False),
    ('zai_coding', 'glm-5.3', 'low', 'max', True),
    ('venice', 'gemini-4-argon', 'low', 'medium', True),
])
def test_actual_transport_captures_routed_effort(
        monkeypatch, provider, name, preset, override, nested):
    preset_kwargs = ({'extra_body': {'reasoning_effort': preset}} if nested
                     else {'reasoning_effort': preset})
    model_kwargs = dict(preset_kwargs)
    model_kwargs['extra_body'] = dict(model_kwargs.get('extra_body') or {})
    model_kwargs['extra_body']['vendor'] = {'keep': True}
    ext_mod, ext, entry, created, calls = _effort_case(
        monkeypatch, provider=provider, name=name, model_kwargs=model_kwargs,
        preset_kwargs=preset_kwargs,
        override={'model': f'{provider}/{name}', 'effort': override})
    model = _run(ext)['model']
    chat = _transport_requests(model, 'chat_completions')
    responses = _transport_requests(model, 'responses')
    assert chat['model'] == responses['model'] == f'{provider}/{name}'
    if nested:
        assert 'reasoning_effort' not in chat
        assert chat['extra_body']['reasoning_effort'] == override
        assert responses['extra_body']['reasoning_effort'] == override
    else:
        assert chat['reasoning_effort'] == override
        assert responses['reasoning'] == {'effort': override}
    assert chat['extra_body']['vendor'] == {'keep': True}
    assert responses['extra_body']['vendor'] == {'keep': True}


def _stub_model_factory_dependencies(monkeypatch, preset, captured, *, catalog=None):
    class Config:
        def __init__(self, cfg):
            self.provider = cfg['provider']
            self.name = cfg['name']
            self.kwargs = cfg.get('kwargs', {})
            self.api_base = cfg['api_base']

        def build_kwargs(self):
            return {**self.kwargs, 'api_base': self.api_base} if self.api_base else dict(self.kwargs)

    fake_model_config = types.ModuleType(
        'plugins._model_config.helpers.model_config')
    presets = [preset] if catalog is None else catalog
    fake_model_config.get_presets = lambda: presets
    fake_model_config.get_preset_by_name = lambda name: next(
        (p for p in presets if p['name'] == name), None)
    # Mirror the reference plugin: the whole chat block passes through,
    # including rl_requests / rl_input / rl_output, not only kwargs.
    fake_model_config.preset_to_config = lambda value: {
        'chat_model': dict(value['chat'])}

    def build_model_config(cfg, model_type):
        captured.update(cfg)
        return Config(cfg)

    fake_model_config.build_model_config = build_model_config
    fake_models = types.ModuleType('models')
    fake_models.ModelType = SimpleNamespace(CHAT='chat')
    def get_chat_model(provider, name, model_config, **kwargs):
        model = _EffortModel(provider, name, kwargs, model_config.kwargs)
        model.a0_model_conf.limit_requests = captured.get('rl_requests', 0)
        model.a0_model_conf.limit_input = captured.get('rl_input', 0)
        model.a0_model_conf.limit_output = captured.get('rl_output', 0)
        return model

    fake_models.get_chat_model = get_chat_model
    for name in ('plugins', 'plugins._model_config', 'plugins._model_config.helpers'):
        package = types.ModuleType(name)
        package.__path__ = []
        monkeypatch.setitem(sys.modules, name, package)
    monkeypatch.setitem(
        sys.modules, 'plugins._model_config.helpers.model_config', fake_model_config)
    monkeypatch.setitem(sys.modules, 'models', fake_models)


def test_model_factory_uses_existing_preset_kwargs_source(monkeypatch):
    ext_mod = _load_ext('fp-preset-source', [])
    entry = _effort_entry()
    captured = {}
    preset = {'name': 'P', 'chat': {'kwargs': {
        'reasoning_effort': 'low',
        'extra_body': {'vendor': {'keep': True}}}}}

    _stub_model_factory_dependencies(monkeypatch, preset, captured)
    model = ext_mod._make_model_factory()(entry)
    assert captured['kwargs'] == preset['chat']['kwargs']
    assert model.kwargs == preset['chat']['kwargs']
    assert model.kwargs is not preset['chat']['kwargs']


def test_real_fastpath_cache_keeps_selected_factory_inputs(monkeypatch, tmp_path):
    from usr.plugins.jev_router import helpers as plugin_helpers
    from usr.plugins.jev_router.helpers import router
    from usr.plugins.jev_router.helpers.pool import PoolEntry
    from usr.plugins.jev_router.helpers import reasoning

    ext_mod = _load_ext('fp-real-fast', [])
    factory_builder = ext_mod._make_model_factory
    ext = _make_ext(ext_mod, {'enabled': True})
    endpoint = 'https://fast.example.invalid/v1'
    entry = PoolEntry('Fast', 'chat', 'venice', 'm', api_base=endpoint,
                      ctx_length=8192, vision=True)
    preset = {'name': 'Fast', 'chat': {'rl_requests': 1, 'rl_input': 2000,
                                      'rl_output': 300,
                                      'kwargs': {'reasoning_effort': 'high'}}}
    factory_inputs = {}
    _stub_model_factory_dependencies(monkeypatch, preset, factory_inputs)
    (tmp_path / 'routing-policy.yaml').write_text(
        'auto_tune: false\nband_orders:\n  light: [Fast]\n')
    ext_mod.PLUGIN_ROOT = tmp_path
    ext_mod._make_model_factory = factory_builder
    ext_mod._pool_entries = lambda: [entry]
    ext._telemetry_path = lambda: None
    monkeypatch.setattr(reasoning, 'capability', _supported)
    monkeypatch.setattr(router.breaker_mod, 'excluded_providers', lambda _: [])
    monkeypatch.setattr(plugin_helpers, 'messages', router.messages_mod)
    calls, selections = [], []

    async def route(**kwargs):
        assert kwargs['message'] == 'hi'
        result = await router.route(**kwargs)
        calls.append(result.reason)
        return result

    async def unexpected_query(*args, **kwargs):
        pytest.fail('fast path must not query Jev')

    wrapper = sys.modules['usr.plugins.jev_router.helpers.router']
    wrapper.route = route
    monkeypatch.setattr(plugin_helpers, 'router', wrapper)
    ext_mod._jev_query_fn = unexpected_query
    ext_mod._instrument = lambda _, model, actual, **kw: selections.append(actual.preset_name)

    def run():
        turn = {'model': 'ORIGINAL', 'messages': [SimpleNamespace(type='human', id='turn', content='hi')]}
        asyncio.run(ext.execute(call_data=turn))
        return turn['model']

    first, second = run(), run()
    assert len(calls) == 1 and calls[0].startswith('fast-path: trivial message')
    assert first.kwargs.get('api_base') == endpoint
    assert second.kwargs.get('api_base') == endpoint
    assert selections == ['Fast', 'Fast']
    assert [(m.a0_model_conf.limit_requests, m.a0_model_conf.limit_input,
             m.a0_model_conf.limit_output) for m in (first, second)] == [(1, 2000, 300)] * 2
    assert factory_inputs['provider'] == 'venice'
    assert factory_inputs['name'] == 'm'
    assert factory_inputs['api_base'] == endpoint
    assert factory_inputs['ctx_length'] == 8192
    assert factory_inputs['vision'] is True
    assert factory_inputs['kwargs'] == {'reasoning_effort': 'high'}
    for model in (first, second):
        chat = _transport_requests(model, 'chat_completions')
        responses = _transport_requests(model, 'responses')
        assert chat['model'] == responses['model'] == 'venice/m'
        assert chat['api_base'] == responses['api_base'] == endpoint
        assert chat['reasoning_effort'] == 'high'
        assert responses['reasoning']['effort'] == 'high'


@pytest.mark.parametrize('override,expected,origin', [
    ({'model': 'a0_venice/m', 'effort': 'medium'}, 'medium', 'chat_override'),
    (None, 'low', 'preset'),
    ({'model': 'a0_venice/m', 'effort': 'vendor-level'}, 'low', 'preset'),
])
def test_routed_effort_observation_on_fresh_and_cache_hit(
        monkeypatch, override, expected, origin):
    kwargs = {'reasoning_effort': 'low',
              'extra_body': {'vendor': {'keep': True}}}
    ext_mod, ext, entry, created, calls = _effort_case(
        monkeypatch, model_kwargs=kwargs, preset_kwargs=kwargs,
        override=override)
    debug = []
    monkeypatch.setattr(ext_mod, '_dbg', lambda m: debug.append(m() if callable(m) else m))

    first = _run(ext)['model']
    second = _run(ext)['model']
    assert len(calls) == 1, 'second turn must reuse the routing decision'
    for model in (first, second):
        chat = _transport_requests(model, 'chat_completions')
        responses = _transport_requests(model, 'responses')
        assert chat['model'] == responses['model'] == 'a0_venice/m'
        assert chat['reasoning_effort'] == expected
        assert responses['reasoning']['effort'] == expected

    assert _effort_events(debug) == [{
        'model': 'a0_venice/m',
        'disposition': 'routed',
        'origin': origin,
        'outcome': 'applied',
        'route_reason': 'r',
        'chat': {'reasoning_effort': expected},
        'responses': {'field': 'reasoning_effort', 'effort': expected},
    }] * 2


def test_routed_effort_observation_reports_cleared(monkeypatch):
    """A rejected override that strips a stale field is 'cleared', not kept."""
    ext_mod, ext, entry, created, calls = _effort_case(
        monkeypatch, model_kwargs={'reasoning_effort': 'low'},
        preset_kwargs={}, capability=_unknown,
        override={'model': 'a0_venice/m', 'effort': 'medium'})
    debug = []
    monkeypatch.setattr(ext_mod, '_dbg', lambda m: debug.append(m() if callable(m) else m))

    model = _run(ext)['model']
    assert 'reasoning_effort' not in model.kwargs
    assert model.kwargs == {}
    events = _effort_events(debug)
    assert len(events) == 1
    assert events[0]['outcome'] == 'cleared'
    assert events[0]['origin'] == 'chat_override'
    assert events[0]['chat'] == {}
    assert events[0]['responses']['effort'] is None


@pytest.mark.parametrize('state,override,expected', [
    ('hit', 'vendor-level', 'vendor-level'),
    ('hit', 'unlisted-level', 'high'),
    ('hit', 'bad value', 'high'),
    ('miss', 'vendor-level', None),
    ('expired', 'vendor-level', None),
    ('expired', 'bad value', None),
    ('miss', '', None),
])
def test_routed_override_uses_current_catalog_without_rewriting_unknown_preset(
        monkeypatch, state, override, expected):
    from time import monotonic
    from usr.plugins.jev_router.helpers import reasoning

    preset = {'extra_body': {'reasoning_effort': 'high', 'thinking': {'keep': True}}}
    ext_mod, ext, _, created, calls = _effort_case(
        monkeypatch, provider='venice', model_kwargs=preset, preset_kwargs=preset,
        override={'model': 'venice/m', 'effort': override}, capability=reasoning.capability)
    monkeypatch.setattr(reasoning, '_CAPABILITY_CACHE', {})
    monkeypatch.setattr(reasoning, '_registry_capability', lambda *args: None)
    endpoint = 'https://catalog.example.invalid/models'
    providers = types.ModuleType('providers')
    providers.get_provider_config = lambda *_: {'models_list': {'endpoint_url': endpoint}}
    monkeypatch.setitem(sys.modules, 'helpers.providers', providers)
    reference = types.ModuleType('reasoning_effort')
    reference.PROVIDER_METADATA_IDS = {'venice'}
    catalog = {'data': [{'id': 'm', 'model_spec': {'capabilities': {
        'reasoningEffortOptions': ['high', 'vendor-level']}}}]}
    reference._provider_models_cache = {} if state == 'miss' else {
        ('venice', endpoint): (monotonic() + (60 if state == 'hit' else -60), catalog)}
    monkeypatch.setitem(sys.modules, 'usr.plugins.a0_reasoning_effort.helpers.reasoning_effort',
                        reference)

    model = _run(ext)['model']
    if expected is None:
        assert model.kwargs == preset, 'unknown capability must preserve the existing preset field'
    else:
        assert model.kwargs == {'reasoning_effort': expected,
                                'extra_body': {'thinking': {'keep': True}}}
    assert created[0].kwargs == preset
    assert len(calls) == 1


# --- T10: cache freshness and diagnostics ---

def test_cache_invalidated_by_judge_model_change(monkeypatch):
    sync_calls = []
    ext_mod = _load_ext('fp1', sync_calls)
    captured = {}
    async def fake_route(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(model='FAKE_MODEL', reason='r', fallback=False, advice=None)
    sys.modules['usr.plugins.jev_router.helpers.router'].route = fake_route
    ext = _make_ext(ext_mod, {'enabled': True, 'jev_api_key': 'k', 'jev_model': 'jev-1'})
    _run(ext)
    cache_key_1 = list(ext_mod.DECISION_CACHE.keys())[0]
    ext2 = _make_ext(ext_mod, {'enabled': True, 'jev_api_key': 'k', 'jev_model': 'jev-2'})
    _run(ext2)
    cache_key_2 = list(ext_mod.DECISION_CACHE.keys())[1]
    assert cache_key_1 != cache_key_2, 'judge model change must produce different cache key'
    assert len(ext_mod.DECISION_CACHE) == 2

def test_cache_invalidated_by_policy_change(monkeypatch):
    sync_calls = []
    ext_mod = _load_ext('fp1', sync_calls)
    async def fake_route(**kwargs):
        return SimpleNamespace(model='FAKE_MODEL', reason='r', fallback=False, advice=None)
    sys.modules['usr.plugins.jev_router.helpers.router'].route = fake_route
    ext = _make_ext(ext_mod, {'enabled': True, 'jev_api_key': 'k'})
    _run(ext)
    cache_key_1 = list(ext_mod.DECISION_CACHE.keys())[0]
    fp_mod = sys.modules['usr.plugins.jev_router.helpers.pool']
    fp_mod.pool_fingerprint = lambda entries: 'fp2'
    ext2 = _make_ext(ext_mod, {'enabled': True, 'jev_api_key': 'k'})
    _run(ext2)
    cache_key_2 = list(ext_mod.DECISION_CACHE.keys())[1]
    assert cache_key_1 != cache_key_2, 'policy/fingerprint change must produce different cache key'
    assert len(ext_mod.DECISION_CACHE) == 2

def test_cache_invalidated_by_profile_change(monkeypatch):
    sync_calls = []
    ext_mod = _load_ext('fp1', sync_calls)
    async def fake_route(**kwargs):
        return SimpleNamespace(model='FAKE_MODEL', reason='r', fallback=False, advice=None)
    sys.modules['usr.plugins.jev_router.helpers.router'].route = fake_route
    ext = _make_ext(ext_mod, {'enabled': True, 'jev_api_key': 'k'})
    ext.agent = SimpleNamespace(config=SimpleNamespace(profile='developer'), context=SimpleNamespace(id='sess-wire'))
    _run(ext)
    cache_key_1 = list(ext_mod.DECISION_CACHE.keys())[0]
    ext2 = _make_ext(ext_mod, {'enabled': True, 'jev_api_key': 'k'})
    ext2.agent = SimpleNamespace(config=SimpleNamespace(profile='coding'), context=SimpleNamespace(id='sess-wire'))
    _run(ext2)
    cache_key_2 = list(ext_mod.DECISION_CACHE.keys())[1]
    assert cache_key_1 != cache_key_2, 'profile change must produce different cache key'
    assert len(ext_mod.DECISION_CACHE) == 2

def test_failed_judgment_not_cached(monkeypatch):
    sync_calls = []
    ext_mod = _load_ext('fp1', sync_calls)
    async def fake_route_fail(**kwargs):
        raise RuntimeError('Jev query failed')
    sys.modules['usr.plugins.jev_router.helpers.router'].route = fake_route_fail
    ext = _make_ext(ext_mod, {'enabled': True, 'jev_api_key': 'k'})
    call_data = _run(ext)
    assert isinstance(call_data['model'], ext_mod._BlockedTurn)
    assert len(ext_mod.DECISION_CACHE) == 0, 'failed judgments must not be cached'

def test_cache_hit_skips_jev_query_but_preserves_instrumentation(monkeypatch):
    sync_calls = []
    ext_mod = _load_ext('fp1', sync_calls)
    route_calls = []
    async def fake_route(**kwargs):
        route_calls.append(kwargs)
        return SimpleNamespace(model='FAKE_MODEL', reason='r', fallback=False, advice=None)
    sys.modules['usr.plugins.jev_router.helpers.router'].route = fake_route
    ext = _make_ext(ext_mod, {'enabled': True, 'jev_api_key': 'k'})
    _run(ext)
    assert len(route_calls) == 1
    _run(ext)
    assert len(route_calls) == 1, 'cache hit must not call router.route again'


def test_cache_invalidated_by_policy_revision(monkeypatch, tmp_path):
    from usr.plugins.jev_router import helpers as plugin_helpers
    from usr.plugins.jev_router.helpers import router
    from usr.plugins.jev_router.helpers.pool import PoolEntry

    ext_mod = _load_ext('fixed-pool', [])
    ext = _make_ext(ext_mod, {'enabled': True})
    entries = [PoolEntry('First', 'chat', 'venice', 'first', ctx_length=8192),
               PoolEntry('Second', 'chat', 'openrouter', 'second', ctx_length=8192)]
    ext_mod.PLUGIN_ROOT = tmp_path
    ext_mod._pool_entries = lambda: entries
    ext_mod._make_model_factory = lambda _: lambda entry: entry.preset_name
    ext._telemetry_path = lambda: None
    monkeypatch.setattr(router.breaker_mod, 'excluded_providers', lambda _: [])
    monkeypatch.setattr(plugin_helpers, 'messages', router.messages_mod)
    calls = []

    async def route(**kwargs):
        calls.append(kwargs['message'])
        return await router.route(**kwargs)

    wrapper = sys.modules['usr.plugins.jev_router.helpers.router']
    wrapper.route = route
    monkeypatch.setattr(plugin_helpers, 'router', wrapper)

    def run():
        turn = {'model': 'ORIGINAL', 'messages': [SimpleNamespace(type='human', id='turn', content='hi')]}
        asyncio.run(ext.execute(call_data=turn))
        return turn['model']

    policy = tmp_path / 'routing-policy.yaml'
    baseline = 'auto_tune: false\nband_orders:\n  light: [First, Second]\n'
    policy.write_text(baseline)
    assert run() == run() == 'First'
    assert calls == ['hi']
    policy.write_text(baseline + 'provider_rules:\n  exclude: [venice]\n')
    assert run() == run() == 'Second'
    assert calls == ['hi', 'hi']


def test_model_factory_preserves_preset_rate_limits(monkeypatch):
    """Spec Phase 1: routed models keep rl_requests/rl_input/rl_output."""
    ext_mod = _load_ext('fp-rate-limits', [])
    captured = {}
    preset = {'name': 'P', 'chat': {
        'rl_requests': 1, 'rl_input': 2000, 'rl_output': 300,
        'kwargs': {'vendor_option': 'keep'}}}
    _stub_model_factory_dependencies(monkeypatch, preset, captured)
    model = ext_mod._make_model_factory()(_effort_entry())
    assert captured['rl_requests'] == 1
    assert captured['rl_input'] == 2000
    assert captured['rl_output'] == 300
    # Routing metadata must not leak into provider request kwargs.
    assert model.kwargs == {'vendor_option': 'keep'}


def test_model_factory_uses_strictest_shared_quota_limits(monkeypatch):
    """Spec invariant 2: provider+model aliases share one strictest cap."""
    ext_mod = _load_ext('fp-rate-limits-aliases', [])
    presets = [
        {'name': alias, 'chat': {'provider': 'a0_venice', 'name': 'm',
                                 'rl_requests': rpm, 'rl_input': tokens,
                                 'rl_output': output}}
        for alias, rpm, tokens, output in (
            ('Fast', 5, 3000, 50), ('Efficient', 1, 2000, 0),
            ('Third', 3, 0, 100))]
    presets.append({'name': 'Other', 'chat': {'provider': 'a0_venice',
                                              'name': 'other', 'rl_input': 1}})
    for alias in ('Fast', 'Efficient', 'Third'):
        captured = {}
        entry = _effort_entry()
        entry.preset_name = alias
        _stub_model_factory_dependencies(monkeypatch, presets[0], captured,
                                         catalog=presets)
        ext_mod._make_model_factory()(entry)
        assert captured['rl_requests'] == 1
        assert captured['rl_input'] == 2000
        assert captured['rl_output'] == 50


def test_model_factory_missing_or_malformed_limits_are_safe(monkeypatch):
    ext_mod = _load_ext('fp-rate-limits-missing', [])
    captured = {}
    preset = {'name': 'P', 'chat': {
        'rl_requests': 'bad', 'rl_input': None, 'rl_output': -1}}
    _stub_model_factory_dependencies(monkeypatch, preset, captured)
    ext_mod._make_model_factory()(_effort_entry())
    assert captured['rl_requests'] == 0
    assert captured['rl_input'] == 0
    assert captured['rl_output'] == 0


def test_delivery_and_attachment_cache_isolation():
    mod = _load_ext('fp', [])
    ext = _make_ext(mod, {'enabled': True, 'jev_api_key': 'k'})
    seen = []

    async def capture(**kwargs):
        seen.append((kwargs['message'], kwargs['attachments']))
        return SimpleNamespace(model='FAKE_MODEL', reason='ok', fallback=False, advice=None)

    sys.modules['usr.plugins.jev_router.helpers.router'].route = capture
    for mid, image in [('a', ''), ('a', ''), ('b', ''), ('b', 'x'), ('b', 'y'), ('', ''), ('', '')]:
        content = [{'type': 'image_url', 'image_url': {'url': image}}] if image else 'same'
        data = {'messages': [SimpleNamespace(type='human', id=mid, content=content)], 'model': 'original'}
        asyncio.run(ext.execute(call_data=data))
    assert seen == [('same', []), ('same', []), ('', ['image']), ('', ['image']), ('same', []), ('same', [])]

def test_missing_revision_cannot_authorize(monkeypatch):
    mod = _load_ext('legacy', [])
    router = sys.modules['usr.plugins.jev_router.helpers.router']
    monkeypatch.delattr(router, 'live_revision', raising=False)
    ext = _make_ext(mod, {'enabled': True, 'jev_api_key': 'k'})
    assert isinstance(_run(ext)['model'], mod._BlockedTurn)


# --- TypeSafe key-state branches: fresh install vs removed key ---

def test_fresh_install_without_key_keeps_framework_model(monkeypatch):
    mod = _load_ext('fp-keyless', [])
    jev_mod = sys.modules['usr.plugins.jev_router.helpers.jev']
    monkeypatch.setattr(jev_mod, 'resolve_api_key', lambda cfg, env: '')
    route_calls = []

    async def fake_route(**kwargs):
        route_calls.append(kwargs)
        return SimpleNamespace(model='FAKE_MODEL', reason='r', fallback=False, advice=None)

    sys.modules['usr.plugins.jev_router.helpers.router'].route = fake_route
    ext = _make_ext(mod, {'enabled': True})
    call_data = _run(ext)
    assert call_data['model'] == 'ORIGINAL', (
        'fresh install without a key must leave chats working')
    assert route_calls == [], 'route() must not run without a key'


def test_configured_key_removed_blocks_turn(monkeypatch):
    mod = _load_ext('fp-keyremoved', [])
    jev_mod = sys.modules['usr.plugins.jev_router.helpers.jev']
    from usr.plugins.jev_router.helpers import key_state
    # Observe an active key once, then remove it at runtime.
    monkeypatch.setattr(jev_mod, 'resolve_api_key', lambda cfg, env: 'k')
    assert key_state.observe_key_state({}, {}) == 'active'
    monkeypatch.setattr(jev_mod, 'resolve_api_key', lambda cfg, env: '')
    route_calls = []

    async def fake_route(**kwargs):
        route_calls.append(kwargs)
        return SimpleNamespace(model='FAKE_MODEL', reason='r', fallback=False, advice=None)

    sys.modules['usr.plugins.jev_router.helpers.router'].route = fake_route
    ext = _make_ext(mod, {'enabled': True})
    call_data = _run(ext)
    assert isinstance(call_data['model'], mod._BlockedTurn), (
        'a previously configured key that is now missing must fail closed')
    assert route_calls == [], 'route() must not run with a missing key'
