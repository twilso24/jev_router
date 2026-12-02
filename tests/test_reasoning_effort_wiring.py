# TDD: reasoning effort wiring for routed calls (Option B + gap fix).
import importlib
import sys
import types
from types import SimpleNamespace

import pytest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from helpers import reasoning
from helpers.router import RouteResult


def _framework_transport():
    saved = {k: v for k, v in sys.modules.items()
             if k == 'helpers' or k.startswith('helpers.')}
    for key in list(saved):
        del sys.modules[key]
    package = types.ModuleType('helpers')
    package.__path__ = ['/a0/helpers']
    sys.modules['helpers'] = package
    try:
        return importlib.import_module('helpers.litellm_transport')
    finally:
        for key in [k for k in sys.modules
                    if k == 'helpers' or k.startswith('helpers.')]:
            if key not in saved:
                del sys.modules[key]
        sys.modules.update(saved)


def test_route_result_carries_band():
    r = RouteResult(model=None, reason='x', band='light')
    assert r.band == 'light'
    # default must not break existing constructors
    r2 = RouteResult(model=None, reason='x')
    assert r2.band == ''


def test_light_band_maps_to_low_effort():
    assert reasoning.effort_for_band('light') == 'low'


def test_medium_band_maps_to_medium_effort():
    assert reasoning.effort_for_band('medium') == 'medium'


def test_heavy_band_maps_to_high_effort():
    assert reasoning.effort_for_band('heavy') == 'high'


def test_unknown_band_yields_no_effort():
    assert reasoning.effort_for_band('') is None
    assert reasoning.effort_for_band(None) is None


def test_resolve_prefers_chat_override_over_band():
    out = reasoning.resolve_effort('heavy', True, chat_override='minimal')
    assert out == 'minimal'


def test_resolve_falls_back_to_band_effort():
    out = reasoning.resolve_effort('medium', True, chat_override='')
    assert out == 'medium'


def test_resolve_returns_none_for_unsupported_models():
    out = reasoning.resolve_effort('heavy', False, chat_override='high')
    assert out is None


def test_apply_writes_effort_to_kwargs():
    out = reasoning.apply_to_model_kwargs('a0_venice', 'some-model', {}, 'high')
    assert out['reasoning_effort'] == 'high'


def test_apply_none_leaves_kwargs_untouched():
    kwargs = {'api_base': 'http://x'}
    out = reasoning.apply_to_model_kwargs('p', 'm', kwargs, None)
    assert out == {'api_base': 'http://x'}


def test_apply_never_raises_on_bad_input():
    out = reasoning.apply_to_model_kwargs(None, None, None, 'high')
    assert isinstance(out, dict)


def test_apply_glm53_uses_extra_body():
    out = reasoning.apply_to_model_kwargs(
        'zai_coding', 'glm-5.3', {}, 'high')
    assert 'reasoning_effort' not in out
    assert out['extra_body']['reasoning_effort'] == 'high'
    assert out['extra_body']['thinking'] == {'type': 'enabled'}


def test_chat_override_reads_context_key():
    class _Ctx:
        def get_data(self, key):
            return {'model': 'a0_venice/m', 'effort': 'xhigh'}

    class _Agent:
        context = _Ctx()

    assert reasoning.chat_override(_Agent(), 'a0_venice/m') == 'xhigh'


def test_chat_override_mismatched_model_is_ignored():
    class _Ctx:
        def get_data(self, key):
            return {'model': 'other/m', 'effort': 'high'}

    class _Agent:
        context = _Ctx()

    assert reasoning.chat_override(_Agent(), 'a0_venice/m') == ''


# --- apply_for_route: end-to-end effort application on a routed model ---

class _FakeEntry:
    def __init__(self, provider='a0_venice', model='m'):
        self.provider = provider
        self.model = model


class _FakeResult:
    def __init__(self, band='', entry=None, model=None):
        self.band = band
        self.entry = entry
        self.model = model


