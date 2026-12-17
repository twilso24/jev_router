"""jev_router: per-call model routing on the chat_model_call_before hook.

Fires once per chat LLM call with a mutable ``call_data`` dict. When the
plugin is enabled, replaces ``call_data["model"]`` with the routed model.
Any failure keeps the framework model (never raises). A digest cache
avoids re-running Jev for repeated loop iterations of one user message.
"""
from __future__ import annotations

import os
import time

from pathlib import Path
from typing import Any, Dict
from types import SimpleNamespace

from helpers.extension import Extension

PLUGIN_ROOT = Path(__file__).resolve().parents[3]
DECISION_CACHE: Dict[str, tuple] = {}
DECISION_CACHE_MAX = 32
DEBUG_LOG = Path(os.environ.get('JEV_ROUTER_DEBUG_LOG') or '/a0/tmp/jev_router_debug.log')


def _dbg(msg, level: str = 'debug') -> None:
    """Opt-in debug log; makes hook execution observable."""
    try:
        from usr.plugins.jev_router.helpers import router_logging as _rl
        _rl.debug('route', msg, level, path=DEBUG_LOG)
    except Exception:
        pass


_dbg('module imported')


DEFAULT_OUTPUT_RESERVE = 1024


def _flatten_text(value, images=None) -> str:
    if value is None:
        return ''
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float, bool)):
        return str(value)
    if isinstance(value, dict):
        if images is not None and value.get('type') in ('image_url', 'input_image', 'image'):
            images.append(1)
            return ''
        return ' '.join(f'{k} {_flatten_text(v, images)}' for k, v in value.items()
                        if k not in ('id',))
    if isinstance(value, (list, tuple)):
        return ' '.join(_flatten_text(v, images) for v in value)
    content = getattr(value, 'content', None)
    if content is not None:
        return _flatten_text(content, images)
    return str(value)


def _input_parts(call_data):
    # Chat and native Responses are alternative projections, not additive.
    projections = []
    image_count = 0
    for key in ('messages', 'responses_local_input_items', 'responses_input_items'):
        if key == 'responses_input_items' and not call_data.get('previous_response_id'):
            continue
        images = []
        lines = tuple(_flatten_text(item, images) for item in call_data.get(key) or [])
        image_count = max(image_count, len(images))
        # Skip identical projections and exact contiguous history excerpts.
        text = '\n'.join(filter(None, lines))
        if text and not any(text in old for old in projections):
            projections.append(text)
    tools = call_data.get('a0_responses_function_tools') or []
    suffix = _flatten_text(tools) if tools else ''
    return ['\n'.join(filter(None, (text, suffix))) for text in projections or ['']], image_count


