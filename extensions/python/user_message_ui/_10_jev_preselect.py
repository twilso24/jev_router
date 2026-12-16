"""jev_router: WebUI-path new-chat profile pre-selection (spec decision #5B).

The WebUI creates chats via /chat_create (no message yet) and then POSTs
the first message to /message_async, which fires the framework's
``user_message_ui`` hook BEFORE ``context.communicate()`` starts the loop.
This extension runs one bounded Jev task-class judgment on that first
message and swaps the agent profile with the sanctioned pattern from
api/agent_profile_set.py (initialize_agent -> assign config -> persist).

Guards: main agent only; fresh chat only (idle + empty log + profile still
the instance default, so an explicit user choice — or an earlier
pre-selection via the API path — always wins); plugin gates (enabled +
chat_preselect + API key); never raises.

The framework now forwards the optional request ``message_id`` into the
hook payload when the caller supplied one. When present, it is used as a
stable delivery identity: replaying the same context/message ID is inert,
while two distinct IDs are distinct sends even when their text is equal.
Without an ID the legacy single-judgment-per-chat fallback is kept and
documented as best-effort (it cannot distinguish a retry from a deliberate
repeat). Emitted decision records describe what the extension actually did
at the application boundary; they never claim subordinate execution.
"""
import hashlib
import json
import os
import traceback

from helpers.extension import Extension


_PRESELECT_MARK_KEY = 'jev_preselect_ui_decision'
_SEEN_KEY = '_jev_preselect_ui_deliveries'
_SEEN_MAX = 512


def _dbg(msg: str) -> None:
    try:
        from usr.plugins.jev_router.helpers.preselect import _dbg as _pdbg
        _pdbg(msg)
    except Exception:
        pass


def _clean(data, key: str, default: str = '') -> str:
    try:
        value = data.get(key, default)
        return '' if value is None else str(value)
    except Exception:
        return default


def _context_id(context) -> str:
    try:
        return str(getattr(context, 'id', '') or '')
    except Exception:
        return ''


def _delivery(data, message: str):
    mid = _clean(data, 'message_id')
    if not mid:
        try:
            from usr.plugins.jev_router.helpers import dynamic_switch as _ds
            mid = _ds.request_message_id()
        except Exception:
            mid = ''
    if mid:
        return 'message_id', mid, 'message_id_replay'
    digest = hashlib.sha256(
        message.encode('utf-8', 'replace')).hexdigest()[:16]
    return 'context_text_fallback', digest, 'best_effort_context_text'


def _decision_id(kind: str, context, delivery_value: str) -> str:
    prefix = f'{kind}:{_context_id(context)}:{delivery_value}'
    if len(prefix) <= 96:
        return prefix
    return (f'{kind}:{_context_id(context)}:'
            + hashlib.sha256(prefix.encode('utf-8')).hexdigest()[:32])


def _remember_delivery(context, delivery) -> bool:
    """True when this exact context/message-id was already processed."""
    if delivery[0] != 'message_id':
        return False
    seen = context.get_data(_SEEN_KEY) or {}
    key = delivery[1]
    if key in seen:
        return True
    seen[key] = True
    while len(seen) > _SEEN_MAX:
        seen.pop(next(iter(seen)))
    context.set_data(_SEEN_KEY, seen)
    return False


