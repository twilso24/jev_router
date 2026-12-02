# jev_router reasoning effort: band->effort mapping + chat override precedence.
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from helpers import reasoning


@pytest.fixture(autouse=True)
def _clear_capability_cache():
    reasoning._CAPABILITY_CACHE.clear()
    yield
    reasoning._CAPABILITY_CACHE.clear()


# --- band mapping ---

def test_effort_for_band_maps_complexity_bands():
    assert reasoning.effort_for_band('light') == 'low'
    assert reasoning.effort_for_band('medium') == 'medium'
    assert reasoning.effort_for_band('heavy') == 'high'


def test_effort_for_band_unknown_band_returns_none():
    assert reasoning.effort_for_band('') is None
    assert reasoning.effort_for_band('unknown') is None
    assert reasoning.effort_for_band(None) is None


# --- precedence: chat override > band effort ---

def test_chat_override_wins_over_band_effort():
    out = reasoning.resolve_effort(
        band='heavy', supported=True, chat_override='minimal')
    assert out == 'minimal'


def test_band_effort_used_when_no_chat_override():
    out = reasoning.resolve_effort(
        band='medium', supported=True, chat_override='')
    assert out == 'medium'


def test_unsupported_model_gets_none_even_with_override():
    out = reasoning.resolve_effort(
        band='heavy', supported=False, chat_override='high')
    assert out is None


def test_disabled_band_returns_none_without_explicit_effort():
    out = reasoning.resolve_effort(
        band='heavy', supported=True, enabled=False)
    assert out is None


def test_no_band_no_override_returns_none():
    out = reasoning.resolve_effort(
        band='', supported=True, chat_override='')
    assert out is None


# --- capability check: never raises, plugin may be absent ---

def test_supports_reasoning_never_raises():
    val = reasoning.supports_reasoning('some_provider', 'some/model')
    assert isinstance(val, bool)


def test_supports_reasoning_rejects_empty_args():
    assert reasoning.supports_reasoning('', '') is False
    assert reasoning.supports_reasoning(None, None) is False


# --- chat override reader: defensive against missing plugin ---

def test_chat_override_from_context_defensive():
    class _Ctx:
        def get_data(self, key):
            return {'model': 'p/m', 'effort': 'minimal'}

    class _Agent:
        context = _Ctx()

    out = reasoning.chat_override(_Agent(), 'p/m')
    assert out == 'minimal'


def test_chat_override_mismatched_model_returns_empty():
    class _Ctx:
        def get_data(self, key):
            return {'model': 'other/m', 'effort': 'high'}

    class _Agent:
        context = _Ctx()

    out = reasoning.chat_override(_Agent(), 'p/m')
    assert out == ''


def test_chat_override_without_context_returns_empty():
    class _Agent:
        context = None

    assert reasoning.chat_override(_Agent(), 'p/m') == ''


def test_chat_override_broken_context_returns_empty():
    class _Ctx:
        def get_data(self, key):
            raise RuntimeError('boom')

    class _Agent:
        context = _Ctx()

    assert reasoning.chat_override(_Agent(), 'p/m') == ''


# --- apply effort into model kwargs ---

def test_apply_sets_reasoning_effort_kwarg():
    kwargs = {}
    out = reasoning.apply_to_model_kwargs(
        'a0_venice', 'some-model', kwargs, 'high')
    assert out.get('reasoning_effort') == 'high'


def test_apply_none_effort_leaves_kwargs_unchanged():
    kwargs = {'api_base': 'x'}
    out = reasoning.apply_to_model_kwargs('p', 'm', kwargs, None)
    assert out == {'api_base': 'x'}


def test_apply_never_raises_on_bad_input():
    out = reasoning.apply_to_model_kwargs(None, None, None, 'high')
    assert isinstance(out, dict)


def test_apply_glm53_moves_effort_into_extra_body():
    # GLM-5.3 expects reasoning_effort inside extra_body (plugin parity)
    out = reasoning.apply_to_model_kwargs(
        'zai_coding', 'glm-5.3', {}, 'high')
    assert 'reasoning_effort' not in out
    assert out['extra_body']['reasoning_effort'] == 'high'
    # zai providers also need the thinking flag
    assert out['extra_body']['thinking'] == {'type': 'enabled'}

