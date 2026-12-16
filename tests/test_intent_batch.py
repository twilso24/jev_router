from usr.plugins.jev_router.helpers import fastpath, signals, jev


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
