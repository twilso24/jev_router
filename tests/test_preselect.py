"""Pre-selection pure logic: gates, request parsing, mapping, decide, run.

RED first: helpers/preselect.py does not exist yet.
Run: cd /a0 && /opt/venv-a0/bin/python <this file>
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from helpers import preselect

CFG_AUTO = {'enabled': True, 'chat_preselect': True, 'delegation_mode': 'auto'}
CFG_ADVISE = {'enabled': True, 'chat_preselect': True, 'delegation_mode': 'advise'}
from types import SimpleNamespace as Row
from helpers.profile_catalog import snapshot

NAMES = ['default', 'developer', 'researcher', 'hacker', 'agent0']
PROFILES = snapshot([Row(name=n, enabled=True, description=n) for n in NAMES],
    scope=None, default='agent0',
    capabilities={'developer':['coding'], 'researcher':['research'], 'hacker':['security']})


def test_gate_off_when_disabled():
    assert not preselect.should_preselect({'enabled': False, 'chat_preselect': True, 'delegation_mode': 'auto'})

def test_gate_off_when_preselect_disabled():
    assert not preselect.should_preselect({'enabled': True, 'chat_preselect': False, 'delegation_mode': 'auto'})

def test_gate_on_in_advise_mode():
    # chat_preselect owns profile selection; it must not depend on delegation_mode.
    assert preselect.should_preselect(CFG_ADVISE)

def test_gate_on_without_delegation_mode():
    assert preselect.should_preselect({'enabled': True, 'chat_preselect': True})

def test_gate_on_when_all_set():
    assert preselect.should_preselect(CFG_AUTO)

def test_gate_tolerates_missing_keys():
    assert not preselect.should_preselect({})


def test_parse_new_chat_message():
    msg, explicit = preselect.parse_request({'message': 'fix this python bug'})
    assert msg == 'fix this python bug'
    assert explicit is None

def test_parse_skips_existing_context():
    msg, explicit = preselect.parse_request({'message': 'hi', 'context_id': 'abc'})
    assert msg == ''

def test_parse_reports_explicit_profile():
    msg, explicit = preselect.parse_request({'message': 'hi', 'agent_profile': 'researcher'})
    assert msg == 'hi'
    assert explicit == 'researcher'

def test_parse_tolerates_none():
    assert preselect.parse_request(None) == ('', None)


def test_profile_for_known_class():
    assert preselect.profile_for('coding', PROFILES) == 'developer'

def test_profile_for_missing_profile_returns_none():
    assert preselect.profile_for('testing', PROFILES) is None  # test-engineer not in list

def test_profile_for_unknown_class_returns_none():
    assert preselect.profile_for('chat', PROFILES) is None

def test_profile_for_empty_available():
    assert preselect.profile_for('coding', []) is None


def test_decide_chat_class_falls_back_to_agent0():
    profile, reason = preselect.decide('chat', 0.99, PROFILES, CFG_AUTO)
    assert profile == 'agent0'
    assert 'chat' in reason

def test_decide_low_confidence_falls_back_to_agent0():
    profile, reason = preselect.decide('coding', 0.3, PROFILES, CFG_AUTO)
    assert profile == 'agent0'
    assert 'confidence' in reason

def test_decide_low_confidence_skips():
    profile, reason = preselect.decide('coding', 0.3, PROFILES, CFG_AUTO)
    assert profile == 'agent0'
    assert 'confidence' in reason

def test_decide_good_confidence_selects():
    profile, reason = preselect.decide('coding', 0.9, PROFILES, CFG_AUTO)
    assert profile == 'developer'
    assert 'developer' in reason

def test_decide_confidence_threshold_boundary():
    assert preselect.decide('coding', 0.5, PROFILES, CFG_AUTO)[0] == 'developer'


def _fake_query(choice='coding', conf=0.9):
    async def q(client, state, questions, model):
        return {'answers': {'task_class': {'choice': choice, 'confidence': conf}},
                'model': 'jev-latest', 'usage': {}}
    return q


def test_run_success_returns_profile():
    profile, reason = asyncio.run(preselect.run(
        'refactor this module', CFG_AUTO, _fake_query(), object(), 'jev-latest', PROFILES, 2.0))
    assert profile == 'developer'

def test_run_query_failure_falls_back_to_agent0():
    async def boom(client, state, questions, model):
        raise RuntimeError('jev down')
    profile, reason = asyncio.run(preselect.run(
        'x', CFG_AUTO, boom, object(), 'jev-latest', PROFILES, 2.0))
    assert profile == 'agent0'
    assert 'jev query failed' in reason

def test_run_timeout_falls_back_to_agent0():
    async def slow(client, state, questions, model):
        await asyncio.sleep(5)
    profile, reason = asyncio.run(preselect.run(
        'x', CFG_AUTO, slow, object(), 'jev-latest', PROFILES, 0.1))
    assert profile == 'agent0'
    assert 'jev query failed' in reason

def test_run_bad_answer_keeps_default():
    async def weird(client, state, questions, model):
        return {'answers': {'task_class': {'choice': None}}}
    profile, reason = asyncio.run(preselect.run(
        'x', CFG_AUTO, weird, object(), 'jev-latest', PROFILES, 2.0))
    assert profile == 'agent0'


def test_outcome_schema_is_stable_and_never_claims_application_or_execution():
    outcome = preselect.decide_outcome(
        'coding', 0.9, PROFILES, CFG_AUTO, previous_profile='agent0')
    assert outcome.as_dict() == {
        'kind': 'preselect',
        'outcome': 'selected',
        'reason_code': 'task_profile_match',
        'previous_profile': 'agent0',
        'suggested_profile': 'developer',
        'confidence': 0.9,
        'flags': {
            'enabled': True,
            'chat_preselect': True,
            'confidence_threshold': preselect.CONFIDENCE_THRESHOLD,
        },
        'prerequisites': {'plugin_enabled': True, 'chat_preselect': True},
    }
    assert 'effective_profile' not in outcome.as_dict()
    assert 'decision_id' not in outcome.as_dict()
    assert 'configuration_revision' not in outcome.as_dict()
    assert 'applied' not in outcome.as_dict()
    assert 'executed' not in outcome.as_dict()


def test_outcome_retained_when_previous_matches_selected_profile():
    outcome = preselect.decide_outcome(
        'coding', 0.9, PROFILES, CFG_AUTO, previous_profile='developer')
    assert outcome.outcome == 'retained'
    assert outcome.reason_code == 'already_selected'
    assert outcome.suggested_profile == 'developer'
    assert outcome.previous_profile == 'developer'


def test_outcome_low_confidence_selects_documented_agent0_fallback():
    outcome = preselect.decide_outcome(
        'coding', 0.3, PROFILES, CFG_AUTO, previous_profile='researcher')
    assert outcome.outcome == 'selected'
    assert outcome.reason_code == 'low_confidence_fallback'
    assert outcome.suggested_profile == 'agent0'
    assert outcome.confidence == 0.3


def test_outcome_chat_class_selects_agent0_fallback():
    outcome = preselect.decide_outcome('chat', 0.99, PROFILES, CFG_AUTO)
    assert outcome.outcome == 'selected'
    assert outcome.reason_code == 'chat_fallback'
    assert outcome.suggested_profile == 'agent0'


def test_outcome_confidence_threshold_inclusive_and_none_explicit():
    at_boundary = preselect.decide_outcome(
        'coding', 0.5, PROFILES, CFG_AUTO, previous_profile='agent0')
    assert at_boundary.outcome == 'selected'
    assert at_boundary.reason_code == 'task_profile_match'
    below = preselect.decide_outcome(
        'coding', 0.49, PROFILES, CFG_AUTO, previous_profile='agent0')
    assert below.outcome == 'selected'
    assert below.reason_code == 'low_confidence_fallback'
    assert below.suggested_profile == 'agent0'
    missing = preselect.decide_outcome('coding', None, PROFILES, CFG_AUTO)
    assert missing.confidence is None
    assert missing.reason_code == 'confidence_unavailable_fallback'
    assert missing.suggested_profile == 'agent0'


def test_outcome_unavailable_profiles_fail_without_execution_claim():
    missing_target = preselect.decide_outcome(
        'testing', 0.9, PROFILES, CFG_AUTO, previous_profile='agent0')
    assert missing_target.outcome == 'failed'
    assert missing_target.reason_code == 'profile_unavailable'
    assert missing_target.suggested_profile is None
    missing_default = preselect.decide_outcome(
        'chat', 0.9, ['developer'], CFG_AUTO, previous_profile='developer')
    assert missing_default.outcome == 'failed'
    assert missing_default.reason_code == 'fallback_unavailable'


def test_outcome_disabled_and_manual_explicit_precedence():
    disabled = preselect.outcome_for_request(
        {'message': 'fix this'},
        {'enabled': True, 'chat_preselect': False}, PROFILES)
    assert disabled.outcome == 'no-op'
    assert disabled.reason_code == 'chat_preselect_disabled'
    assert disabled.suggested_profile is None
    manual = preselect.outcome_for_request(
        {'message': 'fix this', 'agent_profile': 'researcher'}, CFG_AUTO, PROFILES)
    assert manual.outcome == 'selected'
    assert manual.reason_code == 'manual_profile'
    assert manual.suggested_profile == 'researcher'
    manual_disabled = preselect.outcome_for_request(
        {'message': 'fix this', 'agent_profile': 'researcher'},
        {'enabled': False, 'chat_preselect': False}, PROFILES)
    assert manual_disabled.outcome == 'selected'
    assert manual_disabled.reason_code == 'manual_profile'
    assert manual_disabled.suggested_profile == 'researcher'
    existing = preselect.outcome_for_request(
        {'message': 'fix this', 'context_id': 'chat-a'}, CFG_AUTO, PROFILES)
    assert existing.outcome == 'no-op'
    assert existing.reason_code == 'existing_chat'
    eligible = preselect.outcome_for_request(
        {'message': 'fix this'}, CFG_AUTO, PROFILES)
    assert eligible is None, 'an eligible request still needs a Jev judgment'


def test_outcome_fit_and_delegation_controls_do_not_gate_profile_choice():
    cfg = dict(CFG_AUTO, fit_enabled=False, fit_min_confidence=0.99,
               delegation_auto_execute=True, delegation_auto_execute_floor=0.8)
    outcome = preselect.decide_outcome('coding', 0.9, PROFILES, cfg)
    assert outcome.suggested_profile == 'developer'
    assert 'fit_enabled' not in outcome.flags
    assert 'delegation_auto_execute' not in outcome.flags


def _outcome_query(choice='coding', confidence=0.9):
    async def query(client, state, questions, model):
        return {'answers': {'task_class': {
            'choice': choice, 'confidence': confidence}}}
    return query


def test_run_outcome_timeout_selects_documented_agent0_fallback():
    async def slow(client, state, questions, model):
        await asyncio.sleep(5)
    outcome = asyncio.run(preselect.run_outcome(
        'x', CFG_AUTO, slow, object(), 'jev-latest', PROFILES, 0.01,
        previous_profile='researcher'))
    assert outcome.outcome == 'selected'
    assert outcome.reason_code == 'query_timeout'
    assert outcome.previous_profile == 'researcher'
    assert outcome.suggested_profile == 'agent0'
    assert outcome.confidence is None


def test_run_outcome_query_error_and_malformed_response_are_distinct():
    async def error(client, state, questions, model):
        raise RuntimeError('offline fixture')
    error_outcome = asyncio.run(preselect.run_outcome(
        'x', CFG_AUTO, error, object(), 'jev-latest', PROFILES, 1))
    assert error_outcome.outcome == 'selected'
    assert error_outcome.reason_code == 'query_error'
    assert error_outcome.suggested_profile == 'agent0'
    malformed = asyncio.run(preselect.run_outcome(
        'x', CFG_AUTO, _outcome_query(choice=None, confidence=None),
        object(), 'jev-latest', PROFILES, 1))
    assert malformed.outcome == 'selected'
    assert malformed.reason_code == 'malformed_response'
    assert malformed.suggested_profile == 'agent0'
    assert malformed.confidence is None


def test_legacy_run_adapter_still_returns_tuple_and_agent0_on_errors():
    async def error(client, state, questions, model):
        raise RuntimeError('offline fixture')
    legacy = asyncio.run(preselect.run(
        'x', CFG_AUTO, error, object(), 'jev-latest', PROFILES, 1))
    assert isinstance(legacy, tuple) and len(legacy) == 2
    assert legacy[0] == 'agent0'
    detailed = asyncio.run(preselect.run_outcome(
        'x', CFG_AUTO, error, object(), 'jev-latest', PROFILES, 1))
    assert detailed.outcome == 'selected'
    assert detailed.suggested_profile == legacy[0] == 'agent0'
    assert detailed.reason_code == 'query_error'


def test_registry_specialist_revalidation():
    from types import SimpleNamespace as Row
    from helpers.profile_catalog import snapshot
    rows = [Row(name='maker', description='Build software', enabled=True),
            Row(name='developer', description='Disabled', enabled=False)]
    def read(scope='alpha'):
        return snapshot(rows, scope=scope, default='developer', capabilities={'maker': ['coding']})
    offered = read()
    assert offered.default is None
    assert preselect.profile_for('coding', offered) == 'maker'
    assert offered.accept('maker', read()) == 'maker'
    assert offered.accept('developer', read()) is None
    assert offered.accept('maker', read('beta')) is None
    rows[0].description = 'Changed'
    assert offered.accept('maker', read()) is None
    rows[0].enabled = False
    assert preselect.profile_for('coding', read()) is None
    rows.clear()
    assert offered.accept('maker', read()) is None


def test_catalog_default_and_ambiguity():
    from types import SimpleNamespace as Row
    from helpers.profile_catalog import snapshot
    rows = [Row(name=n, description=n, enabled=True) for n in ('a', 'b', 'main', 'agent0')]
    catalog = snapshot(rows, scope=None, default='main', capabilities={'a':['coding'], 'b':['coding']})
    assert preselect.profile_for('coding', catalog) is None
    assert preselect.decide('chat', 1, catalog, CFG_AUTO)[0] == 'main'
    assert preselect.decide_outcome('chat', 1, catalog, CFG_AUTO).suggested_profile == 'main'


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


def test_profile_names_are_not_capabilities():
    assert preselect.profile_for('coding', NAMES) is None
    assert preselect.decide('coding', .9, NAMES, CFG_AUTO)[0] is None


def test_preselect_task_class_reused_by_routing():
    async def run():
        from helpers import signals
        ctx, client = object(), object()
        calls = []

        async def query(c, state, questions, model):
            calls.append(list(questions))
            return {'answers': {
                'task_class': {'type': 'choice', 'choice': 'coding',
                               'confidence': 0.9},
                'complexity': {'type': 'score', 'score': 1.0},
                'vision_needed': {'type': 'noul', 'noul': 0.0},
                'delegate_worthy': {'type': 'noul', 'noul': 0.0},
            }}

        outcome = await preselect.run_outcome(
            'review this module', {'enabled': True}, query, client, 'm',
            [], 5.0, classification_context=ctx, delivery_id='d1',
            credential='cred')
        assert outcome is not None and len(calls) == 1
        sig = await signals.judge(
            'review this module', [], query, client, 'm',
            delivery_id='d1', classification_context=ctx, credential='cred')
        assert sig is not None and sig.task_class == 'coding'
        assert len(calls) == 2
        assert 'task_class' not in calls[-1]

    asyncio.run(run())