# --- T2: tri-state capability with provenance (R: unknown != unsupported) ---

def _cap(monkeypatch, params, info, raise_info=False):
    """Install a fake litellm registry for deterministic capability tests."""
    import types
    fake = types.ModuleType('litellm')
    fake.get_supported_openai_params = lambda model, custom_llm_provider: params
    def _info(model, custom_llm_provider):
        if raise_info:
            raise RuntimeError('ModelNotMappedError')
        return info
    fake.get_model_info = _info
    monkeypatch.setitem(sys.modules, 'litellm', fake)


def test_capability_supported_from_registry(monkeypatch):
    _cap(monkeypatch, ['reasoning_effort'], {'supports_reasoning': True})
    cap = reasoning.capability('openai', 'gpt-5')
    assert cap['support'] == 'supported'
    assert cap['source'] == 'litellm'
    assert cap['efforts'] == ('low', 'medium', 'high')


def test_capability_preserves_registry_advertised_values(monkeypatch):
    _cap(monkeypatch, ['reasoning_effort'], {
        'supports_reasoning': True,
        'supports_none_reasoning_effort': True,
        'supports_minimal_reasoning_effort': True,
        'supports_low_reasoning_effort': False,
        'supports_xhigh_reasoning_effort': True,
        'supports_max_reasoning_effort': True,
    })
    cap = reasoning.capability('openai', 'advertised-levels')
    assert cap['efforts'] == ('none', 'minimal', 'medium', 'high', 'xhigh', 'max')


def test_capability_explicitly_unsupported_from_registry(monkeypatch):
    _cap(monkeypatch, [], {'supports_reasoning': False})
    cap = reasoning.capability('openai', 'plain-model')
    assert cap['support'] == 'unsupported'
    assert cap['source'] == 'litellm'


def test_capability_unknown_when_registry_raises(monkeypatch):
    """A registry miss must be unknown, never confirmed unsupported."""
    _cap(monkeypatch, ['reasoning_effort'], {'supports_reasoning': True}, raise_info=True)
    cap = reasoning.capability('openai', 'not-in-registry-xyz')
    assert cap['support'] == 'unknown'
    assert cap['source'] in {'none', 'litellm'}


def test_capability_compatibility_table_is_provenance(monkeypatch):
    _cap(monkeypatch, ['reasoning_effort'], {'supports_reasoning': True}, raise_info=True)
    cap = reasoning.capability('zai_coding', 'glm-5.3')
    assert cap['support'] == 'supported'
    assert cap['source'] == 'compatibility'
    assert cap['efforts'] == ('low', 'high', 'max')


def test_capability_absent_plugin_is_not_unsupported():
    """Reference plugin absence must not masquerade as unsupported."""
    cap = reasoning.capability('a-provider-with-no-metadata', 'some-model')
    assert cap['support'] in {'unknown', 'supported'}
    assert cap['support'] != 'unsupported' or cap['source'] == 'litellm'


def test_catalog_error_is_unknown_and_can_recover(monkeypatch):
    _cap(monkeypatch, None, None, raise_info=True)
    calls = []

    def catalog(provider):
        calls.append(provider)
        if len(calls) == 1:
            raise RuntimeError('catalog unavailable')
        return {'data': [{'id': 'Org/Model', 'reasoning': {
            'supported_efforts': ['low'],
        }}]}

    assert reasoning.capability(
        'openrouter', 'Org/Model', provider_catalog=catalog)['support'] == 'unknown'
    assert reasoning.capability('openrouter', 'Org/Model', provider_catalog=catalog) == {
        'support': 'supported', 'source': 'provider', 'efforts': ('low',),
    }
    assert calls == ['openrouter', 'openrouter']


def test_capability_never_raises_on_bad_input():
    for p, m in ((None, None), ('', ''), (7, 9)):
        assert isinstance(reasoning.capability(p, m), dict)
        assert reasoning.capability(p, m)['support'] in {'unknown', 'unsupported', 'supported'}


