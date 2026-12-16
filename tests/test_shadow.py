"""G3a: read-only shadow comparison tests (RED first).

No inference, no state mutation: the comparison only ranks the same
eligible candidates under an allowlisted alternative policy.
"""
import copy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from helpers import shadow
from helpers.shadow import Snapshot


def _snap(**kw):
    base = dict(
        decision_ref='d-1',
        active_revision='rev-a',
        alternative_revision='rev-b',
        eligible_ids=('id:alpha', 'id:beta'),
        alternative_order=('id:beta', 'id:alpha'),
        actual_id='id:alpha',
        band='light',
        evidence={
            'id:alpha': {'ok': 20, 'fail': 1},
            'id:beta': {'ok': 30, 'fail': 0},
        },
    )
    base.update(kw)
    return Snapshot(**base)


def test_alternate_ordering_disagrees_with_primary():
    s = _snap()
    r = shadow.compare(s, policy='band_order')
    assert r['ok'] is True
    assert r['skipped'] is False
    assert r['actual'] == 'id:alpha'
    assert r['predicted'] == 'id:beta'
    assert r['match'] is False
    assert r['disagreement'] is True
    assert r['decision_ref'] == 'd-1'
    assert r['active_revision'] == 'rev-a'
    assert r['alternative_revision'] == 'rev-b'
    assert r['band'] == 'light'


def test_echoing_alternative_agrees_and_is_not_disagreement():
    s = _snap(alternative_order=('id:alpha', 'id:beta'))
    r = shadow.compare(s, policy='band_order')
    assert r['ok'] is True
    assert r['predicted'] == 'id:alpha'
    assert r['match'] is True
    assert r['disagreement'] is False


def test_health_policy_ranks_by_validated_evidence():
    s = _snap(alternative_order=('id:alpha', 'id:beta'))
    r = shadow.compare(s, policy='health')
    assert r['ok'] is True
    assert r['predicted'] == 'id:beta'  # 30 ok / 0 fail beats 20 ok / 1 fail


def test_only_eligible_candidates_can_be_predicted():
    s = _snap(
        alternative_order=('id:gamma', 'id:beta', 'id:alpha'),
        eligible_ids=('id:alpha', 'id:beta'),
    )
    r = shadow.compare(s, policy='band_order')
    assert r['predicted'] == 'id:beta'


def test_blocked_request_is_skipped_with_reason():
    s = _snap(blocked=True)
    r = shadow.compare(s, policy='band_order')
    assert r['ok'] is False
    assert r['skipped'] is True
    assert r['reason'] == 'blocked_request'


def test_empty_evidence_is_skipped():
    s = _snap(eligible_ids=())
    r = shadow.compare(s, policy='band_order')
    assert r['ok'] is False
    assert r['skipped'] is True
    assert r['reason'] == 'empty_evidence'


def test_unknown_policy_is_unavailable_alternative():
    s = _snap()
    r = shadow.compare(s, policy='model:gpt-x')
    assert r['ok'] is False
    assert r['skipped'] is True
    assert r['reason'] == 'unavailable_alternative'


def test_no_eligible_candidate_in_alternative_order_is_unavailable():
    s = _snap(alternative_order=('id:gamma',))
    r = shadow.compare(s, policy='band_order')
    assert r['ok'] is False
    assert r['skipped'] is True
    assert r['reason'] == 'unavailable_alternative'


def test_no_actual_selection_is_skipped():
    s = _snap(actual_id=None)
    r = shadow.compare(s, policy='band_order')
    assert r['ok'] is False
    assert r['skipped'] is True
    assert r['reason'] == 'no_actual_selection'


def test_missing_decision_ref_is_invalid():
    s = _snap(decision_ref='')
    r = shadow.compare(s, policy='band_order')
    assert r['ok'] is False
    assert r['skipped'] is True
    assert r['reason'] == 'invalid_snapshot'


def test_health_requires_valid_evidence():
    s = _snap(
        alternative_order=('id:alpha', 'id:beta'),
        evidence={
            'id:alpha': {'ok': True, 'fail': -1},
            'id:beta': {'ok': 'x'},
        },
    )
    r = shadow.compare(s, policy='health')
    assert r['ok'] is False
    assert r['skipped'] is True
    assert r['reason'] == 'empty_evidence'


def test_compare_is_pure_and_read_only():
    s = _snap()
    before = copy.deepcopy(s.__dict__)
    shadow.compare(s, policy='health')
    shadow.compare(s, policy='band_order')
    assert s.__dict__ == before
    assert set(shadow.RANKING_POLICIES) == {'band_order', 'health'}
