import asyncio, agent
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
from usr.plugins.jev_router.extensions.python.chat_model_call_before import _10_jev_route as hook
from usr.plugins.jev_router.helpers import router, pool
from langchain_core.messages import HumanMessage
from pathlib import Path
from tempfile import TemporaryDirectory
async def probe():
    provider=NS(kwargs={}, unified_turn=AsyncMock(return_value=NS(response='returned',reasoning='', capability={})))
    a=agent.Agent.__new__(agent.Agent)
    a.context=NS(id='probe')
    a.number=0
    a.loop_data=agent.LoopData()
    a.set_data=lambda *args: None
    a.get_data=lambda *args: None
    a.get_chat_model=lambda:provider
    ext=hook.JevRouteChatCall.__new__(hook.JevRouteChatCall)
    ext.agent=a
    hook._plugin_cfg=lambda agent:dict(enabled=True,jev_api_key='offline')
    hook._pool_entries=lambda:[]
    ext._jev_client=lambda:object()
    ext._jev_model=lambda:'offline'
    ext._telemetry_path=lambda:None
    hook._instrument_kept_model=lambda *args,**kw:None
    trace=[]
    original=router.route
    async def traced(**kw):
        result=await original(**kw)
        trace.append((result.rule,result.reason))
        return result
    router.route=traced
    async def dispatch(name,*args,**kw):
        if name=='chat_model_call_before' and blocked:
            await ext.execute(**kw)
    agent.extension.call_extensions_async=dispatch
    with TemporaryDirectory() as tmp:
        hook.PLUGIN_ROOT=Path(tmp)
        for blocked in (False, True):
            provider.unified_turn.reset_mock()
            result=await a.call_chat_model_turn([HumanMessage('Explain a complex system')])
            print('empty pool hook:',blocked,'calls',provider.unified_turn.await_count,'response',result.response,'trace',trace)
asyncio.run(probe())
