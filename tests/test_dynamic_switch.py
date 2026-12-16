"""Dynamic profile switching: gates, decision logic, consecutive matching, cooldown.

Pure-helper contract (T4): decisions only recommend or retain; nothing here claims
switching, application, or execution. Those are T5 observations.
"""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from helpers import dynamic_switch

CFG_AUTO = {'enabled': True, 'chat_preselect': True, 'delegation_mode': 'auto',
            'dynamic_switch_enabled': True, 'dynamic_switch_threshold': 0.7,
            'dynamic_switch_consecutive': 2, 'dynamic_switch_cooldown_seconds': 30}
from types import SimpleNamespace as Row
from helpers.profile_catalog import snapshot

NAMES = ['default', 'developer', 'researcher', 'hacker', 'test-engineer']
PROFILES = snapshot([Row(name=n, enabled=True, description=n) for n in NAMES],
    scope=None, default='default',
    capabilities={'developer':['coding'], 'researcher':['research'], 'hacker':['security'],
                  'test-engineer':['testing']})


def test_gate_off_when_dynamic_disabled():
    cfg = CFG_AUTO.copy()
    cfg['dynamic_switch_enabled'] = False
    assert not dynamic_switch.should_dynamic_switch(cfg)


def test_gate_off_when_advise_mode():
    cfg = CFG_AUTO.copy()
    cfg['delegation_mode'] = 'advise'
    assert not dynamic_switch.should_dynamic_switch(cfg)


def test_gate_on_when_threshold_missing():
    """Missing threshold defers to decide()'s default; gate stays on."""
    cfg = CFG_AUTO.copy()
    del cfg['dynamic_switch_threshold']
    assert dynamic_switch.should_dynamic_switch(cfg)


def test_gate_on_when_all_set():
    assert dynamic_switch.should_dynamic_switch(CFG_AUTO)


def test_decide_low_confidence():
    profile, reason = dynamic_switch.decide('coding', 0.5, PROFILES, CFG_AUTO)
    assert profile is None
    assert 'confidence' in reason


def test_decide_good_confidence():
    profile, reason = dynamic_switch.decide('coding', 0.9, PROFILES, CFG_AUTO)
    assert profile == 'developer'


def test_decide_unknown_task_class():
    profile, reason = dynamic_switch.decide('creative', 0.9, PROFILES, CFG_AUTO)
    assert profile is None


def test_decide_task_class_no_match():
    profile, reason = dynamic_switch.decide('chat', 0.9, PROFILES, CFG_AUTO)
    assert profile is None


def test_decide_nan_confidence_keeps_current():
    profile, reason = dynamic_switch.decide('coding', float('nan'), PROFILES, CFG_AUTO)
    assert profile is None
    assert 'confidence' in reason


def test_consecutive_matching_first_only():
    """First matching judgment should NOT trigger switch."""
    state = dynamic_switch.new_state()
    assert dynamic_switch.should_switch(state, 'coding', 'developer', 0.9) is False


def test_consecutive_matching_second_triggers():
    """Second consecutive matching judgment SHOULD trigger switch."""
    state = dynamic_switch.new_state()
    state = dynamic_switch.record_match(state, 'coding', 'developer', 0.9)
    assert dynamic_switch.should_switch(state, 'coding', 'developer', 0.9) is True


def test_consecutive_breaks_on_change():
    """A changed class never counts as consecutive with the old one."""
    state = dynamic_switch.new_state()
    state = dynamic_switch.record_match(state, 'coding', 'developer', 0.9)
    # first research message: stored class is still coding -> must NOT switch
    assert dynamic_switch.should_switch(state, 'research', 'researcher', 0.9) is False
    state = dynamic_switch.record_match(state, 'research', 'researcher', 0.9)
    # second consecutive research message: approved policy says switch now
    assert dynamic_switch.should_switch(state, 'research', 'researcher', 0.9) is True


