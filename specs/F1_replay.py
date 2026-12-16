"""Opt-in F1 replay. Use only in a disposable, offline checkout (see specs)."""
import asyncio
from collections import Counter
from datetime import datetime
import json
import math
import os
from pathlib import Path
import sqlite3
from time import perf_counter
from types import SimpleNamespace as NS

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
TASK = 'Review this Python function for correctness.'
CFG = dict(enabled=True, chat_preselect=True, dynamic_switch_enabled=True,
           delegation_mode='auto', jev_timeout_s=2, obs_shadow_enabled=False)


def setup(tmp_path, monkeypatch):
    if os.getenv('JEV_F1') not in ('smoke', 'full'):
        pytest.skip('JEV_F1=full requires an offline disposable checkout')
    assert Path('/a0/usr/plugins/jev_router').resolve() == ROOT
    assert set(os.listdir('/sys/class/net')) == {'lo'}, 'use a network-disabled sibling'
    monkeypatch.syspath_prepend('/a0')
    monkeypatch.setenv('JEV_ROUTER_DEBUG_LOG', str(tmp_path / 'debug.log'))
    import helpers
    import typesafe_sdk
    from usr.plugins.jev_router.helpers import (
        circuit_breaker, dynamic_switch, jev, pool, schedules, telemetry, webui_data)
    from usr.plugins.jev_router.extensions.python.chat_model_call_before import _10_jev_route as hook
    from usr.plugins.jev_router.extensions.python.user_message_ui import (
        _10_jev_preselect as pre, _20_jev_dynamic_switch as switch)
    assert hook.PLUGIN_ROOT.resolve() == ROOT
    assert Path(pool.__file__).resolve().is_relative_to(ROOT)
    r = NS(root=tmp_path, hook=hook, pre=pre, switch=switch, ds=dynamic_switch,
           breaker=circuit_breaker, db=tmp_path / 'events.db', tel=telemetry,
           panel=webui_data, counts=Counter(), hour=12, fault=None)
    patch = monkeypatch.setattr
    patch(helpers, 'plugins', NS(get_plugin_config=lambda *args: CFG), raising=False)
    patch(helpers, 'settings', NS(get_settings=lambda: {'agent_profile': 'agent0'}), raising=False)
    patch(helpers, 'subagents', NS(get_agents_list=lambda project_name=None: [
        NS(name='agent0', enabled=True, description='General assistant')]), raising=False)
    patch(hook, 'PLUGIN_ROOT', tmp_path)
    patch(hook, '_pool_entries', lambda: pool.load_pool(tmp_path / 'models.yaml').entries)
    patch(hook, '_make_model_factory', lambda ext: lambda entry: entry)
    patch(hook, '_prepare_routed_model', lambda ext, result, **kw: result.model)
    patch(hook.JevRouteChatCall, '_telemetry_path', lambda self: r.db)
    patch(jev, 'resolve_api_key', lambda *args: 'offline')
    patch(jev, 'get_client', lambda *args: object())
    from contextlib import nullcontext
    patch(typesafe_sdk, 'AsyncTypeSafeClient', lambda **kw: nullcontext(object()))
    patch(schedules, 'datetime', NS(now=lambda: datetime(2026, 1, 5, r.hour)))
    patch(circuit_breaker, 'time', NS(time=lambda: 1767614400))
    patch(hook, 'DECISION_CACHE', {})
    patch(switch, '_SEEN', {})
    patch(circuit_breaker, '_STATES', {})
    load, connect = yaml.safe_load, sqlite3.connect

    def parse(*args, **kw):
        r.counts['yaml'] += 1
        return load(*args, **kw)

    def observe(sql):
        if sql.lstrip().lower().startswith('pragma table_info'):
            r.counts['schema'] += 1

    def open_db(*args, **kw):
        db = connect(*args, **kw)
        db.set_trace_callback(observe)
        r.counts['db'] += 1
        return db

    async def query(client, state, questions, model, **kw):
        r.counts['judge' if 'attachments' in state else 'profile'] += 1
        await asyncio.sleep(0)
        if r.fault:
            raise r.fault()
        answers = {
            **{k:dict(type='choice', choice='0' if k=='intent_count' else 'unused', confidence=.99) for k in questions if k.startswith('intent_')},
            'task_class': dict(type='choice', choice='coding', confidence=.99),
            'complexity': dict(type='score', score=.5),
            'vision_needed': dict(type='noul', noul=float(bool(state.get('attachments')))),
            'delegate_worthy': dict(type='noul', noul=0.)}
        if 'profile' in questions:
            answers['profile'] = dict(type='choice', choice='agent0', confidence=.99)
        return {'answers': {name: answers[name] for name in questions if name in answers}}

    patch(yaml, 'safe_load', parse)
    patch(sqlite3, 'connect', open_db)
    patch(jev, 'query', query)
    return r


