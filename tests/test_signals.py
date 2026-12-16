# Task 3 (TDD): Jev signal batch - RED first.
# helpers/signals.py does not exist yet; expect ImportError.
# Run: /opt/venv-a0/bin/python tests/test_signals.py
import asyncio
import json
import sys
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from helpers import signals


def _ok_result():
    return {'model': 'jev-latest', 'elapsed_ms': 500, 'answers': {
        'task_class': {'type': 'choice', 'choice': 'coding',
                       'confidence': 0.9,
                       'probabilities': {'coding': 0.9, 'other': 0.1}},
        'complexity': {'type': 'score', 'score': 1.5, 'confidence': 0.8,
                       'legend': {'0': 'trivial', '1': 'medium', '2': 'hard'},
                       'probabilities': {'0': 0.1, '1': 0.3, '2': 0.6}},
        'vision_needed': {'type': 'noul', 'noul': 0.05},
        'delegate_worthy': {'type': 'noul', 'noul': 0.8},
    }}


def test_success_parses_into_signals():
    async def fake_query(client, state, questions, model):
        return _ok_result()
    sig = asyncio.run(signals.judge(
        message='refactor this module and add tests',
        attachments=[],
        query_fn=fake_query, client=object(), model='jev-latest'))
    assert sig is not None
    assert sig.task_class == 'coding'
    assert sig.task_class_confidence == 0.9
    assert sig.complexity == 1.5
    assert sig.vision_needed == 0.05
    assert sig.delegate_worthy == 0.8


def test_query_exception_returns_none():
    async def boom(client, state, questions, model):
        raise RuntimeError('jev down')
    sig = asyncio.run(signals.judge(
        message='anything', attachments=[],
        query_fn=boom, client=object(), model='jev-latest'))
    assert sig is None


def test_timeout_returns_none():
    async def slow(client, state, questions, model):
        await asyncio.sleep(10)
        return _ok_result()
    sig = asyncio.run(signals.judge(
        message='anything', attachments=[],
        query_fn=slow, client=object(), model='jev-latest',
        timeout_s=0.05))
    assert sig is None


def test_malformed_answers_return_none():
    async def weird(client, state, questions, model):
        return {'model': 'x', 'answers': {'only_one': {'type': 'noul', 'noul': 0.5}}}
    sig = asyncio.run(signals.judge(
        message='x', attachments=[],
        query_fn=weird, client=object(), model='jev-latest'))
    assert sig is None


def test_build_state_without_pool_omits_snapshot():
    state = signals.build_state('hi', [])
    assert 'available_models' not in state


def test_judge_passes_pool_snapshot_to_query():
    captured = {}

    async def fake_query(client, state, questions, model):
        captured['state'] = state
        return _ok_result()

    from helpers.pool import PoolEntry
    entries = [
        PoolEntry('A', 'chat', 'p', 'm', description='First preset'),
        PoolEntry('B', 'chat', 'p', 'm', description='Second preset'),
    ]
    asyncio.run(signals.judge(
        message='x', attachments=[], query_fn=fake_query,
        client=object(), model='jev-latest', pool_entries=entries))
    assert captured['state']['available_models'][0]['preset'] == 'A'


def _with_dbg_capture():
     """Patch signals._dbg to capture lines; returns (logged, restore)."""
     logged = []
     orig = getattr(signals, '_dbg', None)
     signals._dbg = lambda msg: logged.append(msg() if callable(msg) else msg)

     def restore():
         if orig is not None:
             signals._dbg = orig
         elif hasattr(signals, '_dbg'):
             del signals._dbg

     return logged, restore


def test_timeout_failure_is_logged_with_detail():
     logged, restore = _with_dbg_capture()
     try:
         async def slow(client, state, questions, model):
             await asyncio.sleep(10)
             return _ok_result()
         sig = asyncio.run(signals.judge(
             message='anything', attachments=[], query_fn=slow,
             client=object(), model='jev-latest', timeout_s=0.05))
         assert sig is None
         assert logged, 'timeout failure was not logged'
         line = logged[0]
         assert 'TimeoutError' in line, line
         assert 'timeout_s=0.05' in line, line
         assert 'elapsed_ms=' in line, line
     finally:
         restore()