def test_second_consecutive_after_change_switches():
    """E2E regression: other -> coding -> coding switches on the 2nd coding."""
    state = dynamic_switch.new_state()
    assert dynamic_switch.should_switch(state, 'other', None, 0.9) is False
    state = dynamic_switch.record_match(state, 'other', None, 0.9)
    assert dynamic_switch.should_switch(state, 'coding', 'developer', 1.0) is False
    state = dynamic_switch.record_match(state, 'coding', 'developer', 1.0)
    # msg3: second consecutive coding judgment (conf 1.00 then 0.99 live)
    assert dynamic_switch.should_switch(state, 'coding', 'developer', 0.99) is True


def test_consecutive_tunable_honored():
    """dynamic_switch_consecutive=3 requires three total judgments."""
    state = dynamic_switch.new_state()
    state = dynamic_switch.record_match(state, 'coding', 'developer', 0.9)
    assert dynamic_switch.should_switch(
        state, 'coding', 'developer', 0.9, consecutive=3) is False  # 2 < 3
    state = dynamic_switch.record_match(state, 'coding', 'developer', 0.9)
    assert dynamic_switch.should_switch(
        state, 'coding', 'developer', 0.9, consecutive=3) is True  # 3 >= 3


def test_cooldown_prevents_switch():
    """Within cooldown, switch should NOT occur."""
    state = dynamic_switch.new_state()
    state = dynamic_switch.record_match(state, 'coding', 'developer', 0.9)
    state = dynamic_switch.record_match(state, 'coding', 'developer', 0.9)
    state['last_switch_time'] = 100
    state['last_switch_profile'] = 'developer'
    assert dynamic_switch.should_switch(state, 'coding', 'developer', 0.9, now=110) is False


def test_cooldown_allows_switch_after():
    """After cooldown, switch SHOULD occur."""
    state = dynamic_switch.new_state()
    state = dynamic_switch.record_match(state, 'coding', 'developer', 0.9)
    state = dynamic_switch.record_match(state, 'coding', 'developer', 0.9)
    state['last_switch_time'] = 100
    state['last_switch_profile'] = 'developer'
    assert dynamic_switch.should_switch(state, 'coding', 'developer', 0.9, now=140) is True


def test_class_flip_requires_new_streak():
    """A single flipped-class judgment must NOT switch (conservative policy)."""
    state = dynamic_switch.new_state()
    state = dynamic_switch.record_match(state, 'coding', 'developer', 0.9)
    state = dynamic_switch.record_match(state, 'coding', 'developer', 0.9)
    state['last_switch_time'] = 100
    state['last_switch_profile'] = 'developer'
    assert dynamic_switch.should_switch(state, 'security', 'hacker', 0.9, now=110) is False


def test_different_profile_bypasses_cooldown_after_new_streak():
    """Different target profile bypasses the same-profile cooldown."""
    state = dynamic_switch.new_state()
    state = dynamic_switch.record_match(state, 'coding', 'developer', 0.9)
    state = dynamic_switch.record_match(state, 'coding', 'developer', 0.9)
    state['last_switch_time'] = 100
    state['last_switch_profile'] = 'developer'
    state = dynamic_switch.record_match(state, 'security', 'hacker', 0.9)  # flip resets
    state = dynamic_switch.record_match(state, 'security', 'hacker', 0.9)  # streak=1
    assert dynamic_switch.should_switch(state, 'security', 'hacker', 0.9, now=110) is True


def test_state_decision_schema_is_stable_without_application_claim():
    state = dynamic_switch.new_state()
    state = dynamic_switch.record_match(state, 'coding', 'developer', 0.9)
    d = dynamic_switch.evaluate_state(
        state, 'coding', 'developer', 0.9, current_profile='agent0',
        cfg=CFG_AUTO, now=50, previous_profile='agent0')
    assert d.as_dict() == {
        'kind': 'dynamic_switch',
        'outcome': 'suggested',
        'reason_code': 'consecutive_ready',
        'previous_profile': 'agent0',
        'suggested_profile': 'developer',
        'confidence': 0.9,
        'flags': {
            'dynamic_switch_enabled': True,
            'delegation_mode': 'auto',
            'threshold': 0.7,
            'consecutive': 2,
            'cooldown_seconds': 30.0,
            'threshold_met': True,
        },
        'prerequisites': {
            'plugin_enabled': True,
            'dynamic_switch_enabled': True,
            'delegation_auto': True,
            'profile_available': None,
        },
        'streak': 2,
        'cooldown_blocked': False,
    }
    assert 'applied' not in d.as_dict()
    assert 'switched' not in d.as_dict()
    assert 'executed' not in d.as_dict()
    assert 'decision_id' not in d.as_dict()
    assert 'configuration_revision' not in d.as_dict()


