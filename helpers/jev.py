"""Self-contained Jev query helper for jev_router.

Replaces the typesafe_ai dependency. Uses the typesafe_sdk package directly.
"""
import os
import asyncio
import threading
import json
import math
import time

from pathlib import Path

DEBUG_LOG = Path(os.environ.get('JEV_ROUTER_DEBUG_LOG') or '/a0/tmp/jev_router_debug.log')


def _dbg(msg, level: str = 'debug') -> None:
    """Opt-in debug log; checks the gate before building payloads."""
    try:
        from . import router_logging as _rl
        _rl.debug('jev', msg, level, path=DEBUG_LOG)
    except Exception:
        pass


def validate_request(state, questions):
    """Validate the shape of a Jev system_one request."""
    if not isinstance(state, (str, dict, list)):
        raise ValueError("state must be text, an object, or an array.")
    if not isinstance(questions, dict) or not questions:
        raise ValueError("questions must be a nonempty object keyed by question ID.")
    json.dumps({"state": state, "questions": questions}, allow_nan=False)
    for name, question in questions.items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Each question needs a nonempty string ID.")
        if not isinstance(question, dict) or question.get("type") not in {"choice", "noul", "score"}:
            raise ValueError(f"Question {name!r} needs type choice, noul, or score.")
        if set(question) - {"type", "instructions", "criteria"}:
            raise ValueError(f"Question {name!r} accepts only type, instructions, and criteria.")
        instructions = question.get("instructions")
        if not isinstance(instructions, (str, dict, list)) or not instructions:
            raise ValueError(f"Question {name!r} needs instructions as text, an object, or an array.")
        kind, criteria = question["type"], question.get("criteria")
        if kind == "choice" and (not isinstance(criteria, dict) or len(criteria) < 2):
            raise ValueError(f"Choice {name!r} needs at least two named criteria.")
        if kind == "score" and (not isinstance(criteria, list) or len(criteria) < 2):
            raise ValueError(f"Score {name!r} needs at least two ordered criteria.")
        if kind == "noul" and criteria is not None and (
            not isinstance(criteria, dict) or set(criteria) - {"true", "false"}
        ):
            raise ValueError(f"Noul {name!r} criteria may only describe true and false.")
        if isinstance(criteria, dict) and any(not isinstance(k, str) or not k.strip() for k in criteria):
            raise ValueError(f"Question {name!r} has an empty or non-string criterion name.")
        values = criteria.values() if isinstance(criteria, dict) else criteria or []
        if any(not isinstance(v, (str, dict, list)) and not (v is None and kind != "score") for v in values):
            raise ValueError(f"Question {name!r} criteria must be descriptions, not numbers or booleans.")


def resolve_api_key(config, environ=None):
    """Return the TypeSafe API key: config wins, else TYPESAFE_API_KEY env."""
    import os
    env = environ if environ is not None else os.environ
    key = str((config or {}).get('jev_api_key') or '').strip()
    if key:
        return key
    return str(env.get('TYPESAFE_API_KEY') or '').strip()


DEFAULT_MODEL = "jev-latest"


def resolve_model(config):
    """Return the effective judge model ID for a config.

    A valid nonempty string is the configured intent and round-trips with
    only surrounding space trimmed. Absent, blank or wrong-typed values
    resolve to DEFAULT_MODEL as the *effective* ID; the fallback is never
    written back into the config, so intent and resolution stay distinct.
    Never raises.
    """
    try:
        raw = (config or {}).get("model")
    except Exception:
        return DEFAULT_MODEL
    if isinstance(raw, str):
        text = raw.strip()
        if text:
            return text
    return DEFAULT_MODEL


def validate_config(config):
    """Validate jev_router Jev config; returns (model, timeout).

    A blank or omitted model is valid and resolves to DEFAULT_MODEL; a
    non-string type is rejected so a caller still sees the bad save. The
    input config is never mutated.
    """
    api_key = config.get("api_key", "")
    if not isinstance(api_key, str) or not api_key.strip():
        raise ValueError("TypeSafe API key must be a non-empty string.")
    raw_model = config.get("model")
    if raw_model is not None and not isinstance(raw_model, str):
        raise ValueError("Jev model must be a string; leave blank for jev-latest.")
    model = resolve_model(config)
    timeout = config.get("timeout", 30)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or not 1 <= timeout <= 300:
        raise ValueError("TypeSafe timeout must be between 1 and 300 seconds.")
    return model.strip(), timeout


_CLIENT_CACHE: dict = {}
_CLIENT_CACHE_MAX = 8
# Resolved effective model per live client id. Some SDK stand-ins (test
# doubles, fake modules) cannot take attributes, so the capture must not
# depend on setattr succeeding.
_CAPTURED_CLIENT_MODEL: dict = {}


def captured_model(client):
    """Return the resolved effective ID captured for a client, or None."""
    if client is None:
        return None
    captured = getattr(client, '_jev_model', None)
    if isinstance(captured, str) and captured:
        return captured
    return _CAPTURED_CLIENT_MODEL.get(id(client))


def _capture(client, resolved):
    """Record the resolved effective ID for one client, bounded.

    Registry first: attribute stamping is optional because SDK stand-ins may
    reject it. Keeps at most `_CLIENT_CACHE_MAX` extra entries.
    """
    if client is None or not resolved:
        return
    try:
        while len(_CAPTURED_CLIENT_MODEL) >= _CLIENT_CACHE_MAX:
            _CAPTURED_CLIENT_MODEL.pop(next(iter(_CAPTURED_CLIENT_MODEL)))
        _CAPTURED_CLIENT_MODEL[id(client)] = resolved
    except Exception:
        pass
    try:
        client._jev_model = resolved
    except Exception:
        pass


