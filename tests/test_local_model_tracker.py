# E3: measure actual local inference, never construction.
import asyncio
import sys
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from helpers import call_tracker, local_model_tracker as lmt


@pytest.fixture(autouse=True)
def clean_state():
    lmt.reset_all()
    yield
    lmt.reset_all()


def test_construction_never_warms_local_state():
    assert lmt.get_cold_start_stats('lm_studio', model='m1') == {}
    assert lmt.get_state('lm_studio', model='m1').last_success_ts == 0


def test_model_identity_separates_warm_history():
    start = lmt.record_call_start('lm_studio', model='m1')
    lmt.record_call_outcome('lm_studio', start, True, model='m1')
    assert lmt.get_state('lm_studio', model='m1').last_success_ts > 0
    assert lmt.get_state('lm_studio', model='m2').last_success_ts == 0
    first = lmt.get_cold_start_stats('lm_studio', model='m1')
    assert first['first_observed_use'] is True
    assert first['first_token_ms'] is None
    lmt.record_call_outcome('lm_studio', lmt.record_call_start('lm_studio', model='m1'),
                            True, model='m1')
    assert lmt.get_cold_start_stats('lm_studio', model='m1')['first_observed_use'] is False


def test_factory_vs_stream_delay(monkeypatch):
    from helpers import router
    from helpers.pool import PoolEntry
    clock = [100.0]
    monkeypatch.setattr(call_tracker, '_now', lambda: clock[0])
    for name, build, delay in [('fast', 20, 0.125), ('slow', 0, 12)]:
        entry = PoolEntry('Local', 'chat', 'custom_e3', name, capabilities={'local': True})

        class Model:
            async def stream(self):
                clock[0] += delay
                yield 'first'
                clock[0] += 0.25
                yield 'last'

            async def unified_turn(self):
                return [chunk async for chunk in self.stream()]

        def factory(candidate):
            clock[0] += build
            return Model()

        model, actual, error = router._dispatch([entry], factory, 3, 1)
        assert actual == entry and error is None
        assert not lmt.get_cold_start_stats(entry.provider, name)
        seen = []
        call_tracker.instrument(model, entry.provider, 'Local', lambda *a: seen.append(a),
                                model_name=name, capabilities=entry.capabilities)
        assert asyncio.run(model.unified_turn()) == ['first', 'last']
        stats = lmt.get_cold_start_stats(entry.provider, name)
        assert stats['invocation_count'] == len(seen) == 1
        assert stats['last_invocation_ms'] == (delay + 0.25) * 1000
        assert stats['first_observed_use'] and stats['cold_start_count'] == 0
        assert stats['first_token_ms'] is None


def test_failure_and_cancellation_do_not_warm_or_trip_breaker_state():
    class Model:
        def __init__(self, cancel=False):
            self.cancel = cancel
        async def unified_turn(self, **kwargs):
            if self.cancel:
                await asyncio.Future()
            raise RuntimeError('boom')
    seen = []
    model = Model()
    call_tracker.instrument(model, 'lm_studio', 'Local', lambda *a: seen.append(a),
                            model_name='m1', capabilities={'local': True})
    with pytest.raises(RuntimeError):
        asyncio.run(model.unified_turn())
    state = lmt.get_state('lm_studio', model='m1')
    assert state.last_success_ts == 0
    assert state.consecutive_failures == 1
    assert lmt.get_cold_start_stats('lm_studio', model='m1')['invocation_count'] == 0
    pending = Model(cancel=True)
    call_tracker.instrument(pending, 'lm_studio', 'Local', lambda *a: seen.append(a),
                            model_name='m1', capabilities={'local': True})

    async def cancel():
        task = asyncio.create_task(pending.unified_turn())
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(cancel())
    state = lmt.get_state('lm_studio', model='m1')
    assert state.last_success_ts == 0
    assert state.consecutive_failures == 1
    assert lmt.get_cold_start_stats('lm_studio', model='m1')['invocation_count'] == 0
    assert len(seen) == 1


def test_non_local_instrumentation_leaves_no_local_state():
    class Model:
        async def unified_turn(self, **kwargs):
            return 'ok'
    model = Model()
    call_tracker.instrument(model, 'cloud', 'Remote', lambda *a: None,
                            model_name='m1', capabilities={'local': False})
    assert asyncio.run(model.unified_turn()) == 'ok'
    assert lmt.get_cold_start_stats('cloud', model='m1') == {}
