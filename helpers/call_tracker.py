# jev_router call tracker: wraps routed chat models to record real API-call
# outcomes (success/failure, duration, error text) and feed the circuit
# breaker with live evidence instead of build-time failures only.
import asyncio
import inspect
import logging
import time


_now = time.monotonic

_MARK = '_jev_tracked'
_CB = '_jev_on_outcome'
_PROVIDER = '_jev_provider'
_PRESET = '_jev_preset'
_FALLBACK = '_jev_fallback'
_COLD_START = '_jev_cold_start'
_COLD_START_MS = '_jev_cold_start_ms'
_CONTEXT_PRESSURE = '_jev_context_pressure'
_CTX_LENGTH = '_jev_ctx_length'
_ESTIMATED_TOKENS = '_jev_estimated_tokens'
_MODEL_NAME = '_jev_model_name'
_CAPABILITIES = '_jev_capabilities'
# framework entry points that reach the provider: the chat turn path uses
# unified_turn, legacy/utility paths use unified_call
_METHODS = ('unified_call', 'unified_turn')


def instrument(model, provider: str, preset: str, on_outcome,
                fallback_from_preset: str | None = None,
                cold_start: bool = False,
                cold_start_ms: int | None = None,
                context_pressure: bool = False,
                ctx_length: int | None = None,
                estimated_tokens: int | None = None,
                model_name: str = '',
                capabilities=None) -> bool:
    """Wrap the model's unified entry points so each call reports an outcome
    tuple (provider, preset, ok, duration_s, error_or_None) via on_outcome.

    Legacy callbacks and pure varargs receive five fields. Extended callbacks
    receive the registered prefix of usage, fallback, cold_start, cold_start_ms,
    context_pressure, ctx_length and estimated_tokens.

    Idempotent per model instance: a second instrument() on the same object
    refreshes attribution/callback and never double-wraps. Wrapping both
    entry points stays safe when one delegates to the other: the in-flight
    guard reports exactly one outcome per outermost call. Never raises; a
    broken on_outcome can never affect the model call itself.
    """
    if model is None:
        return False
    on_outcome = _bind_callback(on_outcome)
    if getattr(model, _MARK, False):
        # already wrapped (e.g. cached model): refresh attribution/callback
        # only, never double-wrap the call itself.
        try:
            setattr(model, _CB, on_outcome)
            setattr(model, _PROVIDER, str(provider or ''))
            setattr(model, _PRESET, str(preset or ''))
            setattr(model, _FALLBACK,
                    str(fallback_from_preset) if fallback_from_preset else None)
            setattr(model, _COLD_START, cold_start)
            setattr(model, _COLD_START_MS, cold_start_ms)
            setattr(model, _CONTEXT_PRESSURE, context_pressure)
            setattr(model, _CTX_LENGTH, ctx_length)
            setattr(model, _ESTIMATED_TOKENS, estimated_tokens)
            setattr(model, _MODEL_NAME, str(model_name or ''))
            setattr(model, _CAPABILITIES, capabilities if isinstance(capabilities, dict) else None)
        except Exception:
            pass
        return False
    try:
        # per-model in-flight set keyed by asyncio Task: same-task delegation
        # (unified_call -> unified_turn) reports once, while concurrent calls
        # on the same (cached) instance each report their own outcome
        inflight: set = set()
        for name in _METHODS:
            _wrap_method(model, name, inflight)
        setattr(model, _CB, on_outcome)
        setattr(model, _PROVIDER, str(provider or ''))
        setattr(model, _PRESET, str(preset or ''))
        setattr(model, _FALLBACK,
                str(fallback_from_preset) if fallback_from_preset else None)
        setattr(model, _COLD_START, cold_start)
        setattr(model, _COLD_START_MS, cold_start_ms)
        setattr(model, _CONTEXT_PRESSURE, context_pressure)
        setattr(model, _CTX_LENGTH, ctx_length)
        setattr(model, _ESTIMATED_TOKENS, estimated_tokens)
        setattr(model, _MODEL_NAME, str(model_name or ''))
        setattr(model, _CAPABILITIES, capabilities if isinstance(capabilities, dict) else None)
        setattr(model, _MARK, True)
        return True
    except Exception:
        return False


