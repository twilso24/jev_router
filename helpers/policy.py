# jev_router policy: map signals to a pool entry. Pure code, no LLM.
from dataclasses import dataclass
from pathlib import Path

import yaml

from .pool import PoolEntry
from .signals import Signals

# Preference order per complexity band (preset names). Every preset is
# first-class: each band ranks the full set and the first preset present in
# the live pool wins. Override any band via routing-policy.yaml band_orders.
DEFAULT_BAND_ORDERS = {
    'light': ['Fast', 'Efficiency', 'Default', 'Unhinged', 'Local', 'Power'],
    'medium': ['Default', 'Power', 'Unhinged', 'Local', 'Efficiency', 'Fast'],
    'heavy': ['Power', 'Unhinged', 'Default', 'Local', 'Efficiency', 'Fast'],
}

BANDS = ('light', 'medium', 'heavy')

VISION_THRESHOLD = 0.5


def _norm(name) -> str:
    """Normalize a preset name for matching: lowercase, alphanumerics only."""
    if not isinstance(name, str):
        return ''
    return ''.join(c for c in name.lower() if c.isalnum())


# Human renames of first-class presets break band-order lookups silently.
# Normalized-name aliases keep routing dynamic when users rename
# 'Efficiency' -> 'Efficient' or 'Power' -> 'High Power'. Direct normalized
# matches always win; aliases are only consulted otherwise.
BAND_NAME_ALIASES = {
    'fast': ['efficient', 'efficiency'],
    'efficiency': ['efficient', 'fast'],
    'efficient': ['efficiency', 'fast'],
    'power': ['highpower'],
    'highpower': ['power'],
}


class PresetIndex:
    def __init__(self, pairs):
        self.ids = {}
        self.exact = {}
        self.normalized = {}
        for name, value in pairs:
            uid = getattr(value, 'preset_id', '')
            if isinstance(value, str) and value.startswith('id:'):
                uid = value[3:]
            if uid:
                self.ids.setdefault(uid, []).append(value)
            if isinstance(name, str) and name:
                self.exact.setdefault(name, []).append(value)
                self.normalized.setdefault(_norm(name), []).append(value)

    def match(self, name):
        if not isinstance(name, str) or not name:
            return None
        if name.startswith('id:'):
            matches = self.ids.get(name[3:], ())
            return matches[0] if len(matches) == 1 else None
        matches = self.exact.get(name)
        if not matches:
            key = _norm(name)
            if not key:
                return None
            matches = self.normalized.get(key)
            if not matches:
                matches = [value for alias in BAND_NAME_ALIASES.get(key, ())
                           for value in self.normalized.get(alias, ())]
        return matches[0] if len(matches) == 1 else None


def validate_band_orders(orders: dict, entry_names: list) -> dict:
    # Missing and ambiguous references are both unusable.
    index = PresetIndex((getattr(n, 'preset_name', n), n) for n in entry_names or [])
    missing = {}
    for band, names in (orders or {}).items():
        bad = [n for n in names or [] if index.match(n) is None]
        if bad:
            missing[band] = bad
    return missing


@dataclass
class Decision:
    entry: PoolEntry | None
    band: str
    reason: str
    compromise: bool = False
    wanted: str | None = None
    fit_used: bool = False
    rule: str = 'band'
    reason_human: str = ''


def complexity_band(score: float) -> str:
    if score <= 0.66:
        return 'light'
    if score <= 1.33:
        return 'medium'
    return 'heavy'


def load_band_orders(path) -> dict:
    """Merge user band_orders from routing-policy.yaml over the defaults.

    Tolerant of any malformed input: unreadable bands keep their default.
    """
    orders = {band: list(names) for band, names in DEFAULT_BAND_ORDERS.items()}
    try:
        p = Path(path)
        if not p.exists():
            return orders
        from .policy_store import read_policy
        data = read_policy(p).policy or {}
    except Exception:
        return orders
    if not isinstance(data, dict):
        return orders
    raw = data.get('band_orders')
    if not isinstance(raw, dict):
        return orders
    for band in BANDS:
        val = raw.get(band)
        if not isinstance(val, list):
            continue
        names = [str(x).strip() for x in val
                 if isinstance(x, str) and x.strip()]
        if names:
            orders[band] = names
    return orders


def boost_preferred(orders: dict, entries: list[PoolEntry],
                  providers: list) -> dict:
    """Soft-boost presets of preferred providers to band front (stable)."""
    provs = set(providers or [])
    boosts = {e.preset_name for e in entries if e.provider in provs}
    out = {}
    for band, names in orders.items():
        out[band] = ([n for n in names if n in boosts] +
                     [n for n in names if n not in boosts])
    return out


