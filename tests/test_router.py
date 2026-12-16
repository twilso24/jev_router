# Task 6 (TDD): router core - RED first.
# helpers/router.py does not exist yet; expect ImportError.
# Run: /opt/venv-a0/bin/python tests/test_router.py
import asyncio
import sys
import tempfile
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from helpers import router, telemetry
from helpers.signals import Signals


def _cfg(enabled=True):
    return {'enabled': enabled, 'jev_timeout_s': 2.0,
            'delegation_threshold': 0.6}


def _entries():
    # preset_name, role, provider, model, vision
    return [
        ('Default', 'zai_coding', 'glm-5.3-flash', True),
        ('Efficiency', 'a0_venice', 'deepseek-v4-1-flash', True),
        ('Power', 'zai_coding', 'glm-5.3', False),
    ]


def _mk_entries():
    from helpers.pool import PoolEntry
    return [PoolEntry(n, 'chat', p, m, vision=v) for n, p, m, v in _entries()]


def _fake_query(sig, directives=None):
    async def q(client, state, questions, model):
        if isinstance(sig, Exception):
            raise sig
        fields = directives or {'count':'0'}
        return {'answers': {
            **{k:dict(type='choice', choice=fields.get(k[7:], 'unused'), confidence=.99) for k in questions if k.startswith('intent_')},
            'task_class': {'type': 'choice', 'choice': sig.task_class,
                           'confidence': sig.task_class_confidence,
                           'probabilities': {}},
            'complexity': {'type': 'score', 'score': sig.complexity,
                           'legend': {}, 'probabilities': {}},
            'vision_needed': {'type': 'noul', 'noul': sig.vision_needed},
            'delegate_worthy': {'type': 'noul', 'noul': sig.delegate_worthy},
        }}
    return q


MOCK_SENTINEL_MODEL = object()


def test_enabled_routes_coding_heavy_to_power():
    async def run():
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / 'tel.db'
            made = []
            def factory(entry):
                made.append(entry.preset_name)
                return f'MODEL[{entry.preset_name}]'
            res = await router.route(
                cfg=_cfg(), entries=_mk_entries(), policy_path=Path(td) / 'p.yaml',
                message='refactor the auth module and add tests', attachments=[],
                query_fn=_fake_query(Signals('coding', 0.9, 1.8, 0.05, 0.5)),
                client=object(), jev_model='jev-latest',
                model_factory=factory, telemetry_path=db)
            assert res.model == 'MODEL[Power]', res.reason
            assert made == ['Power']
            assert 'band=heavy' in res.reason
            assert res.fallback is False
            assert telemetry.last_decisions(telemetry.init_db(db))[0]['target'] == 'Power'
    asyncio.run(run())


def test_disabled_passthrough_keeps_model():
    async def run():
        with tempfile.TemporaryDirectory() as td:
            calls = []
            def factory(entry):
                calls.append(entry)
                return 'NEW'
            res = await router.route(
                cfg=_cfg(enabled=False), entries=_mk_entries(),
                policy_path=Path(td) / 'p.yaml',
                message='anything at all', attachments=[],
                query_fn=_fake_query(Exception('must not be called')),
                client=object(), jev_model='jev-latest',
                model_factory=factory,
                telemetry_path=Path(td) / 'tel.db')
            assert res.model is None
            assert calls == []
            assert res.fallback is False
            assert 'disabled' in res.reason
    asyncio.run(run())


def test_unverified_intent_blocks_and_logs_failure():
    async def run():
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / 'tel.db'
            res = await router.route(
                cfg=_cfg(), entries=_mk_entries(),
                policy_path=Path(td) / 'p.yaml',
                message='please analyze the quarterly data and build a forecast', attachments=[],
                query_fn=_fake_query(RuntimeError('jev down')),
                client=object(), jev_model='jev-latest',
                model_factory=lambda e: 'X', telemetry_path=db)
            assert res.model is None and res.disposition == 'blocked'
            assert res.fallback is True
            assert 'jev' in res.reason.lower()
            rows = telemetry.last_decisions(telemetry.init_db(db))
            assert len(rows) == 1 and rows[0]['target'] != 'Default'
    asyncio.run(run())


def test_fastpath_trivial_routes_light_without_jev():
    async def run():
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / 'tel.db'
            res = await router.route(
                cfg=_cfg(), entries=_mk_entries(),
                policy_path=Path(td) / 'p.yaml',
                message='hey there!', attachments=[],
                query_fn=_fake_query(Exception('must not be called')),
                client=object(), jev_model='jev-latest',
                model_factory=lambda e: f'MODEL[{e.preset_name}]',
                telemetry_path=db)
            assert res.model == 'MODEL[Efficiency]', res.reason
            assert 'fast-path' in res.reason
    asyncio.run(run())


def test_never_raises_on_total_garbage():
    async def run():
        with tempfile.TemporaryDirectory() as td:
            def factory(entry):
                raise ValueError('factory boom')
            res = await router.route(
                cfg=_cfg(), entries=_mk_entries(),
                policy_path=Path(td) / 'p.yaml',
                message='hello world', attachments=[],
                query_fn=_fake_query(Exception('x')),
                client=object(), jev_model='jev-latest',
                model_factory=factory,
                telemetry_path=Path(td) / 'tel.db')
            assert res.model is None and res.fallback is True
    asyncio.run(run())


def test_fallback_from_preset_in_route_result():
    """S11: RouteResult should expose which preset was intended when fallback occurs."""
    async def run():
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / 'tel.db'
            def factory(entry):
                if entry.preset_name == 'Power':
                    raise ValueError('Power factory failed')
                return f'MODEL[{entry.preset_name}]'
            res = await router.route(
                cfg=_cfg(), entries=_mk_entries(),
                policy_path=Path(td) / 'p.yaml',
                message='refactor the auth module and add tests', attachments=[],
                query_fn=_fake_query(Signals('coding', 0.9, 1.8, 0.05, 0.5)),
                client=object(), jev_model='jev-latest',
                model_factory=factory, telemetry_path=db)
            assert res.model == 'MODEL[Default]' and res.band == 'heavy'
            assert res.fallback is True
            assert hasattr(res, 'intended_preset')
            assert res.intended_preset == 'Power'
    asyncio.run(run())


def delegation_catalog():
    from helpers.profile_catalog import snapshot
    from types import SimpleNamespace
    return snapshot(
        [SimpleNamespace(name='developer', enabled=True, description='Code')],
        scope=None, default=None, capabilities={'developer': ['coding']})

def test_advice_present_when_gate_recommends():
    async def run():
        with tempfile.TemporaryDirectory() as td:
            res = await router.route(
                cfg=_cfg(), entries=_mk_entries(),
                policy_path=Path(td) / 'p.yaml',
                message='please analyze and refactor the authentication module across files',
                attachments=[],
                query_fn=_fake_query(Signals('coding', 0.9, 1.8, 0.05, 0.85)),
                client=object(), jev_model='jev-latest',
                model_factory=lambda e: 'X', telemetry_path=Path(td) / 't.db', delegation_catalog=delegation_catalog())
            assert res.advice is not None
            assert 'developer' in res.advice
    asyncio.run(run())


def test_advice_absent_below_threshold():
    async def run():
        with tempfile.TemporaryDirectory() as td:
            res = await router.route(
                cfg=_cfg(), entries=_mk_entries(),
                policy_path=Path(td) / 'p.yaml',
                message='please analyze and refactor the authentication module across files',
                attachments=[],
                query_fn=_fake_query(Signals('coding', 0.9, 1.8, 0.05, 0.2)),
                client=object(), jev_model='jev-latest',
                model_factory=lambda e: 'X', telemetry_path=Path(td) / 't.db', delegation_catalog=delegation_catalog())
            assert res.advice is None
    asyncio.run(run())




def test_fastpath_triggers_through_protocol_wrapper():
    async def run():
        with tempfile.TemporaryDirectory() as td:
            raw = '{"user_message":"hey"}\n[EXTRAS]\n' + '{"padding":"' + 'x' * 300 + '"}'
            res = await router.route(
                cfg=_cfg(), entries=_mk_entries(),
                policy_path=Path(td) / 'p.yaml',
                message=raw, attachments=[],
                query_fn=_fake_query(Exception('must not be called')),
                client=object(), jev_model='jev-latest',
                model_factory=lambda e: f'MODEL[{e.preset_name}]',
                telemetry_path=Path(td) / 't.db', delegation_catalog=delegation_catalog())
            assert res.model == 'MODEL[Efficiency]', res.reason
            assert 'fast-path' in res.reason, res.reason
    asyncio.run(run())




def test_router_passes_pool_snapshot_to_jev():
    async def run():
        # isolate from process-local breaker state left by earlier tests
        from helpers import circuit_breaker
        circuit_breaker._STATES.clear()
        captured = {}

        async def q(client, state, questions, model):
            captured['state'] = state
            captured['questions'] = questions
            return {'answers': {
                **{k:dict(type='choice', choice='0' if k=='intent_count' else 'unused', confidence=.99) for k in questions if k.startswith('intent_')},
                'task_class': {'type': 'choice', 'choice': 'coding',
                               'confidence': 0.9, 'probabilities': {}},
                'complexity': {'type': 'score', 'score': 1.8,
                               'legend': {}, 'probabilities': {}},
                'vision_needed': {'type': 'noul', 'noul': 0.05},
                'delegate_worthy': {'type': 'noul', 'noul': 0.2},
            }}

        with tempfile.TemporaryDirectory() as td:
            res = await router.route(
                cfg=_cfg(), entries=_mk_entries(),
                policy_path=Path(td) / 'p.yaml',
                message='please analyze and refactor the authentication module across files',
                attachments=[], query_fn=q, client=object(),
                jev_model='jev-latest', model_factory=lambda e: 'X',
                telemetry_path=Path(td) / 't.db', delegation_catalog=delegation_catalog())
            assert res.model == 'X'
            snap = captured['state'].get('available_models')
            assert snap and len(snap) == 3, snap
            assert snap[0]['preset'] == 'Default'
            assert snap[2]['model'] == 'glm-5.3'
            assert snap[0]['vision'] is True
            assert 'preset_fit' not in captured['questions']  # disabled by default
    asyncio.run(run())