def reset(r, size):
    r.hook.DECISION_CACHE.clear()
    r.switch._SEEN.clear()
    r.breaker.reset()
    r.hour, r.fault = 12, None
    r.db.unlink(missing_ok=True)
    (r.root / 'wire-state.json').unlink(missing_ok=True)
    names = [f'M{i}' for i in range(size)]
    catalog = [dict(name=name, chat=dict(provider=f'p{i}', name=name, ctx_length=128000, vision=i > 0))
               for i, name in enumerate(names)]
    (r.root / 'models.yaml').write_text(yaml.safe_dump(catalog))
    r.policy = r.root / 'routing-policy.yaml'
    r.policy.write_text(yaml.safe_dump(dict(
        auto_tune=False, band_orders={key: names[:] for key in ('light', 'medium', 'heavy')},
        schedules=[dict(name='pause', window='13:00-14:00', exclude=['p0'])])))
    r.counts.clear()


async def deliver(r, case, i, history=(), image=False, session=None, anonymous=False):
    text = {'hello': 'Hello!', 'short': 'Corrige el error.'}.get(case, TASK)
    store = {}
    if case == 'later':
        store[r.switch._STATE_KEY] = r.ds.new_state()
    context = NS(id=session or str(i), get_data=store.get, set_data=store.__setitem__,
                 log=NS(logs=[NS(type='user')] if store else []), is_running=lambda: False)
    agent = NS(context=context, number=0, config=NS(profile='agent0'))
    data = dict(message=text) if anonymous else dict(message=text, message_id=str(i))
    if case == 'first':
        await r.pre.JevPreselectUi(agent).execute(data=data)
    elif case == 'later':
        await r.switch.JevDynamicSwitch(agent).execute(data=data)
    if anonymous:
        context.log.logs.append(NS(type='user', content=text))
    content = [dict(type='text', text=text), dict(type='image')] if image else text
    call = dict(messages=[*history, NS(type='human', content=content, id=str(i))],
                model=NS(provider='framework'))
    await r.hook.JevRouteChatCall(agent).execute(call_data=call)
    if isinstance(call['model'], r.hook._BlockedTurn):
        return 'blocked'
    return call['model'].provider


def test_controls(tmp_path, monkeypatch):
    r = setup(tmp_path, monkeypatch)
    reset(r, 3)
    for i, case in enumerate(('hello', 'short', 'first', 'later', 'route')):
        r.counts.clear()
        picked = asyncio.run(deliver(r, case, i))
        print('CONTROL', case, picked, dict(r.counts))
        assert picked == 'p0', (tmp_path / 'debug.log').read_text()[-900:]
        if case in ('first', 'later'):
            assert r.counts['profile'] == 1, (tmp_path / 'debug.log').read_text()[-900:]
        if case == 'hello':
            assert not r.counts['judge']
    assert r.counts['judge'] == 1 and r.db.is_file()