# --- T2: stale model identity re-evaluates ---

def test_capability_re_evaluates_per_model(monkeypatch):
    _cap(monkeypatch, ['reasoning_effort'], {'supports_reasoning': True})
    assert reasoning.capability('openai', 'model-a')['support'] == 'supported'
    _cap(monkeypatch, [], {'supports_reasoning': False})
    assert reasoning.capability('openai', 'model-b')['support'] == 'unsupported'
    assert reasoning.capability('openai', 'model-a')['support'] == 'supported'


def test_capability_cache_keyed_by_model(monkeypatch):
    calls = []
    import types
    fake = types.ModuleType('litellm')
    def _params(model, custom_llm_provider):
        calls.append(model)
        return ['reasoning_effort']
    fake.get_supported_openai_params = _params
    fake.get_model_info = lambda model, custom_llm_provider: {'supports_reasoning': True}
    monkeypatch.setitem(sys.modules, 'litellm', fake)
    reasoning.capability('openai', 'm1')
    reasoning.capability('openai', 'm1')
    assert calls.count('m1') == 1, 'same model must be cached'
    reasoning.capability('openai', 'm2')
    assert calls.count('m2') == 1


# --- T2: precedence + reset gap ---

def test_precedence_chat_override_beats_preset_and_band():
    out = reasoning.resolve_effort(
        band='heavy', supported=True, chat_override='minimal',
        preset_effort='low')
    assert out == 'minimal'


def test_precedence_preset_beats_band():
    out = reasoning.resolve_effort(
        band='heavy', supported=True, chat_override='', preset_effort='low')
    assert out == 'low'


def test_band_applies_when_no_override_and_no_preset():
    out = reasoning.resolve_effort(
        band='heavy', supported=True, chat_override='', preset_effort='')
    assert out == 'high'


def test_reset_skips_band_for_preset_or_provider_default():
    """Reset must not silently become band effort when a preset value exists."""
    assert reasoning.resolve_effort(
        band='heavy', supported=True, chat_override='', preset_effort='low',
        reset=True) == 'low'
    assert reasoning.resolve_effort(
        band='heavy', supported=True, chat_override='', preset_effort='',
        reset=True) is None


def test_unknown_capability_does_not_emit_but_is_not_unsupported():
    assert reasoning.resolve_effort(
        band='heavy', supported='unknown', chat_override='') is None
    assert reasoning.resolve_effort(
        band='heavy', supported='unknown', chat_override='high') is None
    assert reasoning.resolve_effort(
        band='heavy', supported='unsupported', chat_override='high') is None


def test_resolve_enforces_advertised_effort_values():
    allowed = ('low', 'medium', 'high')
    assert reasoning.resolve_effort(
        band='heavy', supported='supported', chat_override='xhigh',
        allowed_efforts=allowed) is None
    assert reasoning.resolve_effort(
        band='heavy', supported='supported', preset_effort='max',
        allowed_efforts=allowed) is None
    assert reasoning.resolve_effort(
        band='heavy', supported='supported', chat_override='low',
        allowed_efforts=allowed) == 'low'


# --- T2: advisory preservation + compatibility filtering ---

def test_compatible_effort_applied_and_unrelated_kwargs_preserved():
    out = reasoning.apply_to_model_kwargs('p', 'm', {'api_base': 'x'}, 'high')
    assert out['api_base'] == 'x'
    assert out['reasoning_effort'] == 'high'


def test_glm53_rejects_off_ladder_effort():
    out = reasoning.apply_to_model_kwargs('zai_coding', 'glm-5.3', {'a': 1}, 'medium')
    assert 'reasoning_effort' not in out
    assert 'extra_body' not in out
    assert out == {'a': 1}


def test_invalid_effort_shape_is_not_emitted():
    for bad in ('bad value', '-bad', 'x' * 65):
        out = reasoning.apply_to_model_kwargs('p', 'm', {}, bad)
        assert 'reasoning_effort' not in out