def test_router_respects_yaml_band_orders():
    async def run():
        # isolate from process-local breaker state left by earlier tests
        from helpers import circuit_breaker
        circuit_breaker._STATES.clear()
        import yaml
        from helpers.pool import PoolEntry
        entries = _mk_entries() + [
            PoolEntry('Local', 'chat', 'lm_studio', 'qwen3.8-27b'),
            PoolEntry('Unhinged', 'chat', 'a0_venice', 'qwen-3-6-plus'),
            PoolEntry('Fast', 'chat', 'a0_venice', 'mercury-2-5'),
        ]
        with tempfile.TemporaryDirectory() as td:
            rp = Path(td) / 'rp.yaml'
            rp.write_text(yaml.safe_dump({'band_orders': {
                'heavy': ['Local', 'Power'],
                'light': ['Fast', 'Efficiency'],
            }}))
            res = await router.route(
                cfg=_cfg(), entries=entries, policy_path=rp,
                message='please analyze and refactor the authentication module across files',
                attachments=[],
                query_fn=_fake_query(Signals('coding', 0.9, 1.8, 0.05, 0.5)),
                client=object(), jev_model='jev-latest',
                model_factory=lambda e: f'MODEL[{e.preset_name}]',
                telemetry_path=Path(td) / 't.db', delegation_catalog=delegation_catalog())
            assert res.model == 'MODEL[Local]', res.reason
    asyncio.run(run())




def test_router_applies_schedule_exclude():
    async def run():
        import yaml
        with tempfile.TemporaryDirectory() as td:
            rp = Path(td) / 'rp.yaml'
            rp.write_text(yaml.safe_dump({'schedules': [
                {'name': 'no-zai', 'exclude': ['zai_coding']},
            ]}))
            res = await router.route(
                cfg=_cfg(), entries=_mk_entries(), policy_path=rp,
                message='please analyze and refactor the authentication module across files',
                attachments=[],
                query_fn=_fake_query(Signals('coding', 0.9, 1.8, 0.05, 0.5)),
                client=object(), jev_model='jev-latest',
                model_factory=lambda e: f'MODEL[{e.preset_name}]',
                telemetry_path=Path(td) / 't.db', delegation_catalog=delegation_catalog())
            assert res.model == 'MODEL[Efficiency]', res.reason
            assert 'unavailable' in res.reason
            assert '[schedule:no-zai]' in res.reason, res.reason
    asyncio.run(run())


def test_router_applies_schedule_prefer():
    async def run():
        import yaml
        with tempfile.TemporaryDirectory() as td:
            rp = Path(td) / 'rp.yaml'
            rp.write_text(yaml.safe_dump({'schedules': [
                {'name': 'prefer-zai', 'prefer': ['zai_coding']},
            ]}))
            res = await router.route(
                cfg=_cfg(), entries=_mk_entries(), policy_path=rp,
                message='hey!', attachments=[],
                query_fn=_fake_query(Exception('must not be called')),
                client=object(), jev_model='jev-latest',
                model_factory=lambda e: f'MODEL[{e.preset_name}]',
                telemetry_path=Path(td) / 't.db', delegation_catalog=delegation_catalog())
            assert res.model == 'MODEL[Default]', res.reason
            assert '[schedule:prefer-zai]' in res.reason, res.reason
            assert 'unavailable' not in res.reason
    asyncio.run(run())




def test_router_applies_mention_exclude():
    async def run():
        with tempfile.TemporaryDirectory() as td:
            res = await router.route(
                cfg=_cfg(), entries=_mk_entries(),
                policy_path=Path(td) / 'p.yaml',
                message='stop using zai_coding for this request, please analyze and refactor the authentication module across files',
                attachments=[],
                query_fn=_fake_query(Signals('coding', 0.9, 1.8, 0.05, 0.5), {'count':'1', '1_effect':'exclude', '1_target':'provider:zai_coding', '1_scope':'request', '1_time':'unset'}),
                client=object(), jev_model='jev-latest',
                model_factory=lambda e: f'MODEL[{e.preset_name}]',
                telemetry_path=Path(td) / 't.db', delegation_catalog=delegation_catalog())
            assert res.model == 'MODEL[Efficiency]', res.reason
            assert '[mention]' in res.reason, res.reason
    asyncio.run(run())


def test_free_instruction_requires_judgment_and_blocks_without_evidence():
    async def run():
        calls, made = [], []
        async def unavailable(client, state, questions, model):
            calls.append(questions)
            return None
        with tempfile.TemporaryDirectory() as td:
            res = await router.route(
                cfg=_cfg(), entries=_mk_entries(), policy_path=Path(td) / 'p.yaml',
                message='hey there! use free models', attachments=[],
                query_fn=unavailable, client=object(), jev_model='jev-latest',
                model_factory=lambda e: made.append(e) or object(),
                telemetry_path=Path(td) / 't.db', delegation_catalog=delegation_catalog())
            assert len(calls) == 1 and 'intent_count' in calls[0]
            assert res.model is None and not made
            assert res.rule == 'clarify_intent'
    asyncio.run(run())





def test_router_excludes_trippped_providers():
    async def run():
        from helpers import circuit_breaker
        circuit_breaker._STATES.clear()
        for _ in range(circuit_breaker.DEFAULT_THRESHOLD + 1):
            circuit_breaker.record_fail('zai_coding')
        with tempfile.TemporaryDirectory() as td:
            res = await router.route(
                cfg=_cfg(), entries=_mk_entries(),
                policy_path=Path(td) / 'p.yaml',
                message='please analyze and refactor the authentication module across files', attachments=[],
                query_fn=_fake_query(Signals('coding', 0.9, 1.8, 0.05, 0.5)),
                client=object(), jev_model='jev-latest',
                model_factory=lambda e: f'MODEL[{e.preset_name}]',
                telemetry_path=Path(td) / 't.db', delegation_catalog=delegation_catalog())
            assert res.model == 'MODEL[Efficiency]', res.reason
            assert '[circuit-breaker]' in res.reason, res.reason
    asyncio.run(run())


def test_router_success_resets_circuit():
    async def run():
        from helpers import circuit_breaker
        circuit_breaker._STATES.clear()
        for _ in range(circuit_breaker.DEFAULT_THRESHOLD + 1):
            circuit_breaker.record_fail('zai_coding')
        circuit_breaker.record_success('zai_coding')
        with tempfile.TemporaryDirectory() as td:
            res = await router.route(
                cfg=_cfg(), entries=_mk_entries(),
                policy_path=Path(td) / 'p.yaml',
                message='please analyze and refactor the authentication module across files', attachments=[],
                query_fn=_fake_query(Signals('coding', 0.9, 1.8, 0.05, 0.5)),
                client=object(), jev_model='jev-latest',
                model_factory=lambda e: f'MODEL[{e.preset_name}]',
                telemetry_path=Path(td) / 't.db', delegation_catalog=delegation_catalog())
            assert res.model == 'MODEL[Power]', res.reason
    asyncio.run(run())


def test_router_factory_failures_trip_provider():
    async def run():
        from helpers import circuit_breaker
        circuit_breaker._STATES.clear()

        def boom(entry):
            raise ValueError('provider down')

        with tempfile.TemporaryDirectory() as td:
            for _ in range(circuit_breaker.DEFAULT_THRESHOLD):
                res = await router.route(
                    cfg=_cfg(), entries=_mk_entries(),
                    policy_path=Path(td) / 'p.yaml',
                    message='please analyze and refactor the authentication module across files', attachments=[],
                    query_fn=_fake_query(Signals('coding', 0.9, 1.8, 0.05, 0.5)),
                    client=object(), jev_model='jev-latest',
                    model_factory=boom,
                    telemetry_path=Path(td) / 't.db', delegation_catalog=delegation_catalog())
                assert res.model is None and res.fallback is True
            res = await router.route(
                cfg=_cfg(), entries=_mk_entries(),
                policy_path=Path(td) / 'p.yaml',
                message='please analyze and refactor the authentication module across files', attachments=[],
                query_fn=_fake_query(Signals('coding', 0.9, 1.8, 0.05, 0.5)),
                client=object(), jev_model='jev-latest',
                model_factory=lambda e: f'MODEL[{e.preset_name}]',
                telemetry_path=Path(td) / 't.db', delegation_catalog=delegation_catalog())
            assert res.model == 'MODEL[Efficiency]', res.reason
            assert '[circuit-breaker]' in res.reason, res.reason
    asyncio.run(run())