class _FakeModel:
    def __init__(self, kwargs=None):
        self.kwargs = kwargs if kwargs is not None else {}


class _NoAgent:
    context = None


def test_apply_for_route_sets_band_effort(monkeypatch):
    monkeypatch.setattr(reasoning, 'capability',
                        lambda p, m: _cap('supported'))
    model = _FakeModel()
    result = _FakeResult(band='heavy', entry=_FakeEntry(), model=model)
    out = reasoning.apply_for_route(_NoAgent(), result)
    assert out == 'high'
    assert model.kwargs['reasoning_effort'] == 'high'


def test_apply_for_route_chat_override_wins(monkeypatch):
    monkeypatch.setattr(reasoning, 'capability',
                        lambda p, m: _cap('supported'))

    class _Ctx:
        def get_data(self, key):
            return {'model': 'a0_venice/m', 'effort': 'xhigh'}

    class _Agent:
        context = _Ctx()

    model = _FakeModel()
    result = _FakeResult(band='light', entry=_FakeEntry(), model=model)
    out = reasoning.apply_for_route(_Agent(), result)
    assert out == 'xhigh'
    assert model.kwargs['reasoning_effort'] == 'xhigh'


def _cap(support, efforts=None):
    if efforts is None:
        efforts = ('low', 'medium', 'high', 'xhigh') if support == 'supported' else ()
    return {'support': support, 'source': 'litellm', 'efforts': efforts}


def test_apply_for_route_unsupported_model_untouched(monkeypatch):
    monkeypatch.setattr(reasoning, 'capability',
                        lambda p, m: _cap('unsupported'))
    model = _FakeModel({'api_base': 'x'})
    result = _FakeResult(band='heavy', entry=_FakeEntry(), model=model)
    out = reasoning.apply_for_route(_NoAgent(), result)
    assert out is None
    assert 'reasoning_effort' not in model.kwargs
    assert model.kwargs == {'api_base': 'x'}


def test_apply_for_route_missing_entry_or_model_returns_none():
    # no model object -> nothing to write
    assert reasoning.apply_for_route(
        _NoAgent(), _FakeResult(band='light', entry=_FakeEntry(),
                                model=None)) is None
    # no entry -> no capability check possible
    assert reasoning.apply_for_route(
        _NoAgent(), _FakeResult(band='light', entry=None,
                                model=_FakeModel())) is None
    # fallback result (model None, entry None) must never raise
    assert reasoning.apply_for_route(_NoAgent(), _FakeResult()) is None


def test_apply_for_route_never_raises(monkeypatch):
    def _boom(p, m):
        raise RuntimeError('capability probe exploded')
    monkeypatch.setattr(reasoning, 'capability', _boom)
    result = _FakeResult(band='heavy', entry=_FakeEntry(),
                         model=_FakeModel())
    # resolve_effort/supports failures degrade to no-op, not raise
    assert reasoning.apply_for_route(_NoAgent(), result) is None


def test_apply_for_route_unknown_capability_does_not_emit(monkeypatch):
    """Unknown is not reported unsupported, but cannot validate an effort."""
    monkeypatch.setattr(reasoning, 'capability',
                        lambda p, m: _cap('unknown'))
    model = _FakeModel({'api_base': 'x'})
    result = _FakeResult(band='heavy', entry=_FakeEntry(), model=model)
    out = reasoning.apply_for_route(_NoAgent(), result)
    assert out is None
    assert model.kwargs == {'api_base': 'x'}


def test_apply_for_route_preset_effort_beats_band(monkeypatch):
    monkeypatch.setattr(reasoning, 'capability',
                        lambda p, m: _cap('supported'))
    model = _FakeModel({'reasoning_effort': 'low', 'api_base': 'x'})
    result = _FakeResult(band='heavy', entry=_FakeEntry(), model=model)
    assert reasoning.apply_for_route(_NoAgent(), result, preset_effort='low') == 'low'
    assert model.kwargs == {'reasoning_effort': 'low', 'api_base': 'x'}


