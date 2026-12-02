"""jev_router dynamic_switch: mid-chat main-profile switching policy.

Pure logic lives here; the extension at
extensions/python/user_message_ui/_20_jev_dynamic_switch.py calls into it.

Policy (user-approved): evaluate every user message, switch only the main
chat profile, manual profile choice always wins, and switching is
conservative - confidence threshold, consecutive matching judgments, and a
same-profile cooldown. Never raises; any failure keeps the current profile.
"""
import math
from dataclasses import dataclass

DEFAULT_THRESHOLD = 0.7
DEFAULT_CONSECUTIVE = 2
DEFAULT_COOLDOWN_SECONDS = 30.0

# Only classes that have a real subordinate profile (mirrors preselect).
TASK_TO_PROFILE = {
    'coding': 'developer',
    'research': 'researcher',
    'security': 'hacker',
    'testing': 'test-engineer',
}


def _finite(value, fallback: float) -> float:
    """Coerce to a finite float; any malformed/NaN/inf value falls back."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return fallback
    if math.isnan(number) or math.isinf(number):
        return fallback
    return number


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


def should_dynamic_switch(cfg: dict) -> bool:
    """True when automatic dynamic switching is enabled and configured.

    A missing threshold defers to decide()'s default; an explicitly
    malformed threshold keeps the feature safely off.
    """
    try:
        if not (bool(cfg.get('enabled'))
                and bool(cfg.get('dynamic_switch_enabled'))
                and str(cfg.get('delegation_mode') or '').lower() == 'auto'):
            return False
        if cfg.get('dynamic_switch_threshold') is not None:
            float(cfg.get('dynamic_switch_threshold'))
        return True
    except (TypeError, ValueError):
        return False


def profile_for(task_class: str, profiles: list) -> str | None:
    """Map task_class to a profile that actually exists; else None."""
    target = TASK_TO_PROFILE.get(task_class)
    if target and target in (profiles or []):
        return target
    return None


def decide(task_class: str, confidence: float, profiles: list,
           cfg: dict) -> tuple[str | None, str]:
    """Decide a candidate profile from task class + confidence."""
    threshold = _finite(cfg.get('dynamic_switch_threshold', DEFAULT_THRESHOLD),
                        DEFAULT_THRESHOLD)
    conf = _finite(confidence, 0.0)
    if conf < threshold:
        return None, (f'confidence={conf:.2f} below dynamic threshold '
                      f'{threshold:.2f}')
    if task_class in ('chat', 'other'):
        return None, f'task_class={task_class}; no profile switch'
    profile = profile_for(task_class, profiles)
    if profile:
        return profile, (f'task_class={task_class} '
                         f'confidence={conf:.2f} -> profile={profile}')
    return None, f'task_class={task_class} has no matching profile'


@dataclass(frozen=True)
class DynamicSwitchOutcome:
    """Stable, helper-only dynamic-switch decision record.

    Reports what the policy *recommends* (suggested) or why the current
    profile is *retained*. It never claims the profile was switched or
    applied: those are T5 observations after the real context mutation is
    seen. `next_state` is the caller-owned state that *would* result from
    recording this judgment; it is not an application record.
    """
    kind: str = 'dynamic_switch'
    outcome: str = ''
    reason_code: str = ''
    previous_profile: str | None = None
    suggested_profile: str | None = None
    confidence: float | None = None
    flags: dict = None
    prerequisites: dict = None
    streak: int = 0
    cooldown_blocked: bool = False
    next_state: dict = None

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
            'streak': self.streak,
            'cooldown_blocked': self.cooldown_blocked,
        }


def new_state() -> dict:
    """Fresh per-chat switching state (stored in context data)."""
    return {
        'streak': 0,
        'task_class': None,
        'profile': None,
        'last_switch_time': 0.0,
        'last_switch_profile': None,
    }


def record_match(state: dict, task_class: str, profile: str | None,
                 confidence: float) -> dict:
    """Record one Jev judgment into the state and return it.

    Same task class extends the streak; any new class (first observation or
    change) starts a fresh run at 1, so two consecutive judgments of a new
    class complete the approved policy before any switch.
    """
    prev = state.get('task_class')
    if prev == task_class:
        state['streak'] = int(state.get('streak') or 0) + 1
    else:
        state['streak'] = 1
    state['task_class'] = task_class
    state['profile'] = profile
    return state


def should_switch(state: dict, task_class: str, profile: str | None,
                  confidence: float, now: float | None = None,
                  cooldown_seconds: float = DEFAULT_COOLDOWN_SECONDS,
                  consecutive: int = DEFAULT_CONSECUTIVE) -> bool:
    """Whether this judgment completes the policy and may switch.

    The judgment calling this function is the newest observation; it counts
    toward the streak. `consecutive` is configurable via the
    dynamic_switch_consecutive tunable. The same-profile cooldown applies
    only when the target equals the profile we last switched to; a different
    target bypasses it.
    """
    if not profile:
        return False
    if state.get('task_class') != task_class:
        return False
    need = max(1, int(_finite(consecutive, DEFAULT_CONSECUTIVE)))
    streak = int(state.get('streak') or 0) + 1
    if streak < need:
        return False
    if (now is not None
            and state.get('last_switch_profile') == profile
            and (float(now) - float(state.get('last_switch_time') or 0.0))
            < float(_finite(cooldown_seconds, DEFAULT_COOLDOWN_SECONDS))):
        return False
    return True


def evaluate_state(state: dict, task_class: str, profile: str | None,
                   confidence, cfg: dict, *, current_profile: str | None = None,
                   previous_profile: str | None = None,
                   profiles: list | None = None,
                   now: float | None = None) -> DynamicSwitchOutcome:
    """Recommend-or-retain decision as a stable record (T4 contract).

    Mirrors the consumer's `decide` -> `should_switch` + `record_match`
    sequence without mutating caller state, and returns the next-state dict
    that recording this judgment would produce. It never claims the profile
    was switched or applied; `suggested` is only a recommendation.
    """
    flags = {
        'dynamic_switch_enabled': bool(cfg.get('dynamic_switch_enabled')),
        'delegation_mode': str(cfg.get('delegation_mode') or '').lower(),
        'threshold': _finite(cfg.get('dynamic_switch_threshold', DEFAULT_THRESHOLD),
                             DEFAULT_THRESHOLD),
        'consecutive': max(1, int(_finite(
            cfg.get('dynamic_switch_consecutive', DEFAULT_CONSECUTIVE),
            DEFAULT_CONSECUTIVE))),
        'cooldown_seconds': _finite(
            cfg.get('dynamic_switch_cooldown_seconds', DEFAULT_COOLDOWN_SECONDS),
            DEFAULT_COOLDOWN_SECONDS),
        'threshold_met': False,
    }
    prereqs = {
        'plugin_enabled': bool(cfg.get('enabled')),
        'dynamic_switch_enabled': bool(cfg.get('dynamic_switch_enabled')),
        'delegation_auto': str(cfg.get('delegation_mode') or '').lower() == 'auto',
        'profile_available': None,
    }
    previous = previous_profile or None
    if previous is None:
        previous = current_profile or None

    if not prereqs['plugin_enabled']:
        return DynamicSwitchOutcome(outcome='no-op', reason_code='plugin_disabled',
                                   previous_profile=previous, suggested_profile=None,
                                   confidence=None, flags=flags, prerequisites=prereqs,
                                   next_state=dict(state or {}))
    if not prereqs['dynamic_switch_enabled']:
        return DynamicSwitchOutcome(outcome='no-op',
                                   reason_code='dynamic_switch_disabled',
                                   previous_profile=previous, suggested_profile=None,
                                   confidence=None, flags=flags, prerequisites=prereqs,
                                   next_state=dict(state or {}))
    if not prereqs['delegation_auto']:
        return DynamicSwitchOutcome(outcome='no-op',
                                   reason_code='delegation_not_auto',
                                   previous_profile=previous, suggested_profile=None,
                                   confidence=None, flags=flags, prerequisites=prereqs,
                                   next_state=dict(state or {}))

    target = profile or ''
    conf = _confidence_or_none(confidence)
    state = state or {}
    if not isinstance(state, dict):
        return DynamicSwitchOutcome(outcome='failed', reason_code='state_inconsistent',
                                   previous_profile=previous, suggested_profile=None,
                                   confidence=None, flags=flags, prerequisites=prereqs,
                                   streak=0, cooldown_blocked=False,
                                   next_state=new_state())
    stored_class = state.get('task_class')
    stored_streak = state.get('streak')
    if stored_class is None:
        # A fresh state has no prior class and zero streak; anything else with
        # no prior class is internally inconsistent (cannot be produced by the
        # public API) and must fail rather than guess.
        if stored_streak not in (None, 0):
            return DynamicSwitchOutcome(outcome='failed', reason_code='state_inconsistent',
                                       previous_profile=previous, suggested_profile=None,
                                       confidence=None, flags=flags, prerequisites=prereqs,
                                       streak=int(stored_streak or 0), cooldown_blocked=False,
                                       next_state=dict(state))
    elif not isinstance(stored_class, str):
        return DynamicSwitchOutcome(outcome='failed', reason_code='state_inconsistent',
                                   previous_profile=previous, suggested_profile=None,
                                   confidence=None, flags=flags, prerequisites=prereqs,
                                   streak=int(stored_streak or 0), cooldown_blocked=False,
                                   next_state=dict(state))
    # A nonqualifying judgment breaks only the pending streak, not cooldown.
    reset_state = {**state, 'streak': 0}
    if conf is None:
        flags['threshold_met'] = False
        return DynamicSwitchOutcome(outcome='retained',
                                   reason_code='confidence_unavailable',
                                   previous_profile=previous,
                                   suggested_profile=target or None,
                                   confidence=None, flags=flags, prerequisites=prereqs,
                                   streak=0,
                                   cooldown_blocked=False,
                                   next_state=reset_state)
    threshold = flags['threshold']
    if conf < threshold:
        flags['threshold_met'] = False
        return DynamicSwitchOutcome(outcome='retained',
                                   reason_code='confidence_below_threshold',
                                   previous_profile=previous,
                                   suggested_profile=target or None,
                                   confidence=conf, flags=flags, prerequisites=prereqs,
                                   streak=0,
                                   cooldown_blocked=False,
                                   next_state=reset_state)
    flags['threshold_met'] = True

    if target and profiles is not None and target not in profiles:
        return DynamicSwitchOutcome(outcome='failed', reason_code='profile_unavailable',
                                   previous_profile=previous, suggested_profile=None,
                                   confidence=conf, flags=flags, prerequisites=prereqs,
                                   streak=0,
                                   cooldown_blocked=False,
                                   next_state=reset_state)
    if not target:
        return DynamicSwitchOutcome(outcome='retained',
                                   reason_code='no_profile_match',
                                   previous_profile=previous, suggested_profile=None,
                                   confidence=conf, flags=flags, prerequisites=prereqs,
                                   streak=0,
                                   cooldown_blocked=False,
                                   next_state=reset_state)
    if profiles is not None:
        prereqs['profile_available'] = True

    if state.get('task_class') != task_class:
        return DynamicSwitchOutcome(outcome='retained',
                                   reason_code='consecutive_incomplete',
                                   previous_profile=previous,
                                   suggested_profile=target,
                                   confidence=conf, flags=flags, prerequisites=prereqs,
                                   streak=1, cooldown_blocked=False,
                                   next_state=record_match(
                                       dict(state), task_class, target, conf))

    need = flags['consecutive']
    streak = int(state.get('streak') or 0) + 1
    if streak < need:
        return DynamicSwitchOutcome(outcome='retained',
                                   reason_code='consecutive_incomplete',
                                   previous_profile=previous,
                                   suggested_profile=target,
                                   confidence=conf, flags=flags, prerequisites=prereqs,
                                   streak=streak, cooldown_blocked=False,
                                   next_state=record_match(
                                       dict(state), task_class, target, conf))

    cooldown_seconds = flags['cooldown_seconds']
    blocked = (now is not None
               and state.get('last_switch_profile') == target
               and (float(now) - float(state.get('last_switch_time') or 0.0))
               < cooldown_seconds)
    next_state = record_match(dict(state), task_class, target, conf)
    if blocked:
        return DynamicSwitchOutcome(outcome='retained',
                                   reason_code='cooldown_active',
                                   previous_profile=previous,
                                   suggested_profile=target,
                                   confidence=conf, flags=flags, prerequisites=prereqs,
                                   streak=streak, cooldown_blocked=True,
                                   next_state=next_state)
    if previous == target:
        return DynamicSwitchOutcome(outcome='retained',
                                   reason_code='already_selected',
                                   previous_profile=previous,
                                   suggested_profile=target,
                                   confidence=conf, flags=flags, prerequisites=prereqs,
                                   streak=streak, cooldown_blocked=False,
                                   next_state=next_state)
    return DynamicSwitchOutcome(outcome='suggested',
                               reason_code='consecutive_ready',
                               previous_profile=previous,
                               suggested_profile=target,
                               confidence=conf, flags=flags, prerequisites=prereqs,
                               streak=streak, cooldown_blocked=False,
                               next_state=next_state)