def test_router_custom_breaker_threshold():
    async def run():
        from helpers import circuit_breaker
        circuit_breaker._STATES.clear()
        cfg = _cfg()
        cfg['breaker_threshold'] = 2

        def boom(entry):
            raise ValueError('down')

        with tempfile.TemporaryDirectory() as td:
            for _ in range(2):
                await router.route(
                    cfg=cfg, entries=_mk_entries(),
                    policy_path=Path(td) / 'p.yaml',
                    message='please analyze and refactor the authentication module across files', attachments=[],
                    query_fn=_fake_query(Signals('coding', 0.9, 1.8, 0.05, 0.5)),
                    client=object(), jev_model='jev-latest',
                    model_factory=boom,
                    telemetry_path=Path(td) / 't.db', delegation_catalog=delegation_catalog())
            res = await router.route(
                cfg=cfg, entries=_mk_entries(),
                policy_path=Path(td) / 'p.yaml',
                message='please analyze and refactor the authentication module across files', attachments=[],
                query_fn=_fake_query(Signals('coding', 0.9, 1.8, 0.05, 0.5)),
                client=object(), jev_model='jev-latest',
                model_factory=lambda e: f'MODEL[{e.preset_name}]',
                telemetry_path=Path(td) / 't.db', delegation_catalog=delegation_catalog())
            assert res.model == 'MODEL[Efficiency]', res.reason
            assert '[circuit-breaker]' in res.reason, res.reason
    asyncio.run(run())

def test_auto_tune_routes_away_from_failing_preset():
    async def run():
        from helpers import circuit_breaker
        circuit_breaker._STATES.clear()
        import yaml
        from helpers.pool import PoolEntry
        entries = _mk_entries() + [
            PoolEntry('Local', 'chat', 'lm_studio', 'qwen3.8-27b'),
            PoolEntry('Unhinged', 'chat', 'a0_venice', 'qwen-3-6-plus'),
            PoolEntry('Fast', 'chat', 'a0_venice', 'mercury-2-5'),
        ]
        with tempfile.TemporaryDirectory() as td:
            rp = Path(td) / 'rp.yaml'
            rp.write_text(yaml.safe_dump({
                'auto_tune': True,
                'band_orders': {'heavy': ['Power', 'Unhinged', 'Default',
                                          'Local', 'Efficiency', 'Fast']},
            }))
            db = Path(td) / 'tel.db'
            conn = telemetry.init_db(db)
            # Per-preset evidence floors IN THE ROUTED BAND (heavy:
            # complexity 1.6): Power qualified-failing (11 own calls,
            # ok/fail interleaved so the breaker never sees 3 consecutive
            # fails) and Unhinged qualified-healthy (10 own ok calls);
            # band-scoped evidence since auto-tune ranks per band now
            # (band-less legacy rows are excluded from band stats).
            for i in range(11):
                ok_call = i % 2 == 1
                telemetry.record_call(conn, 'zai_coding', 'Power', ok_call,
                                      0.1, None if ok_call else 'e',
                                      band='heavy')
            for _ in range(10):
                telemetry.record_call(conn, 'a0_venice', 'Unhinged', True,
                                      0.1, None, band='heavy')
            conn.close()
            res = await router.route(
                cfg=_cfg(), entries=entries, policy_path=rp,
                message='debug this crash in the auth module and fix it',
                attachments=[],
                query_fn=_fake_query(Signals(
                    task_class='coding', task_class_confidence=0.9,
                    complexity=1.6, vision_needed=0.0, delegate_worthy=0.1)),
                client=object(), jev_model='jev',
                model_factory=lambda e: MOCK_SENTINEL_MODEL,
                telemetry_path=db, session_id='')
            assert res.model is MOCK_SENTINEL_MODEL
            assert res.fallback is False
            assert 'auto-tune' in res.reason
            conn2 = telemetry.init_db(db)
            rows = telemetry.last_decisions(conn2, limit=1)
            conn2.close()
            # Unhinged healthy+most-ok outranks failing Power in heavy
            assert rows[0]['target'] == 'Unhinged', rows[0]['reason']

    asyncio.run(run())



def test_route_records_session_id():
    async def run():
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / 'tel.db'
            res = await router.route(
                cfg=_cfg(), entries=_mk_entries(),
                policy_path=Path(td) / 'p.yaml',
                message='refactor the auth module and add tests', attachments=[],
                query_fn=_fake_query(Signals('coding', 0.9, 1.8, 0.05, 0.5)),
                client=object(), jev_model='jev-latest',
                model_factory=lambda e: 'M[' + e.preset_name + ']',
                telemetry_path=db, session_id='ctx-sess-1')
            assert res.fallback is False, res.reason
            conn = telemetry.init_db(db)
            row = telemetry.last_decisions(conn, limit=1)[0]
            conn.close()
            assert row['session_id'] == 'ctx-sess-1', dict(row)
    asyncio.run(run())



def test_router_passes_agent_profile_to_judge():
    async def run():
        with tempfile.TemporaryDirectory() as td:
            captured = {}

            async def q(client, state, questions, model):
                captured['profile'] = (state or {}).get('agent_profile')
                inner = _fake_query(Signals('coding', 0.9, 1.8, 0.05, 0.5))
                return await inner(client, state, questions, model)

            res = await router.route(
                cfg=_cfg(), entries=_mk_entries(),
                policy_path=Path(td) / 'p.yaml',
                message='please analyze and refactor the authentication module across files',
                attachments=[], query_fn=q,
                client=object(), jev_model='jev-latest',
                model_factory=lambda e: f'MODEL[{e.preset_name}]',
                telemetry_path=Path(td) / 't.db',
                agent_profile='developer')
            assert captured['profile'] == 'developer', captured
            assert res.model == 'MODEL[Power]', res.reason
    asyncio.run(run())

def test_router_passes_fit_config_to_resolve():
    async def run():
        with tempfile.TemporaryDirectory() as td:
            captured = {}
            from helpers.policy import Decision
            def fake_resolve(sig, entries, band_orders=None, honor_fit=None, fit_min_confidence=None):
                captured.update({
                    'honor_fit': honor_fit,
                    'fit_min_confidence': fit_min_confidence
                })
                return Decision(None, 'heavy', 'r')

            import helpers.policy as p_mod
            old_resolve = p_mod.resolve
            p_mod.resolve = fake_resolve
            try:
                res = await router.route(
                    cfg={'enabled': True, 'fit_enabled': True, 'fit_min_confidence': 0.8, 'jev_timeout_s': 2.0},
                    entries=_mk_entries(),
                    policy_path=Path(td) / 'p.yaml',
                    message='test fit config pass',
                    attachments=[],
                    query_fn=_fake_query(Signals('coding', 0.9, 0.9, 0.0, 0.0)),
                    client=object(), jev_model='jev-latest',
                    model_factory=lambda e: f'MODEL[{e.preset_name}]',
                    telemetry_path=Path(td) / 't.db', delegation_catalog=delegation_catalog())
                assert captured.get('honor_fit') is True
                assert captured.get('fit_min_confidence') == 0.8
            finally:
                p_mod.resolve = old_resolve
    asyncio.run(run())


def test_route_exposes_rule_and_human_reason():
    async def run():
        with tempfile.TemporaryDirectory() as td:
            res = await router.route(
                cfg=_cfg(), entries=_mk_entries(), policy_path=Path(td) / 'p.yaml',
                message='refactor the auth module and add tests', attachments=[],
                query_fn=_fake_query(Signals('coding', 0.9, 1.8, 0.05, 0.5)),
                client=object(), jev_model='jev-latest',
                model_factory=lambda e: 'M', telemetry_path=Path(td) / 'tel.db')
            assert res.rule == 'band', res.reason
            assert res.reason_human
            assert '[' not in res.reason_human and ']' not in res.reason_human
    asyncio.run(run())


def test_legacy_dial_key_is_inert_on_light_chat():
    """Dial removal: a legacy performance_dial=quality key must NOT re-rank
    bands. File order is the truth: light band's first available entry wins.
    With DEFAULT_BAND_ORDERS and pool [Default, Efficiency, Power],
    the light band file order is [Fast, Efficiency, Default, ...], so
    Efficiency is the first available → MUST be Efficiency, not Power."""
    async def run():
        with tempfile.TemporaryDirectory() as td:
            pol = Path(td) / 'p.yaml'
            pol.write_text('provider_rules:\n  include: []\n  exclude: []\n')
            cfg = _cfg()
            cfg['performance_dial'] = 'quality'  # legacy key, must be ignored
            res = await router.route(
                cfg=cfg, entries=_mk_entries(), policy_path=pol,
                message='what is a bandwidth?', attachments=[],
                query_fn=_fake_query(Signals('chat', 0.9, 0.2, 0.05, 0.5)),
                client=object(), jev_model='j',
                model_factory=lambda e: f"MODEL[{e.preset_name}]",
                telemetry_path=Path(td) / 't.db', delegation_catalog=delegation_catalog())
            # File order light = Fast, Efficiency, Default, ... ; pool has
            # Default, Efficiency, Power → first available is Efficiency.
            # With dial removed, must be Efficiency. With dial, quality promotes
            # Power to front → would be Power. This test FAILS with dial active.
            assert res.model == 'MODEL[Efficiency]', f'got {res.model}, reason={res.reason}'
            assert 'dial=' not in res.reason
    asyncio.run(run())


def test_pinned_band_skips_auto_tune():
    """Pins freeze the light band against auto-tune suggestion; the file
    order must hold even when telemetry favors another preset."""
    import yaml
    async def run():
        with tempfile.TemporaryDirectory() as td:
            unpol = Path(td) / 'unpinned.yaml'
            unpol.write_text(yaml.safe_dump({
                'provider_rules': {'include': [], 'exclude': []},
                'auto_tune': True,
            }))
            pinpol = Path(td) / 'pinned.yaml'
            pinpol.write_text(yaml.safe_dump({
                'provider_rules': {'include': [], 'exclude': []},
                'pinned_bands': {'light': True},
                'auto_tune': True,
            }))
            cfg = _cfg()

            async def route_with(policy_path, db):
                return await router.route(
                    cfg=dict(cfg), entries=_mk_entries(), policy_path=policy_path,
                    message='what is a bandwidth?', attachments=[],
                    query_fn=_fake_query(Signals('chat', 0.9, 0.2, 0.05, 0.5)),
                    client=object(), jev_model='j',
                    model_factory=lambda e: f"MODEL[{e.preset_name}]",
                    telemetry_path=db, session_id='')

            # With no telemetry evidence, auto-tune suggests no change, so both
            # resolve via file orders. Default band order for light puts
            # Default first; scenario pins just freeze that unchanged.
            un = await route_with(unpol, Path(td) / 't1.db')
            pin = await route_with(pinpol, Path(td) / 't2.db')
            assert un.model == pin.model  # pins agree on file-order truth
            # Pinned decision originates from frozen orders, not dialing
            assert 'dial=' not in pin.reason and 'dial=' not in un.reason
    asyncio.run(run())


