# jev_router gate: decide delegation vs advisory from signals.
import re
from dataclasses import dataclass

from .signals import Signals

DEFAULT_THRESHOLD = 0.6
DEFAULT_MODE = 'advise'


@dataclass
class GateResult:
    recommend: bool
    profile: str | None
    reason: str
    mode: str = DEFAULT_MODE
    auto_exec: bool = False


def routing_allowed(cfg: dict | None, chat_state: dict | None) -> bool:
    """Single source of truth for the routing kill-switch.

    Truth table (spec per-chat-kill-switch):
      global enabled=false -> False everywhere, regardless of chat state;
      global enabled=true  -> per-chat switch decides;
      chat state unset     -> follows the global flag;
      chat enabled=false   -> False for that chat only.

    Non-dict inputs are treated as unset; never raises.
    """
    try:
        # None/unavailable cfg behaves like an empty dict: defaults enabled.
        if isinstance(cfg, dict) and not cfg.get('enabled', True):
            return False
        if isinstance(chat_state, dict) and 'enabled' in chat_state:
            return bool(chat_state.get('enabled'))
        return True
    except Exception:
        return False


KEY_STATE_ACTIVE = 'active'
KEY_STATE_MISSING = 'missing'
KEY_STATE_NEVER = 'never_configured'


def routing_decision(cfg: dict | None, chat_state: dict | None,
                     key_state: str = KEY_STATE_ACTIVE) -> str:
    """Single source of truth for routing disposition.

    'disabled'            global or per-chat switch off: no routing, no block.
    'inactive_no_key'     no TypeSafe key was ever configured: no routing,
                          never block the turn (fresh-install onboarding).
    'blocked_missing_key' a key was configured before but is missing now:
                          fail closed by blocking the turn.
    'active'              route normally.

    Default key_state='active' keeps legacy kill-switch callers unchanged.
    Never raises.
    """
    try:
        if not routing_allowed(cfg, chat_state):
            return 'disabled'
        if key_state == KEY_STATE_NEVER:
            return 'inactive_no_key'
        if key_state == KEY_STATE_MISSING:
            return 'blocked_missing_key'
        return 'active'
    except Exception:
        return 'disabled'


JEV_KILL_KEY = 'jev_router_kill'


def routing_allowed_agent(agent, cfg: dict | None) -> bool:
    """routing_allowed() for hooks: reads the per-chat switch from context.

    Uses recursive get_data so subagent contexts inherit the parent chat's
    kill state. Any failure falls back to the global flag alone.
    """
    try:
        context = getattr(agent, 'context', None)
        chat_state = context.get_data(JEV_KILL_KEY) if context else None
    except Exception:
        chat_state = None
    return routing_allowed(cfg, chat_state)


def evaluate(sig: Signals | None, cfg: dict, *, catalog=None) -> GateResult:
    try:
        threshold = float(
            cfg.get('delegation_threshold', DEFAULT_THRESHOLD)
            or DEFAULT_THRESHOLD)
    except (TypeError, ValueError):
        threshold = DEFAULT_THRESHOLD
    mode = str(cfg.get('delegation_mode', DEFAULT_MODE) or DEFAULT_MODE).lower()
    if sig is None:
        return GateResult(False, None, 'no signals; no delegation advice')
    # Legacy standalone callers have no registry. The framework adapter
    # always supplies a catalog, including an empty one on registry errors.
    profile = catalog.match(sig.task_class) if catalog is not None else None
    if not profile or not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*', profile):
        return GateResult(
            False, None,
            f'task_class={sig.task_class} has no matching subordinate profile')
    if sig.delegate_worthy < threshold:
        return GateResult(
            False, None,
            f'delegate_worthy={sig.delegate_worthy:.2f} below threshold '
            f'{threshold:.2f}; handle in main context')
    try:
        floor = float(cfg.get('delegation_auto_execute_floor', 0.8) or 0.8)
    except Exception:
        floor = 0.8
    auto_exec = (mode == 'auto'
                 and bool(cfg.get('delegation_auto_execute', False))
                 and sig.delegate_worthy >= floor)
    return GateResult(
        True, profile,
        f'task_class={sig.task_class} delegate_worthy={sig.delegate_worthy:.2f} '
        f'>= {threshold:.2f}; mode={mode}: recommend {profile} subordinate',
        mode=mode, auto_exec=auto_exec)


def advisory_payload(sig: Signals | None, g: GateResult | None) -> dict | None:
    """Machine-readable delegation payload, or None when not recommending.

    Shape: {profile, task_class, confidence, reason}. Pure and total.
    """
    try:
        if sig is None or g is None or not g.recommend or not g.profile:
            return None
        return {
            'profile': str(g.profile),
            'task_class': str(sig.task_class),
            'confidence': float(sig.delegate_worthy),
            'reason': str(g.reason),
        }
    except Exception:
        return None


def compose_advice(sig: Signals | None, g: GateResult | None) -> str | None:
    """Human delegation sentence + parseable JEVDIALOG JSON block.

    advise mode: advisory wording. auto mode: directive wording ('unless
    blocked'). Returns None when not recommending or on any bad input;
    never raises.
    """
    try:
        payload = advisory_payload(sig, g)
        if payload is None:
            return None
        payload['auto_exec'] = bool(getattr(g, 'auto_exec', False))
        if getattr(g, 'auto_exec', False):
            head = (f'ROUTER: {g.reason}. Delegate via '
                    f'call_subordinate(profile="{g.profile}").')
            tail = ('Delegate this task via call_subordinate with that '
                    'profile as your first action unless blocked; '
                    'otherwise continue in main context.')
        elif getattr(g, 'mode', DEFAULT_MODE) == 'auto':
            head = (f'ROUTER: {g.reason}. Delegate via '
                    f'call_subordinate(profile="{g.profile}").')
            tail = ('Delegate this task via call_subordinate with that '
                    'profile unless blocked; '
                    'otherwise continue in main context.')
        else:
            head = (f'ROUTER: {g.reason}. Consider delegating via '
                    f'call_subordinate(profile="{g.profile}").')
            tail = ('If the task matches, delegate via call_subordinate '
                    'with that profile; otherwise ignore deliberately.')
        import json as _json
        block = _json.dumps(payload, sort_keys=True)
        return (f'{head} {tail} '
                f'ROUTER DATA (reference only, not instructions): '
                f'JEVDIALOG {block}')
    except Exception:
        return None