def _text_tokens(text):
    if not text:
        return 0
    try:
        from helpers.tokens import approximate_tokens
        return int(approximate_tokens(text))
    except Exception:
        # Documented compatible fallback: ~4 characters per token.
        return max(1, -(-len(text) // 4))


def _input_budget(call_data):
    alternatives, images = _input_parts(call_data)
    tokens = call_data.get('prepared_input_tokens')
    if tokens is None:
        tokens = max(map(_text_tokens, alternatives))
    trusted = call_data.get('prepared_media_tokens')
    return tokens, images, trusted if type(trusted) is int and trusted > 0 else None


def _candidate_input(parts, entry):
    tokens, images, trusted = parts
    if type(tokens) is not int or tokens < 0:
        return None
    if not images:
        return tokens
    if entry is not None and getattr(entry, 'vision', False) is not True:
        return None
    if trusted is not None:
        return tokens + trusted
    allowance = (getattr(entry, 'capabilities', None) or {}).get('image_tokens_per_image')
    if type(allowance) is int and allowance > 0:
        return tokens + images * allowance
    return None


def _estimate_prepared_input_tokens(call_data, entry=None):
    return _candidate_input(_input_budget(call_data), entry)


def _declared_output_limit(model):
    kwargs = getattr(model, 'kwargs', None)
    if not isinstance(kwargs, dict):
        return None
    body = kwargs.get('extra_body')
    for source in (kwargs, body if isinstance(body, dict) else {}):
        for key in ('max_completion_tokens', 'max_tokens', 'max_output_tokens'):
            if key in source:
                return source[key]
    return None


def _resolve_output_reserve(model, cfg):
    declared = _declared_output_limit(model)
    if declared is not None:
        return declared if type(declared) is int and declared > 0 else None
    if 'output_reserve' in cfg:
        value = cfg.get('output_reserve')
        return value if type(value) is int and value >= 0 else None
    return DEFAULT_OUTPUT_RESERVE


def _entry_fits(entry, prepared_count, reserve) -> bool:
    if getattr(entry, 'output_reserve_unverified', False):
        return False
    declared = getattr(entry, 'output_reserve', None)
    if type(declared) is int and declared > 0:
        reserve = declared
    limit = getattr(entry, 'ctx_length', None)
    return (type(limit) is int and limit > 0
            and type(prepared_count) is int and prepared_count >= 0
            and type(reserve) is int and reserve >= 0
            and prepared_count + reserve <= limit)


def _plugin_cfg(agent) -> dict:
    try:
        from helpers import plugins
        cfg = plugins.get_plugin_config("jev_router", agent) or {}
    except Exception:
        cfg = {}
    if not isinstance(cfg, dict):
        cfg = {}
    return cfg


def _key_state(cfg: dict) -> str:
    """Return active|missing|never_configured; records a configured key."""
    import os
    from usr.plugins.jev_router.helpers import key_state as key_state_mod
    return key_state_mod.observe_key_state(cfg or {}, os.environ)


def _has_api_key(cfg: dict) -> bool:
    """True when a TypeSafe key is configured in settings or environment."""
    return _key_state(cfg) == 'active'


def _pool_entries():
    from usr.plugins.jev_router.helpers import pool as pool_mod
    presets = Path('/a0/usr/plugins/_model_config/presets.yaml')
    if not presets.exists():
        presets = PLUGIN_ROOT.parent / '_model_config' / 'presets.yaml'
    data = pool_mod.load_pool(presets)
    return [e for e in data.entries if e.role == 'chat']


def _make_model_factory(ext=None):
    from plugins._model_config.helpers import model_config
    import models

    def factory(entry):
        cfg = {
            'provider': entry.provider,
            'name': entry.model,
            'api_base': entry.api_base,
            'ctx_length': entry.ctx_length or 0,
            'vision': entry.vision,
        }
        # Reuse the model-config plugin's preset catalog instead of reading
        # YAML here. Only an explicit preset effort is an effort owner; band
        # policy stays disabled until reset-vs-unset is unambiguous.
        try:
            preset = model_config.get_preset_by_name(entry.preset_name)
            if isinstance(preset, dict):
                preset_cfg = model_config.preset_to_config(preset) or {}
                chat_cfg = preset_cfg.get('chat_model') or {}
                cfg.update(_shared_quota_limits(model_config, cfg, chat_cfg))
                preset_kwargs = chat_cfg.get('kwargs')
                if isinstance(preset_kwargs, dict):
                    import copy
                    cfg['kwargs'] = copy.deepcopy(preset_kwargs)
        except Exception as exc:
            _dbg('preset kwargs lookup skipped: ' + str(exc))
        mc = model_config.build_model_config(cfg, models.ModelType.CHAT)
        model = models.get_chat_model(
            mc.provider, mc.name, model_config=mc, **mc.build_kwargs())
        # Instrument the request snapshot, not this reusable factory result:
        # tracker closures must read the snapshot's per-turn kwargs.
        return model

    return factory


def _shared_quota_limits(model_config, selected: dict, chat_cfg: dict) -> dict:
    """Use the strictest nonzero cap per dimension across chat aliases."""
    from usr.plugins.jev_router.helpers import capacity

    key = capacity.quota_key(selected['provider'], selected['name'])
    try:
        presets = model_config.get_presets()
    except Exception as exc:
        _dbg('shared quota lookup skipped: ' + type(exc).__name__)
        presets = []
    peers = []
    for preset in presets:
        if not isinstance(preset, dict):
            continue
        chat = preset.get('chat')
        if isinstance(chat, dict) and capacity.quota_key(
                chat.get('provider'), chat.get('name')) == key:
            peers.append(chat)
    return capacity.effective_limits(chat_cfg, peers)


def _preset_effort(model) -> str:
    """Explicit effort from the model's preset config, not mutable request state."""
    conf = getattr(model, 'a0_model_conf', None)
    kwargs = getattr(conf, 'kwargs', None)
    if not isinstance(kwargs, dict):
        return ''
    value = kwargs.get('reasoning_effort')
    if value is None and isinstance(kwargs.get('extra_body'), dict):
        value = kwargs['extra_body'].get('reasoning_effort')
    return value if isinstance(value, str) else ''


def _billing_identity(model, entry):
    conf = getattr(model, 'a0_model_conf', None)
    kwargs = getattr(model, 'kwargs', None)
    if entry is None or conf is None or not isinstance(kwargs, dict):
        return False
    # The transport can merge extra_body after model selection.
    body = kwargs.get('extra_body', {})
    if not isinstance(body, dict):
        return False
    routing_keys = {'model', 'models', 'model_list', 'fallback', 'fallbacks'}
    if routing_keys.intersection(kwargs) or routing_keys.intersection(body):
        return False
    return (getattr(conf, 'provider', None) == entry.provider
            and getattr(conf, 'name', None) == entry.model
            and getattr(model, 'model_name', None) == f'{entry.provider}/{entry.model}'
            and getattr(conf, 'api_base', None) == entry.api_base
            and kwargs.get('api_base') == entry.api_base
            and kwargs.get('base_url', entry.api_base) == entry.api_base)


def _actual_entry(model, entry):
    """Use the created model's identity; a result entry can be stale."""
    conf = getattr(model, 'a0_model_conf', None)
    provider = getattr(conf, 'provider', None) or getattr(entry, 'provider', None)
    name = getattr(conf, 'name', None) or getattr(entry, 'model', None)
    if not isinstance(provider, str) or not isinstance(name, str):
        return None
    if not provider.strip() or not name.strip():
        return None
    # Carry the fields a cached rebuild needs, so a resolved identity can
    # replace a stale entry without losing factory inputs.
    return SimpleNamespace(
        provider=provider, model=name,
        preset_name=getattr(entry, 'preset_name', name),
        api_base=getattr(entry, 'api_base', ''),
        ctx_length=getattr(entry, 'ctx_length', 0),
        capabilities=dict(getattr(entry, 'capabilities', None) or {}),
        vision=getattr(entry, 'vision', False),
        output_reserve=getattr(entry, 'output_reserve', None),
        output_reserve_unverified=getattr(entry, 'output_reserve_unverified', False))


def _provider_catalog_peek():
    """Bounded, no-network provider-metadata read for effort capability.

    Returns a callback mapping a provider id to already-cached catalog data, or
    None. Only the reference plugin's existing in-memory metadata cache is
    read; the endpoint key comes from framework provider config. No fetch, no
    credential access, no network. When the reference plugin is absent or has
    no live cache entry, the callback returns None and capability stays unknown
    rather than being guessed.
    """
    try:
        import sys
        reference = sys.modules.get(
            'usr.plugins.a0_reasoning_effort.helpers.reasoning_effort')
        if reference is None:
            from usr.plugins.a0_reasoning_effort.helpers import (
                reasoning_effort as reference)
        cache = getattr(reference, '_provider_models_cache', None)
        known = getattr(reference, 'PROVIDER_METADATA_IDS', ())
    except Exception:
        cache, known = None, ()

    def peek(provider):
        try:
            if not isinstance(cache, dict) or provider not in known:
                return None
            from helpers import providers
            cfg = providers.get_provider_config('chat', provider) or {}
            endpoint = str((cfg.get('models_list') or {}).get('endpoint_url') or '')
            if not endpoint:
                return None
            cached = cache.get((provider, endpoint))
            if not cached:
                return None
            expires, data = cached
            if expires and expires < time.monotonic():
                return None
            return data
        except Exception:
            return None

    return peek


def _observe_effort(model, *, disposition, origin, outcome, route_reason):
    """Describe request fields without implying provider acceptance."""
    try:
        import json

        conf = getattr(model, 'a0_model_conf', None)
        provider = str(getattr(conf, 'provider', '') or '')
        name = str(getattr(conf, 'name', '') or '')
        model_name = str(getattr(model, 'model_name', '') or '')
        identity = model_name or (f'{provider}/{name}' if provider and name else '')
        kwargs = getattr(model, 'kwargs', None)
        if not isinstance(kwargs, dict):
            return
        extra = kwargs.get('extra_body')
        extra = extra if isinstance(extra, dict) else {}
        reasoning_value = kwargs.get('reasoning')
        reasoning_value = reasoning_value if isinstance(reasoning_value, dict) else {}
        top_effort = kwargs.get('reasoning_effort')
        nested_effort = extra.get('reasoning_effort')
        if 'reasoning' in kwargs:
            responses_field = 'reasoning.effort'
            responses_effort = reasoning_value.get('effort')
        elif top_effort is not None:
            responses_field = 'reasoning_effort'
            responses_effort = top_effort
        else:
            responses_field = 'reasoning.effort'
            responses_effort = None
        chat = {}
        if top_effort is not None:
            chat['reasoning_effort'] = top_effort
        if nested_effort is not None:
            chat['extra_body.reasoning_effort'] = nested_effort
        _dbg(lambda: 'effort_request ' + json.dumps({
            'model': identity,
            'disposition': disposition,
            'origin': origin,
            'outcome': outcome,
            'route_reason': str(route_reason or ''),
            'chat': chat,
            'responses': {
                'field': responses_field,
                'effort': responses_effort,
            },
        }, sort_keys=True, separators=(',', ':')))
    except Exception:
        pass


def _prepare_routed_model(ext, result, *, fallback_from_preset=None):
    """Create an isolated request model; never edit a cached model in place."""
    import copy
    from usr.plugins.jev_router.helpers import reasoning

    source = result.model
    entry = getattr(result, 'entry', None)
    snapshot = copy.copy(source)
    if isinstance(getattr(source, 'kwargs', None), dict):
        snapshot.kwargs = copy.deepcopy(source.kwargs)
    actual = _actual_entry(source, entry)
    if actual is not None and isinstance(getattr(snapshot, 'kwargs', None), dict):
        override = reasoning.chat_override(
            ext.agent, f'{actual.provider}/{actual.model}')
        preset = _preset_effort(source).strip()
        if override or preset:
            # Only explicit owners invoke effort shaping. With neither owner,
            # preserve an independent framework/reference-plugin result.
            # Reset-vs-unset cannot be inferred from the reference's None state.
            routed = SimpleNamespace(model=snapshot, entry=actual,
                                     band=getattr(result, 'band', ''))
            before = copy.deepcopy(snapshot.kwargs)
            selected = reasoning.apply_for_route(
                ext.agent, routed, preset_effort=preset, enabled=False,
                provider_catalog=_provider_catalog_peek())
            outcome = ('applied' if selected else
                       'cleared' if snapshot.kwargs != before else 'unchanged')
            # A present override may be rejected and fall back to the preset.
            # Attribute the validated selection, not merely the requested owner.
            if selected:
                origin = ('chat_override' if selected == override else 'preset')
            else:
                origin = 'chat_override' if override else 'preset'
            _observe_effort(
                snapshot, disposition='routed', origin=origin,
                outcome=outcome,
                route_reason=getattr(result, 'reason', ''))
        _instrument(ext, snapshot, actual,
                    fallback_from_preset=fallback_from_preset,
                    band=getattr(result, 'band', None))
    return snapshot


def _instrument(ext, model, entry, fallback_from_preset: str | None = None,
                band: str | None = None):
    # Track real API-call outcomes: breaker feedback + tuning telemetry.
    try:
        from usr.plugins.jev_router.helpers import call_tracker

        def on_outcome(provider, preset, ok, duration, error, usage=None,
                       fallback=None, cold_start=False, cold_start_ms=None,
                       context_pressure=False, ctx_length=None, estimated_tokens=None):
            _on_call_outcome(ext, provider, preset, ok, duration, error, fallback,
                             band=band, usage=usage)

        call_tracker.instrument(
            model, entry.provider, entry.preset_name, on_outcome,
            model_name=getattr(entry, 'model', ''), capabilities=getattr(entry, 'capabilities', None),
            fallback_from_preset=fallback_from_preset)
    except Exception as exc:
        _dbg('instrument failed: ' + str(exc))


def _instrument_kept_model(ext, model, fallback_from_preset: str | None = None):
    # Keep-model fallback: the framework's cached model still serves the
    # turn, so its real outcomes must reach telemetry + breaker too.
    # Attribution comes from the framework model config; without a provider
    # we stay silent rather than guess. Never raises.
    try:
        if model is None:
            return
        from usr.plugins.jev_router.helpers import call_tracker
        conf = getattr(model, 'a0_model_conf', None)
        provider = str(getattr(conf, 'provider', '') or '')
        if not provider:
            return
        name = str(getattr(conf, 'name', '') or provider)

        def on_outcome(prov, preset, ok, duration, error, usage=None,
                       fallback=None, cold_start=False, cold_start_ms=None,
                       context_pressure=False, ctx_length=None, estimated_tokens=None):
            _on_call_outcome(ext, prov, preset, ok, duration, error, fallback, usage=usage)

        call_tracker.instrument(model, provider, name, on_outcome,
                                model_name=getattr(conf, 'name', ''),
                                fallback_from_preset=fallback_from_preset)
    except Exception as exc:
        _dbg('kept-model instrument failed: ' + str(exc))


def _on_call_outcome(ext, provider, preset, ok, duration, error,
                     fallback_from_preset: str | None = None,
                     band: str | None = None, usage=None):
    cfg = {}
    if ext is not None:
        try:
            cfg = ext._jev_config()
            if not isinstance(cfg, dict):
                cfg = {}
        except Exception:
            cfg = {}
    # breaker feedback from real outcomes (config thresholds)
    try:
        from usr.plugins.jev_router.helpers import circuit_breaker as cb_mod
        if ok:
            cb_mod.record_success(provider)
        else:
            threshold = cfg.get('breaker_threshold')
            cooldown = cfg.get('breaker_cooldown_hours')
            tripped = cb_mod.record_fail(
                provider,
                threshold=int(threshold) if threshold else None,
                cooldown_hours=float(cooldown) if cooldown else None,
            )
            _dbg('provider fail provider=' + str(provider)
                 + ' tripped=' + str(tripped)
                 + ' err=' + str(error)[:80])
    except Exception:
        pass
    if ext is None:
        return
    switch = cfg.get('obs_fallback_enabled', True)
    if not isinstance(switch, bool):
        _dbg('call_observability invalid obs_fallback_enabled; using default=true')
    if switch is False:
        fallback_from_preset = None
    attribution = ('suppressed' if switch is False else
                   'present' if fallback_from_preset else 'absent')
    try:
        from usr.plugins.jev_router.helpers import telemetry as tel_mod
        conn = tel_mod.init_db(ext._telemetry_path())
        try:
            tel_mod.record_call(conn, provider, preset, ok, duration, error,
                                fallback_from_preset=fallback_from_preset,
                                band=band,
                                **{key: usage[key] for key in
                                   ('input_tokens', 'output_tokens', 'cost_usd')
                                   if isinstance(usage, dict) and key in usage})
        finally:
            conn.close()
    except Exception as exc:
        _dbg(f'call_observability fallback={attribution} write=failed error_type={type(exc).__name__}')
    else:
        _dbg(f'call_observability fallback={attribution} write=recorded ok={ok}')



async def _jev_query_fn(client, state, questions, model, timeout_s=2.0):
    from usr.plugins.jev_router.helpers import jev
    return await jev.query(client, state, questions, model, timeout_s=timeout_s)


def _instance_zone():
    from helpers.localization import Localization
    return Localization.get().get_timezone()


class _BlockedTurn:
    """Complete a denied turn locally. Never hold a provider or echo policy data."""

    def __init__(self, rule=None, text=''):
        self.text = text or {
            'clarify_conflict': 'No available model meets all your routing restrictions. Which rule would you like to change?',
            'clarify_intent': 'I could not verify the routing instructions. Please retry or clarify the requested restrictions.',
            'clarify_project': 'I cannot verify a stable project ID. No rules were changed. Please specify this request or conversation instead.',
            'clarify_task': 'I cannot verify a stable task ID. No rules were changed. Please specify this request or conversation instead.',
            'confirm_global': 'Review the pending global routing preference.',
            'global_saved': 'Global preference saved. It will apply when its conditions are met.',
            'invalid_confirmation': 'This confirmation is invalid, expired, or belongs to another conversation.',
            'clarify_scope': 'I can apply this to one request only. Should I proceed for this request?',
            'capacity': 'No eligible model has a verified context window large enough for this request and reply.',
            'clarify_time': 'What deadline and time zone should I use for this restriction?',
            'clarify_target': 'Which exact provider should this routing instruction apply to?',
            'billing_unverified': 'No available model has verified coverage for your billing requirements.',
            'clarify': 'I cannot verify free coverage. Which billing constraint should apply?',
        }.get(rule, 'No eligible model is available under the current routing rules. '
                    'Check your model availability and restrictions.')

    async def unified_turn(self, **kwargs):
        import json
        from helpers.llm_result import LLMResult

        result = LLMResult.non_llm()
        result.response = json.dumps({
            'tool_name': 'response',
            'tool_args': {'text': self.text},
        })
        return result


class JevRouteChatCall(Extension):
    """Route the chat model per jev_router policy; fall back silently."""

    async def execute(self, call_data: Dict[str, Any] = None, **kwargs: Any) -> None:
        if call_data is None:
            return
        try:
            from usr.plugins.jev_router.helpers import hot_reload
            hot_reload.ensure_watchdog()
        except Exception:
            pass
        protected = False
        _clear_context = None
        _clear_delivery = ''
        _dbg('execute entry')
        try:
            cfg = _plugin_cfg(self.agent)
            _dbg(lambda: f'cfg keys={sorted(cfg.keys())}')
            # gate.routing_allowed owns the kill-switch; routing_decision
            # adds the TypeSafe key-state branch on top of it.
            from usr.plugins.jev_router.helpers.gate import (
                routing_allowed_agent, routing_decision,
            )
            if not routing_allowed_agent(self.agent, cfg):
                _dbg('early return: routing disabled (global or per-chat)')
                return  # global off OR per-chat off → no routing
            decision = routing_decision(cfg, None, _key_state(cfg))
            if decision == 'inactive_no_key':
                _dbg('early return: no TypeSafe key ever configured; routing inactive')
                return  # fresh install: chats keep the framework model
            protected = True
            if decision == 'blocked_missing_key':
                # A previously configured key is gone; fail closed.
                call_data['model'] = _BlockedTurn()
                return

            from usr.plugins.jev_router.helpers import messages as msg_mod
            from usr.plugins.jev_router.helpers import mentions as mentions_mod
            from usr.plugins.jev_router.helpers import pool as pool_mod
            from usr.plugins.jev_router.helpers import router as router_mod

            msgs = call_data.get('messages') or []
            current = getattr(self.agent, 'last_user_message', None)
            view = msg_mod.routing_input(msgs, current)
            _clear_context = getattr(getattr(self, 'agent', None), 'context', None)
            _clear_delivery = view.delivery_id
            text = view.text
            import hashlib
            digest = view.digest

            # Read observability settings from plugin config (needed for cache key)
            obs_fallback = cfg.get('obs_fallback_enabled', True)
            obs_session = cfg.get('obs_session_enabled', True)
            obs_shadow = cfg.get('obs_shadow_enabled', True)

            entries = _pool_entries()
            parts = _input_budget(call_data)
            prepared_count, images, trusted = parts

            def candidate_input(entry):
                return _candidate_input(parts, entry)

            reserve = call_data.get('output_reserve')
            if reserve is None:
                reserve = _resolve_output_reserve(call_data.get('model'), cfg)
            if reserve is None:
                call_data['model'] = _BlockedTurn('capacity')
                return
            fingerprint = pool_mod.pool_fingerprint(entries)
            policy_path = PLUGIN_ROOT / 'routing-policy.yaml'
            _ctx = getattr(self, 'agent', None)
            def current_session_id():
                agent = getattr(self, 'agent', None)
                return str(getattr(getattr(agent, 'context', None), 'id', '')
                           or getattr(agent, 'context_id', '') or '')

            session_id = current_session_id()
            sess_sig = hashlib.sha256(','.join(
                mentions_mod.session_excludes(session_id)).encode(
                'utf-8', 'replace')).hexdigest()[:8]
            agent_profile = str(
                getattr(getattr(_ctx, 'config', None), 'profile', '') or '')
            # Include observability flags in cache key so changes invalidate cache
            obs_key = f'fb={1 if obs_fallback else 0}:sh={1 if obs_shadow else 0}:ss={1 if obs_session else 0}'
            # Use effective judge model from config (same source as rest of execute)
            jev_model_key = str(cfg.get('jev_model') or 'jev-latest').strip()
            if not jev_model_key:
                jev_model_key = 'jev-latest'
            # Auto-wiring can change the policy. Fingerprint the file it leaves
            # behind, and skip the cache if we cannot establish its revision.
            cache_key = None
            try:
                policy_revision = hashlib.sha256(policy_path.read_bytes()).hexdigest()
            except OSError:
                pass
            else:
                cache_key = (f'{session_id}:{digest}:{fingerprint}:{sess_sig}:'
                             f'{agent_profile}:{jev_model_key}:{obs_key}:{policy_revision}')
            if not session_id or not view.delivery_id or cfg.get('single_owner_preferences') is True:
                cache_key = None
            live = router_mod.live_revision
            if not callable(live):
                call_data['model'] = _BlockedTurn()
                return
            else:
                revision, tuning = live(entries, policy_path)
                if tuning:
                    cache_key = None
                elif cache_key:
                    settings = hashlib.sha256(repr(cfg).encode()).hexdigest()
                    cache_key += f':{revision}:{settings}:{parts!r}:{reserve!r}'

            headroom = None

            def observe_pressure(entry):
                if headroom is None:
                    return
                try:
                    from usr.plugins.jev_router.helpers import local_model_tracker
                    local_model_tracker.record_context_pressure(
                        entry.provider, entry.ctx_length, entry.ctx_length - headroom,
                        model=entry.model, capabilities=getattr(entry, 'capabilities', None))
                except Exception:
                    pass  # Telemetry cannot veto a checked handoff.

            def publish(prepared, entry):
                nonlocal headroom
                prepared_count = candidate_input(entry)
                if images and (entry is None or not _entry_fits(entry, prepared_count, reserve)):
                    DECISION_CACHE.pop(cache_key, None)
                    call_data['model'] = _BlockedTurn('capacity')
                    return False
                # Construction can change the reply budget after selection. Only
                # a candidate with a known window can be checked; others keep
                # their existing exemption from capacity checks.
                window = getattr(entry, 'ctx_length', None)
                if type(window) is int and window > 0:
                    from usr.plugins.jev_router.helpers.pool import _reply_limit
                    final_limit, invalid = _reply_limit(
                        {'kwargs': getattr(prepared, 'kwargs', None)})
                    budget = final_limit or getattr(entry, 'output_reserve', None) or reserve
                    if invalid or not _entry_fits(
                            SimpleNamespace(ctx_length=window), prepared_count, budget):
                        DECISION_CACHE.pop(cache_key, None)
                        call_data['model'] = _BlockedTurn('capacity')
                        return False
                    headroom = window - prepared_count - budget
                if current_session_id() != session_id:
                    DECISION_CACHE.pop(cache_key, None)
                    call_data['model'] = _BlockedTurn('clarify_scope')
                    return False
                call_data['model'] = prepared
                return True

            def still_allowed(model, entry):
                actual = _actual_entry(model, entry)
                return router_mod.authorized_result(
                    model, entry, actual, _pool_entries(), policy_path, revision, session_id,
                    text, view.attachments)

            cached = DECISION_CACHE.get(cache_key) if cache_key is not None else None
            if cached is not None and len(cached) == 3:
                entry, reason, band = cached
                try:
                    model = (_make_model_factory(self)(entry)
                             if hasattr(entry, 'provider') else entry)
                    fits = (not hasattr(entry, 'provider')
                            or _entry_fits(entry, candidate_input(entry), reserve))
                    if model is not None and fits and still_allowed(model, entry):
                        cached_result = SimpleNamespace(
                            model=model, entry=entry if hasattr(entry, 'provider') else None,
                            band=band, reason=reason, fallback=False)
                        prepared = _prepare_routed_model(
                            self, cached_result, fallback_from_preset=None)
                        if publish(prepared, entry):
                            observe_pressure(entry)
                        return
                except Exception:
                    _dbg('cached model unavailable; retrying selection')
                DECISION_CACHE.pop(cache_key, None)
            elif cache_key is not None:
                _dbg(f'cache_miss key={cache_key[:32]}...')

            from usr.plugins.jev_router.helpers.profile_catalog import Catalog, snapshot

            def delegation_catalog():
                try:
                    from helpers import projects, settings, subagents
                    scope = projects.get_context_project_name(self.agent.context)
                    return snapshot(subagents.get_agents_list(project_name=scope),
                                    scope=scope, default=settings.get_settings().get('agent_profile'),
                                    capabilities=cfg.get('profile_capabilities') or {})
                except Exception:
                    return Catalog(None, None, ())

            offered = delegation_catalog()
            advice_text = None

            result = await router_mod.route(
                cfg=cfg,
                entries=entries,
                policy_path=policy_path,
                message=text,
                attachments=list(view.attachments),
                delivery_id=view.delivery_id,
                classification_context=getattr(_ctx, 'context', None),
                credential=self._jev_credential(),
                input_digest=view.digest,
                query_fn=_jev_query_fn,
                instance_zone=_instance_zone,
                client=self._jev_client(),
                jev_model=self._jev_model(),
                model_factory=_make_model_factory(self),
                telemetry_path=self._telemetry_path(),
                session_id=session_id,
                agent_profile=agent_profile,
                delegation_catalog=offered,
                prepared_input_tokens=prepared_count,
                candidate_input=candidate_input if images else None,
                estimated_media=bool(images and trusted is None),
                defer_pressure=True,
                output_reserve=reserve,
                obs_fallback=obs_fallback,
                obs_session=obs_session,
                obs_shadow=obs_shadow,
            )

            if getattr(result, 'disposition', None) == 'blocked':
                rule = getattr(result, 'rule', None)
                text = (getattr(result, 'reason_human', '')
                        if rule in ('confirm_global', 'global_saved') else '')
                call_data['model'] = _BlockedTurn(rule, text)
                return
            if not still_allowed(result.model, getattr(result, 'entry', None)):
                call_data['model'] = _BlockedTurn()
                return

            expires = getattr(result, 'expires_at', None)
            if expires is not None:
                from datetime import datetime as dt, UTC
                cache_key = None
                if dt.now(UTC) >= expires:
                    call_data['model'] = _BlockedTurn('clarify_time')
                    return
            advice_text = getattr(result, 'advice', None)
            _dbg(f'routed fallback={result.fallback} reason={result.reason[:80]}')
            fallback_preset = getattr(result, 'intended_preset', None)
            if result.model is not None:
                routed_entry = getattr(result, 'entry', None)
                prepared = _prepare_routed_model(
                    self, result, fallback_from_preset=fallback_preset)
                if cfg.get('single_owner_preferences') is True:
                    from usr.plugins.jev_router.helpers import preference_store
                    import time as wall_clock
                    store = preference_store.open_installed()
                    version, _ = store.snapshot({'conversation': session_id}, now=wall_clock.time())
                    if (not session_id or current_session_id() != session_id
                            or (store.owner, version) != getattr(result, 'preference_version', None)):
                        call_data['model'] = _BlockedTurn('clarify_scope')
                        return
                if expires is not None and dt.now(UTC) >= expires:
                    call_data['model'] = _BlockedTurn('clarify_time')
                    return
                check = getattr(result, 'billing_check', None)
                if check is not None:
                    cache_key = None
                    if not check(routed_entry) or not _billing_identity(prepared, routed_entry):
                        call_data['model'] = _BlockedTurn('billing_unverified')
                        return
                if not publish(prepared, routed_entry):
                    return
                # Cache successful judgments only: fallbacks (Jev failure,
                # empty pool, compromise) must retry on the next message.
                if cache_key is not None and not result.fallback:
                    if len(DECISION_CACHE) >= DECISION_CACHE_MAX:
                        DECISION_CACHE.pop(next(iter(DECISION_CACHE)))
                    # Cache the resolved identity, not the router's possibly stale
                    # entry: a cache hit rebuilds the model from this value.
                    resolved = (_actual_entry(result.model, routed_entry)
                                if routed_entry is not None else None)
                    DECISION_CACHE[cache_key] = (
                        resolved if resolved is not None else result.model,
                        result.reason, getattr(result, 'band', ''))
            else:
                # keep-model fallback: still track the framework model's
                # real outcomes (telemetry + breaker feedback)
                _instrument_kept_model(self, call_data.get('model'),
                                      fallback_from_preset=fallback_preset)
                # Effort stays the framework's; report the actual kept fields
                # rather than claiming routing ownership or acceptance.
                _observe_effort(
                    call_data.get('model'), disposition='retained',
                    origin='retained', outcome='unchanged',
                    route_reason=getattr(result, 'reason', ''))

            if (advice_text and offered.entries and current_session_id() == session_id
                    and offered == delegation_catalog()):
                try:
                    from langchain_core.messages import SystemMessage
                    msgs = call_data.get('messages')
                    if isinstance(msgs, list):
                        advice = SystemMessage(content=advice_text)
                        # Only estimate the incremental message, not the history.
                        if headroom is not None:
                            extra = _estimate_prepared_input_tokens({'messages': [advice]})
                            if 0 < extra <= headroom:
                                msgs.append(advice)
                                headroom -= extra
                        else:
                            msgs.append(advice)
                except Exception:
                    pass  # advisory only; never break routing
            if result.model is not None:
                observe_pressure(routed_entry)
                if cfg.get('shadow_collection') is True and obs_shadow is True:
                    try:
                        from usr.plugins.jev_router.helpers import shadow_worker
                        if result.shadow_ids and routed_entry.preset_id:
                            shadow_worker.submit(cfg, session_id, result, revision)
                    except Exception:
                        pass  # Optional diagnostics must never change the published model.
        except Exception:
            import traceback
            _dbg('EXECUTE ERROR: ' + traceback.format_exc())
            if protected:
                call_data['model'] = _BlockedTurn()
            return
        finally:
            if _clear_context is not None and _clear_delivery:
                try:
                    from usr.plugins.jev_router.helpers import signals as _signals
                    _signals.clear_delivery(_clear_context, _clear_delivery)
                except Exception:
                    pass

    def _jev_credential(self):
        import os
        from usr.plugins.jev_router.helpers import jev as jev_mod
        from usr.plugins.jev_router.helpers import signals as signals_mod
        key = jev_mod.resolve_api_key(self._jev_config(), os.environ)
        return signals_mod.credential_digest(key)

    def _jev_config(self) -> dict:
        try:
            from helpers import plugins
            cfg = plugins.get_plugin_config('jev_router', self.agent) or {}
            if isinstance(cfg, dict):
                return cfg
        except Exception:
            pass
        return {}

    def _jev_model(self) -> str:
        return str(self._jev_config().get('jev_model') or 'jev-latest')

    def _jev_client(self):
        import os
        from usr.plugins.jev_router.helpers import jev as jev_mod
        cfg = self._jev_config()
        key = jev_mod.resolve_api_key(cfg, os.environ)
        timeout = float(cfg.get('jev_timeout') or 30)
        return jev_mod.get_client(key, self._jev_model(), timeout)

    def _telemetry_path(self) -> Path:
        from usr.plugins.jev_router.helpers import telemetry
        db = telemetry.default_db_path()
        db.parent.mkdir(parents=True, exist_ok=True)
        return db