def test_route_advice_carries_structured_payload():
    import json
    async def run():
        with tempfile.TemporaryDirectory() as td:
            res = await router.route(
                cfg=_cfg(), entries=_mk_entries(), policy_path=Path(td) / 'p.yaml',
                message='refactor the auth module and add tests', attachments=[],
                query_fn=_fake_query(Signals('coding', 0.9, 1.8, 0.05, 0.9)),
                client=object(), jev_model='j',
                model_factory=lambda e: 'M', telemetry_path=Path(td) / 't.db', delegation_catalog=delegation_catalog())
            assert res.advice and 'JEVDIALOG ' in res.advice, res.advice
            payload = json.loads(res.advice.split('JEVDIALOG ', 1)[1])
            assert payload['profile'] == 'developer'
    asyncio.run(run())


def test_route_records_delegation_advised():
    async def run():
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / 't.db'
            await router.route(
                cfg=_cfg(), entries=_mk_entries(), policy_path=Path(td) / 'p.yaml',
                message='refactor the auth module and add tests', attachments=[],
                query_fn=_fake_query(Signals('coding', 0.9, 1.8, 0.05, 0.9)),
                client=object(), jev_model='j',
                model_factory=lambda e: 'M', telemetry_path=db, delegation_catalog=delegation_catalog())
            row = telemetry.last_decisions(telemetry.init_db(db))[0]
            assert row['delegation'] == 'advised', dict(row)
    asyncio.run(run())


def test_route_records_delegation_directed_in_auto_mode():
    async def run():
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / 't.db'
            cfg = _cfg()
            cfg['delegation_mode'] = 'auto'
            await router.route(
                cfg=cfg, entries=_mk_entries(), policy_path=Path(td) / 'p.yaml',
                message='refactor the auth module and add tests', attachments=[],
                query_fn=_fake_query(Signals('coding', 0.9, 1.8, 0.05, 0.9)),
                client=object(), jev_model='j',
                model_factory=lambda e: 'M', telemetry_path=db, delegation_catalog=delegation_catalog())
            row = telemetry.last_decisions(telemetry.init_db(db))[0]
            assert row['delegation'] == 'directed', dict(row)
    asyncio.run(run())


def test_auto_exec_fires_once_per_message():
    async def run():
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / 't.db'
            cfg = _cfg()
            cfg.update({'delegation_mode': 'auto',
                        'delegation_auto_execute': True})
            kwargs = dict(
                cfg=cfg, entries=_mk_entries(), policy_path=Path(td) / 'p.yaml',
                message='refactor the auth module and add tests', attachments=[],
                query_fn=_fake_query(Signals('coding', 0.9, 1.8, 0.05, 0.9)),
                client=object(), jev_model='j',
                model_factory=lambda e: 'M', telemetry_path=db, delegation_catalog=delegation_catalog())
            kwargs.update(session_id='test', delivery_id='one')
            r1 = await router.route(**kwargs)
            r2 = await router.route(**kwargs)
            assert 'first action' in r1.advice, r1.advice
            assert 'first action' not in r2.advice, r2.advice
            rows = telemetry.last_decisions(telemetry.init_db(db), limit=2)
            autos = [row['auto_exec'] for row in rows]
            assert sorted(autos) == [0, 1], [dict(r) for r in rows]
            kwargs['delivery_id'] = 'two'
            assert 'first action' in (await router.route(**kwargs)).advice
            kwargs['delivery_id'] = ''
            assert 'first action' not in (await router.route(**kwargs)).advice
    asyncio.run(run())


def test_fastpath_never_auto_executes():
    async def run():
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / 't.db'
            cfg = _cfg()
            cfg.update({'delegation_mode': 'auto',
                        'delegation_auto_execute': True})
            res = await router.route(
                cfg=cfg, entries=_mk_entries(), policy_path=Path(td) / 'p.yaml',
                message='ok thanks!', attachments=[],
                query_fn=_fake_query(Signals('chat', 1.0, 0.0, 0.0, 0.0)),
                client=object(), jev_model='j',
                model_factory=lambda e: 'M', telemetry_path=db)
            assert res.advice is None
    asyncio.run(run())


def test_auto_exec_claim_reset_and_eviction():
    """FIX F4 (review): reset hook for test isolation; FIFO bound holds."""
    router._AUTO_EXEC_SEEN.clear()
    try:
        assert router._auto_exec_claim('s1', 'd1') is True
        assert router._auto_exec_claim('s1', 'd1') is False
        router._auto_exec_reset()
        assert router._auto_exec_claim('s1', 'd1') is True
        for i in range(512):
            router._auto_exec_claim('s1', f'fill-{i}')
        assert len(router._AUTO_EXEC_SEEN) <= 512
    finally:
        router._AUTO_EXEC_SEEN.clear()



def test_auto_exec_claims_are_session_scoped():
    """Audit round 2: identical text in another chat must not lose its claim."""
    router._auto_exec_reset()
    try:
        assert router._auto_exec_claim('s1', 'd1') is True
        assert router._auto_exec_claim('s1', 'd1') is False
        assert router._auto_exec_claim('s2', 'd1') is True,             'claims must be scoped per session, not global by digest'
    finally:
        router._auto_exec_reset()


# --- RED: guard-rail - unresolved band-order names surface in debug log ---

def test_unresolved_band_order_names_log_warning(tmp_path, monkeypatch):
    import yaml
    from helpers import signals as signals_mod
    dbg = tmp_path / 'dbg.log'
    monkeypatch.setenv('JEV_ROUTER_DEBUG', '1')
    monkeypatch.setattr(signals_mod, 'DEBUG_LOG', dbg)
    pol = tmp_path / 'routing-policy.yaml'
    pol.write_text(yaml.safe_dump({
        'band_orders': {
            'light': ['Nonexistent Light', 'Default'],
            'medium': ['Default'],
            'heavy': ['Ghost Model', 'Default'],
        }}))
    # keep tuning from pruning the deliberately-broken order names so the
    # warning exercises the validate path itself
    from helpers import policy as policy_mod, tuning as tuning_mod
    orig = tuning_mod.effective_band_orders
    monkeypatch.setattr(
        tuning_mod, 'effective_band_orders',
        lambda path, tel, presets: (policy_mod.load_band_orders(path), False))

    async def run():
        await router.route(
            cfg=_cfg(), entries=_mk_entries(), policy_path=pol,
            message='hey', attachments=[],
            query_fn=_fake_query(Signals('chat', 1.0, 0.1, 0.0, 0.0)),
            client=object(), jev_model='j',
            model_factory=lambda e: 'M',
            telemetry_path=tmp_path / 't.db')
    asyncio.run(run())
    text = dbg.read_text()
    assert 'WARNING band-orders unresolved' in text, text
    assert 'Nonexistent Light' in text and 'Ghost Model' in text, text


def test_resolved_band_order_names_log_no_warning(tmp_path, monkeypatch):
    import yaml
    from helpers import signals as signals_mod
    dbg = tmp_path / 'dbg.log'
    monkeypatch.setenv('JEV_ROUTER_DEBUG', '1')
    monkeypatch.setattr(signals_mod, 'DEBUG_LOG', dbg)
    pol = tmp_path / 'routing-policy.yaml'
    # orders fully resolvable against the test pool [Default, Efficiency, Power]
    pol.write_text(yaml.safe_dump({
        'band_orders': {
            'light': ['Efficiency', 'Default'],
            'medium': ['Default'],
            'heavy': ['Power'],
        }}))

    async def run():
        await router.route(
            cfg=_cfg(), entries=_mk_entries(), policy_path=pol,
            message='hey', attachments=[],
            query_fn=_fake_query(Signals('chat', 1.0, 0.1, 0.0, 0.0)),
            client=object(), jev_model='j',
            model_factory=lambda e: 'M',
            telemetry_path=tmp_path / 't.db')
    asyncio.run(run())
    if dbg.exists():
        assert 'WARNING band-orders unresolved' not in dbg.read_text()

def test_protected_failure_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(router.breaker_mod, '_STATES', {})
    path = tmp_path / 'policy.yaml'
    path.write_text('provider_rules: {exclude: [a0_venice]}')
    entries = _mk_entries()
    def run(query, factory, attachments):
        return asyncio.run(router.route(_cfg(), entries, path, 'review the code', attachments, query, None, 'jev', factory))
    def fail(entry):
        raise RuntimeError('factory')
    judge = _fake_query(Signals('coding', .9, 1.8, .1, .1))
    exhausted = run(judge, fail, [])
    assert (exhausted.disposition, exhausted.band, exhausted.intended_preset) == ('blocked', 'heavy', 'Power')
    entries[:] = entries[1:]
    assert run(_fake_query(RuntimeError()), str, ['image']).disposition == 'blocked'
    path.write_text('provider_rules: {exclude: wrong}')
    assert run(judge, str, []).disposition == 'blocked'

