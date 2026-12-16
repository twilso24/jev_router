# TDD RED: real API-call tracking feeding breaker + telemetry.
# helpers/call_tracker.py does not exist yet.
# Run: /opt/venv-a0/bin/python tests/test_call_tracker.py
import asyncio
import sys
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from helpers import call_tracker


class _FakeModel:
    def __init__(self, behave='ok'):
        self.behave = behave
        self.calls = 0

    async def unified_call(self, **kwargs):
        self.calls += 1
        if self.behave == 'raise':
            raise RuntimeError('boom')
        return 'resp'


def _run(coro):
    return asyncio.run(coro)


def test_instrument_wraps_once():
    m = _FakeModel()
    assert call_tracker.instrument(m, 'prov', 'Preset', lambda *a: None) is True
    assert call_tracker.instrument(m, 'prov', 'Preset', lambda *a: None) is False
    assert m.calls == 0  # wrap does not call the model


def test_success_records_outcome():
    m = _FakeModel()
    seen = []
    call_tracker.instrument(m, 'prov', 'Preset', lambda *a: seen.append(a))
    resp = _run(m.unified_call(messages=[]))
    assert resp == 'resp'
    assert len(seen) == 1
    provider, preset, ok, dur, err = seen[0]
    assert provider == 'prov' and preset == 'Preset'
    assert ok is True and err is None and dur >= 0


def test_failure_records_and_reraises():
    m = _FakeModel('raise')
    seen = []
    call_tracker.instrument(m, 'prov', 'Preset', lambda *a: seen.append(a))
    try:
        _run(m.unified_call(messages=[]))
        raise AssertionError('should have raised')
    except RuntimeError as exc:
        assert str(exc) == 'boom'
    assert len(seen) == 1
    provider, preset, ok, dur, err = seen[0]
    assert provider == 'prov' and ok is False and 'boom' in err


def test_callback_failure_never_breaks_call():
    m = _FakeModel()

    def bad(*a):
        raise ValueError('cb')

    call_tracker.instrument(m, 'prov', 'Preset', bad)
    assert _run(m.unified_call(messages=[])) == 'resp'
    assert m.calls == 1


def test_instrument_refreshes_callback_on_cached_model():
    # models may be cached; a second instrument() must rebind the outcome
    # callback (and attribution) without double-wrapping the call.
    m = _FakeModel()
    seen1, seen2 = [], []
    assert call_tracker.instrument(m, 'prov', 'Preset', lambda *a: seen1.append(a)) is True
    assert call_tracker.instrument(m, 'prov', 'Preset2', lambda *a: seen2.append(a)) is False
    _run(m.unified_call(messages=[]))
    assert seen1 == []
    assert len(seen2) == 1
    _provider, preset, ok, _dur, _err = seen2[0]
    assert preset == 'Preset2' and ok is True


def _main():
    fns = [(k, v) for k, v in sorted(globals().items())
           if k.startswith('test_') and callable(v)]
    passed = 0
    for name, fn in fns:
        try:
            fn()
            passed += 1
            print(f'PASS {name}')
        except Exception as exc:
            print(f'FAIL {name}: {exc}')
    print(f'--- {passed}/{len(fns)} passed')
    if passed != len(fns):
        raise SystemExit(1)


if __name__ == '__main__':
    _main()



# --- Regression: framework chat turns call unified_turn, not unified_call ---


class _TurnModel:
    def __init__(self, behave='ok'):
        self.behave = behave
        self.turns = 0

    async def unified_turn(self, **kwargs):
        self.turns += 1
        if self.behave == 'raise':
            raise RuntimeError('boom')
        return ('resp', 'reasoning')


class _DelegatingModel:
    # unified_call internally delegating to unified_turn: no double-report
    async def unified_turn(self, **kwargs):
        return 'turn-resp'

    async def unified_call(self, **kwargs):
        return await self.unified_turn(**kwargs)


def test_instrument_wraps_unified_turn():
    m = _TurnModel()
    seen = []
    assert call_tracker.instrument(
        m, 'prov', 'Preset', lambda *a: seen.append(a)) is True
    resp = _run(m.unified_turn(messages=[]))
    assert resp == ('resp', 'reasoning')
    assert len(seen) == 1
    provider, preset, ok, dur, err = seen[0]
    assert provider == 'prov' and preset == 'Preset'
    assert ok is True and err is None and dur >= 0


def test_unified_turn_failure_records_and_reraises():
    m = _TurnModel('raise')
    seen = []
    call_tracker.instrument(
        m, 'prov', 'Preset', lambda *a: seen.append(a))
    try:
        _run(m.unified_turn(messages=[]))
        raise AssertionError('should have raised')
    except RuntimeError as exc:
        assert str(exc) == 'boom'
    assert len(seen) == 1
    provider, preset, ok, dur, err = seen[0]
    assert ok is False and err == 'boom'


def test_instrument_wraps_both_call_and_turn_once():
    class _Both(_FakeModel):
        def __init__(self, behave='ok'):
            super().__init__(behave)
            self.turns = 0

        async def unified_turn(self, **kwargs):
            self.turns += 1
            return 'turn-resp'

    m = _Both()
    seen = []
    assert call_tracker.instrument(
        m, 'prov', 'Preset', lambda *a: seen.append(a)) is True
    # re-instrument on an already-wrapped (cached) model refreshes the
    # callback instead of double-wrapping
    seen2 = []
    assert call_tracker.instrument(
        m, 'prov2', 'Preset2', lambda *a: seen2.append(a)) is False
    _run(m.unified_call(messages=[]))
    _run(m.unified_turn(messages=[]))
    assert m.calls == 1 and m.turns == 1   # methods executed exactly once
    assert seen == []                      # old callback was replaced
    assert len(seen2) == 2                 # one report per framework call
    for report in seen2:
        provider, preset, ok, dur, err = report
        assert provider == 'prov2' and preset == 'Preset2'


