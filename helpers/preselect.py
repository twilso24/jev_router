"""jev_router preselect: one-shot task-class judgment for new-chat profiles.

Pure logic lives here; the implicit-hook extension at
extensions/python/_functions/initialize/initialize_agent/start/ calls into it.
Spec decision #5B: pre-select the agent profile for NEW chats from a Jev
task-class judgment; explicit user choice always wins; never raises.
"""
import os
import asyncio
import math
from dataclasses import dataclass
from pathlib import Path

DEBUG_LOG = Path(os.environ.get('JEV_ROUTER_DEBUG_LOG') or '/a0/tmp/jev_router_debug.log')

CONFIDENCE_THRESHOLD = 0.5
# Default profile for chats with no task-class match, so every chat gets one.
DEFAULT_PROFILE = 'agent0'
# Only classes that have a real subordinate profile.
TASK_TO_PROFILE = {
    'coding': 'developer',
    'research': 'researcher',
    'security': 'hacker',
    'testing': 'test-engineer',
}


def _dbg(msg: str) -> None:
    """Best-effort debug-log write; never raises."""
    try:
        from datetime import datetime as _dt
        stamp = _dt.now().strftime('%H:%M:%S.%f')[:-3]
        with open(DEBUG_LOG, 'a') as f:
            f.write(stamp + ' [preselect] ' + msg + chr(10))
    except Exception:
        pass


@dataclass(frozen=True)
class PreselectOutcome:
    """A stable, helper-only preselect decision record.

    Reports what the helper *recommends* or why it did nothing. It never
    claims the profile was applied to a context or that a subordinate ran:
    those are T5 observations after the real mutation/execution is seen.
    """
    kind: str = 'preselect'
    outcome: str = ''
    reason_code: str = ''
    previous_profile: str | None = None
    suggested_profile: str | None = None
    confidence: float | None = None
    flags: dict = None
    prerequisites: dict = None

    def as_dict(self) -> dict:
        return {
            'kind': self.kind,
            'outcome': self.outcome,
            'reason_code': self.reason_code,
            'previous_profile': self.previous_profile,
            'suggested_profile': self.suggested_profile,
            'confidence': self.confidence,
            'flags': self.flags,
            'prerequisites': self.prerequisites,
        }


def _flags(cfg: dict) -> dict:
    return {
        'enabled': bool(cfg.get('enabled')),
        'chat_preselect': bool(cfg.get('chat_preselect')),
        'confidence_threshold': CONFIDENCE_THRESHOLD,
    }


def _prereqs(cfg: dict) -> dict:
    return {
        'plugin_enabled': bool(cfg.get('enabled')),
        'chat_preselect': bool(cfg.get('chat_preselect')),
    }


def _confidence_or_none(value) -> float | None:
    """Return a finite confidence float, or None for absent/invalid values."""
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or math.isinf(number):
        return None
    return number


def decide_outcome(task_class: str, confidence, profiles: list, cfg: dict,
                   previous_profile: str | None = None) -> PreselectOutcome:
    """Preselect recommendation/inert decision as a stable record.

    Mirrors `decide` but returns a schema-stable record. `outcome` is one
    of selected/retained/failed; it never claims application or execution.
    """
    previous = previous_profile or None
    conf = _confidence_or_none(confidence)
    flags = _flags(cfg)
    prereqs = _prereqs(cfg)

    if task_class in ('chat', 'other'):
        if DEFAULT_PROFILE in (profiles or []):
            return PreselectOutcome(
                outcome='selected', reason_code='chat_fallback',
                previous_profile=previous, suggested_profile=DEFAULT_PROFILE,
                confidence=conf, flags=flags, prerequisites=prereqs)
        return PreselectOutcome(
            outcome='failed', reason_code='fallback_unavailable',
            previous_profile=previous, suggested_profile=None,
            confidence=conf, flags=flags, prerequisites=prereqs)

    if conf is None:
        if DEFAULT_PROFILE in (profiles or []):
            return PreselectOutcome(
                outcome='selected', reason_code='confidence_unavailable_fallback',
                previous_profile=previous, suggested_profile=DEFAULT_PROFILE,
                confidence=None, flags=flags, prerequisites=prereqs)
        return PreselectOutcome(
            outcome='failed', reason_code='fallback_unavailable',
            previous_profile=previous, suggested_profile=None,
            confidence=None, flags=flags, prerequisites=prereqs)

    if conf < CONFIDENCE_THRESHOLD:
        if DEFAULT_PROFILE in (profiles or []):
            return PreselectOutcome(
                outcome='selected', reason_code='low_confidence_fallback',
                previous_profile=previous, suggested_profile=DEFAULT_PROFILE,
                confidence=conf, flags=flags, prerequisites=prereqs)
        return PreselectOutcome(
            outcome='failed', reason_code='fallback_unavailable',
            previous_profile=previous, suggested_profile=None,
            confidence=conf, flags=flags, prerequisites=prereqs)

    suggested = profile_for(task_class, profiles)
    if suggested is None:
        return PreselectOutcome(
            outcome='failed', reason_code='profile_unavailable',
            previous_profile=previous, suggested_profile=None,
            confidence=conf, flags=flags, prerequisites=prereqs)

    if previous == suggested:
        return PreselectOutcome(
            outcome='retained', reason_code='already_selected',
            previous_profile=previous, suggested_profile=suggested,
            confidence=conf, flags=flags, prerequisites=prereqs)

    return PreselectOutcome(
        outcome='selected', reason_code='task_profile_match',
        previous_profile=previous, suggested_profile=suggested,
        confidence=conf, flags=flags, prerequisites=prereqs)