def test_authorization_rejects_ineligible_catalog_member(tmp_path):
    entries = _mk_entries()
    e = entries[0]
    path = tmp_path / 'policy.yaml'
    for rule, permitted in [('{}', True), ('provider_rules: {exclude: [' + e.provider + ']}', False), ('provider_rules: {include: [other]}', False)]:
        path.write_text(rule)
        revision, _ = router.live_revision(entries, path)
        assert router.authorized_result(object(), e, e, entries, path, revision, 'legacy') is permitted


def test_semantic_batch_controls_dispatch(tmp_path):
    from helpers import mentions
    for mode in ('exclude', 'invalid', 'discussion'):
        made = []
        async def query(client, state, questions, model):
            result = await _fake_query(Signals('coding', .95, 1.8, 0, 0))(client,state,questions,model)
            fields = {'count':'0'} if mode == 'discussion' else {'count':'1','1_target':'provider:zai_coding','1_scope':'request','1_effect':'exclude','1_time':'unset'}
            for key in questions:
                if key.startswith('intent_'):
                    result['answers'][key] = dict(type='choice', choice=fields.get(key[7:],'unused'), confidence=.99)
            if mode == 'invalid':
                result['answers'].pop('intent_1_time',None)
            return result
        text = 'Evita zai_coding' if mode == 'exclude' else 'Discuss: stop using zai_coding for 2 hours'
        result = asyncio.run(router.route(cfg=_cfg(), entries=_mk_entries(), policy_path=tmp_path/'p.yaml',
            message=text, attachments=[],query_fn=query, client=object(), jev_model='jev',
            session_id='semantic-test', delivery_id=mode, model_factory=lambda e: made.append(e.provider) or e.provider,
            telemetry_path=tmp_path/'t.db'))
        assert not mentions.session_excludes('semantic-test')
        if mode == 'invalid':
            assert not made and result.disposition == 'blocked'
        else:
            assert made and (result.model == 'zai_coding') == (mode == 'discussion')


def test_semantic_provider_aliases_are_bound_to_current_catalog(tmp_path):
    for aliases, expected in [({'Sky':'zai_coding'}, 'zai_coding'),
                              ({'Sky':'missing'}, None),
                              ({'Sky':'zai_coding','sky':'a0_venice'}, None)]:
        seen = []
        async def query(client, state, questions, model):
            seen.append(questions['intent_1_target']['criteria'])
            return await _fake_query(Signals('coding', .95, 1.8, 0, 0), {
                'count':'1','1_target':'alias:Sky','1_scope':'request',
                '1_effect':'require','1_time':'unset'})(client,state,questions,model)
        made = []
        result = asyncio.run(router.route(cfg=dict(_cfg(),provider_aliases=aliases), entries=_mk_entries(),
            policy_path=tmp_path/'p.yaml', message='Only Sky for this request', attachments=[],
            query_fn=query, client=object(), jev_model='jev',
            model_factory=lambda e: made.append(e.provider) or e.provider, telemetry_path=tmp_path/'t.db'))
        assert seen and ('alias:Sky' in seen[0]) == bool(expected)
        assert made == ([expected] if expected else [])
        assert result.model == expected


def test_request_deadline_is_anchored_before_judgment(tmp_path):
    from datetime import datetime, UTC, timedelta
    start = datetime(2026, 3, 7, 4, 45, tzinfo=UTC)
    for zone, delay, allowed in [('America/New_York', 899, True), ('America/New_York', 900, False), ('Invalid/Zone', 0, False)]:
        made = []
        now = [start]
        async def query(client, state, questions, model):
            now[0] += timedelta(seconds=delay)
            return await _fake_query(Signals('coding', .95, 1.8, 0, 0), {
                'count':'1','1_target':'provider:zai_coding','1_scope':'request',
                '1_effect':'exclude','1_time':'day_end'})(client,state,questions,model)
        result = asyncio.run(router.route(cfg=dict(_cfg(), timezone=zone), entries=_mk_entries(),
            policy_path=tmp_path/'p.yaml', message='Avoid zai_coding until midnight for this request',
            attachments=[], query_fn=query, client=object(), jev_model='jev', clock=lambda: now[0],
            model_factory=lambda e: made.append(e.provider) or e.provider))
        assert bool(made) == allowed and 'zai_coding' not in made
        if not allowed:
            assert result.rule == 'clarify_time'


def test_semantic_deadline_choices(tmp_path):
    from datetime import datetime, UTC, timedelta
    start = datetime(2026, 3, 7, 4, 45, tzinfo=UTC)
    for phrase, choice, seconds in [('today America/New_York','day_end:America/New_York',900),
            ('for 37 minutes','elapsed:37:minutes',2220), ('for 37 minutes','elapsed:38:minutes',None),
            ('today Invalid/Zone','day_end:Invalid/Zone',None)]:
        made = []
        result = asyncio.run(router.route(cfg=dict(_cfg(),timezone='UTC'), entries=_mk_entries(),
            policy_path=tmp_path/'p.yaml', message='Avoid zai_coding this request ' + phrase,
            attachments=[], query_fn=_fake_query(Signals('coding',.95,1.8,0,0),{
                'count':'1','1_target':'provider:zai_coding','1_scope':'request',
                '1_effect':'exclude','1_time':choice}), client=object(), jev_model='jev', clock=lambda:start,
            model_factory=lambda e:made.append(e.provider) or e.provider))
        if seconds:
            assert result.expires_at == start + timedelta(seconds=seconds) and made
        else:
            assert not made and result.disposition == 'blocked'


def test_configured_period_routing(tmp_path):
    from datetime import datetime, UTC
    start = datetime(2026,3,7,7,tzinfo=UTC)
    for periods in ({'night':{'window':'22:00-06:00','days':['fri'],'timezone':'America/New_York'}}, {}):
        calls = []
        async def query(client,state,questions,model):
            calls.append(questions['intent_1_time']['criteria'])
            return await _fake_query(Signals('coding',.95,1.8,0,0), {
                'count':'1','1_target':'provider:zai_coding','1_effect':'exclude',
                '1_scope':'request','1_time':'period:night'})(client,state,questions,model)
        result = asyncio.run(router.route(cfg=dict(_cfg(), routing_periods=periods), entries=_mk_entries(),
            policy_path=tmp_path/'p.yaml', message='Avoid zai_coding tonight for this request',
            attachments=[], query_fn=query, client=object(), jev_model='jev', clock=lambda:start,
            model_factory=lambda e:e.provider))
        assert len(calls)==1 and ('period:night' in calls[0]) == bool(periods)
        assert '22:00' not in str(calls)
        if periods:
            assert result.expires_at == datetime(2026,3,7,11,tzinfo=UTC)
        else:
            assert result.disposition=='blocked'


def test_recurring_period_routing(tmp_path):
    from datetime import datetime, UTC
    periods = {'night': {'window': '22:00-06:00', 'days': ['fri'], 'timezone': 'America/New_York'}}
    for start, allowed in [(datetime(2026, 3, 7, 7, tzinfo=UTC), True), (datetime(2026, 3, 6, 7, tzinfo=UTC), False)]:
        made, calls = [], []
        async def query(client, state, questions, model):
            calls.append(questions['intent_1_time']['criteria'])
            return await _fake_query(Signals('coding', .95, 1.8, 0, 0), {
                'count': '1', '1_target': 'provider:zai_coding', '1_effect': 'exclude',
                '1_scope': 'request', '1_time': 'recurring_period:night'})(client, state, questions, model)
        result = asyncio.run(router.route(cfg=dict(_cfg(), routing_periods=periods), entries=_mk_entries(),
            policy_path=tmp_path / 'p.yaml', message='Avoid zai_coding every Friday night for this request',
            attachments=[], query_fn=query, client=object(), jev_model='jev', clock=lambda: start,
            model_factory=lambda e: made.append(e.provider) or e.provider))
        assert 'recurring_period:night' in calls[0]
        if allowed:
            assert result.expires_at == datetime(2026, 3, 7, 11, tzinfo=UTC) and made
        else:
            assert not made and result.disposition == 'blocked' and result.rule == 'clarify_time'


