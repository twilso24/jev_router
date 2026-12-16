# jev_router mentions: ephemeral chat-mention dials parsed per message.
from datetime import UTC, datetime
from . import temporal
import re
import time
from dataclasses import dataclass, field


@dataclass
class Mentions:
    exclude: list = field(default_factory=list)   # hard provider excludes
    prefer: list = field(default_factory=list)    # soft provider boost
    free: bool = False                            # free-models dial
    ambiguous_target: bool = False
    clarify: bool = False
    ttl_hours: float = 0                          # 0 = this call only


EXCLUDE_VERBS = "stop using|do not use|don't use|no more|without|drop|exclude"
PREFER_VERBS = "use|switch to|prefer|route to"


def _strip_quoted(text: str) -> str:
    """Remove quoted / non-authored content that must not fire dials.

    Targets text that quotes files or tool output rather than the user's own
    command: fenced code blocks, full-line comments, blockquote lines, and
    inline backtick spans. Never raises; returns the input on any error.
    """
    try:
        out = text
        # fenced code blocks first, so later rules cannot break them up
        out = re.sub(r'(?ms)^[ \t]*(?:```|~~~).*?^[ \t]*(?:```|~~~)[ \t]*$',
                     ' ', out)
        out = re.sub(r'(?m)^[ \t]*#.*$', ' ', out)      # comment lines
        out = re.sub(r'(?m)^[ \t]*>.*$', ' ', out)      # blockquote lines
        out = re.sub(r'`[^`\n]*`', ' ', out)            # inline code spans
        return out
    except Exception:
        return text


def _alias_map(providers, registered):
    names = set(providers or ())
    mapping = {}
    for name in names:
        key = name.casefold().strip()
        mapping[key] = name if key not in mapping else None
    for alias, target in (registered or {}).items():
        key = alias.casefold().strip()
        if key:
            mapping[key] = target if key not in mapping and target in names else None
    return mapping


def offered_aliases(entries, registered):
    """Offer unambiguous aliases only, never inferred catalog fragments."""
    if not registered:
        return {}
    mapping = _alias_map({e.provider for e in entries}, registered)
    reserved = {name.casefold() for e in entries for name in (e.model, e.preset_name)}
    return {f'alias:{name}': f'provider:{provider}'
            for name, provider in registered.items()
            if name and name == name.strip() and name.isprintable()
            and name.casefold() not in reserved and provider
            and mapping.get(name.casefold()) == provider}


def _find(low: str, verbs: str, aliases: dict) -> list:
    found = []
    for alias, prov in aliases.items():
        pat = (r'\b(?:' + verbs + r')\s+(?:the\s+)?'
               + re.escape(alias) + r'\b')
        if re.search(pat, low):
            found.append(prov)
    return list(dict.fromkeys(found))


def parse(text: str, providers, *, now=None, zone=None, aliases=None) -> Mentions:
    """Parse provider mentions from one user message. Tolerant, never raises."""
    m = Mentions()
    try:
        if not isinstance(text, str) or not text.strip():
            return m
        # Dials fire only on the user's own words: quoted file/comment/
        # tool content is stripped before any matching (false-positive fix).
        low = _strip_quoted(text).lower()
        aliases = _alias_map(providers, aliases)
        m.exclude = _find(low, EXCLUDE_VERBS, aliases)
        m.prefer = [p for p in _find(low, PREFER_VERBS, aliases)
                    if p not in m.exclude]
        if None in m.exclude or None in m.prefer:
            return Mentions(clarify=True, ambiguous_target=True)
        if 'free models' in low or 'free model' in low:
            m.free = True
        hm = re.search(r'for\s+(\d+)\s+hours?\b', low)
        if hm:
            m.ttl_hours = float(hm.group(1))
        elif re.search(r'\btonight\b', low):
            m.clarify = bool(m.exclude or m.prefer)
        elif re.search(r'\btoday\b', low):
            if m.exclude or m.prefer:
                clock = now or datetime.now(UTC)
                try:
                    if zone is None and now is not None and now.tzinfo is UTC:
                        zone = 'UTC'
                    deadline = temporal.day_end(clock, zone)
                    m.ttl_hours = (deadline - clock.astimezone(UTC)).total_seconds() / 3600
                except (ValueError, OverflowError):
                    m.clarify = True
        return m
    except Exception:
        return Mentions()


# session_id -> list of (expiry_ts, [providers]); process-local by design.
_SESSIONS: dict = {}


def remember(session_id, providers, ttl_hours, now=None) -> None:
    """Store an exclude set for a chat session until expiry."""
    if not session_id or not providers or not ttl_hours or ttl_hours <= 0:
        return
    now = time.time() if now is None else now
    _SESSIONS.setdefault(str(session_id), []).append(
        (now + float(ttl_hours) * 3600.0, [str(p) for p in providers]))


def session_excludes(session_id, now=None) -> list:
    """Active excludes for the session; expired entries are pruned."""
    now = time.time() if now is None else now
    entries = _SESSIONS.get(str(session_id)) or []
    active = []
    keep = []
    for expiry, provs in entries:
        if expiry > now:
            keep.append((expiry, provs))
            active.extend(provs)
    if keep:
        _SESSIONS[str(session_id)] = keep
    else:
        _SESSIONS.pop(str(session_id), None)
    return sorted(set(active))


def apply_request(operations, entries, orders, *, durable=False):
    """Resolve all directives against the same catalog before narrowing it."""
    remaining = list(entries)
    scopes = {'global': 0, 'conversation': 1, 'request': 2} if durable else {'request': 2}
    boosts = []
    for op in operations:
        kind, _, value = op.target.partition(':')
        if kind == 'billing':
            return [], {}, 'clarify'
        if op.scope not in scopes or op.effect == 'cancel':
            return [], {}, 'clarify_scope'
        attr = {'provider':'provider', 'model':'model', 'preset':'preset_name'}.get(kind)
        if not attr or not value:
            return [], {}, 'clarify_target'
        matches = [e for e in entries if getattr(e, attr) == value]
        if not matches or (kind == 'model' and len({e.provider for e in matches}) > 1):
            return [], {}, 'clarify_target'
        if op.effect in ('exclude', 'require'):
            remaining = [e for e in remaining if (e in matches) == (op.effect == 'require')]
        elif op.effect in ('prefer', 'avoid_soft'):
            boosts.append((scopes[op.scope], op.effect, {e.preset_name for e in matches}))
        else:
            return [], {}, 'clarify_intent'
    # Stable passes: later and narrower preferences win, retaining earlier tie-breaks.
    ranked = dict(orders)
    for _, effect, targets in sorted(boosts, key=lambda item: item[0]):
        ranked = {band: sorted(names, key=targets.__contains__, reverse=effect == 'prefer')
                  for band, names in ranked.items()}
    return remaining, ranked, None