def test_apply_for_route_rejects_unadvertised_preset(monkeypatch):
    monkeypatch.setattr(
        reasoning, 'capability',
        lambda p, m: _cap('supported', ('low', 'medium', 'high')))
    model = _FakeModel({'api_base': 'x'})
    result = _FakeResult(band='light', entry=_FakeEntry(), model=model)
    assert reasoning.apply_for_route(_NoAgent(), result, preset_effort='max') is None
    assert model.kwargs == {'api_base': 'x'}


@pytest.mark.parametrize('status,preset,enabled', [
    ('supported', 'max', True),
    ('supported', '', False),
    ('unknown', '', True),
    ('unsupported', 'high', True),
], ids=['rejected-preset', 'no-selection', 'unknown', 'unsupported'])
def test_apply_for_route_removes_stale_effort(monkeypatch, status, preset, enabled):
    efforts = ('low', 'medium', 'high') if status == 'supported' else ()
    monkeypatch.setattr(reasoning, 'capability', lambda p, m: _cap(status, efforts))
    kwargs = {
        'temperature': 0.2,
        'reasoning_effort': 'max',
        'extra_body': {'reasoning_effort': 'xhigh', 'thinking': {'type': 'enabled'},
                       'vendor_option': True},
    }
    model = _FakeModel(kwargs)
    result = _FakeResult(band='heavy', entry=_FakeEntry(), model=model)

    assert reasoning.apply_for_route(_NoAgent(), result, preset_effort=preset,
                                     enabled=enabled) is None
    assert model.kwargs == {
        'temperature': 0.2,
        'extra_body': {'thinking': {'type': 'enabled'}, 'vendor_option': True},
    }
    assert kwargs == {
        'temperature': 0.2,
        'reasoning_effort': 'max',
        'extra_body': {'reasoning_effort': 'xhigh', 'thinking': {'type': 'enabled'},
                       'vendor_option': True},
    }


@pytest.mark.parametrize('entry', [None, _FakeEntry(provider=' '), _FakeEntry(model=' ')])
def test_apply_for_route_preserves_effort_without_route_identity(entry):
    kwargs = {'reasoning_effort': 'high', 'extra_body': {'reasoning_effort': 'low'}}
    model = _FakeModel(kwargs)
    result = _FakeResult(band='heavy', entry=entry, model=model)

    assert reasoning.apply_for_route(_NoAgent(), result) is None
    assert model.kwargs is kwargs
    assert kwargs == {'reasoning_effort': 'high', 'extra_body': {'reasoning_effort': 'low'}}


def _agent_with_override(model_key, effort):
    return SimpleNamespace(context=SimpleNamespace(
        get_data=lambda key: {'model': model_key, 'effort': effort}
        if key == 'a0_reasoning_effort_override' else None))


def test_apply_for_route_does_not_infer_preset_from_stale_kwargs(monkeypatch):
    monkeypatch.setattr(reasoning, 'capability', lambda p, m: _cap('supported'))
    model = _FakeModel({'reasoning_effort': 'low', 'api_base': 'x'})
    result = _FakeResult(band='heavy', entry=_FakeEntry(), model=model)
    assert reasoning.apply_for_route(_NoAgent(), result) == 'high'
    assert model.kwargs == {'reasoning_effort': 'high', 'api_base': 'x'}


def test_apply_for_route_accepts_explicit_preset_reset_and_band_policy(monkeypatch):
    monkeypatch.setattr(reasoning, 'capability', lambda p, m: _cap('supported'))
    agent = _agent_with_override('a0_venice/m', 'medium')
    model = _FakeModel({'reasoning_effort': 'high', 'api_base': 'x'})
    result = _FakeResult(band='heavy', entry=_FakeEntry(), model=model)
    assert reasoning.apply_for_route(agent, result, preset_effort='low', enabled=False) == 'medium'
    assert reasoning.apply_for_route(agent, result, preset_effort='low', reset=True) == 'low'
    assert reasoning.apply_for_route(agent, result, reset=True) is None
    assert model.kwargs == {'api_base': 'x'}