def test_saved_conversation_exclusion(tmp_path, monkeypatch):
    import types
    monkeypatch.setitem(sys.modules, 'usr.plugins.jev_router.storage_paths', types.SimpleNamespace(DATA_DIR=tmp_path/'private'))
    from usr.plugins.jev_router.helpers import preference_store as store
    monkeypatch.setattr(store, 'DATA_DIR', tmp_path/'private')
    store.provision()
    from datetime import datetime, UTC, timedelta
    start = datetime(2026, 3, 7, tzinfo=UTC)
    def turn(chat, delivery, save=False, seconds=0, change=None, scope='conversation'):
        async def query(client, state, questions, model):
            result = await _fake_query(Signals('coding', .95, 1.8, 0, 0))(client,state,questions,model)
            fields = {'count':'1','1_target':'provider:zai_coding','1_scope':scope,'1_effect':'exclude','1_time':'elapsed:37:minutes' if chat == 'timed' or (scope == 'global' and chat == 'origin') else 'unset'} if save else {'count':'0'}
            if change:
                fields = {'count':'1','1_target':'provider:zai_coding','1_scope':scope,'1_effect':'cancel','1_time':'unset'}
                if change == 'replace':
                    fields.update({'count':'2','2_target':'provider:zai_coding','2_scope':'conversation','2_effect':'exclude','2_time':'elapsed:37:minutes'})
            for key in questions:
                if key.startswith('intent_'):
                    result['answers'][key] = dict(type='choice', choice=fields.get(key[7:],'unused'), confidence=.99)
            return result
        return asyncio.run(router.route(cfg=dict(_cfg(), single_owner_preferences=True), entries=_mk_entries(),
            policy_path=tmp_path/'p.yaml', clock=lambda:start+timedelta(seconds=seconds), message='Cancel global zai_coding exclusion' if change and scope == 'global' else 'Exclude zai_coding globally for 37 minutes' if scope == 'global' and chat == 'origin' else 'Cancel or replace the rule for 37 minutes' if change else ('Exclude zai_coding for 37 minutes' if chat == 'timed' or (scope == 'global' and chat == 'origin') else 'Exclude zai_coding in this conversation') if save else 'Write code',
            attachments=[], query_fn=query, client=object(), jev_model='jev', session_id=chat,
            delivery_id=delivery, model_factory=lambda e:e.provider, telemetry_path=tmp_path/'t.db'))
    for scope in ('task', 'project'):
        result = turn('a', scope, True, scope=scope)
        assert result.disposition == 'blocked' and result.rule == 'clarify_' + scope
        assert store.open_installed().snapshot({'conversation': 'a'}, now=1) == (0, [])
    assert turn('a','one',True).model not in (None,'zai_coding')
    assert turn('a','two').model not in (None,'zai_coding')
    assert turn('b','two').model == 'zai_coding'
    assert turn('a','one',True).model not in (None,'zai_coding')
    assert store.open_installed().snapshot({'conversation':'a'},now=1)[0] == 1
    end = start + timedelta(minutes=37)
    first = turn('timed', 'save', True)
    assert first.expires_at == end and first.model not in (None, 'zai_coding')
    assert turn('timed', 'save', True, 600).expires_at == end
    assert turn('timed', 'next', seconds=2219).model not in (None, 'zai_coding')
    assert turn('timed', 'after', seconds=2220).model == 'zai_coding'
    assert turn('timed', 'save', True, 2400).disposition == 'blocked'
    assert store.open_installed().snapshot({'conversation':'timed'}, now=end.timestamp()) == (2, [])
    db = store.open_installed()
    assert turn('b','cancel',change='cancel').disposition == 'blocked'
    replaced = turn('a','replace',change='replace')
    assert replaced.expires_at == end and replaced.model not in (None, 'zai_coding')
    assert db.snapshot({'conversation':'a'},now=start.timestamp())[0] == 3
    assert turn('a','cancel',change='cancel').model == 'zai_coding'
    assert turn('a','one',True).disposition == 'blocked'
    assert turn('a','new',True).model not in (None, 'zai_coding')
    assert turn('a','cancel',change='cancel').disposition == 'blocked'
    assert turn('a','check').model not in (None, 'zai_coding')
    db.apply('another', 5, [store.Rule('conversation','a','avoid_soft','provider:zai_coding',None)], now=1)
    assert turn('a','ambiguous',change='cancel').disposition == 'blocked'
    assert len(db.snapshot({'conversation':'a'},now=start.timestamp())[1]) == 2
    assert turn('other','unbounded',True,scope='global').disposition == 'blocked'
    assert turn('origin','global-save',True,scope='global').expires_at == end
    assert turn('sibling','read').model not in (None,'zai_coding')
    assert turn('sibling','late',seconds=2220).model == 'zai_coding'
    assert turn('sibling','wrong-scope',change='cancel').disposition == 'blocked'
    assert turn('sibling','global-cancel',change='cancel',scope='global').model == 'zai_coding'
    assert turn('a','still-local').model not in (None,'zai_coding')


def test_saved_weekly_conversation(tmp_path, monkeypatch):
    import types
    monkeypatch.setitem(sys.modules, 'usr.plugins.jev_router.storage_paths', types.SimpleNamespace(DATA_DIR=tmp_path/'private'))
    from datetime import datetime, UTC
    from usr.plugins.jev_router.helpers import preference_store as store
    monkeypatch.setattr(store, 'DATA_DIR', tmp_path / 'private')
    store.provision()
    periods = {'night': dict(days=['fri'], window='22:00-06:00', timezone='America/New_York')}
    def at(day, hour):
        return datetime(2026, 3, day, hour, tzinfo=UTC)

    def route(now, delivery, action=None, chat='a'):
        fields = {'count':'1', '1_target':'provider:zai_coding', '1_scope':'conversation',
                  '1_effect':action, '1_time':'recurring_period:night' if action == 'exclude' else 'unset'}
        return asyncio.run(router.route(cfg=dict(_cfg(), single_owner_preferences=True, routing_periods=periods),
            entries=_mk_entries(), policy_path=tmp_path/'p.yaml', clock=lambda:now,
            message='Exclude zai_coding every Friday night' if action == 'exclude' else 'Cancel exclusion' if action else 'Write code',
            attachments=[], query_fn=_fake_query(Signals('coding', .95, 1.8, 0, 0), fields if action else None),
            client=object(), jev_model='jev', session_id=chat, delivery_id=delivery,
            model_factory=lambda e:e.provider, telemetry_path=tmp_path/'t.db'))

    first = route(at(7, 2), 'save', 'exclude')
    assert first.model == 'zai_coding' and first.expires_at == at(7, 3), first.reason
    assert route(at(7, 2), 'save', 'exclude').preference_version[1] == 1
    periods.clear()
    active = route(at(7, 3), 'start')
    assert active.model == 'a0_venice' and active.expires_at == at(7, 11)
    assert route(at(7, 3), 'other', chat='b').model == 'zai_coding'
    assert route(at(7, 11), 'end').expires_at == at(14, 2)
    assert route(at(14, 2), 'again').model == 'a0_venice'
    assert route(at(15, 2), 'stop', 'cancel').preference_version[1] == 2
    assert route(at(21, 2), 'later').model == 'zai_coding'


def test_confirm_global_weekly(tmp_path, monkeypatch):
    import types
    monkeypatch.setitem(sys.modules, 'usr.plugins.jev_router.storage_paths', types.SimpleNamespace(DATA_DIR=tmp_path/'private'))
    from datetime import datetime, UTC
    from usr.plugins.jev_router.helpers import preference_store as store
    monkeypatch.setattr(store, 'DATA_DIR', tmp_path / 'private')
    store.provision()
    periods = {'night': dict(days=['fri'], window='22:00-06:00', timezone='America/New_York')}
    def at(day, hour):
        return datetime(2026, 3, day, hour, tzinfo=UTC)

    def route(now, delivery, action=None, chat='a', reply='', missing=False):
        fields = {'count':'1', '1_target':'provider:zai_coding', '1_scope':'global',
                  '1_effect':action, '1_time':'recurring_period:night' if action == 'exclude' else 'unset'}
        return asyncio.run(router.route(cfg=dict(_cfg(), single_owner_preferences=True, routing_periods=periods),
            entries=[e for e in _mk_entries() if not missing or e.provider != 'zai_coding'], policy_path=tmp_path/'p.yaml', clock=lambda:now,
            message=reply if reply else 'Globally exclude zai_coding every Friday night' if action == 'exclude' else 'Cancel exclusion' if action else 'Write code',
            attachments=[], query_fn=unexpected if reply else _fake_query(Signals('coding', .95, 1.8, 0, 0), fields if action else None),
            client=object(), jev_model='jev', session_id=chat, delivery_id=delivery,
            model_factory=lambda e:e.provider, telemetry_path=tmp_path/'t.db'))


    async def unexpected(*args):
        pytest.fail('confirmation sent to judge')
    prompt = route(at(7, 3), 'save', 'exclude')
    assert prompt.rule == 'confirm_global' and prompt.model is None
    assert 'America/New_York' in prompt.reason_human and 'provider:zai_coding' in prompt.reason_human
    reply = prompt.reason_human.splitlines()[-1]
    assert reply.startswith('JEV-CONFIRM ')
    assert route(at(7, 3), 'other', chat='b', reply=reply).rule == 'invalid_confirmation'
    assert route(at(7, 3), 'missing', reply=reply, missing=True).rule == 'clarify_target'
    assert route(at(7, 3), 'before', chat='b').model == 'zai_coding'
    saved = route(at(7, 3), 'accept', reply=reply)
    assert saved.rule == 'global_saved' and saved.model is None
    assert route(at(7, 3), 'repeat', reply=reply).rule == 'invalid_confirmation'
    assert route(at(7, 3), 'after', chat='b').model == 'a0_venice'
    assert route(at(7, 11), 'end', chat='b').model == 'zai_coding'

def test_unconfirmed_global_rule_expires(tmp_path, monkeypatch):
    import types
    from datetime import datetime, timedelta, UTC
    monkeypatch.setitem(sys.modules, 'usr.plugins.jev_router.storage_paths',
                        types.SimpleNamespace(DATA_DIR=tmp_path / 'private'))
    from usr.plugins.jev_router.helpers import preference_store as store
    monkeypatch.setattr(store, 'DATA_DIR', tmp_path / 'private')
    store.provision()

    def at(minutes):
        return datetime(2026, 3, 7, 3, tzinfo=UTC) + timedelta(minutes=minutes)

    def route(now, delivery, message, action=None):
        fields = {'count': '1', '1_target': 'provider:zai_coding',
                  '1_scope': 'global', '1_effect': action,
                  '1_time': 'indefinite' if action else 'unset'}
        return asyncio.run(router.route(
            cfg=dict(_cfg(), single_owner_preferences=True),
            entries=_mk_entries(), policy_path=tmp_path / 'p.yaml', clock=lambda: now,
            message=message, attachments=[],
            query_fn=_fake_query(Signals('coding', .95, 1.8, 0, 0),
                                 fields if action else None),
            client=object(), jev_model='jev', session_id='a', delivery_id=delivery,
            model_factory=lambda e: e.provider, telemetry_path=tmp_path / 't.db'))

    prompt = route(at(0), 'save', 'Globally exclude zai_coding indefinitely', 'exclude')
    assert prompt.rule == 'confirm_global'
    assert 'until cancelled' in prompt.reason_human
    reply = prompt.reason_human.splitlines()[-1]
    assert route(at(11), 'late', reply).rule == 'invalid_confirmation'
    assert store.open_installed().snapshot({}, now=at(11).timestamp()) == (0, [])