def test_state_decision_requires_completed_consecutive_streak():
    state = dynamic_switch.new_state()
    state = dynamic_switch.record_match(state, 'coding', 'developer', 0.9)
    d = dynamic_switch.evaluate_state(
        state, 'coding', 'developer', 0.9, current_profile='agent0',
        cfg=CFG_AUTO, now=50)
    assert d.outcome == 'suggested'
    assert d.reason_code == 'consecutive_ready'
    assert d.suggested_profile == 'developer'
    assert d.streak == 2

    need_three = dict(CFG_AUTO, dynamic_switch_consecutive=3)
    d3 = dynamic_switch.evaluate_state(
        state, 'coding', 'developer', 0.9, current_profile='agent0',
        cfg=need_three, now=50)
    assert d3.outcome == 'retained'
    assert d3.reason_code == 'consecutive_incomplete'
    assert d3.streak == 2


def test_state_decision_retained_when_already_on_suggested():
    state = dynamic_switch.new_state()
    state = dynamic_switch.record_match(state, 'coding', 'developer', 0.9)
    d = dynamic_switch.evaluate_state(
        state, 'coding', 'developer', 0.9, current_profile='developer',
        cfg=CFG_AUTO, now=50)
    assert d.outcome == 'retained'
    assert d.reason_code == 'already_selected'
    assert d.suggested_profile == 'developer'


def test_state_decision_cooldown_blocks_same_target_only():
    state = dynamic_switch.new_state()
    state = dynamic_switch.record_match(state, 'coding', 'developer', 0.9)
    state['last_switch_profile'] = 'developer'
    state['last_switch_time'] = 40  # now=50, cooldown=30 -> blocked
    same = dynamic_switch.evaluate_state(
        state, 'coding', 'developer', 0.9, current_profile='agent0',
        cfg=CFG_AUTO, now=50)
    assert same.outcome == 'retained'
    assert same.reason_code == 'cooldown_active'
    assert same.cooldown_blocked is True

    state = dynamic_switch.record_match(state, 'security', 'hacker', 0.9)
    state = dynamic_switch.record_match(state, 'security', 'hacker', 0.9)
    different = dynamic_switch.evaluate_state(
        state, 'security', 'hacker', 0.9, current_profile='agent0',
        cfg=CFG_AUTO, now=50)
    assert different.outcome == 'suggested'
    assert different.cooldown_blocked is False


def test_state_decision_requires_metadata_and_marks_unknown_confidence():
    state = dynamic_switch.new_state()
    state = dynamic_switch.record_match(state, 'coding', 'developer', None)
    d = dynamic_switch.evaluate_state(
        state, 'coding', 'developer', None, current_profile='agent0',
        cfg=CFG_AUTO, now=50)
    assert d.outcome == 'retained'
    assert d.reason_code == 'confidence_unavailable'
    assert d.confidence is None

    missing = {'streak': 2, 'task_class': None, 'profile': 'developer',
               'last_switch_time': 0.0, 'last_switch_profile': None}
    d2 = dynamic_switch.evaluate_state(
        missing, 'coding', 'developer', 0.9, current_profile='agent0',
        cfg=CFG_AUTO, now=50)
    assert d2.outcome == 'failed'
    assert d2.reason_code == 'state_inconsistent'
    assert d2.suggested_profile is None