def test_query_exception_failure_is_logged_with_detail():
     logged, restore = _with_dbg_capture()
     try:
         async def boom(client, state, questions, model):
             raise RuntimeError('jev down')
         sig = asyncio.run(signals.judge(
             message='anything', attachments=[], query_fn=boom,
             client=object(), model='jev-latest'))
         assert sig is None
         assert logged, 'exception failure was not logged'
         line = logged[0]
         assert 'RuntimeError' in line, line
         assert 'jev down' in line, line
         assert 'elapsed_ms=' in line, line
     finally:
         restore()


def test_timeout_retry_recovers_on_second_attempt():
    logged, restore = _with_dbg_capture()
    calls = []
    try:
        async def flaky(client, state, questions, model):
            calls.append(json.dumps((state, questions, model), sort_keys=True))
            if len(calls) == 1:
                await asyncio.sleep(10)
            return _ok_result()
        sig = asyncio.run(signals.judge(
            message='refactor module and add tests', attachments=[],
            query_fn=flaky, client=object(), model='jev-latest',
            timeout_s=0.05))
        assert sig is not None, 'retry did not recover the judgment'
        assert sig.task_class == 'coding', sig
        assert len(calls) == 2, f'expected 2 attempts, got {len(calls)}'
        assert calls[0] == calls[1], 'the retry changed the judgment input'
        assert any('retry' in m.lower() for m in logged), logged
    finally:
        restore()


def test_timeout_retry_exhausted_returns_none():
    logged, restore = _with_dbg_capture()
    calls = []
    try:
        async def always_slow(client, state, questions, model):
            calls.append(1)
            await asyncio.sleep(10)
            return _ok_result()
        sig = asyncio.run(signals.judge(
            message='anything', attachments=[], query_fn=always_slow,
            client=object(), model='jev-latest', timeout_s=0.05))
        assert sig is None
        assert len(calls) == 2, f'expected 2 attempts, got {len(calls)}'
        assert any('attempts=2' in m for m in logged), logged
        assert any('TimeoutError' in m for m in logged), logged
    finally:
        restore()


def test_non_timeout_error_is_not_retried():
    logged, restore = _with_dbg_capture()
    calls = []
    try:
        async def boom(client, state, questions, model):
            calls.append(1)
            raise RuntimeError('jev down')
        sig = asyncio.run(signals.judge(
            message='anything', attachments=[], query_fn=boom,
            client=object(), model='jev-latest', timeout_s=0.05))
        assert sig is None
        assert len(calls) == 1, f'non-timeout error was retried ({len(calls)})'
        assert any('RuntimeError' in m and 'attempts=1' in m for m in logged), logged
    finally:
        restore()




# --- Fit-aware routing & profile-aware judgments (T1) ---


def _entries():
    from helpers.pool import PoolEntry
    return [
        PoolEntry('Fast', 'chat', 'openrouter', 'm1', vision=False,
                  description='Very fast model that is not very smart'),
        PoolEntry('Story', 'chat', 'a0_venice', 'aion', vision=True,
                  description='Local model best for private inference'),
    ]


def _fit_result(fit='Story', conf=0.8, profile=0.9):
    r = _ok_result()
    r['answers']['preset_fit'] = {
        'type': 'choice', 'choice': fit, 'confidence': conf,
        'probabilities': {fit: conf}}
    r['answers']['profile_match'] = {'type': 'noul', 'noul': profile}
    return r


def test_build_questions_default_returns_core_four():
    q = signals.build_questions()
    assert set(q) == {'task_class', 'complexity', 'vision_needed',
                      'delegate_worthy'}


def test_build_questions_pool_adds_preset_fit_choice():
    q = signals.build_questions(pool_entries=_entries())
    fit = q.get('preset_fit')
    assert fit and fit['type'] == 'choice'
    assert set(fit['criteria']) == {'Fast', 'Story'}
    # NEW contract: criteria = plain-text description ONLY, verbatim.
    # Equality already pins the full text, so technical facts cannot leak.
    # (Substring checks are deliberately avoided: descriptions may contain
    # words like 'model' or 'vision' naturally.)
    assert fit['criteria']['Fast'] == 'Very fast model that is not very smart'
    assert fit['criteria']['Story'] == 'Local model best for private inference'


def test_build_questions_single_preset_skips_fit():
    from helpers.pool import PoolEntry
    q = signals.build_questions(pool_entries=[PoolEntry('Only', 'chat', 'p', 'm')])
    assert 'preset_fit' not in q


def test_build_questions_profile_adds_profile_match():
    q = signals.build_questions(agent_profile='developer')
    pm = q.get('profile_match')
    assert pm and pm['type'] == 'noul'
    assert 'developer' in pm['instructions']