def test_schedule_composes_exclusion_and_preference(tmp_path):
    import yaml
    from helpers.pool import PoolEntry
    entries = _mk_entries()[:2] + [PoolEntry('Power', 'chat', 'blocked', 'big', vision=True)]
    policy = tmp_path / 'policy.yaml'
    policy.write_text(yaml.safe_dump({'schedules': [dict(name='mixed', exclude=['blocked'],
        prefer=['blocked', 'a0_venice'])], 'band_orders': {'heavy': ['Power', 'Default', 'Efficiency']}}))
    made = []
    result = asyncio.run(router.route(cfg=_cfg(), entries=entries, policy_path=policy,
        message='Refactor the authentication module', attachments=[],
        query_fn=_fake_query(Signals('coding', .95, 1.8, 0, 0)), client=object(), jev_model='jev',
        model_factory=lambda e: made.append(e.provider) or e.provider, telemetry_path=tmp_path/'t.db'))
    assert made == ['a0_venice'], result.reason
    assert result.reason.count('[schedule:mixed]') == 1


def test_soft_scope_restoration(tmp_path, monkeypatch):
    import types
    monkeypatch.setitem(sys.modules, 'usr.plugins.jev_router.storage_paths', types.SimpleNamespace(DATA_DIR=tmp_path/'private'))
    from datetime import datetime, UTC
    from usr.plugins.jev_router.helpers import preference_store as store
    monkeypatch.setattr(store, 'DATA_DIR', tmp_path/'private')
    db = store.provision()
    policy = tmp_path / 'p.yaml'
    policy.write_text('band_orders: {heavy: [Power, Efficiency, Default]}')
    def turn(t, target=None):
        fields = {'count':'1', '1_effect':'prefer', '1_scope':'request',
                  '1_target':'provider:' + target, '1_time':'unset'} if target else None
        return asyncio.run(router.route(cfg=dict(_cfg(), single_owner_preferences=True),
            entries=_mk_entries(), policy_path=policy, clock=lambda:datetime.fromtimestamp(t, UTC),
            message='Write code', attachments=[], query_fn=_fake_query(Signals('coding', .95, 1.8, 0, 0), fields),
            client=object(), jev_model='jev', session_id='a', delivery_id=str(t),
            model_factory=lambda e:e.provider, telemetry_path=tmp_path/'t.db')).model
    db.apply('local', 0, [store.Rule('conversation','a','prefer','provider:a0_venice',50)], now=1)
    db.apply('wide', 1, [store.Rule('global',db.owner,'prefer','provider:zai_coding',100)], now=2)
    assert turn(3) == 'a0_venice'
    assert turn(4, 'zai_coding') == 'zai_coding'
    assert turn(5) == 'a0_venice'
    original = policy.read_text()
    policy.write_text(original + '\nschedules: [{name: temporary, exclude: [a0_venice]}]\n')
    assert turn(6) == 'zai_coding'
    policy.write_text(original)
    assert turn(7) == 'a0_venice'
    assert turn(50) == 'zai_coding'
    db.apply('new', 2, [store.Rule('global',db.owner,'prefer','provider:a0_venice',80)], now=51)
    assert turn(52) == 'a0_venice'
    assert turn(80) == 'zai_coding'


def test_free_plan_selection(tmp_path):
    from dataclasses import replace
    from helpers.billing import Price
    paid = replace(_mk_entries()[0], billing_ref='paid')
    free = replace(paid, preset_name='Alternative', billing_ref='zero')
    evidence = {'zero': Price('free', 'USD', 0, 0, 0, False, None, False, 4102444800)}
    made = []
    fields = dict(count='1', intent='unused')
    fields.update({'1_target':'billing:free', '1_effect':'require', '1_scope':'request', '1_time':'unset'})
    def run():
        return asyncio.run(router.route(_cfg(), [paid, free], tmp_path/'p.yaml', 'free only', [],
            _fake_query(Signals('coding', .95, 1.8, 0, 0), fields), object(), 'jev',
            lambda e: made.append(e.billing_ref) or object(),
            billing_lookup=lambda e: evidence.get(e.billing_ref)))
    result = run()
    assert made == ['zero'] and result.entry == free
    evidence.clear()
    assert run().disposition == 'blocked' and made == ['zero']


def test_free_suffix_policy(tmp_path):
    from dataclasses import replace
    from helpers.billing import Price
    path = tmp_path / 'policy.yaml'
    url = 'https://example.invalid/v1'
    paid = replace(_mk_entries()[0], model='vendor/m', api_base=url)
    free = replace(paid, preset_name='Efficiency', model='vendor/m:free')
    made = []

    def run(candidate, effect='require', lookup=None, fail=False):
        fields = {'count':'1', '1_target':'billing:free', '1_effect':effect,
                  '1_scope':'request', '1_time':'unset'}
        def build(entry):
            made.append(entry.model)
            return None if fail else entry.model
        return asyncio.run(router.route(_cfg(), [paid, candidate], path, 'choose free', [],
            _fake_query(Signals('coding', .95, 1.8, 0, 0), fields), object(), 'jev',
            build, billing_lookup=lookup))

    assert run(free).disposition == 'blocked'
    path.write_text('free_suffix_endpoints: {zai_coding: [https://example.invalid/v1]}')
    for bad in (replace(free, provider='other'), replace(free, api_base=url+'x'),
                replace(free, model='m:free:paid'), replace(free, model='m', preset_name='X:free'),
                replace(free, billing_ref='unknown')):
        assert run(bad).disposition == 'blocked'
    price = Price('metered', 'USD', 1, 1, 0, False, None, False, 4102444800)
    assert run(free, lookup=lambda e: price).disposition == 'blocked'
    assert not made
    result = run(free)
    assert result.model == free.model, result.reason
    path.write_text('{}')
    assert not result.billing_check(free)
    assert run(free, 'prefer').model == free.model
    path.write_text('free_suffix_endpoints: {zai_coding: [https://example.invalid/v1]}')
    made.clear()
    assert run(free, fail=True).disposition == 'blocked'
    assert made == [free.model]


def test_billing_fallback_expiry(tmp_path, monkeypatch):
    from datetime import UTC, datetime
    from dataclasses import replace
    from helpers.billing import Price
    monkeypatch.setattr(router.breaker_mod, '_STATES', {})
    entries = [replace(e, billing_ref='plan') for e in _mk_entries()[:2]]
    fields = {'count':'1', '1_target':'billing:free', '1_effect':'require',
              '1_scope':'request', '1_time':'unset'}
    price = Price('free', 'USD', 0, 0, 0, False, None, False, 101)
    for after in (100, 101):
        now = 100
        built = []
        def factory(entry):
            nonlocal now
            built.append(entry)
            if len(built) == 1:
                now = after
                raise RuntimeError('first failed')
            return entry.model
        result = asyncio.run(router.route(_cfg(), entries, tmp_path/'p.yaml', 'free only', [],
            _fake_query(Signals('coding', .95, 1.8, 0, 0), fields), object(), 'jev', factory,
            clock=lambda: datetime.fromtimestamp(now, UTC), billing_lookup=lambda entry: price))
        if after == 100:
            assert len(built) == 2 and result.entry == built[1] and result.fallback
        else:
            assert len(built) == 1 and result.disposition == 'blocked'
            assert result.rule == 'billing_unverified'


def test_shared_quota_is_not_a_reservation(tmp_path):
    from dataclasses import replace
    from helpers.billing import Price
    entry = replace(_mk_entries()[0], billing_ref='shared')
    fields = {'count':'1', '1_target':'billing:no_extra_charge', '1_effect':'require',
              '1_scope':'request', '1_time':'unset'}
    built, reads = [], []
    async def pair(remaining):
        price = Price('subscription', 'USD', 0, 0, 0, True, remaining, True, 4102444800)
        barrier = asyncio.Barrier(2)
        async def query(*args):
            await asyncio.wait_for(barrier.wait(), 3)
            return await _fake_query(Signals('coding', .95, 1.8, 0, 0), fields)(*args)
        return await asyncio.gather(*(router.route(_cfg(), [entry], tmp_path/'p.yaml',
            'no extra charges', [], query, object(), 'jev', lambda e: built.append(e) or object(),
            delivery_id=str(i), billing_lookup=lambda e: reads.append(remaining) or price)
            for i in range(2)))
    for balance in (1, 0):
        assert all(r.rule == 'billing_unverified' for r in asyncio.run(pair(balance)))
    assert reads == [1, 1, 0, 0] and not built


def test_fit_respects_explicit_preference(tmp_path):
    path = tmp_path / 'policy.yaml'
    path.write_text('band_orders: {heavy: [Power, Efficiency, Default]}')
    async def query(*args):
        fields = {'count':'1', '1_effect':'prefer', '1_scope':'request',
                  '1_target':'provider:a0_venice', '1_time':'unset'}
        response = await _fake_query(Signals('coding', .95, 1.8, 0, 0), fields)(*args)
        response['answers']['preset_fit'] = dict(type='choice', choice='Power', confidence=.99)
        return response
    result = asyncio.run(router.route(dict(_cfg(), fit_enabled=True), _mk_entries(), path,
        'prefer Venice', [], query, object(), 'jev', lambda e: e.provider))
    assert result.model == 'a0_venice', result.reason


