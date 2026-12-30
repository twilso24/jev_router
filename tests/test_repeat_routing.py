"""Offline repeat calls through the real routing hook and intent judge."""
import asyncio
import sys
from types import SimpleNamespace as NS

from usr.plugins.jev_router.helpers import hot_reload, router, signals
from usr.plugins.jev_router.helpers.pool import PoolEntry


def test_repeat_after_input_budget_cache_miss(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, 'helpers.extension', NS(Extension=object))
    from usr.plugins.jev_router.extensions.python.chat_model_call_before import _10_jev_route as hook

    now = 100.0
    monkeypatch.setattr(signals, 'time', NS(monotonic=lambda: now))
    monkeypatch.setattr(hot_reload, 'ensure_watchdog', lambda: None)
    monkeypatch.setattr(router.breaker_mod, 'excluded_providers', lambda _: [])
    cfg = dict(enabled=True, jev_total_budget_s=5, jev_timeout_s=2)
    ctx = NS(id='repeat-session')
    entries = [PoolEntry('Efficient', 'chat', 'venice', 'first', ctx_length=8192),
               PoolEntry('Alternate', 'chat', 'openrouter', 'second', ctx_length=8192)]
    policy = tmp_path / 'routing-policy.yaml'
    baseline = 'auto_tune: false\nband_orders:\n  light: [Efficient, Alternate]\n'
    policy.write_text(baseline)
    monkeypatch.setattr(hook, 'PLUGIN_ROOT', tmp_path)
    monkeypatch.setattr(hook, 'DECISION_CACHE', {})
    monkeypatch.setattr(hook, '_plugin_cfg', lambda _: cfg)
    monkeypatch.setattr(hook, '_key_state', lambda _: 'active')
    monkeypatch.setattr(hook, '_pool_entries', lambda: entries)
    monkeypatch.setattr(hook, '_make_model_factory', lambda _: lambda e: e.preset_name)
    monkeypatch.setattr(hook, '_prepare_routed_model', lambda _, result, **kw: result.model)
    ext = hook.JevRouteChatCall.__new__(hook.JevRouteChatCall)
    ext.agent = NS(context=ctx)
    ext._jev_client = lambda: object()
    ext._jev_model = lambda: 'offline'
    ext._jev_credential = lambda: 'offline'
    ext._telemetry_path = lambda: None
    queries = []

    async def query(client, state, questions, model):
        queries.append((now, set(questions)))
        answers = {k: dict(type='choice', confidence=.99,
                           choice='unset' if k.endswith('_time') else 'unused')
                   for k in questions if k.startswith('intent_')}
        answers['intent_count']['choice'] = '0'
        answers.update(task_class=dict(type='choice', choice='chat', confidence=.99),
                       complexity=dict(type='score', score=.1),
                       vision_needed=dict(type='noul', noul=0),
                       delegate_worthy=dict(type='noul', noul=0))
        return {'answers': answers}

    monkeypatch.setattr(hook, '_jev_query_fn', query)

    def run(tokens):
        turn = dict(model='ORIGINAL', prepared_input_tokens=tokens, output_reserve=512,
                    messages=[NS(type='human', id='turn', content='Explain why the sky looks blue.')])
        asyncio.run(ext.execute(call_data=turn))
        return turn['model']

    signals.profile_budget(cfg, ctx, ('message_id', 'turn'))
    now += 1
    assert run(100) == 'Efficient'
    assert len(queries) == 1 and 'intent_count' in queries[0][1]
    assert hook.DECISION_CACHE
    now += 27.149
    repeat = run(200)
    assert len(queries) == 2, (repeat, queries)
    assert queries[-1][0] == now and 'intent_count' in queries[-1][1]
    assert repeat == 'Efficient'
    assert run(200) == 'Efficient' and len(queries) == 2

    # A changed policy must invalidate the cached decision, even for identical input.
    policy.write_text(baseline + 'provider_rules:\n  exclude: [venice]\n')
    assert run(200) == 'Alternate'
    assert len(queries) == 3