def _wrap_method(model, name: str, inflight: set) -> None:
    orig = getattr(model, name, None)
    if not callable(orig):
        return

    async def tracked(*args, **kwargs):
        # an outer tracked method in this task already owns the call (e.g.
        # unified_call delegating to unified_turn): pass through silently
        task = asyncio.current_task()
        # outside a running loop (task is None) the guard cannot correlate
        # entries, so every entry point reports: conservative, never drops
        if task is not None and task in inflight:
            return await orig(*args, **kwargs)
        callback = getattr(model, _CB, None)
        attribution = tuple(getattr(model, attr, default) for attr, default in (
            (_PROVIDER, ''), (_PRESET, ''), (_FALLBACK, None),
            (_COLD_START, False), (_COLD_START_MS, None),
            (_CONTEXT_PRESSURE, False), (_CTX_LENGTH, None), (_ESTIMATED_TOKENS, None),
        ))
        identity = getattr(model, _MODEL_NAME, '')
        caps = getattr(model, _CAPABILITIES, None)
        if task is not None:
            inflight.add(task)
        start = _now()
        try:
            resp = await orig(*args, **kwargs)
        except asyncio.CancelledError:
            _local_outcome(attribution[0], identity, caps, start, _now(), False, True)
            raise
        except Exception as exc:
            end = _now()
            _local_outcome(attribution[0], identity, caps, start, end, False)
            _report(callback, attribution, False, end - start, str(exc), None)
            raise
        finally:
            if task is not None:
                inflight.discard(task)
        end = _now()
        _local_outcome(attribution[0], identity, caps, start, end, True)
        _report(callback, attribution, True, end - start, None, resp)
        return resp

    setattr(model, name, tracked)


def _local_outcome(provider, identity, caps, start, end, ok, cancelled=False):
    if not identity:
        return
    try:
        from . import local_model_tracker
        local_model_tracker.record_call_outcome(
            provider, start, ok, model=identity, capabilities=caps,
            finished_at=end, cancelled=cancelled)
    except Exception:
        pass  # Measurement must not mask the provider outcome.


def _report(cb, attribution: tuple, ok: bool, duration: float,
            error: str | None, resp=None) -> None:
    try:
        if cb is None:
            return
        callback, width = cb
        provider, preset, *metadata = attribution
        args = [provider, preset, ok, duration, error]
        if width > 5:
            usage = {
                'input_tokens': None, 'output_tokens': None,
                'cost_usd': None,
            }
            if ok and resp is not None:
                try:
                    from .telemetry import usage_fields
                    usage = usage_fields(resp)
                except Exception:
                    pass
            args.extend([usage, *metadata])
        callback(*args[:width])
    except Exception:
        pass  # observability must never break the call


def _bind_callback(cb):
    """Choose the positional contract once, without probing by invocation."""
    if cb is None:
        return None
    try:
        sig = inspect.signature(cb)
        slots = [p.name for p in sig.parameters.values()
                 if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
        width = len(slots)
        extra = ['usage', 'fallback', 'cold_start', 'cold_start_ms',
                 'context_pressure', 'ctx_length']
        if width in (9, 10, 11) and slots[5:] != extra[:width - 5]:
            raise ValueError('unknown intermediate fields')
        if width not in (9, 10, 11, 12):
            width = 5
        sig.bind(*([None] * width))
        return cb, width
    except Exception:
        logging.getLogger(__name__).warning('Unsupported Jev outcome callback signature')
        return None


def is_wrapped(model) -> bool:
    return bool(getattr(model, _MARK, False))