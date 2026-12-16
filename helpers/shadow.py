"""G3a: read-only shadow comparison for Jev Router.

Computes what an allowlisted alternative ranking policy would have selected
for the SAME eligible candidates, without inference, model calls or any
mutation of live state, caches, learning or configuration.

Pure and total: never raises, never writes. Callers enqueue only compact
validated snapshots (G3b); this module only answers the comparison question.
"""
from dataclasses import dataclass

# Only allowlisted policy names are accepted. Arbitrary callables, model
# wrappers or code strings are never an alternative.
RANKING_POLICIES = ('band_order', 'health')


def _valid_count(value) -> bool:
    """Strict non-negative int check; booleans and strings are rejected."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


@dataclass
class Snapshot:
    """Compact read-only view of one primary routing decision."""

    decision_ref: str = ''
    active_revision: str = ''
    alternative_revision: str = ''
    eligible_ids: tuple = ()
    alternative_order: tuple = ()
    actual_id: str | None = None
    band: str = ''
    evidence: dict | None = None
    blocked: bool = False


def _skip(reason: str, snap: Snapshot) -> dict:
    return {
        'ok': False,
        'skipped': True,
        'reason': reason,
        'decision_ref': getattr(snap, 'decision_ref', ''),
        'actual': getattr(snap, 'actual_id', None),
        'predicted': None,
        'match': False,
        'disagreement': False,
        'band': getattr(snap, 'band', ''),
        'active_revision': getattr(snap, 'active_revision', ''),
        'alternative_revision': getattr(snap, 'alternative_revision', ''),
    }


def _health_order(eligible: list, evidence: dict) -> list:
    """Rank eligible candidates healthy-first from validated evidence only.

    Same ordering semantics as tuning.suggest_band_orders: most ok first,
    failures last, original relative order as the stable tie-break.
    Candidates with missing or malformed evidence are not ranked at all.
    """
    if not isinstance(evidence, dict):
        return []
    ranked = []
    for pos, uid in enumerate(eligible):
        stats = evidence.get(uid)
        if not isinstance(stats, dict):
            continue
        ok = stats.get('ok')
        fail = stats.get('fail')
        if not (_valid_count(ok) and _valid_count(fail)):
            continue
        key = (1, fail, -ok, pos) if fail > 0 else (0, 0, -ok, pos)
        ranked.append((key, uid))
    ranked.sort()
    return [uid for _, uid in ranked]


def compare(snapshot: Snapshot, policy: str = 'band_order') -> dict:
    """Evaluate an allowlisted alternative ranking against a primary decision.

    Returns ok=True with actual/predicted/match/disagreement when the
    comparison is valid, or ok=False with skipped=True and a stable reason:
    invalid_snapshot, blocked_request, empty_evidence,
    unavailable_alternative or no_actual_selection.
    """
    try:
        if not isinstance(snapshot, Snapshot):
            snap = Snapshot()
            return _skip('invalid_snapshot', snap)
        snap = snapshot
        if not isinstance(snap.decision_ref, str) or not snap.decision_ref.strip():
            return _skip('invalid_snapshot', snap)
        if snap.blocked is True:
            return _skip('blocked_request', snap)
        if not isinstance(snap.eligible_ids, (list, tuple)) or not snap.eligible_ids:
            return _skip('empty_evidence', snap)
        eligible = [uid for uid in snap.eligible_ids if isinstance(uid, str) and uid]
        if not eligible:
            return _skip('empty_evidence', snap)
        if policy not in RANKING_POLICIES:
            return _skip('unavailable_alternative', snap)
        if policy == 'band_order':
            order = snap.alternative_order if isinstance(snap.alternative_order, (list, tuple)) else ()
            ranked = [uid for uid in order if isinstance(uid, str) and uid in eligible]
        else:
            ranked = _health_order(eligible, snap.evidence)
        if not ranked:
            return _skip('unavailable_alternative' if policy == 'band_order' else 'empty_evidence', snap)
        actual = snap.actual_id
        if actual is None or actual == '':
            return _skip('no_actual_selection', snap)
        if not isinstance(actual, str) or actual not in eligible:
            return _skip('invalid_snapshot', snap)
        predicted = ranked[0]
        match = predicted == actual
        return {
            'ok': True,
            'skipped': False,
            'reason': None,
            'decision_ref': snap.decision_ref,
            'actual': actual,
            'predicted': predicted,
            'match': match,
            'disagreement': not match,
            'band': snap.band,
            'active_revision': snap.active_revision,
            'alternative_revision': snap.alternative_revision,
        }
    except Exception:
        return _skip('invalid_snapshot', snapshot if isinstance(snapshot, Snapshot) else Snapshot())