def test_build_questions_no_profile_skips_profile_match():
    assert 'profile_match' not in signals.build_questions()


def test_build_state_carries_profile():
    state = signals.build_state('hi', [], agent_profile='hacker')
    assert state['agent_profile'] == 'hacker'
    assert signals.build_state('hi', [])['agent_profile'] == ''


def test_signals_new_fields_default_off():
    s = signals.Signals(task_class='chat', task_class_confidence=1.0,
                        complexity=0.0, vision_needed=0.0, delegate_worthy=0.0)
    assert s.preset_fit is None
    assert s.preset_fit_confidence == 0.0
    assert s.profile_match is None


def test_parse_tolerates_missing_fit_answers():
    s = signals._parse(_ok_result())
    assert s is not None
    assert s.preset_fit is None
    assert s.preset_fit_confidence == 0.0
    assert s.profile_match is None


def test_parse_reads_valid_fit_and_profile():
    s = signals._parse(_fit_result(fit='Default'),
                       fit_options=['Fast', 'Default'])
    assert s is not None
    assert (s.task_class, s.preset_fit) == ('coding', 'Default')
    assert s.task_class_confidence == 0.9
    assert s.task_class_confidence == 0.9
    assert s.preset_fit_confidence == 0.8
    assert s.profile_match == 0.9


def test_parse_rejects_fit_outside_options():
    s = signals._parse(_fit_result(fit='Ghost'), fit_options=['Fast', 'Story'])
    assert s is not None
    assert s.task_class == 'coding'
    assert s.preset_fit is None
    assert s.preset_fit_confidence == 0.0


def test_parse_fit_confidence_defaults_to_zero():
    r = _fit_result()
    del r['answers']['preset_fit']['confidence']
    s = signals._parse(r, fit_options=['Story'])
    assert s.preset_fit == 'Story'
    assert s.preset_fit_confidence == 0.0


def test_judge_carries_profile_and_fit_into_query():
    captured = {}

    async def fake_query(client, state, questions, model):
        captured['state'] = state
        captured['questions'] = questions
        return _fit_result()

    s = asyncio.run(signals.judge(
        message='write an epic', attachments=[], query_fn=fake_query,
        client=object(), model='jev-latest', agent_profile='developer',
        pool_entries=_entries()))
    assert captured['state']['agent_profile'] == 'developer'
    assert 'preset_fit' in captured['questions']
    assert 'profile_match' in captured['questions']
    assert s.preset_fit == 'Story'
    assert s.profile_match == 0.9


def test_judge_without_profile_or_pool_asks_core_only():
    captured = {}

    async def fake_query(client, state, questions, model):
        captured['questions'] = questions
        return _ok_result()

    asyncio.run(signals.judge(
        message='hi', attachments=[], query_fn=fake_query,
        client=object(), model='jev-latest'))
    assert 'profile_match' not in captured['questions']
    assert 'preset_fit' not in captured['questions']


def test_judge_drops_invalid_fit_choice():
    async def fake_query(client, state, questions, model):
        return _fit_result(fit='Ghost')

    s = asyncio.run(signals.judge(
        message='x', attachments=[], query_fn=fake_query,
        client=object(), model='jev-latest', pool_entries=_entries()))
    assert s.preset_fit is None
    assert s.preset_fit_confidence == 0.0


# --- Audit round 2: task_class must be one of the offered options ---


def test_parse_out_of_options_task_class_falls_back_to_chat():
    res = {'answers': {
        'task_class': {'type': 'choice', 'choice': 'drop table users',
                       'confidence': 0.9},
        'complexity': {'score': 1.2},
        'vision_needed': {'noul': 0.1},
        'delegate_worthy': {'noul': 0.5}}}
    sig = signals._parse(res)
    assert sig is not None, 'a bogus class must not kill the judgment'
    assert sig.task_class == 'chat'


# --- T9: minimal request and strict answer path ---


def test_build_state_undescribed_single_keeps_technical_metadata():
    """A missing description does not erase technical facts."""
    from helpers.pool import PoolEntry
    entries = [PoolEntry('Fast', 'chat', 'openrouter', 'm1', vision=False)]
    state = signals.build_state('refactor module', [], pool_entries=entries)
    assert state['available_models'] == [dict(preset='Fast', provider='openrouter',
                                              model='m1', vision=False, ctx_length=None)]
    assert state['message'] == 'refactor module'
    assert state['attachments'] == []
    assert state['agent_profile'] == ''