_CLIENT_LOCK = threading.Lock()
_CLIENT_BUSY: dict = {}      # id(client) -> in-flight query count
_CLIENT_RETIRED: set = set() # ids waiting for in-flight work to finish
_CLIENT_OWNER: dict = {}     # id(client) -> event loop that owns it


async def _close(client):
    try:
        await client.aclose()
    except Exception as exc:
        _dbg('client cleanup failed: ' + type(exc).__name__)


def _retire_locked(client) -> None:
    """Caller holds _CLIENT_LOCK. Never run SDK code under that lock."""
    cid = id(client)
    if _CLIENT_BUSY.get(cid):
        _CLIENT_RETIRED.add(cid)
        return
    _CLIENT_RETIRED.discard(cid)
    _CAPTURED_CLIENT_MODEL.pop(cid, None)
    owner = _CLIENT_OWNER.pop(cid, None)
    if owner is not None and not owner.is_closed():
        try:
            owner.call_soon_threadsafe(lambda: owner.create_task(_close(client)))
        except RuntimeError:
            pass  # Loop shut down concurrently.


def _release(client) -> None:
    with _CLIENT_LOCK:
        cid = id(client)
        _CLIENT_BUSY[cid] -= 1
        if not _CLIENT_BUSY[cid]:
            del _CLIENT_BUSY[cid]
            if cid in _CLIENT_RETIRED:
                _retire_locked(client)


def close_clients() -> None:
    """Retire cached clients; outstanding queries release them in finally."""
    with _CLIENT_LOCK:
        for client in _CLIENT_CACHE.values():
            _retire_locked(client)
        _CLIENT_CACHE.clear()


def get_client(api_key, model, timeout):
    """Reuse only within the event loop that owns the HTTP transport."""
    from typesafe_sdk import AsyncTypeSafeClient, RetryPolicy
    try:
        owner = asyncio.get_running_loop()
    except RuntimeError:
        owner = None
    resolved = resolve_model({'model': model})
    key = (str(api_key or ''), resolved, float(timeout or 30), owner)
    with _CLIENT_LOCK:
        if key in _CLIENT_CACHE:
            return _CLIENT_CACHE[key]
        # Only the routing judge may retry within the remaining deadline.
        client = AsyncTypeSafeClient(api_key=key[0], model=resolved, timeout=key[2],
                                     retry=RetryPolicy(max_retries=0))
        _capture(client, resolved)
        while len(_CLIENT_CACHE) >= _CLIENT_CACHE_MAX:
            _retire_locked(_CLIENT_CACHE.pop(next(iter(_CLIENT_CACHE))))
        _CLIENT_OWNER[id(client)] = owner
        _CLIENT_CACHE[key] = client
        return client


async def query(client, state, questions, model, timeout_s=2.0, on_error=None):
    """Run one Jev system_one call while holding the client open."""
    cid = id(client)
    with _CLIENT_LOCK:
        _CLIENT_BUSY[cid] = _CLIENT_BUSY.get(cid, 0) + 1
    try:
        return await _query_inner(client, state, questions, model, on_error)
    finally:
        _release(client)


async def _query_inner(client, state, questions, model, on_error=None):
    """Run one Jev system_one call. Returns result dict or None on any failure.

    Failures are logged with their concrete reason (type + message, no
    secrets). When on_error is provided it receives the same detail string.
    """
    try:
        from msgspec import to_builtins

        validate_request(state, questions)
        start = time.monotonic()
        response = await client.system_one(state=state, questions=questions, model=model)
        # SDK 0.6 responses are msgspec structs; keep JSON-style score keys.
        result = to_builtins(response, str_keys=True)
        answers = result['answers']
        # Only the routing batch allows partial optional evidence. Other
        # callers still require an exact set of answers.
        core = {'task_class', 'complexity', 'vision_needed', 'delegate_worthy'}
        if core.issubset(questions):
            optional = {'preset_fit', 'profile_match'}
            for key in optional - questions.keys():
                answers.pop(key, None)
            missing = questions.keys() - answers.keys() - optional
        else:
            missing = questions.keys() - answers.keys()
        if missing or answers.keys() - questions.keys():
            raise ValueError("TypeSafe returned an incomplete set of answers; do not act on this result.")
        result["elapsed_ms"] = round((time.monotonic() - start) * 1000)
        return result
    except Exception as exc:
        detail = f'{type(exc).__name__}: {exc}'
        _dbg('query failed: ' + detail[:300])
        if on_error is not None:
            try:
                on_error(detail)
            except Exception:
                pass
        return None


def result_cards(result, questions):
    """Format a Jev result into visual card data for the WebUI."""
    cards = []
    for name, answer in result["answers"].items():
        card = {"id": name, "instructions": questions[name]["instructions"], **answer}
        legend = answer.get("legend", {})
        card["distribution"] = [
            {"label": str(label), "probability": probability,
             "description": legend.get(label, legend.get(str(label)))}
            for label, probability in answer.get("probabilities", {}).items()
        ]
        card.pop("probabilities", None)
        card.pop("legend", None)
        cards.append(card)
    return {"model": result["model"], "usage": result["usage"],
            "elapsed_ms": result["elapsed_ms"], "cards": cards}
