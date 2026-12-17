"""Offline framework integration. Run in a disposable process, never on a live agent."""
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import agent
from helpers.llm_result import LLMResult
from langchain_core.messages import HumanMessage
from tools.response import ResponseTool
from usr.plugins.jev_router.extensions.python.chat_model_call_before import _10_jev_route as hook
from usr.plugins.jev_router.helpers.pool import PoolEntry
assert Path(hook.__file__).resolve().is_relative_to(Path(__file__).resolve().parents[1])


async def probe(mode, denied, root, scenario="normal"):
    result = LLMResult.non_llm()
    result.response = json.dumps({'tool_name': 'response', 'tool_args': {'text': 'allowed'}})
    provider = NS(kwargs={'a0_api_mode': mode}, unified_turn=AsyncMock(return_value=result))
    log = Mock()
    a = agent.Agent.__new__(agent.Agent)
    a.context = NS(id='probe', log=log, task=None)
    a.agent_name = 'probe'
    a.number = 0
    a.last_user_message = None
    a.data = {}
    a.get_chat_model = lambda: provider
    a.handle_intervention = AsyncMock()
    a.prepare_prompt = AsyncMock(return_value=[HumanMessage('hello')])
    a.hist_add_ai_response = Mock()
    a.get_tool = lambda **kw: ResponseTool(agent=a, **kw) if kw['name'] == 'response' else None
    ext = hook.JevRouteChatCall.__new__(hook.JevRouteChatCall)
    ext.agent = a
    hook.PLUGIN_ROOT = root
    hook._plugin_cfg = lambda _: dict(enabled=True, jev_api_key='offline')
    # keyless = a previously configured key is now missing: fail closed.
    hook._key_state = lambda cfg: 'missing' if scenario == 'keyless' else 'active'
    hook._pool_entries = lambda: [PoolEntry('Only', 'chat', 'private', 'm',
                                         ctx_length=None if scenario == 'unknown_window' else 8192)]
    def construct(entry):
        if scenario == 'policy_change':
            (root / 'routing-policy.yaml').write_text('provider_rules: {exclude: [private]}\n')
        return provider
    hook._make_model_factory = lambda _: construct
    hook._prepare_routed_model = lambda ext, route, **kw: route.model
    ext._jev_client = lambda: object()
    ext._jev_model = lambda: 'offline'
    ext._telemetry_path = lambda: None
    (root / 'routing-policy.yaml').write_text('provider_rules: {exclude: [private]}\n' if denied and scenario not in ("policy_change", "unknown_window") else '{}\n')
    turns = []

    async def dispatch(name, *args, **kw):
        if name == 'chat_model_call_before':
            turns.append(name)
            assert len(turns) == 1, 'retry'
            await ext.execute(**kw)

    async def fail(stage, error):
        raise error

    a.handle_exception = fail
    agent.extension.call_extensions_async = dispatch
    agent.build_responses_function_tools = Mock(return_value=([], {}))
    answer = await asyncio.wait_for(a.monologue(), 5)
    visible = [c.kwargs['content'] for c in log.log.call_args_list if c.kwargs.get('type') == 'response']
    print(mode, denied, provider.unified_turn.await_count, visible)
    assert len(turns) == 1 and visible == [answer]
    assert agent.build_responses_function_tools.call_count == int(mode == 'responses')
    assert provider.unified_turn.await_count == int(not denied)
    if scenario == 'unknown_window':
        assert 'context window' in answer
    if denied:
        local = a.hist_add_ai_response.call_args.kwargs['llm_result']
        assert not local.usage and not local.response_id and local.state == 'off'
        assert 'eligible' in answer and 'private' not in answer
    else:
        assert answer == 'allowed'


if __name__ == '__main__':
    with TemporaryDirectory() as tmp:
        for mode in ('chat', 'responses'):
            for denied in (False, True, True, False):
                asyncio.run(probe(mode, denied, Path(tmp)))
            for scenario in ('policy_change', 'keyless', 'unknown_window'):
                asyncio.run(probe(mode, True, Path(tmp), scenario))