async def boundary_cases(r):
    for change in ('policy', 'image', 'breaker', 'window', 'expiry'):
        reset(r, 3)
        if change == 'expiry':
            r.hour = 13
        before = await deliver(r, 'route', 1)
        assert before == ('p1' if change == 'expiry' else 'p0')
        if change == 'policy':
            with r.policy.open('a') as out:
                out.write('provider_rules: {exclude: [p0]}\n')
        elif change == 'breaker':
            assert r.breaker.record_fail('p0', threshold=1)
        elif change == 'window':
            r.hour = 13
        elif change == 'expiry':
            r.hour = 14
        image = change == 'image'
        if image:
            assert await deliver(r, 'route', 1, image=True) == 'blocked'
            path = r.root / 'models.yaml'
            catalog = yaml.safe_load(path.read_text())
            catalog[1]['routing'] = {'capabilities': {'image_tokens_per_image': 512}}
            path.write_text(yaml.safe_dump(catalog))
        cached = await deliver(r, 'route', 1, image=image)
        r.hook.DECISION_CACHE.clear()
        fresh = await deliver(r, 'route', 1, image=image)
        assert fresh == ('p0' if change == 'expiry' else 'p1')
        assert cached == fresh, change
        print('COMPARE', change, before, cached, fresh, 'diverged=', cached != fresh)

    reset(r, 3)
    for case, i in [('original', 1), ('duplicate', 1), ('new_same_text', 2)]:
        r.counts.clear()
        assert await deliver(r, 'route', i, session='same') == 'p0'
        assert r.counts['judge'] == (0 if case == 'duplicate' else 1)
        print('IDENTITY', case, dict(r.counts))

    for error in (TimeoutError, ImportError, asyncio.CancelledError):
        reset(r, 3)
        r.fault = error
        with r.policy.open('a') as out:
            out.write('provider_rules: {exclude: [framework]}\n')
        try:
            picked = await deliver(r, 'route', 0)
        except asyncio.CancelledError:
            picked = 'cancelled'
        assert picked != 'framework'
        print('FAULT', error.__name__, picked, dict(r.counts))
        assert r.counts['judge'] > 0
        if error is asyncio.CancelledError:
            assert picked == 'cancelled'
        else:
            assert picked == 'blocked'


def test_boundaries(tmp_path, monkeypatch):
    asyncio.run(boundary_cases(setup(tmp_path, monkeypatch)))


async def measure(r, case, size, depth, width, n):
    history = [NS(type='human', content='Prior context.' * 20) for _ in range(depth)]
    samples, lag = [], []
    totals = Counter()
    queue = asyncio.Queue(maxsize=1)
    queue.put_nowait('occupied')  # Test-only saturation control, not a G3 producer.

    async def side_work():
        conn = r.tel.init_db(r.db)
        try:
            r.tel.record_call(conn, 'p0', 'M0', True, .1, None)
        finally:
            conn.close()
        assert r.panel.stats_from_db(r.db)['totals']['decisions'] > 0
        r.counts['poll'] += 1

    async def timed(i, start):
        if case == 'pressure':
            try:
                queue.put_nowait(i)
            except asyncio.QueueFull:
                r.counts['test_drop'] += 1
        key = i % width if case == 'duplicate' else i
        provider = await deliver(r, case, key, history)
        samples.append(1000 * (perf_counter() - start))
        assert provider == 'p0', (case, provider)

    async def heartbeat():
        while True:
            due = perf_counter() + .001
            await asyncio.sleep(.001)
            lag.append(max(0, perf_counter() - due) * 1000)

    reset(r, size)
    if case != 'cold':
        for i in range(20):
            key = i % width if case == 'duplicate' else -i - 1
            assert await deliver(r, case, key, history) == 'p0'
    for offset in range(0, n, width):
        if case == 'cold':
            reset(r, size)
        r.counts.clear()
        beat = asyncio.create_task(heartbeat())
        await asyncio.sleep(0)
        try:
            start = perf_counter()
            jobs = [timed(i, start) for i in range(offset, min(offset + width, n))]
            if case == 'pressure' and offset % 8 == 0:
                jobs.append(side_work())
            await asyncio.gather(*jobs)
            await asyncio.sleep(.0015)
        finally:
            beat.cancel()
            await asyncio.gather(beat, return_exceptions=True)
        totals.update(r.counts)
    assert len(samples) == n and lag
    samples.sort()
    return dict(case=case, models=size, depth=depth, width=width, n=n,
                p50=round(samples[math.ceil(.5*n)-1], 3),
                p95=round(samples[math.ceil(.95*n)-1], 3), lag=round(max(lag), 3),
                counts={k: v / n for k, v in totals.items()})


async def run_matrix(r):
    full = os.environ['JEV_F1'] == 'full'
    for size, depth in [(3, 0), (3, 100), (30, 0), (30, 100)]:
        cold = await measure(r, 'cold', size, depth, 1, 30 if full else 2)
        print('F1', json.dumps(cold), flush=True)
        cases = ['route', 'duplicate']
        if (size, depth) == (3, 0):
            cases += ['hello', 'short', 'first', 'later', 'pressure']
        for case in cases:
            for width in (1, 8):
                for _ in range(3 if full else 1):
                    row = await measure(r, case, size, depth, width, 200 if full else 8)
                    print('F1', json.dumps(row), flush=True)


