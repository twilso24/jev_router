"""Catalog maintenance. Name-only compatibility is not a catalog assessment."""
import os
import tempfile
import json
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import policy_store
from .policy import DEFAULT_BAND_ORDERS, load_band_orders


@dataclass
class WireReport:
    added: list = field(default_factory=list)
    pruned: list = field(default_factory=list)
    pinned: list = field(default_factory=list)
    stale: list = field(default_factory=list)
    unassigned: dict = field(default_factory=dict)
    ts: float = 0.0
    revision: str | None = None


def unwired_presets(policy_path, pool_presets) -> list:
    """Pool presets missing from every band order (steady state: [])."""
    try:
        orders = load_band_orders(policy_path)
        listed = set()
        for names in orders.values():
            listed.update(str(n) for n in names)
        pool = [str(p) for p in (pool_presets or [])]
        seen, out = set(), []
        for p in pool:
            if p not in listed and p not in seen:
                seen.add(p)
                out.append(p)
        return out
    except Exception:
        return []


def read_wire_state(state_path) -> dict | None:
    """Last persisted wire report, or None when absent/unreadable."""
    try:
        p = Path(state_path)
        if not p.exists():
            return None
        data = json.loads(p.read_text())
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def sync_band_orders(policy_path, pool_presets, state_path=None, *,
                     revision=None, strict=False, catalog_path=None) -> WireReport:
    """Keep automatic callers best-effort; surface policy errors to manual sync."""
    report = WireReport()

    def sync(data):
        # Compute against the locked snapshot, never a pre-lock order or pin.
        orders = {**DEFAULT_BAND_ORDERS, **data.get('band_orders', {})}
        pinned = data.get('pinned_bands', {})
        listed = set()
        for names in orders.values():
            listed.update(str(n) for n in names)
        added = [p for p in pool if p not in listed]

        pruned: list = []
        pruned_seen = set()
        pinned_set = {b for b, v in (pinned or {}).items() if v}
        new_orders = {}
        for band, names in orders.items():
            if band in pinned_set:
                # pinned band: frozen verbatim, no adds or prunes
                new_orders[band] = [str(n) for n in names]
                continue
            kept = []
            for n in names:
                sn = str(n).strip()
                if sn in pool:
                    kept.append(sn)
                elif sn not in pruned_seen:
                    pruned_seen.add(sn)
                    pruned.append(sn)
            new_orders[band] = kept

        if added or pruned:
            for band in new_orders:
                if band in pinned_set:
                    continue  # pinned: tail-append frozen too
                new_orders[band] = new_orders[band] + [
                    p for p in added if p not in new_orders[band]]
            if not all(new_orders.values()):
                raise policy_store.PolicyError('invalid_input')
            data['band_orders'] = new_orders
            report.added = added
            report.pruned = pruned
            report.pinned = sorted(pinned_set)
            report.ts = time.time()
            return True
        return False

    try:
        if catalog_path is not None:
            try:
                state = Path(state_path) if state_path is not None else Path(policy_path).parent / 'wire-state.json'
                return _maintain(policy_path, Path(catalog_path), state, revision)
            except OSError as exc:
                raise policy_store.PolicyError('write_failed') from exc
        pool = list(dict.fromkeys(str(p) for p in (pool_presets or []) if str(p)))
        snapshot = policy_store.update_policy(policy_path, sync, revision=revision)
        report.revision = snapshot.revision
        if report.ts and state_path is not None:
            try:
                sp = Path(state_path)
                sp.parent.mkdir(parents=True, exist_ok=True)
                sp.write_text(json.dumps({
                    'added': report.added,
                    'pruned': report.pruned,
                    'pinned': report.pinned,
                    'ts': report.ts,
                }))
            except OSError:
                pass
        return report
    except Exception:
        if strict:
            raise
        return WireReport()