def test_build_state_includes_available_models_for_described_pair():
    """Preserve descriptions for both models."""
    from helpers.pool import PoolEntry
    entries = [
        PoolEntry('Fast', 'chat', 'openrouter', 'm1', vision=False, description='Quick work'),
        PoolEntry('Story', 'chat', 'a0_venice', 'aion', vision=True, description='Deep work'),
    ]
    state = signals.build_state('refactor module', [], pool_entries=entries)
    assert 'available_models' in state
    assert len(state['available_models']) == 2
    assert state['available_models'][0]['preset'] == 'Fast'
    assert state['available_models'][0]['description'] == 'Quick work'


def test_build_state_preserves_attachment_presence():
    """Minimal request retains attachment presence indicator."""
    state = signals.build_state('look at this', ['image1.png'])
    assert state['attachments'] == ['image1.png']


def test_build_questions_only_supported_builtins():
    """Only supported built-in questions are included."""
    q = signals.build_questions()
    supported = {'task_class', 'complexity', 'vision_needed', 'delegate_worthy'}
    assert set(q) == supported, 'only core four questions by default'


def test_build_questions_preset_fit_only_with_two_plus_presets():
    """preset_fit only added when 2+ presets available."""
    from helpers.pool import PoolEntry
    # Single preset - no preset_fit
    q = signals.build_questions(pool_entries=[PoolEntry('Only', 'chat', 'p', 'm')])
    assert 'preset_fit' not in q
    # Two presets - preset_fit included
    q = signals.build_questions(pool_entries=[
        PoolEntry('A', 'chat', 'p', 'm'),
        PoolEntry('B', 'chat', 'p', 'm'),
    ])
    assert 'preset_fit' in q
    assert q['preset_fit']['type'] == 'choice'


def test_build_questions_profile_match_only_with_active_profile():
    """profile_match only added when active profile supplied."""
    q = signals.build_questions()
    assert 'profile_match' not in q
    q = signals.build_questions(agent_profile='developer')
    assert 'profile_match' in q
    assert q['profile_match']['type'] == 'noul'
    assert 'developer' in q['profile_match']['instructions']


def test_parse_fail_closed_on_missing_required_answers():
    """Missing required answers (task_class, complexity, vision_needed, delegate_worthy) fail closed."""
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


def test_parse_optional_answers_remain_absent_when_missing():
    """Missing optional answers (preset_fit, profile_match) remain absent, don't fail."""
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


def test_parse_out_of_range_values_invalid():
    """Out-of-range/non-finite values are invalid and fail closed."""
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


def test_parse_preset_fit_confidence_out_of_range():
    """preset_fit confidence out of range falls back to 0.0, doesn't fail batch."""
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
    assert sig.preset_fit_confidence == 0.0  # clamped to 0.0 for out of range


def test_parse_profile_match_out_of_range():
    """profile_match out of range becomes None, doesn't fail batch."""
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
    """No arbitrary custom observables are added to questions."""
    from helpers.pool import PoolEntry
    entries = [
        PoolEntry('A', 'chat', 'p', 'm', description='desc'),
        PoolEntry('B', 'chat', 'p', 'm', description='desc'),
    ]
    q = signals.build_questions(pool_entries=entries, agent_profile='developer')
    # Only allowed question types
    for name, question in q.items():
        assert question['type'] in ('choice', 'noul', 'score'), f'unexpected type: {question["type"]}'
        assert set(question.keys()).issubset({'type', 'instructions', 'criteria'}), f'extra keys: {set(question.keys())}'
    # No custom question IDs
    allowed_ids = {'task_class', 'complexity', 'vision_needed', 'delegate_worthy', 'preset_fit', 'profile_match'}
    assert set(q.keys()).issubset(allowed_ids), f'unexpected question IDs: {set(q.keys()) - allowed_ids}'


if __name__ == '__main__':
    import pytest
    sys.exit(pytest.main([__file__]))


def test_bad_fit_does_not_change_task_or_profile():
    for choice in (None, [], 1, '', 'Unknown'):
        result = _fit_result()
        result['answers']['preset_fit']['choice'] = choice
        sig = signals._parse(result, fit_options=['Fast', 'Story'])
        assert (sig.task_class, sig.task_class_confidence) == ('coding', 0.9)
        assert (sig.preset_fit, sig.preset_fit_confidence) == (None, 0.0)
        assert sig.profile_match == 0.9


