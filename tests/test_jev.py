"""Tests for the bundled jev query helper."""
import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

from msgspec import Struct
from typesafe_sdk import AsyncTypeSafeClient, RetryPolicy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from helpers import jev



def _valid_questions():
    return {
        'task': {'type': 'choice', 'instructions': 'Classify', 'criteria': {'code': 'coding', 'other': 'other'}},
        'complexity': {'type': 'score', 'instructions': 'Rate', 'criteria': ['low', 'high']},
        'vision': {'type': 'noul', 'instructions': 'Need vision?'},
    }


def test_accepts_string_state():
    jev.validate_request('hello', _valid_questions())

def test_accepts_dict_state():
    jev.validate_request({'key': 'val'}, _valid_questions())

def test_accepts_list_state():
    jev.validate_request(['a', 'b'], _valid_questions())

def test_rejects_none_state():
    try:
        jev.validate_request(None, _valid_questions())
        assert False, 'should raise'
    except ValueError:
        pass

def test_rejects_empty_questions():
    try:
        jev.validate_request('hello', {})
        assert False, 'should raise'
    except ValueError:
        pass

def test_rejects_non_dict_questions():
    try:
        jev.validate_request('hello', ['a'])
        assert False, 'should raise'
    except ValueError:
        pass

def test_rejects_bad_question_type():
    try:
        jev.validate_request('hello', {'q': {'type': 'unknown', 'instructions': 'x'}})
        assert False, 'should raise'
    except ValueError:
        pass

def test_rejects_missing_instructions():
    try:
        jev.validate_request('hello', {'q': {'type': 'noul'}})
        assert False, 'should raise'
    except ValueError:
        pass

def test_rejects_choice_with_one_criterion():
    try:
        jev.validate_request('hello', {'q': {'type': 'choice', 'instructions': 'x', 'criteria': {'a': 'desc'}}})
        assert False, 'should raise'
    except ValueError:
        pass

def test_rejects_score_with_one_criterion():
    try:
        jev.validate_request('hello', {'q': {'type': 'score', 'instructions': 'x', 'criteria': ['a']}})
        assert False, 'should raise'
    except ValueError:
        pass

def test_config_valid_minimal():
    model, timeout = jev.validate_config({'api_key': 'k'})
    assert model == 'jev-latest'
    assert timeout == 30

def test_config_valid_full():
    model, timeout = jev.validate_config({'api_key': 'k', 'model': 'jev-1', 'timeout': 10})
    assert model == 'jev-1'
    assert timeout == 10

def test_config_rejects_missing_key():
    try:
        jev.validate_config({})
        assert False, 'should raise'
    except ValueError:
        pass

def test_config_blank_model_resolves_without_writeback():
    config = {'api_key': 'k', 'model': '  '}
    assert jev.validate_config(config) == ('jev-latest', 30)
    assert config['model'] == '  '

def test_config_rejects_bad_timeout():
    try:
        jev.validate_config({'api_key': 'k', 'timeout': 0})
        assert False, 'should raise'
    except ValueError:
        pass


class _Response(Struct):
    answers: dict
    model: str = 'jev-latest'


def test_query_success():
    response = _Response({
        'task': {'choice': 'code', 'confidence': 0.8},
        'complexity': {'score': 1.2},
        'vision': {'noul': 0.1},
    })
    client = MagicMock(system_one=AsyncMock(return_value=response))
    result = asyncio.run(jev.query(client, 'hello', _valid_questions(), 'jev-latest'))
    assert result is not None
    assert result['answers'] == response.answers
    assert result['elapsed_ms'] >= 0
    assert result['model'] == 'jev-latest'
    client.system_one.assert_awaited_once_with(
        state='hello', questions=_valid_questions(), model='jev-latest')


def test_query_incomplete_answers_fails_closed():
    response = _Response({'task': {'choice': 'code', 'confidence': 0.5}})
    client = MagicMock(system_one=AsyncMock(return_value=response))
    diagnostics = []
    result = asyncio.run(jev.query(
        client, 'hello', _valid_questions(), 'jev-latest', on_error=diagnostics.append))
    assert result is None
    assert len(diagnostics) == 1 and 'incomplete set of answers' in diagnostics[0]
    assert client.system_one.await_count == 1

def test_query_network_error_returns_none():
    client = MagicMock()
    client.system_one = AsyncMock(side_effect=RuntimeError('connection refused'))
    result = asyncio.run(jev.query(client, 'hello', _valid_questions(), 'jev-latest'))
    assert result is None