def test_state_decision_reports_disabled_and_prerequisite_failures():
    disabled = dict(CFG_AUTO, dynamic_switch_enabled=False)
    p = dynamic_switch.evaluate_state(
        dynamic_switch.new_state(), 'coding', 'developer', 0.9,
        current_profile='agent0', cfg=disabled)
    assert p.outcome == 'no-op'
    assert p.reason_code == 'dynamic_switch_disabled'

    advise = dict(CFG_AUTO, delegation_mode='advise')
    p2 = dynamic_switch.evaluate_state(
        dynamic_switch.new_state(), 'coding', 'developer', 0.9,
        current_profile='agent0', cfg=advise)
    assert p2.outcome == 'no-op'
    assert p2.reason_code == 'delegation_not_auto'

    noprofile = dict(CFG_AUTO, enabled=False)
    p3 = dynamic_switch.evaluate_state(
        dynamic_switch.new_state(), 'coding', 'developer', 0.9,
        current_profile='agent0', cfg=noprofile)
    assert p3.outcome == 'no-op'
    assert p3.reason_code == 'plugin_disabled'


def test_state_decision_target_profile_unavailable_fails_noop():
    state = dynamic_switch.new_state()
    state = dynamic_switch.record_match(state, 'testing', 'test-engineer', 0.9)
    d = dynamic_switch.evaluate_state(
        state, 'testing', 'test-engineer', 0.9, current_profile='agent0',
        cfg=CFG_AUTO, now=50, profiles=['default', 'developer'])
    assert d.outcome == 'failed'
    assert d.reason_code == 'profile_unavailable'
    assert d.suggested_profile is None


def test_state_decision_unverified_profiles_mark_availability_unknown_not_failed():
    state = dynamic_switch.new_state()
    state = dynamic_switch.record_match(state, 'coding', 'developer', 0.9)
    d = dynamic_switch.evaluate_state(
        state, 'coding', 'developer', 0.9, current_profile='agent0',
        cfg=CFG_AUTO, now=50)
    assert d.outcome == 'suggested'
    assert d.prerequisites['profile_available'] is None


def test_state_decision_first_observation_on_new_state_is_valid():
    d = dynamic_switch.evaluate_state(
        dynamic_switch.new_state(), 'coding', 'developer', 0.9,
        current_profile='agent0', cfg=CFG_AUTO, now=50)
    assert d.outcome == 'retained'
    assert d.reason_code == 'consecutive_incomplete'
    assert d.streak == 1
    assert d.next_state['streak'] == 1
    assert d.next_state['task_class'] == 'coding'


def test_state_decision_cross_chat_state_is_isolated_by_caller():
    a = dynamic_switch.new_state()
    b = dynamic_switch.new_state()
    a = dynamic_switch.record_match(a, 'coding', 'developer', 0.9)
    da = dynamic_switch.evaluate_state(
        a, 'coding', 'developer', 0.9, current_profile='agent0',
        cfg=CFG_AUTO, now=50)
    # B has no prior observation; its first judgment must stay retained.
    db = dynamic_switch.evaluate_state(
        b, 'research', 'researcher', 0.9, current_profile='agent0',
        cfg=CFG_AUTO, now=50)
    assert da.outcome == 'suggested' and da.reason_code == 'consecutive_ready'
    assert db.outcome == 'retained' and db.reason_code == 'consecutive_incomplete'
    assert da.next_state is not a and db.next_state is not b
    assert a is not b


def test_state_decision_next_state_is_observable_without_mutating_input():
    state = dynamic_switch.new_state()
    state = dynamic_switch.record_match(state, 'coding', 'developer', 0.9)
    before = dict(state)
    d = dynamic_switch.evaluate_state(
        state, 'coding', 'developer', 0.9, current_profile='agent0',
        cfg=CFG_AUTO, now=50)
    assert state == before, 'evaluate_state must not mutate caller state'
    assert d.next_state['streak'] == 2
    assert d.next_state['task_class'] == 'coding'
    assert d.next_state['profile'] == 'developer'


def test_legacy_decide_tuple_and_nan_are_preserved():
    profile, reason = dynamic_switch.decide('coding', 0.9, PROFILES, CFG_AUTO)
    assert isinstance(profile, str) and profile == 'developer'
    assert isinstance(reason, str)
    profile2, reason2 = dynamic_switch.decide(
        'coding', float('nan'), PROFILES, CFG_AUTO)
    assert profile2 is None and 'confidence' in reason2