def test_invalid_confidence_isolated_by_field():
    for value in (float('nan'), float('inf'), True, 10**400):
        result = _fit_result(conf=value)
        sig = signals._parse(result, fit_options=['Fast', 'Story'])
        assert (sig.task_class, sig.task_class_confidence) == ('coding', 0.9)
        assert (sig.preset_fit, sig.preset_fit_confidence) == ('Story', 0.0)
        result['answers']['task_class']['confidence'] = value
        assert signals._parse(result) is None


def test_judge_rejects_unsolicited_fit_for_empty_single_and_duplicate_pool():
    async def answer(client, state, questions, model):
        assert 'preset_fit' not in questions
        return _fit_result()

    story = _entries()[1]
    for pool in ([], [story], [story, story]):
        sig = asyncio.run(signals.judge('inspect module', [], answer, object(),
                                        'jev-latest', pool_entries=pool))
        assert (sig.task_class, sig.preset_fit, sig.preset_fit_confidence) == ('coding', None, 0.0)


def test_remaining_budget_caps_retry(monkeypatch):
    from types import SimpleNamespace
    elapsed = [350]
    waits = []

    async def expire(coro, timeout):
        coro.close()
        waits.append(round(timeout * 1000))
        elapsed[0] += waits[-1]
        raise TimeoutError

    async def query(*args):
        pass

    monkeypatch.setattr(signals, 'time', SimpleNamespace(monotonic=lambda: elapsed[0] / 1000))
    monkeypatch.setattr(signals, 'asyncio', SimpleNamespace(wait_for=expire, TimeoutError=TimeoutError))
    assert asyncio.run(signals.judge('review module', [], query, None, 'm',
                                     timeout_s=.5, deadline=.5, retries=4)) is None
    assert waits == [150]


def test_anonymous_fifo(monkeypatch):
    from types import SimpleNamespace as NS
    monkeypatch.setattr(signals, 'time', NS(monotonic=lambda: 10))
    ctx = NS(log=NS(logs=[]))
    for end in (11, 12):
        signals.stage_anonymous(ctx, end)
        ctx.log.logs.append(NS(type='user', content='same'))
    assert signals.classification_deadline({}, ctx, 'one') == 11
    assert signals.classification_deadline({}, ctx, 'one') == 11
    assert signals.classification_deadline({}, ctx, 'two') == 12


def test_anonymous_abandoned(monkeypatch):
    from types import SimpleNamespace as NS
    now = [10]
    monkeypatch.setattr(signals, 'time', NS(monotonic=lambda: now[0]))
    ctx = NS(log=NS(logs=[]))
    signals.stage_anonymous(ctx, 11)
    now[0] = 12
    assert signals.stage_anonymous(ctx, 13) == 13
    ctx.log.logs.append(NS(type='user'))
    now[0] = 14
    assert signals.classification_deadline({}, ctx, 'late') == 13


def test_anonymous_overflow(monkeypatch):
    from types import SimpleNamespace as NS
    monkeypatch.setattr(signals, 'time', NS(monotonic=lambda: 10))
    ctx = NS(log=NS(logs=[]))
    for i in range(10):
        signals.stage_anonymous(ctx, 11 + i / 10)
        ctx.log.logs.append(NS(type='user'))
    assert [signals.classification_deadline({}, ctx, str(i)) for i in range(10)] == [15, 15] + [11 + i / 10 for i in range(2, 10)]


def test_anonymous_explicit_isolation(monkeypatch):
    from types import SimpleNamespace as NS
    monkeypatch.setattr(signals, 'time', NS(monotonic=lambda: 10))
    ctx = NS(log=NS(logs=[]))
    signals.stage_anonymous(ctx, 11)
    ctx.log.logs.append(NS(type='user'))
    assert signals.profile_budget({'jev_timeout_s': 5}, ctx, ('message_id', 'explicit')) == 5
    assert signals.classification_deadline({}, ctx, 'generated') == 11


def test_concurrent_delivery_judgments():
    async def run():
        calls = []
        owner, client = object(), object()

        async def query(c, state, questions, model):
            calls.append(c)
            await asyncio.sleep(0)
            return _ok_result()

        def ask(mid='one', ctx=owner, c=client):
            return signals.judge('review this', [], query, c, 'm',
                                 delivery_id=mid, classification_context=ctx)

        first, second = await asyncio.gather(ask(), ask())
        assert len(calls) == 1
        assert first.task_class == second.task_class == 'coding'
        assert first is not second
        await asyncio.gather(ask(), ask('two'), ask(ctx=object()), ask(c=object()))
        assert len(calls) == 5

    asyncio.run(run())