def test_query_timeout_returns_none():
    client = MagicMock(system_one=AsyncMock(side_effect=TimeoutError()))
    diagnostics = []
    result = asyncio.run(jev.query(
        client, 'hello', _valid_questions(), 'jev-latest', on_error=diagnostics.append))
    assert result is None
    assert diagnostics == ['TimeoutError: ']
    assert client.system_one.await_count == 1  # the adapter does not retry

def test_result_cards_shape():
    result = {
        'answers': {
            'task': {'choice': 'code', 'probabilities': {'code': 0.9, 'other': 0.1}, 'confidence': 0.8},
        },
        'model': 'jev-latest',
        'usage': {'input_tokens': 10},
        'elapsed_ms': 50,
    }
    questions = {'task': {'type': 'choice', 'instructions': 'Classify', 'criteria': {'code': 'coding', 'other': 'other'}}}
    cards = jev.result_cards(result, questions)
    assert 'cards' in cards
    assert len(cards['cards']) == 1
    assert cards['cards'][0]['id'] == 'task'
    assert 'distribution' in cards['cards'][0]


def test_resolve_api_key_prefers_config():
    assert jev.resolve_api_key({'jev_api_key': 'cfg-key'}, {'TYPESAFE_API_KEY': 'env-key'}) == 'cfg-key'

def test_resolve_api_key_falls_back_to_env():
    assert jev.resolve_api_key({'jev_api_key': ''}, {'TYPESAFE_API_KEY': 'env-key'}) == 'env-key'

def test_resolve_api_key_missing_everywhere():
    assert jev.resolve_api_key({}, {}) == ''

def test_resolve_api_key_strips_config_value():
    assert jev.resolve_api_key({'jev_api_key': '  k  '}, {}) == 'k'

def test_query_reports_errors_via_on_error():
    client = MagicMock()
    client.system_one = AsyncMock(side_effect=RuntimeError('boom'))
    seen = []
    result = asyncio.run(jev.query(
        client, 'hello', _valid_questions(), 'jev-latest', on_error=seen.append))
    assert result is None
    assert seen, 'on_error must receive the failure detail'
    assert 'RuntimeError' in seen[0]


def test_get_client_reuses_instance_per_key_model_timeout():
    a = jev.get_client('k1', 'jev-latest', 30)
    assert jev.get_client('k1', 'jev-latest', 30) is a
    assert jev.get_client('k2', 'jev-latest', 30) is not a


def test_get_client_keyed_by_resolved_model():
    a = jev.get_client('k1', '', 30)
    assert jev.get_client('k1', 'jev-latest', 30) is a
    assert jev.get_client('k1', '  ', 30) is a


def test_get_client_captures_resolved_model_on_client():
    client = jev.get_client('k1', 'jev-latest', 30)
    assert jev.captured_model(client) == 'jev-latest'
    client2 = jev.get_client('k2', 'jev-2', 10)
    assert jev.captured_model(client2) == 'jev-2'


def test_captured_model_returns_none_for_missing():
    class Dummy:
        pass
    assert jev.captured_model(Dummy()) is None
    assert jev.captured_model(None) is None


def test_validate_config_accepts_blank_model_via_fallback():
    model, timeout = jev.validate_config({'api_key': 'k', 'model': ''})
    assert model == 'jev-latest'
    assert timeout == 30


def test_validate_config_rejects_non_string_model():
    try:
        jev.validate_config({'api_key': 'k', 'model': 123})
        assert False, 'should raise'
    except ValueError:
        pass


def test_invalid_model_rejects_without_mutating_last_accepted_state():
    original = {'api_key': 'k', 'model': 'jev-1', 'timeout': 10}
    try:
        jev.validate_config({**original, 'model': 123})
        assert False, 'should raise'
    except ValueError:
        pass
    assert original['model'] == 'jev-1'
    assert original['timeout'] == 10


# --- T9: minimal request and strict answer path (integration) ---


def test_minimal_request_omits_available_models_for_empty_pool():
    """An empty catalog has no metadata and cannot offer a fit."""
    from helpers import signals

    entries = []
    state = signals.build_state('test message', [], pool_entries=entries)
    questions = signals.build_questions(pool_entries=entries)
    
    assert 'preset_fit' not in questions
    assert 'available_models' not in state
    assert 'available_models' not in str(questions)
    assert state['message'] == 'test message'
    assert state['attachments'] == []