if __name__ == '__main__':
    tests = [v for k, v in sorted(globals().items()) if k.startswith('test_')]
    failed = 0
    for t in tests:
        try:
            t()
            print(f'PASS {t.__name__}')
        except Exception as exc:
            failed += 1
            print(f'FAIL {t.__name__}: {type(exc).__name__}: {exc}')
    print(f'--- {len(tests) - failed}/{len(tests)} passed')
    sys.exit(1 if failed else 0)


def test_streak_resets_on_below_threshold_judgment():
    """A below-threshold judgment must break the consecutive streak."""
    state = dynamic_switch.new_state()
    # First coding judgment (streak becomes 1)
    state = dynamic_switch.record_match(state, 'coding', 'developer', 0.9)
    assert state['streak'] == 1
    # Below-threshold coding judgment should reset streak to 0
    d = dynamic_switch.evaluate_state(
        state, 'coding', 'developer', 0.4, current_profile='agent0', cfg=CFG_AUTO)
    assert d.outcome == 'retained'
    assert d.reason_code == 'confidence_below_threshold'
    assert d.next_state['streak'] == 0, 'streak must reset on non-qualifying judgment'
    assert d.next_state['task_class'] == 'coding'


def test_streak_resets_on_no_profile_match():
    """A no-profile-match judgment must break the consecutive streak."""
    state = dynamic_switch.new_state()
    state = dynamic_switch.record_match(state, 'coding', 'developer', 0.9)
    assert state['streak'] == 1
    # A task class with no matching profile should reset streak
    d = dynamic_switch.evaluate_state(
        state, 'creative', None, 0.9, current_profile='agent0', cfg=CFG_AUTO,
        profiles=PROFILES)
    assert d.outcome == 'retained'
    assert d.reason_code == 'no_profile_match'
    assert d.next_state['streak'] == 0, 'streak must reset on non-qualifying judgment'


def test_intervening_nonmatch_prevents_switch():
    """coding -> below-threshold coding -> coding must NOT trigger switch."""
    state = dynamic_switch.new_state()
    state = dynamic_switch.record_match(state, 'coding', 'developer', 0.9)
    d1 = dynamic_switch.evaluate_state(
        state, 'coding', 'developer', 0.4, current_profile='agent0', cfg=CFG_AUTO)
    assert d1.outcome == 'retained'
    state = d1.next_state
    d2 = dynamic_switch.evaluate_state(
        state, 'coding', 'developer', 0.9, current_profile='agent0', cfg=CFG_AUTO)
    assert d2.outcome == 'retained', 'intervening nonmatch breaks streak, no switch'
    assert d2.reason_code == 'consecutive_incomplete'


def test_independent_switch_upgrade_matrix():
    for mode in ('advise', 'auto'):
        for enabled in (False, True):
            old = dict(CFG_AUTO, delegation_mode=mode, dynamic_switch_enabled=enabled)
            migrated = dynamic_switch.migrate_switch_settings(old)
            assert migrated['dynamic_switch_enabled'] is (enabled and mode == 'auto')
            assert migrated['delegation_mode'] == mode and old['dynamic_switch_enabled'] is enabled
            for choice in (True, False):
                cfg = dict(migrated, dynamic_switch_enabled=choice)
                assert dynamic_switch.migrate_switch_settings(cfg) == cfg
                assert dynamic_switch.should_dynamic_switch(cfg) is choice
                state = dynamic_switch.record_match(dynamic_switch.new_state(), 'coding', 'developer', .9)
                result = dynamic_switch.evaluate_state(state, 'coding', 'developer', .9, cfg, current_profile='agent0', now=50)
                assert (result.outcome == 'suggested') is choice
                assert cfg['delegation_mode'] == mode
    for partial in ({}, {'dynamic_switch_enabled': True}, {'delegation_mode': 'auto'}):
        assert dynamic_switch.migrate_switch_settings(partial) == partial


def test_profile_names_are_not_capabilities():
    assert dynamic_switch.profile_for('coding', NAMES) is None
    assert dynamic_switch.decide('coding', .9, NAMES, CFG_AUTO)[0] is None