def test_delivery_owner_cancel_and_failure():
    async def run():
        ctx, client = object(), object()
        started, gate = asyncio.Event(), asyncio.Event()
        calls = []

        async def query(*args):
            calls.append(1)
            if len(calls) == 1:
                started.set()
                await gate.wait()
                return _ok_result()
            if len(calls) == 2:
                raise ValueError('offline')
            return _ok_result()

        def ask():
            return signals.judge('review', [], query, client, 'm', delivery_id='owner',
                                 classification_context=ctx)

        owner = asyncio.create_task(ask())
        await started.wait()
        waiter = asyncio.create_task(ask())
        await asyncio.sleep(0.01)
        owner.cancel()
        gate.set()
        cancelled, result = await asyncio.gather(owner, waiter, return_exceptions=True)
        assert isinstance(cancelled, asyncio.CancelledError)
        assert result is not None and result.task_class == 'coding'
        assert len(calls) == 1 and not signals._inflight
        assert await ask() is None
        assert len(calls) == 2 and not signals._inflight
        assert (await ask()).task_class == 'coding'
        assert len(calls) == 3

    asyncio.run(run())


def test_successful_field_reuse_and_changed_alternatives():
    async def run():
        from helpers.pool import PoolEntry
        ctx, client = object(), object()
        calls = []

        async def query(c, state, questions, model):
            calls.append((state, questions))
            source = _fit_result()['answers']
            return {'answers': {k: source[k] for k in questions if k in source}}

        pool = [PoolEntry('Fast', 'chat', 'p', 'm', description='fast'),
                PoolEntry('Story', 'chat', 'p', 'm2', description='writing')]
        first = await signals.judge('review this', [], query, client, 'm',
                                    pool_entries=pool, delivery_id='d1',
                                    classification_context=ctx, credential='cred')
        assert first.preset_fit == 'Story' and len(calls) == 1
        again = await signals.judge('review this', [], query, client, 'm',
                                    pool_entries=pool, delivery_id='d1',
                                    classification_context=ctx, credential='cred')
        assert again.preset_fit == 'Story' and len(calls) == 1
        changed = [PoolEntry('Fast', 'chat', 'p', 'm', description='fast'),
                   PoolEntry('Story', 'chat', 'p', 'm2', description='deep reasoning')]
        third = await signals.judge('review this', [], query, client, 'm',
                                    pool_entries=changed, delivery_id='d1',
                                    classification_context=ctx, credential='cred')
        assert third.task_class == 'coding' and len(calls) == 2
        assert set(calls[-1][1]) == {'preset_fit'}
        signals.clear_delivery(ctx, 'd1')
        await signals.judge('review this', [], query, client, 'm',
                            pool_entries=pool, delivery_id='d1',
                            classification_context=ctx, credential='cred')
        assert len(calls) == 3 and 'task_class' in calls[-1][1]

    asyncio.run(run())


def test_field_reuse_isolates_owner_delivery_and_credential():
    async def run():
        calls = []

        async def query(c, state, questions, model):
            calls.append(1)
            return _ok_result()

        async def ask(ctx, delivery, credential):
            return await signals.judge('review', [], query, object(), 'm',
                                       delivery_id=delivery, classification_context=ctx,
                                       credential=credential)

        ctx = object()
        assert (await ask(ctx, 'one', 'a')).task_class == 'coding'
        assert (await ask(ctx, 'one', 'a')).task_class == 'coding'
        assert len(calls) == 1
        await ask(ctx, 'two', 'a')
        await ask(object(), 'one', 'a')
        await ask(ctx, 'one', 'b')
        assert len(calls) == 4

    asyncio.run(run())


def test_out_of_criteria_choice_is_not_cached():
    async def run():
        calls = []

        async def query(c, state, questions, model):
            calls.append(dict(questions))
            result = _ok_result()
            if len(calls) == 1:
                result['answers']['task_class']['choice'] = 'not-an-option'
            return result

        ctx = object()
        first = await signals.judge('review', [], query, object(), 'm',
                                    delivery_id='bad-choice', classification_context=ctx,
                                    credential='cred')
        assert first is not None and first.task_class == 'chat' and len(calls) == 1
        second = await signals.judge('review', [], query, object(), 'm',
                                     delivery_id='bad-choice', classification_context=ctx,
                                     credential='cred')
        assert second is not None and second.task_class == 'coding'
        assert len(calls) == 2 and 'task_class' in calls[-1]

    asyncio.run(run())