@pytest.mark.parametrize('status,efforts,effort,expected', [
    ('supported', ('low', 'high', 'vendor-level'), 'vendor-level', 'vendor-level'),
    ('supported', (), 'vendor-level', 'vendor-level'),
    ('supported', ('low', 'high'), 'max', None),
    ('unknown', ('low', 'high'), 'vendor-level', None),
    ('unsupported', ('low', 'high'), 'vendor-level', None),
    ('unknown', (), 'bad value', None),
])
def test_shared_override_allows_only_valid_custom_values(
        monkeypatch, status, efforts, effort, expected):
    monkeypatch.setattr(reasoning, 'capability',
                        lambda p, m: _cap(status, efforts))
    model = _FakeModel({'api_base': 'x'})
    result = _FakeResult(band='heavy', entry=_FakeEntry(), model=model)
    agent = _agent_with_override('a0_venice/m', effort)
    assert reasoning.apply_for_route(agent, result) == expected
    assert model.kwargs == ({'api_base': 'x', 'reasoning_effort': expected}
                            if expected else {'api_base': 'x'})


@pytest.mark.parametrize('provider,name', [('zai', 'glm-5.3'), ('venice', 'gemini-4-argon')])
def test_shared_override_cannot_bypass_compatibility_ladders(monkeypatch, provider, name):
    monkeypatch.setattr(reasoning, 'capability', lambda p, m: _cap('supported'))
    model = _FakeModel({'api_base': 'x'})
    result = _FakeResult(band='heavy', entry=_FakeEntry(provider, name), model=model)
    assert reasoning.apply_for_route(_agent_with_override(f'{provider}/{name}', 'xhigh'), result) is None
    assert model.kwargs == {'api_base': 'x'}


# --- T3: request-local effort snapshots and real framework transport shapes ---

@pytest.mark.parametrize('provider,name,preset,nested', [
    ('a0_venice', 'm', 'low', False),
    ('zai_coding', 'glm-5.3', 'max', True),
    ('venice', 'gemini-4-argon', 'medium', True),
])
def test_transport_capture_preserves_effort_and_unrelated_kwargs(
        monkeypatch, provider, name, preset, nested):
    transport = _framework_transport()
    efforts = ('low', 'high', 'max') if name == 'glm-5.3' else None
    monkeypatch.setattr(reasoning, 'capability',
                        lambda p, m: _cap('supported', efforts))
    model = _FakeModel({'temperature': 0.2, 'timeout': 12,
                        'extra_body': {'vendor_option': {'keep': True}}})
    result = SimpleNamespace(model=model, entry=_FakeEntry(provider, name), band='heavy')
    assert reasoning.apply_for_route(None, result, preset_effort=preset, enabled=False) == preset

    for stream in (False, True):
        chat = transport.LiteLLMTransport(
            model=f'{provider}/{name}', messages=[{'role': 'user', 'content': 'hi'}],
            kwargs={**model.kwargs, 'a0_api_mode': 'chat_completions'})
        chat_request = chat._chat_request(stream=stream)
        responses = transport.LiteLLMTransport(
            model=f'{provider}/{name}', messages=[{'role': 'user', 'content': 'hi'}],
            kwargs={**model.kwargs, 'a0_api_mode': 'responses'})
        response_request = responses._responses_request(stream=stream)
        if nested:
            assert 'reasoning_effort' not in chat_request
            assert chat_request['extra_body']['reasoning_effort'] == preset
            assert response_request['extra_body']['reasoning_effort'] == preset
        else:
            assert chat_request['reasoning_effort'] == preset
            assert response_request['reasoning'] == {'effort': preset}
        assert chat_request['extra_body']['vendor_option'] == {'keep': True}
        assert response_request['extra_body']['vendor_option'] == {'keep': True}
        assert chat_request['model'] == response_request['model'] == f'{provider}/{name}'
