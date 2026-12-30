from usr.plugins.jev_router.helpers import fastpath, signals, jev


def _empty_batch():
    questions = signals.intent_questions({'provider:Orion'})
    answers = {key: dict(type='choice', confidence=.99,
                         choice='unset' if key.endswith('_time') else 'unused')
               for key in questions}
    answers['intent_count']['choice'] = '0'
    return questions, answers


def test_zero_intents_with_unset_times():
    questions, answers = _empty_batch()
    assert signals.decode_intents(questions, answers) == ()


def test_partial_batch_with_unset_times_keeps_exclusion():
    questions, answers = _empty_batch()
    answers['intent_count']['choice'] = '1'
    answers['intent_1_effect']['choice'] = 'exclude'
    answers['intent_1_target']['choice'] = 'provider:Orion'
    answers['intent_1_scope']['choice'] = 'request'
    assert signals.decode_intents(questions, answers) == (
        signals.RoutingIntent('exclude', 'provider:Orion', 'request', 'unset'),)
    answers['intent_1_time']['choice'] = 'unused'
    assert signals.decode_intents(questions, answers) is None


def test_unused_slots_still_require_complete_consistent_answers():
    questions, answers = _empty_batch()
    for field, choice in [('effect', 'exclude'), ('target', 'provider:Orion'),
                          ('scope', 'request'), ('time', 'day_end')]:
        key = 'intent_3_' + field
        bad = {**answers, key: dict(answers[key], choice=choice)}
        assert signals.decode_intents(questions, bad) is None
    answers['intent_3_time']['confidence'] = 1.5
    assert signals.decode_intents(questions, answers) is None
    del answers['intent_3_time']
    assert signals.decode_intents(questions, answers) is None


def test_live_typeasked_unused_slots_with_low_confidence_time_decode():
    questions, answers = _empty_batch()
    for n in (1, 2, 3):
        answers[f'intent_{n}_effect'].update(choice='unused', confidence=0.82)
        answers[f'intent_{n}_target'].update(choice='unused', confidence=0.80)
        answers[f'intent_{n}_scope'].update(choice='unused', confidence=0.62)
        answers[f'intent_{n}_time'].update(choice='unset', confidence=0.46)
    assert signals.decode_intents(questions, answers) == ()


def test_used_slot_low_confidence_still_requires_clarification():
    questions, answers = _empty_batch()
    answers['intent_count']['choice'] = '1'
    answers['intent_1_effect'].update(choice='exclude', confidence=0.9)
    answers['intent_1_target'].update(choice='provider:Orion', confidence=0.9)
    answers['intent_1_scope'].update(choice='request', confidence=0.9)
    answers['intent_1_time'].update(choice='unset', confidence=0.46)
    assert signals.decode_intents(questions, answers) is None
    answers['intent_1_time']['confidence'] = 0.7
    assert signals.decode_intents(questions, answers) == (
        signals.RoutingIntent('exclude', 'provider:Orion', 'request', 'unset'),)


def test_intent_count_confidence_and_range_are_enforced():
    questions, answers = _empty_batch()
    answers['intent_count']['confidence'] = 0.5
    assert signals.decode_intents(questions, answers) is None
    answers['intent_count']['confidence'] = 0.99
    answers['intent_3_time']['confidence'] = 'high'
    assert signals.decode_intents(questions, answers) is None
    answers['intent_3_time']['confidence'] = -0.1
    assert signals.decode_intents(questions, answers) is None


def test_short_tasks_need_judgment():
    for text in ('Traduce esto', 'Continue', 'No Orion', 'Fix', '继续'):
        assert not fastpath.is_trivial(text)


def test_compound_choices():
    from typesafe_sdk._schemas.models import ChoiceQuestion
    import msgspec
    questions = signals.intent_questions({'provider:Orion', 'preset:Blue'})
    jev.validate_request({'message': 'test'}, questions)
    for q in questions.values():
        msgspec.convert(q, type=ChoiceQuestion)
    values = {'count': '2', '1_effect': 'exclude', '1_target': 'provider:Orion',
              '1_scope': 'conversation', '1_time': 'day_end', '2_effect': 'prefer',
              '2_target': 'preset:Blue', '2_scope': 'request', '2_time': 'unset'}
    answers = {k: dict(type='choice', choice=values.get(k[7:], 'unused'), confidence=.99) for k in questions}
    decode = lambda: signals.decode_intents(questions, answers)
    assert [op.target for op in decode()] == ['provider:Orion', 'preset:Blue']
    for field, value in [('count','overflow'), ('1_target','provider:Other'), ('2_scope','unclear'), ('3_effect','exclude')]:
        key = 'intent_' + field
        original = answers[key]['choice']
        answers[key]['choice'] = value
        assert decode() is None
        answers[key]['choice'] = original
    del answers['intent_2_time']
    assert decode() is None


