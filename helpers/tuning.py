# jev_router tuning: telemetry-driven band-order suggestions and safe,
# partial policy writes so route tuning is a repeatable one-click step.
from os.path import samestat
from collections import OrderedDict
from contextlib import closing
from pathlib import Path
from threading import Lock

import yaml

from .policy import BANDS, DEFAULT_BAND_ORDERS, load_band_orders
from .policy_store import _POLICY_LOCK, try_edit


MIN_EVIDENCE_CALLS = 10


def suggest_band_orders(current: dict, pool_presets: list,
                        preset_stats: dict,
                        band_preset_stats: dict | None = None) -> dict:
    """Suggest band orders from per-band outcome stats (global mode opt-in).

    Two modes:
    - band_preset_stats is a dict (even empty {}): BAND MODE. Each band is
      qualified/ranked ONLY from its own band's stats; a band with no own
      evidence keeps the user's file order. Never re-ranks from global
      stats - that was the Default-everywhere flattening regression
      (global health headed every band regardless of band semantics).
    - band_preset_stats omitted (None): GLOBAL MODE. Legacy callers pass
      aggregate preset_stats and every band ranks from them.

    Per-band evidence: when band_preset_stats provides data for a band,
    qualification and ranking use ONLY that band's stats, so a preset
    that succeeds on light calls can head the light band while another
    heads heavy - no global flattening (production: Default with the most
    global ok calls headed every band).

    Per-band evidence floor: a preset needs at least MIN_EVIDENCE_CALLS
    own ok+fail observations IN THAT BAND to be ranked at all.
    Qualified presets rank healthy-first (most ok first), failing-last
    (fewest failures first); unqualified presets - no or sparse own
    evidence - keep their current relative order after the qualified
    group. Presets absent from the live pool are dropped; unknown pool
    presets are appended. Missing bands fall back to DEFAULT_BAND_ORDERS.
    Pure and total: never raises, covers all bands.
    """
    pool = [str(p) for p in (pool_presets or [])]
    stats = preset_stats if isinstance(preset_stats, dict) else {}
    # None = global mode (omitted kwarg); dict (even {}) = band mode.
    # Do NOT coerce None here - that would make global mode unreachable.
    band_stats = band_preset_stats if isinstance(band_preset_stats, dict) \
        else None
    cur_raw = current if isinstance(current, dict) else {}
    defaults = {b: list(names) for b, names in DEFAULT_BAND_ORDERS.items()}
    out = {}
    for band in BANDS:
        base = cur_raw.get(band)
        if not isinstance(base, list) or not base:
            base = defaults[band]
        order = [str(p) for p in base if str(p) in pool]
        for p in pool:
            if p not in order:
                order.append(p)

        # Band-mode contract: a band with no own evidence keeps the user's
        # file order. Falling back to GLOBAL stats here would re-rank every
        # band from aggregate health (the Default-everywhere flattening the
        # per-band feature exists to remove). Only when band_stats is None
        # (caller explicitly wants global ranking) does global apply.
        if band_stats is not None:
            bdata = band_stats.get(band)
            eff = bdata if isinstance(bdata, dict) and bdata else None
        else:
            eff = stats
        if eff is None:
            # no measured evidence in this band: preserve relative file order
            # (unqualified split still applies - everything is unqualified)
            out[band] = list(order)
            continue

        def qualified(p, eff=eff):
            s = eff.get(p) if isinstance(eff.get(p), dict) else {}
            try:
                n = int(s.get('ok') or 0) + int(s.get('fail') or 0)
            except Exception:
                n = 0
            return n >= MIN_EVIDENCE_CALLS

        def key(p, eff=eff, order=order):
            s = eff.get(p) if isinstance(eff.get(p), dict) else {}
            try:
                fail = int(s.get('fail') or 0)
            except Exception:
                fail = 0
            try:
                ok = int(s.get('ok') or 0)
            except Exception:
                ok = 0
            if fail > 0:
                return (1, fail, -ok, 0)
            return (0, -ok, 0, order.index(p))

        qual = [p for p in order if qualified(p)]
        unqual = [p for p in order if not qualified(p)]
        out[band] = sorted(qual, key=key) + unqual
    return out