def test_minimal_request_includes_available_models_for_described_pair():
    """Integration: available_models included when 2+ presets with descriptions."""
    from helpers import signals
    from helpers.pool import PoolEntry
    
    entries = [
        PoolEntry('Fast', 'chat', 'p', 'm', description='Quick work'),
        PoolEntry('Story', 'chat', 'p', 'm', description='Deep work'),
    ]
    state = signals.build_state('test message', [], pool_entries=entries)
    questions = signals.build_questions(pool_entries=entries)
    
    assert 'available_models' in state
    assert len(state['available_models']) == 2
    assert 'preset_fit' in questions


def test_minimal_request_retains_attachment_presence():
    """Integration: minimal request retains attachment presence."""
    from helpers import signals
    
    state = signals.build_state('look at this', ['image1.png', 'image2.jpg'])
    assert state['attachments'] == ['image1.png', 'image2.jpg']


def test_questions_only_supported_builtins():
    """Integration: only supported built-in questions are included."""
    from helpers import signals
    
    q = signals.build_questions()
    supported = {'task_class', 'complexity', 'vision_needed', 'delegate_worthy'}
    assert set(q.keys()) == supported


def test_questions_preset_fit_only_with_two_plus_presets():
    """Integration: preset_fit only added when 2+ presets available."""
    from helpers import signals
    from helpers.pool import PoolEntry
    
    # Single preset - no preset_fit
    q = signals.build_questions(pool_entries=[PoolEntry('Only', 'chat', 'p', 'm')])
    assert 'preset_fit' not in q
    
    # Two presets - preset_fit included
    q = signals.build_questions(pool_entries=[
        PoolEntry('A', 'chat', 'p', 'm', description='desc'),
        PoolEntry('B', 'chat', 'p', 'm', description='desc'),
    ])
    assert 'preset_fit' in q
    assert q['preset_fit']['type'] == 'choice'


def test_questions_profile_match_only_with_active_profile():
    """Integration: profile_match only added when active profile supplied."""
    from helpers import signals
    
    q = signals.build_questions()
    assert 'profile_match' not in q
    
    q = signals.build_questions(agent_profile='developer')
    assert 'profile_match' in q
    assert q['profile_match']['type'] == 'noul'
    assert 'developer' in q['profile_match']['instructions']


def test_query_fail_closed_on_missing_required_answers():
    """Integration: missing required answers fail closed in _parse."""
    from helpers import signals
    
    # Missing task_class
    res = {'answers': {
        'complexity': {'score': 1.2},
        'vision_needed': {'noul': 0.1},
        'delegate_worthy': {'noul': 0.5}}}
    assert signals._parse(res) is None
    # Missing complexity
    res = {'answers': {
        'task_class': {'type': 'choice', 'choice': 'coding', 'confidence': 0.9},
        'vision_needed': {'noul': 0.1},
        'delegate_worthy': {'noul': 0.5}}}
    assert signals._parse(res) is None
    # Missing vision_needed
    res = {'answers': {
        'task_class': {'type': 'choice', 'choice': 'coding', 'confidence': 0.9},
        'complexity': {'score': 1.2},
        'delegate_worthy': {'noul': 0.5}}}
    assert signals._parse(res) is None
    # Missing delegate_worthy
    res = {'answers': {
        'task_class': {'type': 'choice', 'choice': 'coding', 'confidence': 0.9},
        'complexity': {'score': 1.2},
        'vision_needed': {'noul': 0.1}}}
    assert signals._parse(res) is None


def test_query_optional_answers_remain_absent_when_missing():
    """Integration: missing optional answers (preset_fit, profile_match) remain absent."""
    from helpers import signals
    
    res = {'answers': {
        'task_class': {'type': 'choice', 'choice': 'coding', 'confidence': 0.9},
        'complexity': {'score': 1.2},
        'vision_needed': {'noul': 0.1},
        'delegate_worthy': {'noul': 0.5}}}
    sig = signals._parse(res)
    assert sig is not None
    assert sig.preset_fit is None
    assert sig.preset_fit_confidence == 0.0
    assert sig.profile_match is None