def resolve(sig: Signals, entries: list[PoolEntry],
            band_orders: dict | None = None,
            honor_fit: bool = True,
            fit_min_confidence: float = 0.6) -> Decision:
    band = complexity_band(sig.complexity)
    if not entries:
        return Decision(
            None, band, 'empty pool: no eligible entries', rule='empty',
            reason_human='No eligible model presets available; '
                         'keeping the active preset model')
    index = PresetIndex((e.preset_name, e) for e in entries)
    orders = band_orders or DEFAULT_BAND_ORDERS
    wanted = orders.get(band) or DEFAULT_BAND_ORDERS[band]
    vision_hard = sig.vision_needed > VISION_THRESHOLD

    # Jev's dynamic fit pick: honored only when confident, listed in this
    # band's order, present in the filtered pool, and vision-capable when
    # vision is required. Any other case keeps the legacy decision below.
    if honor_fit and sig.preset_fit:
        try:
            confident = float(sig.preset_fit_confidence) >= float(
                fit_min_confidence)
        except (TypeError, ValueError):
            confident = False
        fit_entry = index.match(sig.preset_fit)
        if (confident and fit_entry is not None
                and any(index.match(n) is fit_entry
                        for n in wanted)
                and not (vision_hard and not fit_entry.vision)):
            chosen = (f'preset {fit_entry.preset_name} '
                      f'({fit_entry.provider}/{fit_entry.model})')
            reason = (f'task_class={sig.task_class} band={band} -> '
                      f'{chosen} [fit]')
            human = (f'Best match: {fit_entry.preset_name} '
                     f'({fit_entry.provider}/{fit_entry.model}) - '
                     f'Jev fit pick for this {sig.task_class} task')
            return Decision(fit_entry, band, reason,
                            wanted=wanted[0], fit_used=True,
                            rule='fit', reason_human=human)

    deviated_missing = False
    deviated_vision = False
    for name in wanted:
        entry = index.match(name)
        if entry is None:
            deviated_missing = True
            continue
        if vision_hard and not entry.vision:
            deviated_vision = True
            continue
        chosen = f'preset {entry.preset_name} ({entry.provider}/{entry.model})'
        if deviated_vision:
            reason = (f'vision={sig.vision_needed:.2f} required; vision-incapable '
                      f'preferred skipped -> {chosen}')
            human = (f'Routed to {entry.preset_name} '
                     f'({entry.provider}/{entry.model}): this task needs '
                     f'a vision-capable model')
            return Decision(entry, band, reason, compromise=True,
                            wanted=wanted[0], rule='vision-filter',
                            reason_human=human)
        if deviated_missing:
            reason = f'preferred presets unavailable for band={band} -> {chosen}'
            human = (f'Routed to {entry.preset_name} '
                     f'({entry.provider}/{entry.model}): preferred presets '
                     f'unavailable for {band} tasks')
            return Decision(entry, band, reason, wanted=wanted[0],
                            rule='band-fallback', reason_human=human)
        reason = f'task_class={sig.task_class} band={band} -> {chosen}'
        human = (f'Routed to {entry.preset_name} '
                 f'({entry.provider}/{entry.model}): {band} '
                 f'{sig.task_class} task')
        return Decision(entry, band, reason, wanted=name,
                        rule='band', reason_human=human)

    # No preferred preset usable: deterministic first-fit fallback.
    first = entries[0]
    if vision_hard:
        capable = [e for e in entries if e.vision]
        if not capable:
            return Decision(
                None, band,
                f'empty pool: no vision-capable entry for vision={sig.vision_needed:.2f}',
                rule='empty',
                reason_human='No vision-capable preset available; '
                             'keeping the active preset model')
        first = capable[0]
        reason = (f'vision={sig.vision_needed:.2f} required; preferred unavailable '
                  f'-> vision-capable preset {first.preset_name} '
                  f'({first.provider}/{first.model})')
        human = (f'Routed to {first.preset_name} '
                 f'({first.provider}/{first.model}): vision required and '
                 f'preferred presets unavailable')
        return Decision(first, band, reason, compromise=True,
                        wanted=wanted[0], rule='band-fallback',
                        reason_human=human)
    reason = (
        f'preferred presets unavailable for band={band} '
        f'-> fallback preset {first.preset_name} ({first.provider}/{first.model})'
    )
    human = (f'Routed to {first.preset_name} '
             f'({first.provider}/{first.model}): preferred presets '
             f'unavailable for {band} tasks')
    return Decision(first, band, reason, wanted=wanted[0],
                    rule='band-fallback', reason_human=human)