def test_intent_questions_distinguish_tool_durations_from_routing_directives():
    questions = signals.intent_questions(
        {'provider:Orion'}, ['elapsed:8:seconds'])
    count_prompt = questions['intent_count']['instructions']
    assert 'tool' in count_prompt and 'not routing directives' in count_prompt
    for field in ('effect', 'target', 'scope', 'time'):
        prompt = questions['intent_1_' + field]['instructions']
        assert 'tool or task' in prompt or 'tool instructions' in prompt
    time_prompt = questions['intent_1_time']['instructions']
    assert 'never for a duration that is a tool or task parameter' in time_prompt


def test_plain_message_with_tool_duration_does_not_ask_for_clarification(tmp_path):
    import asyncio
    from usr.plugins.jev_router.helpers import router
    from usr.plugins.jev_router.helpers.pool import PoolEntry
    from usr.plugins.jev_router.helpers.signals import Signals
    entries = [PoolEntry('Blue', 'chat', 'Orion', 'ModelX'),
               PoolEntry('Efficiency', 'chat', 'zai_coding', 'ModelY')]
    message = ('Please use the wait tool for 8 seconds, then tell me why the '
               'sky looks blue in one sentence.')
    seen = []

    async def query(client, state, questions, model):
        seen.append(set(questions))
        assert state['message'] == message
        answers = {k: dict(type='choice', confidence=.99,
                           choice='unset' if k.endswith('_time') else 'unused')
                   for k in questions if k.startswith('intent_')}
        answers['intent_count']['choice'] = '0'
        answers.update(task_class=dict(type='choice', choice='chat', confidence=.99),
                       complexity=dict(type='score', score=.1),
                       vision_needed=dict(type='noul', noul=0),
                       delegate_worthy=dict(type='noul', noul=0))
        return {'answers': answers}

    result = asyncio.run(router.route(
        cfg={'enabled': True, 'jev_timeout_s': 2.0, 'delegation_threshold': 0.6},
        entries=entries, policy_path=tmp_path / 'p.yaml', message=message,
        attachments=[], query_fn=query, client=object(), jev_model='jev-latest',
        model_factory=lambda e: f'MODEL[{e.preset_name}]',
        telemetry_path=tmp_path / 't.db'))
    assert len(seen) == 1 and 'intent_count' in seen[0]
    assert result.rule != 'clarify_intent', result.reason
    assert result.model is not None and result.model.startswith('MODEL[')
    assert result.band and result.entry is not None



def test_one_batch_with_dynamic_targets():
    import asyncio
    from usr.plugins.jev_router.helpers.pool import PoolEntry
    calls = []
    async def query(client, state, questions, model):
        calls.append(questions)
        jev.validate_request(state, questions)
        answers = {k: dict(type='choice', choice='unused', confidence=.99)
                   for k in questions if k.startswith('intent_')}
        answers.update(task_class=dict(type='choice', choice='coding', confidence=.9),
                       complexity=dict(type='score', score=1),
                       vision_needed=dict(type='noul', noul=0), delegate_worthy=dict(type='noul', noul=0))
        for field, value in dict(count='1', **{'1_target':'provider:Orion', '1_effect':'exclude',
                '1_scope':'request', '1_time':'unset'}).items():
            answers['intent_'+field]['choice'] = value
        return {'answers':answers}
    result = asyncio.run(signals.judge('Skip Orion', [], query, None, 'jev',
            pool_entries=[PoolEntry('Blue','chat','Orion','ModelX')], interpret=True))
    assert len(calls) == 1 and 'task_class' in calls[0]
    assert result.intents == (signals.RoutingIntent('exclude','provider:Orion','request','unset'),)