def test_internal_delegation_reports_once():
    m = _DelegatingModel()
    seen = []
    call_tracker.instrument(
        m, 'prov', 'Preset', lambda *a: seen.append(a))
    resp = _run(m.unified_call(messages=[]))
    assert resp == 'turn-resp'
    assert len(seen) == 1  # inner unified_turn must not double-report



def test_concurrent_calls_both_report():
    """Concurrent calls on one (cached) instance each report their own
    outcome; only same-task delegation may suppress a report."""
    class _Slow:
        def __init__(self):
            self.turns = 0

        async def unified_turn(self, **kwargs):
            self.turns += 1
            await asyncio.sleep(0.01)
            return ('r', 'reason')

    m = _Slow()
    seen = []
    call_tracker.instrument(m, 'prov', 'P', lambda *a: seen.append(a))

    async def two():
        return await asyncio.gather(
            m.unified_turn(messages=[]), m.unified_turn(messages=[]))

    res = asyncio.run(two())
    assert len(res) == 2
    assert m.turns == 2
    assert len(seen) == 2, (
        'each concurrent call must report exactly one outcome')



def test_is_wrapped_reflects_instrument_state():
    m = _FakeModel()
    assert call_tracker.is_wrapped(m) is False
    call_tracker.instrument(m, 'prov', 'Preset', lambda *a: None)
    assert call_tracker.is_wrapped(m) is True


def test_outcome_prefixes_and_single_binding():
    import inspect
    from unittest.mock import Mock
    fields = 'provider preset ok duration error usage fallback cold_start cold_start_ms context_pressure ctx_length estimated_tokens'.split()
    for width in (9, 10, 11, 12):
        model = _FakeModel()
        cb = Mock()
        cb.__signature__ = inspect.Signature([
            inspect.Parameter(name, inspect.Parameter.POSITIONAL_ONLY)
            for name in fields[:width]])
        call_tracker.instrument(model, 'p', 'q', cb, fallback_from_preset='prior')
        del cb.__signature__  # invocation must use the registered shape
        for _ in range(2):
            assert _run(model.unified_call()) == 'resp'
        assert cb.call_count == 2
        for call in cb.call_args_list:
            assert len(call.args) == width
            assert call.args[6:] == ('prior', False, None, False, None, None)[:width - 6]


def test_callback_internal_typeerror_not_retried():
    seen = []
    def callback(provider, preset, ok, duration, error, usage=None, fallback=None,
                 cold_start=None, cold_start_ms=None):
        seen.append(provider)
        raise TypeError('internal')
    model = _FakeModel()
    call_tracker.instrument(model, 'p', 'q', callback)
    assert _run(model.unified_call()) == 'resp'
    assert seen == ['p']




class _StreamModel:
    def __init__(self, result=None, early_close=False):
        self.closed = False
        self.result = result
        self.early_close = early_close

    async def _transport(self):
        try:
            yield 'first'
            yield self.result
        finally:
            self.closed = True

    async def unified_turn(self, **kwargs):
        stream = self._transport()
        try:
            async for value in stream:
                if self.early_close:
                    await stream.aclose()
                    return self.result
            return self.result
        finally:
            await stream.aclose()


def test_cancellation_and_early_stream_close_lifecycle():
    class Pending:
        async def unified_turn(self, **kwargs):
            await asyncio.Future()

    seen, model = [], Pending()
    call_tracker.instrument(model, 'p', 'q', lambda *args: seen.append(args))

    async def cancel():
        task = asyncio.create_task(model.unified_turn())
        await asyncio.sleep(0)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    _run(cancel())
    assert seen == []
    from types import SimpleNamespace
    partial = SimpleNamespace(usage={})
    stream = _StreamModel(result=partial, early_close=True)
    call_tracker.instrument(stream, 'p', 'q', lambda *args: seen.append(args))
    # Agent Zero returns its accumulated LLMResult after an early transport close.
    assert _run(stream.unified_turn()) is partial
    assert stream.closed and len(seen) == 1
    assert seen[0][2] is True and seen[0][4] is None


def test_stream_usage_and_clock_monotonicity():
    from types import SimpleNamespace
    from unittest.mock import patch
    from helpers.telemetry import usage_fields

    result = SimpleNamespace(usage={
        'prompt_tokens': 11, 'completion_tokens': 7, 'cost': 0.0})
    seen, stream = [], _StreamModel(result=result)
    call_tracker.instrument(stream, 'p', 'q', lambda *args: seen.append(args))
    mono = iter([100.0, 101.5])
    with patch('helpers.call_tracker._now', lambda: next(mono)):
        assert _run(stream.unified_turn()) is result
    assert stream.closed and len(seen) == 1
    assert seen[0][2] is True and seen[0][3] == 1.5
    assert usage_fields(result) == {
        'input_tokens': 11, 'output_tokens': 7, 'cost_usd': 0.0}