def test_replay(tmp_path, monkeypatch):
    asyncio.run(run_matrix(setup(tmp_path, monkeypatch)))


def test_anonymous_trace(tmp_path, monkeypatch):
    _deadline_trace(tmp_path, monkeypatch, True)


def test_deadline_trace(tmp_path, monkeypatch):
    _deadline_trace(tmp_path, monkeypatch, False)


def _deadline_trace(tmp_path, monkeypatch, anonymous):
    """350 ms used upstream; inspect subsequent budgets without wall-clock sleeps."""
    r = setup(tmp_path, monkeypatch)
    reset(r, 3)
    from usr.plugins.jev_router.helpers import signals
    budgets = []
    elapsed = 0
    profile_complete = False
    from usr.plugins.jev_router.helpers import jev
    original = jev.query

    async def timed_query(client, state, *args, **kwargs):
        nonlocal elapsed, profile_complete
        if 'attachments' not in state:
            elapsed += 350
        result = await original(client, state, *args, **kwargs)
        if 'attachments' not in state:
            profile_complete = True
        return result

    monkeypatch.setattr(jev, 'query', timed_query)

    async def expire(coro, timeout):
        nonlocal elapsed
        # The upstream profile judgment completes after its simulated 350 ms.
        # Only the subsequent routing judgment is forced to consume its budget.
        if not profile_complete:
            return await coro
        budgets.append(round(1000 * timeout))
        elapsed += budgets[-1]
        coro.cancel() if asyncio.isfuture(coro) else coro.close()
        raise TimeoutError

    monkeypatch.setattr(signals, 'asyncio', NS(wait_for=expire, TimeoutError=TimeoutError,
                                            get_running_loop=asyncio.get_running_loop, shield=asyncio.shield))
    monkeypatch.setattr(signals, 'time', NS(monotonic=lambda: elapsed / 1000))
    monkeypatch.setitem(CFG, 'jev_timeout_s', .5)
    monkeypatch.setitem(CFG, 'jev_total_budget_s', .5)
    provider = asyncio.run(deliver(r, 'first', 1, anonymous=anonymous))
    assert provider == 'blocked'
    assert r.counts['profile'] == 1
    assert budgets == [150] and elapsed == 500
    print('SYNTHETIC', budgets, 'total_ms', elapsed, 'target_ms', 500, provider)

def test_cross_hook_field_reuse(tmp_path, monkeypatch):
    r = setup(tmp_path, monkeypatch)
    reset(r, 3)
    from usr.plugins.jev_router.helpers import jev, signals
    original = jev.query
    batches = []

    async def observe(client, state, questions, model, **kwargs):
        batches.append((dict(state), set(questions)))
        return await original(client, state, questions, model, **kwargs)

    monkeypatch.setattr(jev, 'query', observe)
    assert asyncio.run(deliver(r, 'first', 1)) == 'p0'
    profile = [entry for entry in batches if 'attachments' not in entry[0]]
    routing = [entry for entry in batches if 'attachments' in entry[0]]
    assert len(profile) == 1 and len(routing) == 1
    assert 'task_class' not in routing[0][1]
    assert 'complexity' in routing[0][1]
    assert not signals._answer_cache
    assert not signals._inflight


def test_factory_recovery(tmp_path, monkeypatch):
    r = setup(tmp_path, monkeypatch)
    reset(r, 3)
    assert asyncio.run(deliver(r, 'route', 1)) == 'p0'
    def factory(entry):
        if entry.provider == 'p0':
            raise RuntimeError('offline')
        return entry
    monkeypatch.setattr(r.hook, '_make_model_factory', lambda ext: factory)
    assert asyncio.run(deliver(r, 'route', 1)) == 'p1'


def test_default_tuning(tmp_path, monkeypatch):
    r = setup(tmp_path, monkeypatch)
    reset(r, 3)
    r.policy.write_text(r.policy.read_text().replace('auto_tune: false', ''))
    assert asyncio.run(deliver(r, 'route', 1)) == 'p0'
    assert r.breaker.record_fail('p0', threshold=1)
    assert asyncio.run(deliver(r, 'route', 1)) == 'p1'