def _maintain(policy, catalog, state, revision):
    from .pool import load_pool, pool_fingerprint
    from .eligibility import filter_pool, Policy
    from dataclasses import asdict
    import fcntl
    import os

    snapshot = policy_store.read_policy(policy)
    if revision is not None and revision != snapshot.revision:
        raise policy_store.PolicyError('stale_revision')
    raw = catalog.read_bytes()
    pool = load_pool(catalog)
    entries = [e for e in pool.entries if e.role == 'chat']
    names = {e.preset_name for e in entries}
    refs = {e.preset_name: (f'id:{e.preset_id}' if e.preset_id else e.preset_name) for e in entries}
    refset = set(refs.values())
    if pool.warnings or len(names) != len(entries) or catalog.read_bytes() != raw:
        raise policy_store.PolicyError('invalid_input')
    data = snapshot.policy
    rules = data.get('provider_rules', {})
    allowed = filter_pool(entries, Policy(include=rules.get('include', []),
                                          exclude=rules.get('exclude', []))).kept
    fingerprint = pool_fingerprint(entries)
    if state.parent.resolve() != Path(policy).parent.resolve():
        raise policy_store.PolicyError('invalid_input')
    fd = os.open(state.parent, os.O_DIRECTORY | os.O_RDONLY)
    try:
        # Share the policy writer directory lock across both replacements.
        fcntl.flock(fd, fcntl.LOCK_EX)
        old = read_wire_state(state) or {}
        if policy_store.read_policy(policy).revision != snapshot.revision:
            raise policy_store.PolicyError('stale_revision')
        if old.get('revision') == snapshot.revision and old.get('catalog') == fingerprint:
            return WireReport(revision=snapshot.revision, stale=old.get('stale', []),
                              unassigned=old.get('unassigned', {}))
        report = WireReport(ts=time.time())
        orders = {**DEFAULT_BAND_ORDERS, **data.get('band_orders', {})}
        manual = {}
        owned, omitted = {}, {}
        for band, current in orders.items():
            previous = set(old.get('automatic', {}).get(band, []))
            manual[band] = set(current) - previous
        for band, current in list(orders.items()):
            previous = set(old.get('automatic', {}).get(band, []))
            omit = set(old.get('omissions', {}).get(band, [])) | (previous - set(current))
            omitted[band] = sorted(omit - set(current))
            if data.get('pinned_bands', {}).get(band):
                report.pinned.append(band)
                owned[band] = sorted(previous.intersection(current))
            else:
                wanted = [refs[e.preset_name] for e in allowed if band in e.bands
                          and refs[e.preset_name] not in manual[band] and e.preset_name not in manual[band] and refs[e.preset_name] not in omit and e.preset_name not in omit]
                keep = [n for n in current if n not in previous or n in wanted]
                add = [n for n in wanted if n not in keep]
                report.added.extend(add)
                report.pruned.extend(n for n in current if n not in keep)
                orders[band] = keep + add
                owned[band] = sorted(set(wanted) & (previous | set(add)))
            report.stale.extend(n for n in orders[band] if n not in names and n not in refset)
        report.stale = sorted(set(report.stale))
        assigned = set().union(*orders.values())
        report.unassigned = {refs[e.preset_name]: 'No permitted band with sufficient evidence' for e in entries if refs[e.preset_name] not in assigned and e.preset_name not in assigned}
        if catalog.read_bytes() != raw:
            raise policy_store.PolicyError('stale_revision')
        changed = bool(report.added or report.pruned)
        if changed:
            data['band_orders'] = orders
            policy_store._validate(data)
            import hashlib as _hashlib, yaml as _yaml
            predicted = _hashlib.sha256(
                _yaml.safe_dump(data, sort_keys=False).encode('utf-8')).hexdigest()
            report.revision = predicted
        else:
            report.revision = snapshot.revision
        payload = dict(asdict(report), automatic=owned, omissions=omitted,
                       catalog=fingerprint)
        tmp = tempfile.NamedTemporaryFile(mode='w', dir=state.parent, delete=False)
        try:
            with tmp:
                json.dump(payload, tmp)
                tmp.flush()
                os.fsync(tmp.fileno())
            os.replace(tmp.name, state)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
        if changed:
            snapshot = policy_store._publish(Path(policy), data)
            report.revision = snapshot.revision
        return report
    finally:
        os.close(fd)