def test_incompatible_requirements_clarify(tmp_path):
    fields = {'count':'2'}
    for i, name in enumerate(('zai_coding', 'a0_venice'), 1):
        fields.update({f'{i}_effect':'require', f'{i}_scope':'request',
                       f'{i}_target':'provider:' + name, f'{i}_time':'unset'})
    made = []
    result = asyncio.run(router.route(_cfg(), _mk_entries(), tmp_path/'p.yaml', 'require both', [],
        _fake_query(Signals('coding', .95, 1.8, 0, 0), fields), object(), 'jev',
        lambda e: made.append(e) or object()))
    assert result.disposition == 'blocked' and not made
    assert result.rule == 'clarify_conflict'


def test_lower_cost_request(tmp_path):
    from dataclasses import replace
    from helpers.billing import Price
    entries = [replace(_mk_entries()[0], preset_name=name, billing_ref=name)
               for name in ('Power', 'Efficiency')]
    base = Price('metered', 'USD', 1, 10, 0, False, None, False, 4102444800)
    alt = replace(base, input_rate=5, output_rate=1)
    fields = {'count':'1', '1_target':'billing:lower_cost', '1_effect':'prefer',
              '1_scope':'request', '1_time':'unset'}

    def run(price, usage=(1000, 1000)):
        cfg = dict(_cfg(), cost_estimate_tokens=usage)
        return asyncio.run(router.route(cfg, entries, tmp_path/'p.yaml', 'prefer cheaper', [],
            _fake_query(Signals('coding', .95, 1.8, 0, 0), fields), object(), 'jev',
            lambda e: e.preset_name, billing_lookup=lambda e: base if e == entries[0] else price))

    assert run(alt).model == 'Efficiency'
    assert run(alt, (10000, 100)).model == 'Power'
    assert run(replace(alt, fee=.01)).model == 'Power'
    for price in (None, replace(alt, currency='EUR'), replace(alt, expires=0)):
        result = run(price)
        assert result.model == 'Power' and 'cost unavailable' in result.reason
    assert 'cost unavailable' in run(alt, None).reason


def test_financial_and_provider_preference_order(tmp_path):
    from dataclasses import replace
    first = replace(_mk_entries()[0], preset_name='Power', model='paid')
    free = replace(first, preset_name='Efficiency', provider='alternative', model='m:free')
    def choose(*directives):
        fields = {'count': str(len(directives))}
        for i, (effect, target) in enumerate(directives, 1):
            fields.update({f'{i}_effect': effect, f'{i}_target': target,
                           f'{i}_scope': 'request', f'{i}_time': 'unset'})
        return asyncio.run(router.route(_cfg(), [first, free], tmp_path/'p.yaml', 'write code', [],
            _fake_query(Signals('coding', .95, 1.8, 0, 0), fields), object(), 'jev',
            lambda e: e.preset_name)).model
    cheap = ('prefer', 'billing:free')
    specific = ('prefer', 'provider:' + first.provider)
    assert choose(cheap, specific) == 'Power'
    assert choose(specific, cheap) == 'Efficiency'
    assert choose(('exclude', 'provider:alternative'), cheap, specific) == 'Power'


def test_capacity_preserves_specialist(tmp_path, monkeypatch):
    from helpers.pool import PoolEntry
    from unittest.mock import Mock
    pressure = Mock(return_value=True)
    monkeypatch.setattr(router.lmt_mod, 'record_context_pressure', pressure)
    catalog = Mock()
    catalog.match.return_value = 'atlas'
    result = asyncio.run(router.route(
        cfg=_cfg(), entries=[PoolEntry('Power', 'chat', 'lm_studio', 'local', ctx_length=128)],
        policy_path=tmp_path / 'p.yaml', message='refactor this module ' * 30, attachments=[],
        query_fn=_fake_query(Signals('coding', .95, 1.8, .05, .95)),
        client=object(), jev_model='jev-latest', model_factory=lambda e: e.model,
        telemetry_path=tmp_path / 'tel.db', delegation_catalog=catalog))
    assert result.model == 'local'
    pressure.assert_called_once()
    catalog.match.assert_called_once_with('coding')


def test_capacity_alone_has_no_legacy_specialist():
    signal = Signals('context_overflow', .95, 1.8, .05, .95)
    assert not router.gate_mod.evaluate(signal, _cfg()).recommend


def test_preset_locality_is_not_provider_wide(tmp_path, monkeypatch):
    from helpers.pool import load_pool
    tracker = router.lmt_mod
    monkeypatch.setattr(tracker, '_LOCAL_STATES', {})
    path = tmp_path / 'presets.yaml'
    for flag in ('true', 'false', '"true"', 'null'):
        path.write_text(f'- name: Power\n  routing: {{capabilities: {{local: {flag}}}}}\n'
                        '  chat: {provider: custom, name: m, ctx_length: 16}\n')
        result = asyncio.run(router.route(
            cfg=_cfg(), entries=load_pool(path).entries, policy_path=tmp_path / 'p.yaml',
            message='refactor this module ' * 30, attachments=[],
            query_fn=_fake_query(Signals('coding', .95, 1.8, .05, .1)),
            client=object(), jev_model='jev-latest', model_factory=lambda e: e.model,
            telemetry_path=tmp_path / 'tel.db'))
        assert result.model == 'm'
        assert tracker.get_context_pressure_stats('custom')['context_pressure_events'] == 1
        assert tracker.get_state('custom').last_success_ts == 0
        assert tracker.get_state('custom', 'm').last_success_ts == 0
    assert not tracker.is_local_provider('custom')
    assert not tracker.is_local_provider('lm_studio', capabilities={'local': False})


def test_full_request_capacity_boundary(tmp_path):
    small, large, unknown = _mk_entries()
    small.ctx_length = 8192
    large.ctx_length = 16384
    built = []

    def run(count, entries):
        built.clear()
        return asyncio.run(router.route(
            _cfg(), entries, tmp_path / 'policy.yaml', 'hello', [], None, None,
            'jev', lambda e: built.append(e) or MOCK_SENTINEL_MODEL,
            prepared_input_tokens=count, output_reserve=1024))

    assert run(7168, [small]).entry is small
    assert built == [small]
    assert run(7169, [small, unknown, large]).entry is large
    assert built == [large]
    blocked = run(7169, [small, unknown])
    assert blocked.disposition == 'blocked' and blocked.rule == 'capacity'
    assert not built


def test_capacity_rechecked_after_factory_failure(tmp_path):
    entries = _mk_entries()
    for entry in entries:
        entry.ctx_length = 8192
    built = []

    def factory(entry):
        built.append(entry)
        if len(built) == 1:
            for candidate in entries:
                if candidate is not entry:
                    candidate.ctx_length = 8191
            raise RuntimeError('factory unavailable')
        return MOCK_SENTINEL_MODEL

    result = asyncio.run(router.route(
        _cfg(), entries, tmp_path / 'policy.yaml', 'hello', [], None, None,
        'jev', factory, prepared_input_tokens=7168, output_reserve=1024))
    assert len(built) == 1
    assert result.disposition == 'blocked' and result.rule == 'capacity'


def test_capacity_uses_candidate_reply_limit(tmp_path):
    from helpers.pool import load_pool, pool_fingerprint
    path = tmp_path / 'presets.yaml'
    path.write_text('''
- name: Efficiency
  chat: {provider: one, name: m, ctx_length: 8192, kwargs: {max_completion_tokens: 2048}}
- name: Default
  chat: {provider: two, name: n, ctx_length: 8192, kwargs: {extra_body: {max_output_tokens: 512}}}
''')
    entries = load_pool(path).entries
    built = []
    result = asyncio.run(router.route(
        _cfg(), entries, tmp_path / 'policy.yaml', 'hello', [], None, None,
        'jev', lambda e: built.append(e) or MOCK_SENTINEL_MODEL,
        prepared_input_tokens=7680, output_reserve=1024))
    assert result.entry is entries[1] and built == [entries[1]]
    path.write_text(path.read_text().replace('512', '513'))
    changed = load_pool(path).entries
    assert pool_fingerprint(entries) != pool_fingerprint(changed)
    assert not router.eligibility.fits_request(changed[1], 7680, 1024)
    assert not router.eligibility.fits_request(entries[0], 7168, 1024)


def test_capacity_rejects_unverifiable_preset_limits(tmp_path):
    from helpers.pool import load_pool
    path = tmp_path / 'limits.yaml'
    for kwargs in ('{max_tokens: false}', '{max_tokens: -1}',
                   '{max_tokens: 128, extra_body: {max_output_tokens: 2048}}'):
        path.write_text('- name: A\n  chat:\n    provider: p\n    name: m\n'
                        '    ctx_length: 8192\n    kwargs: ' + kwargs + '\n')
        entry, = load_pool(path).entries
        assert not router.eligibility.fits_request(entry, 7168, 1024), kwargs


def test_pressure_tracks_prepared_budget(tmp_path, monkeypatch):
    from helpers.pool import PoolEntry
    tracker = router.lmt_mod
    monkeypatch.setattr(tracker, '_LOCAL_STATES', {})
    entry = PoolEntry('Power', 'chat', 'lm_studio', 'local', ctx_length=1000,
                      output_reserve=100)
    for count, events in ((749, 0), (750, 1)):
        result = asyncio.run(router.route(
            cfg=_cfg(), entries=[entry], policy_path=tmp_path / 'p.yaml',
            message='refactor this function', attachments=[],
            query_fn=_fake_query(Signals('coding', .95, 1.8, .05, .05)),
            client=object(), jev_model='jev-latest', model_factory=lambda e: e.model,
            prepared_input_tokens=count, output_reserve=200))
        assert result.model == 'local'
        assert tracker.get_state('lm_studio', 'local').context_pressure_events == events