def test_chat_override_isolated_between_chats():
    class _Ctx:
        def __init__(self, effort):
            self.effort = effort
        def get_data(self, key):
            return {'model': 'p/m', 'effort': self.effort}

    class _Agent:
        def __init__(self, effort):
            self.context = _Ctx(effort)

    assert reasoning.chat_override(_Agent('high'), 'p/m') == 'high'
    assert reasoning.chat_override(_Agent('low'), 'p/m') == 'low'


@pytest.mark.parametrize('params,info', [
    ([], {}), (None, {'supports_reasoning': True}),
    (['reasoning_effort'], {}), ([], {'supports_reasoning': True}),
])
def test_partial_registry_metadata_is_unknown(monkeypatch, params, info):
    _cap(monkeypatch, params, info)
    assert reasoning.capability('openai', 'partial')['support'] == 'unknown'


def test_native_registry_precedes_compatibility(monkeypatch):
    _cap(monkeypatch, ['reasoning_effort'], {'supports_reasoning': True})
    assert reasoning.capability('zai', 'glm-5.3') == {
        'support': 'supported', 'source': 'litellm', 'efforts': ('low', 'medium', 'high'),
    }


def test_explicit_native_negative_is_not_overridden(monkeypatch):
    _cap(monkeypatch, [], {'supports_reasoning': False})
    assert reasoning.capability('zai', 'glm-5.3')['support'] == 'unsupported'


@pytest.mark.parametrize('provider,entry,expected', [
    ('a0_venice', {'model_spec': {'capabilities': {'reasoningEffortOptions': ['high', 'low', 'high']}}},
     ('supported', ('low', 'high'))),
    ('venice', {'model_spec': {'capabilities': {'supportsReasoningEffort': False}}},
     ('unsupported', ())),
    ('openrouter', {'reasoning': {'supported_efforts': None, 'mandatory': True}},
     ('supported', ('minimal', 'low', 'medium', 'high', 'xhigh', 'max'))),
])
def test_provider_catalog_resolves_exact_model(monkeypatch, provider, entry, expected):
    _cap(monkeypatch, [], {})
    calls = []

    def catalog(provider_id):
        calls.append(provider_id)
        return {'data': [{'id': 'org/model'}, {'id': 'Org/Model', **entry}]}

    state = reasoning.capability(provider, 'Org/Model', provider_catalog=catalog)
    assert (state['support'], state['efforts']) == expected
    assert state['source'] == 'provider'
    assert calls == [provider]
    assert reasoning.capability(provider, 'org/model', provider_catalog=catalog)['support'] == 'unknown'


def test_provider_catalog_is_not_used_for_unlisted_provider(monkeypatch):
    _cap(monkeypatch, [], {})
    calls = []
    state = reasoning.capability('openai', 'partial', provider_catalog=calls.append)
    assert state['support'] == 'unknown'
    assert calls == []


def test_argon_compatibility_moves_effort_and_preserves_nested_options():
    original = {'reasoning_effort': 'low', 'timeout': 7,
                'extra_body': {'metadata': {'label': 'keep'}}}
    result = reasoning.apply_to_model_kwargs('venice', 'gemini-4-argon', original, 'high')
    assert result == {'timeout': 7, 'extra_body': {
        'metadata': {'label': 'keep'}, 'reasoning_effort': 'high'}}
    assert original['reasoning_effort'] == 'low'
    assert 'reasoning_effort' not in original['extra_body']


def test_disabled_band_preserves_manual_and_preset_effort():
    assert reasoning.resolve_effort('heavy', True, chat_override='medium',
                                    preset_effort='low', enabled=False) == 'medium'
    assert reasoning.resolve_effort('heavy', True, preset_effort='low', enabled=False) == 'low'


def test_reset_ignores_override_and_band_even_when_both_exist():
    assert reasoning.resolve_effort('heavy', True, chat_override='medium',
                                    preset_effort='low', reset=True) == 'low'
    assert reasoning.resolve_effort('heavy', True, chat_override='medium', reset=True) is None