def outcome_for_request(body: dict, cfg: dict, profiles: list,
                       previous_profile: str | None = None) -> PreselectOutcome | None:
    """Request-level preselect outcome: explicit/manual, existing-chat, disabled.

    Manual explicit selection wins before any gate. Existing chats and
    disabled gates are no-op decisions that never claim application. A
    request that is eligible for a Jev judgment returns ``None`` to signal
    "call run_outcome()" rather than inventing a decision.
    """
    if not isinstance(body, dict):
        return PreselectOutcome(
            outcome='no-op', reason_code='no_request',
            previous_profile=previous_profile or None, suggested_profile=None,
            confidence=None, flags=_flags(cfg), prerequisites=_prereqs(cfg))
    explicit = body.get('agent_profile') or None
    if body.get('context_id'):
        return PreselectOutcome(
            outcome='no-op', reason_code='existing_chat',
            previous_profile=previous_profile or None, suggested_profile=None,
            confidence=None, flags=_flags(cfg), prerequisites=_prereqs(cfg))
    if explicit:
        return PreselectOutcome(
            outcome='selected', reason_code='manual_profile',
            previous_profile=previous_profile or None, suggested_profile=explicit,
            confidence=None, flags=_flags(cfg), prerequisites=_prereqs(cfg))
    if not bool(cfg.get('enabled')):
        return PreselectOutcome(
            outcome='no-op', reason_code='plugin_disabled',
            previous_profile=previous_profile or None, suggested_profile=None,
            confidence=None, flags=_flags(cfg), prerequisites=_prereqs(cfg))
    if not bool(cfg.get('chat_preselect')):
        return PreselectOutcome(
            outcome='no-op', reason_code='chat_preselect_disabled',
            previous_profile=previous_profile or None, suggested_profile=None,
            confidence=None, flags=_flags(cfg), prerequisites=_prereqs(cfg))
    return None


def should_preselect(cfg: dict) -> bool:
    """True when auto pre-selection is enabled for new chats."""
    try:
        return bool(cfg.get('enabled')) and bool(cfg.get('chat_preselect'))
    except Exception:
        return False


def parse_request(input: dict | None) -> tuple[str, str | None]:
    """Return (message, explicit_profile) from an api_message input body.

    Empty message means skip: existing chats and empty bodies are never
    pre-selected. An explicit agent_profile is reported so callers can
    refuse to override user intent.
    """
    if not isinstance(input, dict):
        return '', None
    explicit = input.get('agent_profile') or None
    if input.get('context_id'):
        return '', explicit
    return input.get('message', '') or '', explicit


def profile_for(task_class: str, profiles: list) -> str | None:
    """Map task_class to a profile that actually exists; else None."""
    target = TASK_TO_PROFILE.get(task_class)
    if target and target in (profiles or []):
        return target
    return None