def test_query_out_of_range_values_invalid():
    """Integration: out-of-range/non-finite values are invalid and fail closed."""
    from helpers import signals
    
    # Non-finite complexity
    res = {'answers': {
        'task_class': {'type': 'choice', 'choice': 'coding', 'confidence': 0.9},
        'complexity': {'score': float('inf')},
        'vision_needed': {'noul': 0.1},
        'delegate_worthy': {'noul': 0.5}}}
    assert signals._parse(res) is None
    # Non-finite vision_needed
    res = {'answers': {
        'task_class': {'type': 'choice', 'choice': 'coding', 'confidence': 0.9},
        'complexity': {'score': 1.2},
        'vision_needed': {'noul': float('nan')},
        'delegate_worthy': {'noul': 0.5}}}
    assert signals._parse(res) is None
    # Out of range noul (>1)
    res = {'answers': {
        'task_class': {'type': 'choice', 'choice': 'coding', 'confidence': 0.9},
        'complexity': {'score': 1.2},
        'vision_needed': {'noul': 1.5},
        'delegate_worthy': {'noul': 0.5}}}
    assert signals._parse(res) is None
    # Out of range noul (<0)
    res = {'answers': {
        'task_class': {'type': 'choice', 'choice': 'coding', 'confidence': 0.9},
        'complexity': {'score': 1.2},
        'vision_needed': {'noul': -0.1},
        'delegate_worthy': {'noul': 0.5}}}
    assert signals._parse(res) is None
    # Negative confidence
    res = {'answers': {
        'task_class': {'type': 'choice', 'choice': 'coding', 'confidence': -0.1},
        'complexity': {'score': 1.2},
        'vision_needed': {'noul': 0.1},
        'delegate_worthy': {'noul': 0.5}}}
    assert signals._parse(res) is None


def test_query_preset_fit_confidence_out_of_range_clamped():
    """Integration: preset_fit confidence out of range clamped to 0.0."""
    from helpers import signals
    
    res = {'answers': {
        'task_class': {'type': 'choice', 'choice': 'coding', 'confidence': 0.9},
        'complexity': {'score': 1.2},
        'vision_needed': {'noul': 0.1},
        'delegate_worthy': {'noul': 0.5},
        'preset_fit': {'type': 'choice', 'choice': 'Fast', 'confidence': 1.5},
    }}
    sig = signals._parse(res, fit_options=['Fast', 'Story'])
    assert sig is not None
    assert sig.preset_fit == 'Fast'
    assert sig.preset_fit_confidence == 0.0


def test_query_profile_match_out_of_range():
    """Integration: profile_match out of range becomes None."""
    from helpers import signals
    
    res = {'answers': {
        'task_class': {'type': 'choice', 'choice': 'coding', 'confidence': 0.9},
        'complexity': {'score': 1.2},
        'vision_needed': {'noul': 0.1},
        'delegate_worthy': {'noul': 0.5},
        'profile_match': {'type': 'noul', 'noul': 1.5},
    }}
    sig = signals._parse(res)
    assert sig is not None
    assert sig.profile_match is None


def test_no_arbitrary_custom_observables_in_questions():
    """Integration: no arbitrary custom observables are added to questions."""
    from helpers import signals
    from helpers.pool import PoolEntry
    
    entries = [
        PoolEntry('A', 'chat', 'p', 'm', description='desc'),
        PoolEntry('B', 'chat', 'p', 'm', description='desc'),
    ]
    q = signals.build_questions(pool_entries=entries, agent_profile='developer')
    for name, question in q.items():
        assert question['type'] in ('choice', 'noul', 'score'), f'unexpected type: {question["type"]}'
        assert set(question.keys()).issubset({'type', 'instructions', 'criteria'}), f'extra keys: {set(question.keys())}'
    allowed_ids = {'task_class', 'complexity', 'vision_needed', 'delegate_worthy', 'preset_fit', 'profile_match'}
    assert set(q.keys()).issubset(allowed_ids), f'unexpected question IDs: {set(q.keys()) - allowed_ids}'


if __name__ == '__main__':
    import pytest

    sys.exit(pytest.main([__file__]))