class JevPreselectUi(Extension):

    async def execute(self, data: dict = None, **kwargs) -> None:
        try:
            agent = self.agent
            if not agent or getattr(agent, 'number', 1) != 0:
                return  # main agent only
            context = getattr(agent, 'context', None)
            if context is None or not isinstance(data, dict):
                return
            message = _clean(data, 'message').strip()
            if not message:
                return

            delivery = _delivery(data, message)
            # No-ID fallback: still one judgment per chat (legacy behavior).
            if delivery[0] != 'message_id':
                try:
                    if context.get_data(_PRESELECT_MARK_KEY):
                        return
                except Exception:
                    pass

            # Fresh chat only: idle and no log entries yet (the greeting and
            # the first user message are logged AFTER this hook fires).
            try:
                if context.is_running():
                    return
            except Exception:
                return
            log = getattr(context, 'log', None)
            if log is not None and any(
                getattr(entry, 'type', '') != 'response'
                for entry in (getattr(log, 'logs', None) or [])
            ):
                return

            if _remember_delivery(context, delivery):
                return

            # Explicit profile (or already pre-selected via API path) wins.
            try:
                from helpers import settings as settings_mod
                default_profile = _clean(settings_mod.get_settings(), 'agent_profile')
            except Exception:
                default_profile = ''
            current_profile = getattr(getattr(agent, 'config', None), 'profile', None)

            try:
                from helpers import plugins
                cfg = plugins.get_plugin_config('jev_router', agent) or {}
            except Exception:
                cfg = {}
            if not isinstance(cfg, dict):
                cfg = {}

            from usr.plugins.jev_router.helpers import preselect
            from usr.plugins.jev_router.helpers.gate import routing_allowed_agent
            plugin_enabled = routing_allowed_agent(agent, cfg)
            flagbase = {
                'enabled': plugin_enabled,
                'chat_preselect': bool(cfg.get('chat_preselect')),
                'confidence_threshold': preselect.CONFIDENCE_THRESHOLD,
            }
            prereqbase = {
                'plugin_enabled': plugin_enabled,
                'chat_preselect': bool(cfg.get('chat_preselect')),
            }

            def _emit(outcome, reason, suggested=None, conf=None,
                      flags=None, prereqs=None):
                current = getattr(getattr(agent, 'config', None), 'profile', None)
                event = {
                    'kind': 'preselect',
                    'decision_id': _decision_id(
                        'preselect', context, delivery[1]),
                    'previous_profile': current_profile or None,
                    'suggested_profile': suggested or None,
                    'current_profile': current or None,
                    'effective_profile': current or None,
                    'flags': flags or flagbase,
                    'prerequisites': prereqs or prereqbase,
                    'confidence': conf,
                    'reason_code': reason,
                    'outcome': outcome,
                    'application_result': outcome,
                    'delivery_identity_source': delivery[0],
                    'deduplication_scope': delivery[2],
                }
                context.set_data(_PRESELECT_MARK_KEY, event['decision_id'])
                _dbg(lambda: 'profile_decision ' + json.dumps(
                    event, sort_keys=True, separators=(',', ':')))

            from usr.plugins.jev_router.helpers import dynamic_switch as ds
            selection = context.get_data(ds.SELECTION_KEY)
            if (not default_profile or current_profile != default_profile
                    or ds.selection_locked(selection, current_profile)):
                _emit('no-op', 'manual_profile_lock')
                return

            if not plugin_enabled:
                _emit('no-op', 'routing_disabled')
                return
            if not preselect.should_preselect(cfg):
                _emit('no-op', 'chat_preselect_disabled')
                return

            from usr.plugins.jev_router.helpers import jev as jev_mod, signals as budget_mod
            key = jev_mod.resolve_api_key(cfg, os.environ)
            if not key:
                _emit('no-op', 'api_key_missing')
                return

            from helpers import projects, subagents
            from usr.plugins.jev_router.helpers.profile_catalog import snapshot

            def catalog():
                scope = projects.get_context_project_name(context)
                return snapshot(subagents.get_agents_list(project_name=scope),
                                scope=scope, default=_clean(settings_mod.get_settings(), 'agent_profile'),
                                capabilities=cfg.get('profile_capabilities') or {})

            profiles = catalog()
            if not profiles.entries or profiles.default != current_profile:
                _emit('no-op', 'profiles_unavailable')
                return

            # One bounded Jev judgment. We are inside the live event loop
            # (async hook), so await directly — never asyncio.run here.
            from typesafe_sdk import AsyncTypeSafeClient, RetryPolicy
            model = str(cfg.get('jev_model') or 'jev-latest')
            async def _query_fn(c, state, questions, m):
                result = await jev_mod.query(c, state, questions, m)
                if not isinstance(result, dict) or not isinstance(result.get('answers'), dict):
                    return {}
                return result

            async with AsyncTypeSafeClient(
                api_key=key, model=model, retry=RetryPolicy(max_retries=0),
                timeout=float(cfg.get('jev_timeout') or 30),
            ) as client:
                decision = await preselect.run_outcome(
                    message, cfg, _query_fn, client, model, profiles,
                    budget_mod.profile_budget(cfg, context, delivery),
                    previous_profile=current_profile or None,
                    classification_context=context,
                    delivery_id=delivery[1] if delivery[0] == 'message_id' else '',
                    credential=budget_mod.credential_digest(key))

            if decision.outcome == 'failed':
                _emit('failed', decision.reason_code,
                      suggested=decision.suggested_profile,
                      conf=decision.confidence,
                      flags=decision.flags, prereqs=decision.prerequisites)
                return
            if decision.outcome == 'retained':
                _emit('retained', decision.reason_code,
                      suggested=decision.suggested_profile,
                      conf=decision.confidence,
                      flags=decision.flags, prereqs=decision.prerequisites)
                return

            suggested = decision.suggested_profile
            if (not profiles.accept(suggested, catalog())
                    or agent.config.profile != current_profile):
                _emit('failed', 'profile_unavailable',
                      conf=decision.confidence,
                      flags=decision.flags, prereqs=decision.prerequisites)
                return
            if suggested == current_profile:
                _emit('retained', decision.reason_code, suggested=suggested,
                      conf=decision.confidence,
                      flags=decision.flags, prereqs=decision.prerequisites)
                return

            # Sanctioned swap pattern (api/agent_profile_set.py): rebuild
            # config before the loop starts, assign, persist.
            try:
                from initialize import initialize_agent
                config = initialize_agent(
                    override_settings={'agent_profile': suggested})
                if (config.profile != suggested or agent.config.profile != current_profile
                        or context.get_data(ds.SELECTION_KEY) != selection
                        ):
                    return
                context.config = config
                agent.config = config
                verified = getattr(getattr(agent, 'config', None), 'profile', None)
                if (verified != suggested
                        or getattr(context.config, 'profile', None) != suggested):
                    raise RuntimeError('profile assignment not reflected')
                ds.record_selection(context, 'preselected', suggested, delivery, profiles)
                try:
                    from helpers.persist_chat import save_tmp_chat
                    save_tmp_chat(context)
                except Exception:
                    pass
                try:
                    from helpers.state_monitor_integration import (
                        mark_dirty_for_context)
                    mark_dirty_for_context(context.id, reason='jev_preselect')
                except Exception:
                    pass
                _emit('applied', decision.reason_code, suggested=suggested,
                      conf=decision.confidence,
                      flags=decision.flags, prereqs=decision.prerequisites)
            except Exception as exc:
                _dbg('ui ERROR ' + ''.join(
                    traceback.format_exception_only(type(exc), exc)).strip())
                _emit('failed', 'profile_apply_error', suggested=suggested,
                      conf=decision.confidence,
                      flags=decision.flags, prereqs=decision.prerequisites)
        except Exception as exc:
            _dbg('ui ERROR ' + ''.join(
                traceback.format_exception_only(type(exc), exc)).strip())
            return