def test_shadow_handoff(tmp_path, monkeypatch):
    r = setup(tmp_path, monkeypatch)
    from usr.plugins.jev_router.helpers import shadow_worker as sw
    reset(r, 3)
    path = r.root / 'models.yaml'
    models = yaml.safe_load(path.read_text())
    for i, item in enumerate(models):
        item['routing'] = {'preset_id': f'p{i}'}
    path.write_text(yaml.safe_dump(models))
    monkeypatch.setitem(CFG, 'obs_shadow_enabled', True)
    db = sw.history_path(r.db)
    assert asyncio.run(deliver(r, 'route', 11)) == 'p0'
    assert not db.exists()
    monkeypatch.setitem(CFG, 'shadow_collection', True)
    monkeypatch.setitem(CFG, 'shadow_fraction', 1.)
    monkeypatch.setitem(CFG, 'shadow_orders', {'light': ['id:p1', 'id:p0']})
    sw.configure(CFG, r.db)
    try:
        assert asyncio.run(deliver(r, 'route', 12)) == 'p0'
        worker = getattr(sw, '_worker', None)
        assert worker is not None
        worker.queue.join()
        assert worker.errors == 0 and r.counts['judge'] == 2
        with sqlite3.connect(db) as conn:
            assert conn.execute('select actual,predicted,status from comparisons').fetchall() == [
                ('id:p0', 'id:p1', 'disagreement')]
    finally:
        sw.shutdown()

    from threading import Event
    started, release = Event(), Event()
    original = sw.shadow.compare
    def stall(*args):
        started.set()
        assert release.wait(5)
        return original(*args)
    monkeypatch.setattr(sw.shadow, 'compare', stall)
    monkeypatch.setitem(CFG, 'shadow_capacity', 1)
    sw.configure(CFG, r.db)
    worker = sw._worker
    try:
        assert asyncio.run(deliver(r, 'route', 13)) == 'p0'
        assert started.wait(2)
        for i in range(14, 24):
            assert asyncio.run(deliver(r, 'route', i)) == 'p0'
        assert worker.dropped == 9 and r.counts['judge'] == 13
    finally:
        sw.shutdown()
        release.set()
        worker.thread.join(2)
    with sqlite3.connect(db) as conn:
        assert conn.execute('select count(*) from comparisons').fetchone() == (1,)


def test_shadow_startup(tmp_path, monkeypatch):
    r = setup(tmp_path, monkeypatch)
    from usr.plugins.jev_router import hooks
    from usr.plugins.jev_router.helpers import shadow_worker as sw
    from helpers import plugins
    monkeypatch.setattr(r.tel, 'default_db_path', lambda: r.db)
    cfg = dict(enabled=True, obs_shadow_enabled=True)
    monkeypatch.setattr(plugins, 'get_plugin_config', lambda name: dict(cfg))
    try:
        hooks.restore_shadow()
        assert sw._worker is None
        cfg['shadow_collection'] = True
        from importlib import import_module
        def startup(module):
            ext = import_module(f'usr.plugins.jev_router.extensions.python._functions.{module}.init_a0.end._50_jev_shadow')
            ext.RestoreJevShadow.execute(None)
        startup('run_ui')
        first = sw._worker
        assert first and first.thread.is_alive()
        startup('__main__')
        assert sw._worker is first
        cfg['obs_shadow_enabled'] = False
        hooks.restore_shadow()
        assert sw._worker is None and first.closed.is_set()
        cfg['obs_shadow_enabled'] = True
        hooks.restore_shadow()
        assert sw._worker is not first and sw._worker is not None
        hooks.save_plugin_config('', '', dict(cfg, shadow_collection=False))
        assert sw._worker is None
    finally:
        sw.shutdown()