def test_sdk_receives_unique_eligible_metadata_independent_of_comparison():
    import json
    from helpers import signals
    from helpers.pool import PoolEntry

    first = PoolEntry('A', 'chat', 'p', 'm', ctx_length=512, description='  handles diagrams  ')
    second = PoolEntry('B', 'chat', 'q', 'n', vision=True, description='   ')
    third = PoolEntry('C', 'chat', 'r', 'o')
    for entries, enabled, names in [([], True, []), ([first], True, ['A']),
                                    ([third], True, ['C']), ([first, first], True, ['A']),
                                    ([first, second], False, ['A', 'B']),
                                    ([first, second, third], True, ['A', 'B', 'C'])]:
        client = MagicMock(system_one=AsyncMock(side_effect=TimeoutError()))
        asyncio.run(signals.judge('analyze diagrams', [], jev.query, client, 'jev-latest',
                                  pool_entries=entries, fit_enabled=enabled))
        client.system_one.assert_awaited_once()
        payload = client.system_one.await_args.kwargs
        rows = payload['state'].get('available_models', [])
        assert [row['preset'] for row in rows] == names
        if 'A' in names:
            assert rows[0] == dict(preset='A', provider='p', model='m', vision=False,
                                   ctx_length=512, description='handles diagrams')
            assert json.dumps(payload).count('handles diagrams') == 1
        assert all('description' not in row for row in rows if row['preset'] != 'A')
        if enabled and len(names) > 1:
            assert list(payload['questions']['preset_fit']['criteria']) == names
        else:
            assert 'preset_fit' not in payload['questions']


def test_sdk_optional_answers_do_not_invalidate_core_routing_batch():
    from helpers import signals
    from helpers.pool import PoolEntry

    answers = {
        'task_class': {'type': 'choice', 'choice': 'coding', 'confidence': 0.9},
        'complexity': {'score': 1.2}, 'vision_needed': {'noul': 0.1},
        'delegate_worthy': {'noul': 0.5},
    }
    entries = [PoolEntry(name, 'chat', 'p', 'm') for name in ('A', 'B')]
    for enabled in (True, False):
        received = dict(answers)
        if not enabled:
            received['preset_fit'] = {'type': 'choice', 'choice': 'A', 'confidence': 1}
        client = MagicMock(system_one=AsyncMock(return_value=_Response(received)))
        sig = asyncio.run(signals.judge('review', [], jev.query, client, 'jev-latest',
                                        pool_entries=entries, fit_enabled=enabled))
        assert sig is not None and sig.task_class == 'coding'
        assert sig.preset_fit is None and sig.preset_fit_confidence == 0.0


def test_client_loop_identity(monkeypatch):
    monkeypatch.setattr(jev, '_CLIENT_CACHE', {})
    async def acquire():
        client = jev.get_client('loop-test', '', 5)
        assert jev.get_client('loop-test', '', 5) is client
        return client
    with asyncio.Runner() as a, asyncio.Runner() as b:
        left, right = a.run(acquire()), b.run(acquire())
        try:
            assert left is not right
        finally:
            a.run(left.aclose())
            b.run(right.aclose())


def test_sdk_single_http_attempt(monkeypatch):
    import httpx2
    import typesafe_sdk
    calls = []
    def fail(request):
        calls.append(request.method)
        return httpx2.Response(503, json={'error': 'offline'})
    monkeypatch.setattr(jev, '_CLIENT_CACHE', {})
    monkeypatch.setattr(typesafe_sdk, 'AsyncTypeSafeClient', lambda **kw:
        AsyncTypeSafeClient(transport=httpx2.MockTransport(fail), **kw))
    async def exercise():
        client = jev.get_client('transport-test', '', 5)
        try:
            assert await jev.query(client, 'hello', _valid_questions(), 'jev-latest') is None
        finally:
            await client.aclose()
    asyncio.run(exercise())
    assert calls == ['POST']


def test_retire_during_query(monkeypatch):
    import typesafe_sdk
    import pytest
    monkeypatch.setattr(jev, '_CLIENT_CACHE', {})
    monkeypatch.setattr(jev, '_CLIENT_CACHE_MAX', 1)
    closed = []
    started = asyncio.Event()

    class Client:
        def __init__(self, **kwargs):
            self.owner = asyncio.get_running_loop()

        async def system_one(self, **kwargs):
            started.set()
            await asyncio.Future()

        async def aclose(self):
            assert self.owner is asyncio.get_running_loop()
            closed.append(self)

    monkeypatch.setattr(typesafe_sdk, 'AsyncTypeSafeClient', Client)

    async def exercise():
        first = jev.get_client('a', '', 5)
        task = asyncio.create_task(jev.query(first, 'hello', _valid_questions(), 'jev-latest'))
        await asyncio.wait_for(started.wait(), 1)
        second = jev.get_client('b', '', 5)
        await asyncio.sleep(0.01)
        assert not closed
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0.01)
        assert closed == [first]
        await asyncio.to_thread(jev.close_clients)
        jev.close_clients()
        await asyncio.sleep(0.01)
        assert closed == [first, second]
        assert not jev._CLIENT_CACHE

    asyncio.run(exercise())
