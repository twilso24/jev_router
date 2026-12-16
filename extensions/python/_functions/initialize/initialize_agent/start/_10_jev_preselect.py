"""jev_router: new-chat agent-profile pre-selection (spec decision #5B).

Implicit start-hook on ``initialize.initialize_agent``: WebUI and API both
create chats through ``/api/message`` -> ``initialize_agent``, so this is the
single shared interception point BEFORE ``AgentConfig(profile=...)`` is built.

Behavior:
- Only for NEW chats (no context_id in the pending request body).
- NEVER overrides an explicit ``agent_profile`` (user intent wins).
- Gates: plugin enabled + chat_preselect + API key.
- One bounded Jev profile judgment against enabled global entries.
- Never raises; any failure leaves override_settings untouched.
"""
import asyncio
import hashlib
import os
import traceback

from helpers.extension import Extension


def _dbg(msg: str) -> None:
    try:
        from usr.plugins.jev_router.helpers.preselect import _dbg as _pdbg
        _pdbg(msg)
    except Exception:
        pass


class JevPreselectProfile(Extension):

    def execute(self, data: dict = None, **kwargs) -> None:
        if not isinstance(data, dict):
            return
        try:
            # 1. Request-context guard: outside an HTTP request (CLI, boot,
            #    programmatic initialize_agent) there is no first message.
            try:
                from flask import request
                body = request.get_json(silent=True)
            except Exception:
                return
            if not isinstance(body, dict):
                return

            # 2. Config gates.
            try:
                from helpers import plugins
                cfg = plugins.get_plugin_config("jev_router") or {}
            except Exception:
                cfg = {}
            if not isinstance(cfg, dict):
                cfg = {}

            from usr.plugins.jev_router.helpers import preselect
            if not preselect.should_preselect(cfg):
                return

            from usr.plugins.jev_router.helpers import jev as jev_mod
            key = jev_mod.resolve_api_key(cfg, os.environ)
            if not key:
                _dbg('skip: no TypeSafe API key configured')
                return

            # 3. New chat only; explicit profile always wins.
            message, explicit = preselect.parse_request(body)
            if not message:
                return
            if explicit:
                _dbg('skip: explicit agent_profile in request wins')
                return

            # Initialization has no verified project context. Defer scoped
            # requests to user_message_ui; never trust a body-supplied scope.
            if data.get('args') or any(body.get(k) for k in ('context', 'project', 'project_name')):
                return

            def caller_selected():
                overrides = (data.get('kwargs') or {}).get('override_settings')
                return overrides is not None and (
                    not isinstance(overrides, dict) or 'agent_profile' in overrides)

            if caller_selected():
                return
            from helpers import settings, subagents
            from usr.plugins.jev_router.helpers.profile_catalog import snapshot

            def catalog():
                return snapshot(subagents.get_agents_list(project_name=None),
                                scope=None, default=settings.get_settings().get('agent_profile'),
                                capabilities=cfg.get('profile_capabilities') or {})

            profiles = catalog()
            if not profiles.default:
                return

            # 5. One bounded Jev judgment.
            from typesafe_sdk import AsyncTypeSafeClient, RetryPolicy
            model = str(cfg.get('jev_model') or 'jev-latest')
            async def _query_fn(c, state, questions, m):
                return await jev_mod.query(c, state, questions, m)

            from usr.plugins.jev_router.helpers import signals
            mid = body.get('message_id')
            end = signals.classification_deadline(cfg)
            data['_jev_init_budget'] = (mid.strip() if isinstance(mid, str) else '', end)
            _budget = min(float(cfg.get('jev_timeout_s') or 2.0),
                          float(cfg.get('jev_timeout') or 30), end - signals.time.monotonic())
            if _budget <= 0:
                return
            attempt_end = min(end, signals.time.monotonic() + _budget)

            async def _judge():
                async with AsyncTypeSafeClient(
                    api_key=key, model=model, retry=RetryPolicy(max_retries=0),
                    timeout=float(cfg.get('jev_timeout') or 30),
                ) as client:
                    return await preselect.run_outcome(
                        message, cfg, _query_fn, client, model, profiles,
                        max(0, attempt_end - signals.time.monotonic()),
                        previous_profile=profiles.default)

            _coro = _judge()
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                decision = asyncio.run(_coro)
            else:
                import threading
                _box = {}
                def _runner():
                    try:
                        _box['v'] = asyncio.run(_coro)
                    except BaseException as _e:
                        _box['e'] = _e
                _th = threading.Thread(target=_runner, daemon=True)
                _th.start()
                _th.join(max(0, attempt_end - signals.time.monotonic()))
                if 'e' in _box:
                    raise _box['e']
                decision = _box.get('v')
                if decision is None:
                    raise TimeoutError('preselect judgment timed out')
            if signals.time.monotonic() >= attempt_end:
                return
            profile = decision.suggested_profile
            fresh = catalog()
            if (decision.outcome == 'selected' and profile != profiles.default
                    and profiles.accept(profile, fresh) and not caller_selected()):
                kw = data.get('kwargs')
                if not isinstance(kw, dict):
                    kw = {}
                    data['kwargs'] = kw
                ov = kw.get('override_settings')
                if not isinstance(ov, dict):
                    ov = {}
                    kw['override_settings'] = ov
                ov['agent_profile'] = profile
                from usr.plugins.jev_router.helpers import dynamic_switch as ds
                mid = body.get('message_id')
                if isinstance(mid, str) and mid:
                    delivery = ('message_id', mid, 'message_id_replay')
                else:
                    digest = hashlib.sha256(
                        message.encode('utf-8', 'replace')).hexdigest()[:16]
                    delivery = ('context_text_fallback', digest,
                                'best_effort_context_text')
                ds.stage_pending_selection(data, 'preselected', profile,
                                           delivery, fresh)
                _dbg('pre-selected agent_profile=' + profile)
        except Exception:
            _dbg('ERROR ' + traceback.format_exc()[:300])
            return