def write_band_orders(path, band_orders: dict) -> bool:
    return try_edit(path, 'write_band_orders', band_orders=band_orders)


def read_auto_tune(path) -> bool:
    """Auto-tune flag from routing-policy.yaml.

    Explicit value wins (non-bool falls back to off). A keyless but
    readable policy file defaults ON: auto-tune is the product default,
    while missing or malformed files fail safe to off. Never raises.
    """
    try:
        p = Path(path)
        if not p.exists():
            return False
        from .policy_store import read_policy
        data = read_policy(p).policy
        if not isinstance(data, dict):
            return False
        if 'auto_tune' not in data:
            return True
        val = data['auto_tune']
        return val if isinstance(val, bool) else False
    except Exception:
        return False


def write_auto_tune(path, enabled: bool) -> bool:
    return try_edit(path, 'set_auto_tune', enabled=enabled)


def read_pinned_bands(path) -> dict:
    """Pinned bands from routing-policy.yaml; {} on absence or failure.

    A pinned band keeps its file order verbatim: auto-tune and auto-wire
    must never reorder it (manual wins). Unknown bands are dropped.
    """
    try:
        p = Path(path)
        if not p.exists():
            return {}
        from .policy_store import read_policy
        data = read_policy(p).policy
        if not isinstance(data, dict):
            return {}
        raw = data.get('pinned_bands')
        if not isinstance(raw, dict):
            return {}
        return {str(b): bool(v) for b, v in raw.items() if b in BANDS}
    except Exception:
        return {}


def write_pin(path, band: str, pinned: bool) -> bool:
    return try_edit(path, 'set_pin', band=band, pinned=pinned)


_rankings = OrderedDict()
_ranking_lock = Lock()


def effective_band_orders(policy_path, telemetry_path=None,
                          pool_presets=None, limit: int = 200) -> tuple:
    """Band orders routing should use right now.

    auto_tune off (or any failure): file orders, applied=False.
    auto_tune on: outcome-ranked orders, applied=True; pinned bands keep
    their file order verbatim. Never raises.
    """
    try:
        orders = load_band_orders(policy_path)
        if not read_auto_tune(policy_path):
            return orders, False
        pins = read_pinned_bands(policy_path)
        pool = tuple(str(p) for p in (pool_presets or ()))
        key = None
        band_stats = {}
        if telemetry_path is not None and Path(telemetry_path).exists():
            from . import telemetry
            path = Path(telemetry_path)
            identity = path.stat()
            with closing(telemetry.init_db(path)) as conn:
                # Calls are append-only. Read the high-water mark and evidence
                # in one snapshot so a concurrent outcome cannot mix revisions.
                conn.execute('BEGIN')
                revision = conn.execute('SELECT MAX(id) FROM calls').fetchone()[0]
                if not samestat(identity, path.stat()):
                    return orders, False
                key = (path.absolute(), identity.st_dev, identity.st_ino, revision, int(limit),
                       tuple((b, tuple(orders.get(b, ())), pins.get(b, False))
                             for b in BANDS), pool, MIN_EVIDENCE_CALLS)
                with _ranking_lock:
                    cached = _rankings.get(key)
                    if cached is not None:
                        _rankings.move_to_end(key)
                        return {b: list(names) for b, names in cached}, True
                band_stats = telemetry.band_preset_call_stats(conn, limit=limit)
        suggested = suggest_band_orders(orders, pool, {}, band_preset_stats=band_stats)
        for band, pin in pins.items():
            if pin and band in suggested:
                suggested[band] = orders.get(band) or suggested[band]
        if key is not None:
            frozen = tuple((b, tuple(names)) for b, names in suggested.items())
            with _ranking_lock:
                _rankings[key] = frozen
                if len(_rankings) > 32:
                    _rankings.popitem(last=False)
        return suggested, True
    except Exception:
        try:
            return load_band_orders(policy_path), False
        except Exception:
            return {b: list(n) for b, n in DEFAULT_BAND_ORDERS.items()}, False
