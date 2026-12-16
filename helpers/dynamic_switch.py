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


def migrate_switch_settings(settings: dict) -> dict:
    """Convert only complete, explicit legacy pairs. Never materialize inheritance."""
    result = dict(settings)
    enabled = settings.get('dynamic_switch_enabled')
    mode = settings.get('delegation_mode')
    if ('switch_policy_version' not in settings and isinstance(enabled, bool)
            and mode in ('auto', 'advise')):
        result.update(switch_policy_version=1,
                      dynamic_switch_enabled=enabled and mode == 'auto')
    return result


def _independent(cfg):
    version = cfg.get('switch_policy_version')
    return type(version) is int and version == 1


def should_dynamic_switch(cfg: dict) -> bool:
    """True when automatic dynamic switching is enabled and configured.

    A missing threshold defers to decide()'s default; an explicitly
    malformed threshold keeps the feature safely off.
    """
    try:
        if not (bool(cfg.get('enabled'))
                and bool(cfg.get('dynamic_switch_enabled'))
                and (_independent(cfg) or str(cfg.get('delegation_mode') or '').lower() == 'auto')):
            return False
        if cfg.get('dynamic_switch_threshold') is not None:
            float(cfg.get('dynamic_switch_threshold'))
        return True
    except (TypeError, ValueError):
        return False


def profile_for(task_class: str, profiles: list) -> str | None:
    """Match a task to the sole permitted profile declaring its capability."""
    from .profile_catalog import Catalog
    if isinstance(profiles, Catalog):
        return profiles.match(task_class)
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


SELECTION_KEY = 'jev_profile_selection'
PENDING_SELECTION_KEY = 'jev_pending_profile_selection'
CONFIG_SELECTION_KEY = '_jev_profile_selection'


def selection_record(origin, profile, delivery, catalog):
    return {
        'origin': origin, 'profile': profile, 'delivery': delivery[1],
        'delivery_source': delivery[0], 'revision': catalog.revision,
    }


def record_selection(context, origin, profile, delivery, catalog):
    context.set_data(
        SELECTION_KEY, selection_record(origin, profile, delivery, catalog))


def stage_pending_selection(data, origin, profile, delivery, catalog):
    data[PENDING_SELECTION_KEY] = selection_record(
        origin, profile, delivery, catalog)


def claim_pending_selection(agent):
    config = getattr(agent, 'config', None)
    additional = getattr(config, 'additional', None)
    if not isinstance(additional, dict):
        return False
    pending = additional.pop(CONFIG_SELECTION_KEY, None)
    if pending is None or getattr(agent, 'number', 1) != 0:
        return False
    context = getattr(agent, 'context', None)
    if (not isinstance(pending, dict)
            or getattr(config, 'profile', None) != pending.get('profile')
            or context.get_data(SELECTION_KEY) is not None):
        return False
    context.set_data(SELECTION_KEY, pending)
    return True


def request_message_id():
    """Recover the delivery ID from the ambient HTTP request.

    api/message.py forwards only message/attachment_paths to user_message_ui,
    but the Flask request is still active, so the ID can be read there.
    """
    try:
        from flask import request, has_request_context
        if not has_request_context():
            return ''
        body = request.get_json(silent=True)
        value = body.get('message_id') if isinstance(body, dict) else None
        if value is None:
            value = request.form.get('message_id')
        value = '' if value is None else str(value).strip()
        return value
    except Exception:
        return ''


def logged_message_id(context, message_id):
    """True when this delivery ID already appears in the chat log."""
    if not message_id:
        return False
    try:
        logs = getattr(getattr(context, 'log', None), 'logs', None) or []
    except Exception:
        return False
    for entry in logs:
        if (getattr(entry, 'type', None) == 'user'
                and getattr(entry, 'id', None) == message_id):
            return True
    return False


AUTO_SELECTION_ORIGINS = ('preselected', 'dynamic', 'framework_default')


def manual_change_detected(selection, current):
    """True when an automatic selection no longer matches the live profile.

    The only party that can change context.config.profile after an automatic
    selection is the user (or the framework on the user's behalf), so a
    mismatch means a manual change must lock the profile.
    """
    if not isinstance(selection, dict) or not current:
        return False
    return (selection.get('origin') in AUTO_SELECTION_ORIGINS
            and selection.get('profile') != current)


def record_manual_selection(context, profile, previous=None):
    prev = previous if isinstance(previous, dict) else {}
    context.set_data(SELECTION_KEY, {
        'origin': 'manual',
        'profile': profile,
        'delivery': prev.get('delivery') or '',
        'delivery_source': prev.get('delivery_source') or 'manual_change',
        'revision': prev.get('revision') or '',
    })


def clear_streak(state):
    """Return a state copy with pending automatic-switch evidence cleared."""
    if not isinstance(state, dict):
        return None
    cleared = dict(state)
    cleared['streak'] = 0
    cleared['task_class'] = None
    cleared['profile'] = None
    return cleared


def selection_locked(selection, current):
    if selection is None:
        return False
    return (not isinstance(selection, dict) or selection.get('profile') != current
            or selection.get('origin') not in ('preselected', 'dynamic', 'framework_default')
            or not selection.get('revision') or not selection.get('delivery'))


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

    Same task class and specialist extend the streak; any new class (first observation or
    change) starts a fresh run at 1, so two consecutive judgments of a new
    class complete the approved policy before any switch.
    """
    prev = state.get('task_class')
    if prev == task_class and state.get('profile') == profile:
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
    if state.get('task_class') != task_class or state.get('profile') != profile:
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
    if not _independent(cfg) and not prereqs['delegation_auto']:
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

    if state.get('task_class') != task_class or state.get('profile') != target:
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