def _fallback(profiles: list, cause: str) -> tuple[str | None, str]:
    """Default profile when no task-class match, if it is available."""
    if DEFAULT_PROFILE in (profiles or []):
        return DEFAULT_PROFILE, f'{cause}; fallback profile={DEFAULT_PROFILE}'
    return None, f'{cause}; default profile {DEFAULT_PROFILE} unavailable'


def decide(task_class: str, confidence: float, profiles: list,
           cfg: dict) -> tuple[str | None, str]:
    """Decide a profile from task class + confidence. Returns (profile, reason)."""
    if task_class in ('chat', 'other'):
        return _fallback(profiles, 'task_class=chat/other')
    if confidence < CONFIDENCE_THRESHOLD:
        return _fallback(profiles, (f'confidence={confidence:.2f} below threshold '
                                    f'{CONFIDENCE_THRESHOLD:.2f}'))
    profile = profile_for(task_class, profiles)
    if profile:
        return profile, (f'task_class={task_class} '
                         f'confidence={confidence:.2f} -> profile={profile}')
    return None, f'task_class={task_class} has no matching subordinate profile'


def _questions() -> dict:
    return {
        'task_class': {
            'type': 'choice',
            'instructions': ('Classify the primary nature of the first user '
                             'message of a new chat.'),
            'criteria': {
                'coding': 'Writing, debugging, refactoring or reviewing code',
                'research': 'Information gathering, analysis, summarizing sources',
                'security': 'Penetration testing, vulnerability analysis',
                'testing': 'Designing or writing tests, verification planning',
                'other': 'Anything else (chat, writing, ops, unclear)',
            },
        },
    }


async def run(message: str, cfg: dict, query_fn, client, model: str,
              profiles: list, budget: float) -> tuple[str | None, str]:
    """One Jev judgment for a new chat. Returns (profile, reason); never raises."""
    try:
        result = await asyncio.wait_for(
            query_fn(client, {'message': message}, _questions(), model),
            timeout=max(float(budget or 0), 0.1))
    except Exception as exc:
        return _fallback(profiles, f'jev query failed ({type(exc).__name__}: {str(exc)[:120]})')
    answers = (result or {}).get('answers') or {}
    tc = answers.get('task_class')
    if not isinstance(tc, dict):
        return _fallback(profiles, 'jev returned malformed task_class')
    choice = tc.get('choice')
    try:
        conf = float(tc.get('confidence') or 0.0)
    except (TypeError, ValueError):
        conf = 0.0
    return decide(choice, conf, profiles, cfg)


async def run_outcome(message: str, cfg: dict, query_fn, client, model: str,
                      profiles: list, budget: float,
                      previous_profile: str | None = None) -> PreselectOutcome:
    """Additive outcome-record variant of `run`.

    Returns a `PreselectOutcome` that distinguishes selected/retained/failed
    and marks query errors/timeouts/malformed responses explicitly. It never
    claims the profile was applied or that a subordinate executed.
    """
    flags = _flags(cfg)
    prereqs = _prereqs(cfg)
    previous = previous_profile or None
    def _fallback_outcome(reason_code: str) -> PreselectOutcome:
        if DEFAULT_PROFILE in (profiles or []):
            return PreselectOutcome(
                outcome='selected', reason_code=reason_code,
                previous_profile=previous, suggested_profile=DEFAULT_PROFILE,
                confidence=None, flags=flags, prerequisites=prereqs)
        return PreselectOutcome(
            outcome='failed', reason_code='fallback_unavailable',
            previous_profile=previous, suggested_profile=None,
            confidence=None, flags=flags, prerequisites=prereqs)

    try:
        timeout = max(float(budget or 0), 0.1)
        result = await asyncio.wait_for(
            query_fn(client, {'message': message}, _questions(), model),
            timeout=timeout)
    except asyncio.TimeoutError:
        return _fallback_outcome('query_timeout')
    except Exception:
        return _fallback_outcome('query_error')
    answers = (result or {}).get('answers') or {}
    tc = answers.get('task_class')
    if not isinstance(tc, dict) or not isinstance(tc.get('choice'), str) \
            or not tc.get('choice').strip():
        return _fallback_outcome('malformed_response')
    choice = tc.get('choice')
    conf = _confidence_or_none(tc.get('confidence'))
    return decide_outcome(choice, conf, profiles, cfg, previous_profile=previous)