def test_shadow_timing(tmp_path, monkeypatch):
    r = setup(tmp_path, monkeypatch)
    from threading import Event
    from usr.plugins.jev_router.helpers import shadow_worker as sw
    reset(r, 3)
    path = r.root / 'models.yaml'
    models = yaml.safe_load(path.read_text())
    for i, item in enumerate(models):
        item['routing'] = {'preset_id': f'p{i}'}
    path.write_text(yaml.safe_dump(models))
    monkeypatch.setitem(CFG, 'obs_shadow_enabled', True)
    monkeypatch.setitem(CFG, 'shadow_orders', {'light': ['id:p1']})
    monkeypatch.setitem(CFG, 'shadow_collection', True)
    n = 200 if os.environ['JEV_F1'] == 'full' else 12
    release = Event()
    async def run():
        for j, mode in enumerate(('zero', 'full', 'stalled')):
            monkeypatch.setitem(CFG, 'shadow_fraction', float(j != 0))
            if j == 2:
                original = sw.shadow.compare
                def stall(*args):
                    assert release.wait(30)
                    return original(*args)
                monkeypatch.setattr(sw.shadow, 'compare', stall)
                monkeypatch.setitem(CFG, 'shadow_capacity', 1)
            sw.configure(CFG, r.db)
            worker = sw._worker
            times = []
            try:
                for i in range(n):
                    start = perf_counter()
                    assert await deliver(r, 'route', j*n+i) == 'p0'
                    times.append(1000*(perf_counter()-start))
                if j == 0:
                    assert worker is None
                elif j == 1:
                    worker.queue.join()
                    assert not worker.errors and sw.history_path(r.db).exists()
                else:
                    assert worker.dropped >= n-2
                print('G3 timing', mode, n, 'p95_ms', round(sorted(times)[math.ceil(n*.95)-1],3), 'drops', worker.dropped if worker else 0)
            finally:
                sw.shutdown()
                if j == 2:
                    release.set()
                if worker:
                    worker.thread.join(2)
        assert r.counts['judge'] == 3*n
    asyncio.run(run())


def test_shadow_rates(tmp_path, monkeypatch):
    r = setup(tmp_path, monkeypatch)
    from threading import Event
    from usr.plugins.jev_router.helpers import shadow_worker as sw
    reset(r, 3)
    path = r.root / 'models.yaml'
    models = yaml.safe_load(path.read_text())
    for i, item in enumerate(models):
        item['routing'] = {'preset_id': f'p{i}'}
    path.write_text(yaml.safe_dump(models))
    monkeypatch.setitem(CFG, 'obs_shadow_enabled', True)
    monkeypatch.setitem(CFG, 'shadow_orders', {'light': ['id:p1']})
    monkeypatch.setitem(CFG, 'shadow_collection', True)
    n = 200 if os.environ['JEV_F1'] == 'full' else 12

    from random import Random
    rates = [0, .1, .25, .5, 1]
    repeats = 3 if n == 200 else 1
    async def run():
        i = 0
        for repeat in range(repeats):
            for rate in rates[repeat:] + rates[:repeat]:
                monkeypatch.setattr(sw.random, 'random', Random(42+repeat).random)
                monkeypatch.setitem(CFG, 'shadow_fraction', rate)
                sw.configure(CFG, r.db)
                worker = sw._worker
                times = []
                try:
                    for _ in range(n):
                        i += 1
                        start = perf_counter()
                        assert await deliver(r, 'route', i) == 'p0'
                        times.append(1000*(perf_counter()-start))
                    if worker:
                        worker.queue.join()
                        assert not worker.errors
                    print('RATE', rate, round(sorted(times)[math.ceil(n*.95)-1],3), worker.dropped if worker else 0, flush=True)
                finally:
                    sw.shutdown()
                    if worker:
                        worker.thread.join(2)
        assert r.counts['judge'] == i
    asyncio.run(run())



def test_shadow_failed_save(tmp_path, monkeypatch):
    r = setup(tmp_path, monkeypatch)
    from usr.plugins.jev_router import hooks
    from usr.plugins.jev_router.helpers import shadow_worker as sw
    monkeypatch.setattr(hooks, 'ROOT', tmp_path)
    monkeypatch.setattr(r.tel, 'default_db_path', lambda: r.db)
    cfg = dict(enabled=True, shadow_collection=True)
    def save(value):
        return hooks.save_plugin_config('', '', value, hook_context={'caller':'api'})
    try:
        with monkeypatch.context() as m:
            m.setattr(os, 'replace', lambda *args: (_ for _ in ()).throw(OSError('full')))
            with pytest.raises(OSError):
                save(cfg)
            assert sw._worker is None
        assert save(cfg) is None
        active = sw._worker
        assert active is not None
        with monkeypatch.context() as m:
            m.setattr(os, 'replace', lambda *args: (_ for _ in ()).throw(OSError('full')))
            with pytest.raises(OSError):
                save(dict(cfg, shadow_collection=False))
        assert sw._worker is active and not active.closed.is_set()
        assert json.loads((tmp_path/'config.json').read_text())['shadow_collection'] is True
    finally:
        sw.shutdown()
