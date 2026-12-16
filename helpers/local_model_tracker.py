# jev_router local model tracker: track actual local-inference invocations
# and context-window pressure per provider+model identity (E3).
#
# Construction is never evidence: warm history changes only when an
# instrumented call to the provider actually completes. First observed use
# is labelled separately from measured load evidence, and first-token
# timing is unobservable through the unified turn/call surface, so it is
# always reported as None rather than inferred from total latency.
import time
from dataclasses import dataclass
from typing import Dict, Optional


@dataclass
class LocalModelState:
    """Per-provider+model state for local models."""
    provider: str
    model: str = ''
    last_success_ts: float = 0.0
    consecutive_failures: int = 0
    invocation_count: int = 0
    last_invocation_ms: int = 0
    cancelled_calls: int = 0
    # Legacy cold-start aggregates. They only move on measured load
    # evidence, which the unified invocation surface does not provide, so
    # they stay at zero instead of being inferred from total latency.
    cold_start_count: int = 0
    total_cold_start_ms: int = 0
    last_cold_start_ms: int = 0
    # Context window pressure tracking
    context_pressure_events: int = 0
    last_context_pressure_ts: float = 0.0


# Process-local state by design; shared by every routing call in this framework run.
# Keys are provider, or provider+model when a model identity is supplied, so
# warm history never leaks across models served by the same provider.
_LOCAL_STATES: Dict[str, LocalModelState] = {}

# Providers considered "local" (cold-start capable)
LOCAL_PROVIDERS = {'lm_studio'}

# Cold-start threshold retained for compatibility; no longer used to infer
# load evidence from invocation latency.
COLD_START_IDLE_THRESHOLD_SECONDS = 300.0  # 5 minutes

# Context window pressure threshold: fraction of ctx_length used
CONTEXT_PRESSURE_THRESHOLD = 0.85

_now = time.monotonic
_wall = time.time


def _key(provider: str, model: str = '') -> str:
    return f'{provider}\0{model}' if model else str(provider)


def is_local_provider(provider: str, *, capabilities=None) -> bool:
    """True when the provider is a local model provider subject to cold starts."""
    if isinstance(capabilities, dict) and 'local' in capabilities:
        return capabilities['local'] is True
    return provider in LOCAL_PROVIDERS


def get_state(provider: str, model: str = '') -> LocalModelState:
    """Get or create state for a local provider+model identity."""
    key = _key(provider, model)
    if key not in _LOCAL_STATES:
        _LOCAL_STATES[key] = LocalModelState(provider=provider, model=model or '')
    return _LOCAL_STATES[key]


def record_call_start(provider: str, model: str = '', *, capabilities=None) -> float:
    """Mark the start of an actual invocation; returns a monotonic token.

    Called at invocation time only, never at model construction. Creating
    the state here records no warm history: last_success_ts stays untouched
    until a successful outcome is reported.
    """
    if not is_local_provider(provider, capabilities=capabilities):
        return _now()
    get_state(provider, model)
    return _now()


def record_call_outcome(provider: str, call_start_ts: float, ok: bool,
                        error: Optional[str] = None, *, model: str = '',
                        capabilities=None, cancelled: bool = False,
                        finished_at: Optional[float] = None) -> None:
    """Record the outcome of an actual invocation.

    Success updates warm history and the measured invocation duration.
    Failure increments consecutive failures without warming. Cancellation
    is counted separately and neither warms nor counts as a failure.
    """
    if not is_local_provider(provider, capabilities=capabilities):
        return
    state = get_state(provider, model)
    finish = _now() if finished_at is None else finished_at
    try:
        duration_ms = max(0, int((finish - float(call_start_ts)) * 1000))
    except (TypeError, ValueError):
        duration_ms = 0
    if cancelled:
        state.cancelled_calls += 1
        return
    if ok:
        state.invocation_count += 1
        state.last_invocation_ms = duration_ms
        state.last_success_ts = _wall()
        state.consecutive_failures = 0
    else:
        state.consecutive_failures += 1


def get_cold_start_stats(provider: str, model: str = '') -> dict:
    """Invocation/load statistics for one provider+model identity.

    Returns {} when nothing has been observed for that identity. First
    observed use is reported separately from measured load evidence;
    first-token latency is unobservable here and always None.
    """
    state = _LOCAL_STATES.get(_key(provider, model))
    if state is None:
        return {}
    avg_cold_start = 0
    if state.cold_start_count > 0:
        avg_cold_start = state.total_cold_start_ms // state.cold_start_count
    return {
        'provider': provider,
        'model': state.model or model,
        'cold_start_count': state.cold_start_count,
        'avg_cold_start_ms': avg_cold_start,
        'last_cold_start_ms': state.last_cold_start_ms,
        'consecutive_failures': state.consecutive_failures,
        'invocation_count': state.invocation_count,
        'last_invocation_ms': state.last_invocation_ms,
        'first_observed_use': state.invocation_count == 1,
        'first_token_ms': None,
        'measurement_method': 'invocation_only',
        'idle_since_last_success': _wall() - state.last_success_ts if state.last_success_ts else None,
    }


def record_context_pressure(provider: str, ctx_length: int, estimated_tokens: int,
                            *, model: str = '', capabilities=None) -> bool:
    """Record context window pressure for a local provider+model.

    Returns True when pressure exceeds threshold.
    """
    if not is_local_provider(provider, capabilities=capabilities) or ctx_length <= 0:
        return False
    state = get_state(provider, model)
    usage_ratio = estimated_tokens / ctx_length
    if usage_ratio >= CONTEXT_PRESSURE_THRESHOLD:
        state.context_pressure_events += 1
        state.last_context_pressure_ts = _wall()
        return True
    return False


def get_context_pressure_stats(provider: str, model: str = '') -> dict:
    """Pressure statistics; exact identity with model, else provider-wide."""
    if model:
        state = _LOCAL_STATES.get(_key(provider, model))
        if state is None:
            return {}
        return {
            'provider': provider,
            'model': state.model or model,
            'context_pressure_events': state.context_pressure_events,
            'last_context_pressure_ts': state.last_context_pressure_ts,
        }
    states = [s for k, s in _LOCAL_STATES.items()
              if k == provider or k.startswith(str(provider) + '\x00')]
    if not states:
        if not is_local_provider(provider):
            return {}
        return {
            'provider': provider,
            'model': '',
            'context_pressure_events': 0,
            'last_context_pressure_ts': 0.0,
        }
    return {
        'provider': provider,
        'model': '',
        'context_pressure_events': sum(s.context_pressure_events for s in states),
        'last_context_pressure_ts': max(s.last_context_pressure_ts for s in states),
    }


def reset_provider(provider: str, model: Optional[str] = None) -> None:
    """Reset state for a provider (all models) or one provider+model."""
    if model is None:
        for key in [k for k in _LOCAL_STATES
                    if k == provider or k.startswith(str(provider) + '\x00')]:
            del _LOCAL_STATES[key]
    else:
        _LOCAL_STATES.pop(_key(provider, model), None)


def reset_all() -> None:
    """Reset all local model state (testing/admin)."""
    _LOCAL_STATES.clear()
