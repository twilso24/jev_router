# jev_router core: orchestrate one routing decision. Never raises.
import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from . import temporal, billing
from pathlib import Path
from typing import Callable

from . import circuit_breaker as breaker_mod, eligibility, fastpath, gate as gate_mod, mentions as mentions_mod, messages as messages_mod, policy as policy_mod, schedules as schedules_mod, signals as signals_mod, telemetry, tuning as tuning_mod, local_model_tracker as lmt_mod
from .pool import PoolEntry
from .signals import Signals


@dataclass
class RouteResult:
    model: object | None   # None retains the framework model unless explicitly blocked
    reason: str
    fallback: bool = False
    advice: str | None = None  # delegation advice when gate recommends
    rule: str = ''
    reason_human: str = ''
    intended_preset: str | None = None  # preset that was meant to serve this call
    band: str = ''          # complexity band that served the call (reasoning effort)
    entry: object = None    # PoolEntry with provider/model/ctx_length for reasoning effort
    reason_code: str = ''
    expires_at: datetime | None = None
    preference_version: tuple | None = None
    billing_check: Callable[[PoolEntry], bool] | None = None

    shadow_ids: tuple = ()

    @property
    def disposition(self) -> str:
        if self.reason_code == 'no_eligible_model':
            return 'blocked'
        return 'dispatch' if self.model is not None else 'retain'


def _digest(message: str) -> str:
    return hashlib.sha256(message.encode('utf-8', 'replace')).hexdigest()[:16]


# Once-per-message auto-execution claims (bounded, module-local).
_AUTO_EXEC_SEEN: dict = {}
_AUTO_EXEC_MAX = 512


def _auto_exec_claim(session_id: str, digest: str) -> bool:
    """True on first claim for this digest; False on repeats."""
    try:
        key = f'{session_id or ""}:{digest}'
        if key in _AUTO_EXEC_SEEN:
            return False
        _AUTO_EXEC_SEEN[key] = True
        while len(_AUTO_EXEC_SEEN) > _AUTO_EXEC_MAX:
            _AUTO_EXEC_SEEN.pop(next(iter(_AUTO_EXEC_SEEN)))
        return True
    except Exception:
        return False


def _auto_exec_reset() -> None:
    """Clear auto-exec claim state (test isolation / admin reset)."""
    try:
        _AUTO_EXEC_SEEN.clear()
    except Exception:
        pass


def _record_safe(db_path: Path, decision, sig, digest,
                 session_id: str = '', delegation: str = '',
                 auto_exec: bool = False,
                 obs_fallback: bool = True,
                 obs_session: bool = True,
                 obs_shadow: bool = True) -> str | None:
    """Best-effort telemetry write; returns error string or None."""
    try:
        conn = telemetry.init_db(db_path)
        try:
            telemetry.record_decision(
                conn, decision, sig, digest, session_id=session_id,
                delegation=delegation, auto_exec=auto_exec,
                obs_fallback=obs_fallback,
                obs_session=obs_session,
                obs_shadow=obs_shadow)
        finally:
            conn.close()
        return None
    except Exception as exc:  # telemetry must never break routing
        return type(exc).__name__


def _breaker_cfg(cfg: dict) -> tuple:
    try:
        thr = int(cfg.get('breaker_threshold', breaker_mod.DEFAULT_THRESHOLD))
    except Exception:
        thr = breaker_mod.DEFAULT_THRESHOLD
    try:
        cd = float(cfg.get('breaker_cooldown_hours')
                   or breaker_mod.DEFAULT_COOLDOWN_HOURS)
    except Exception:
        cd = breaker_mod.DEFAULT_COOLDOWN_HOURS
    return thr, cd


_HUMAN_NO_ELIGIBLE = ('No eligible model is available under the current '
                     'routing rules. Check your model availability and '
                     'restrictions.')


def _blocked(reason, *, intended_preset=None, band='', rule='no_eligible',
             reason_human='', advice=None):
    return RouteResult(None, reason, True, advice=advice, rule=rule,
                       reason_human=reason_human or _HUMAN_NO_ELIGIBLE,
                       intended_preset=intended_preset, band=band,
                       reason_code='no_eligible_model')


def _live_state(entries, path):
    from .policy_store import read_policy
    from .pool import pool_fingerprint
    snapshot = read_policy(path)
    active = schedules_mod.active_schedule(schedules_mod.load_schedules(path))
    unavailable = sorted(breaker_mod.excluded_providers([e.provider for e in entries]))
    revision = (snapshot.revision, repr(active), tuple(unavailable), pool_fingerprint(entries))
    return revision, snapshot.policy, active, unavailable


def live_revision(entries, path):
    revision, policy, _, _ = _live_state(entries, path)
    return revision, policy.get('auto_tune', True)


def authorized_result(model, entry, actual, entries, path, revision, session_id,
                      text='', attachments=()):
    if model is None or entry is None or actual is None:
        return False
    if (actual.provider, actual.model) != (entry.provider, entry.model):
        return False
    current, policy, active, unavailable = _live_state(entries, path)
    if current != revision:
        return False
    # An unchanged revision proves freshness, not permission.
    rules = policy.get('provider_rules', {})
    allowed = eligibility.filter_pool(entries, eligibility.Policy(
        include=rules.get('include', []), exclude=rules.get('exclude', []))).kept
    candidates = [e for e in allowed if e.role == 'chat'
                  and ('image' not in attachments or e.vision)
                  and not (active and e.provider in active.exclude)]
    if (actual.provider in unavailable
            or actual.provider in mentions_mod.session_excludes(session_id)):
        return False
    return any((e.preset_name, e.provider, e.model, e.api_base) ==
               (entry.preset_name, entry.provider, entry.model, entry.api_base)
               for e in candidates)


def _policy_unreadable(path) -> bool:
    try:
        p = Path(path)
        if not p.exists():
            return False
        from .policy_store import read_policy
        read_policy(p)
        return False
    except Exception:
        return True


def _candidates_in_band(pool_entries, band_orders, band, vision_required=False):
    index = policy_mod.PresetIndex((e.preset_name, e) for e in pool_entries)
    ordered = []
    names = (band_orders or {}).get(band) or policy_mod.DEFAULT_BAND_ORDERS.get(band, [])
    for n in names:
        ent = index.match(n)
        if ent is not None and ent not in ordered:
            ordered.append(ent)
    for e in pool_entries:
        if e not in ordered:
            ordered.append(e)
    if vision_required:
        ordered = [e for e in ordered if e.vision]
    return ordered


class _CapacityRejected(Exception):
    pass


class _BillingRejected(Exception):
    """The last eligible candidate lost coverage before construction."""


def _dispatch(candidates, model_factory, thr, cd, vision_required=False, billing_check=None,
              capacity_check=None):
    """Try candidates in order with factory+breaker recording. Returns
    (model, served_entry, last_exc) or (None, None, last_exc)."""
    last_exc = None
    breaker_recorded = False
    for entry in candidates:
        if entry.provider in breaker_mod.excluded_providers([entry.provider]):
            continue
        if capacity_check and not capacity_check(entry):
            last_exc = _CapacityRejected()
            continue
        if vision_required and not entry.vision:
            continue
        if billing_check and not billing_check(entry):
            last_exc = _BillingRejected()
            continue
        try:
            model = model_factory(entry)
            if model is None:
                raise ValueError('missing model')
        except Exception as exc:
            last_exc = exc
            # Only the intended candidate feeds the breaker; trying a
            # verified alternative must not trip every provider for one
            # local factory failure.
            if not breaker_recorded:
                breaker_recorded = True
                try:
                    breaker_mod.record_fail(entry.provider, threshold=thr,
                                            cooldown_hours=cd)
                except Exception:
                    pass
            continue
        return model, entry, last_exc
    return None, None, last_exc


async def route(
    cfg: dict,
    entries: list[PoolEntry],
    policy_path: Path,
    message: str,
    attachments: list,
    query_fn,
    client,
    jev_model: str,
    model_factory,
    telemetry_path: Path | None = None,
    session_id: str = '',
    agent_profile: str = '',
    obs_fallback: bool = True,
    obs_session: bool = True,
    obs_shadow: bool = True,
    delivery_id: str = '',
    classification_context=None,
    credential: str = '',
    input_digest: str = '',
    clock=None,
    instance_zone=None,
    delegation_catalog=None,
    prepared_input_tokens: int | None = None,
    output_reserve: int | None = None,
    billing_lookup: Callable[[PoolEntry], billing.Price | None] | None = None,
    candidate_input: Callable[[PoolEntry], int | None] | None = None,
    estimated_media: bool = False,
    defer_pressure: bool = False,
) -> RouteResult:
    digest = input_digest or _digest(repr((delivery_id, message, attachments)))

    def record(decision, sig, **kwargs):
        if telemetry_path is None:
            return
        error = _record_safe(telemetry_path, decision, sig, digest,
                             session_id=session_id, **kwargs)
        if error is not None:
            signals_mod._dbg('decision_observability write=failed error_type=' + error)

    try:
        if not cfg.get('enabled', False):
            return RouteResult(None, 'jev_router disabled', False)

        if _policy_unreadable(policy_path):
            decision = policy_mod.Decision(
                None, 'unknown', 'routing policy unreadable',
                rule='policy_unreadable')
            record(decision, None)
            return _blocked(
                'routing policy unreadable; no verified model available')

        switches = {'obs_fallback': obs_fallback, 'obs_session': obs_session,
                    'obs_shadow': obs_shadow}
        for name, value in switches.items():
            if not isinstance(value, bool):
                signals_mod._dbg(f'decision_observability invalid {name}; using default=true')
        fallback, session, shadow = (value is not False for value in switches.values())
        # No routing path produces a second, independent prediction.
        signals_mod._dbg(
            f'decision_observability fallback_enabled={fallback} '
            f'session_view={"enabled" if session else "disabled"} '
            f'shadow_enabled={shadow} shadow=unavailable')

        pol = eligibility.load_policy(policy_path)
        band_orders = policy_mod.load_band_orders(policy_path)
        # fit_min_conf is cfg-driven; the 0.6 resolve() default applies
        # only to API callers that do not pass it explicitly.
        fit_enabled = bool(cfg.get('fit_enabled', False))
        fit_min_conf = float(cfg.get('fit_min_confidence', 0.6))
        filtered = eligibility.filter_pool(entries, pol)
        pool_entries = [e for e in filtered.kept if e.role == 'chat' and
                        ('image' not in attachments or e.vision)]

        auto_tag = ''
        try:
            pool_presets = sorted({e.preset_name for e in pool_entries})
            band_orders, auto_on = tuning_mod.effective_band_orders(
                policy_path, telemetry_path, pool_presets)
            if auto_on:
                auto_tag = ' [auto-tune]'
        except Exception:
            auto_tag = ''
        # Band orders are the sole ranking truth (no performance dial):
        # auto-tune may reorder unpinned bands, pins freeze their file order.
        sched_tag = ''
        active = schedules_mod.active_schedule(
            schedules_mod.load_schedules(policy_path))
        if active is not None:
            if active.exclude:
                pool_entries = [e for e in pool_entries
                                if e.provider not in active.exclude]
            if active.prefer:
                band_orders = policy_mod.boost_preferred(
                    band_orders, pool_entries, active.prefer)
            if active.exclude or active.prefer:
                sched_tag = f' [schedule:{active.name}]'

        # Fast path: trivial message, skip Jev entirely.
        clean = message if input_digest else messages_mod.extract_user_text(message)

        exclusions = set(mentions_mod.session_excludes(session_id))
        pool_entries = [e for e in pool_entries if e.provider not in exclusions]
        mention_tag = ' [mention]' if exclusions else ''

        # Circuit breaker: health override, highest precedence (spec).
        thr, cd = _breaker_cfg(cfg)
        breaker_tag = ''
        tripped = breaker_mod.excluded_providers(
            sorted({e.provider for e in pool_entries}))
        if tripped:
            pool_entries = [e for e in pool_entries
                            if e.provider not in tripped]
            breaker_tag = ' [circuit-breaker]'

        def input_for(entry):
            return candidate_input(entry) if candidate_input else prepared_input_tokens

        capacity_check = None
        if candidate_input or prepared_input_tokens is not None or output_reserve is not None:
            def capacity_check(entry):
                return eligibility.fits_request(entry, input_for(entry), output_reserve)

            if pool_entries:
                pool_entries = [entry for entry in pool_entries if capacity_check(entry)]
                if not pool_entries:
                    reason = 'No eligible model has verified room for the request and reply.'
                    record(policy_mod.Decision(None, 'unknown', reason, rule='capacity'), None)
                    return _blocked(reason, rule='capacity', reason_human=reason)

        # Guard rail (layer 3): surface band-order names that match no live
        # preset so a silent fallthrough-to-Default becomes visible.
        try:
            missing_orders = policy_mod.validate_band_orders(
                band_orders, pool_entries)
            if missing_orders:
                flat = []
                for band, names in sorted(missing_orders.items()):
                    flat.append(band + ':' + ','.join(names))
                signals_mod._dbg(
                    'WARNING band-orders unresolved ' + ' | '.join(flat))
        except Exception:
            pass

        if not pool_entries:
            decision = policy_mod.Decision(None, 'unknown', 'no eligible model', rule='empty')
            record(decision, None)
            return RouteResult(None, decision.reason, rule='empty',
                               reason_code='no_eligible_model')

        def shadow_ids(candidates, served, vision=False):
            if cfg.get('shadow_collection') is not True or len(candidates) > 256:
                return ()
            # Failed predecessors cannot be selected by the alternative.
            return tuple('id:' + e.preset_id for e in candidates[candidates.index(served):]
                         if getattr(e, 'preset_id', '') and (not vision or e.vision))

        durable = cfg.get('single_owner_preferences') is True
        if not durable and not candidate_input and fastpath.is_trivial(clean, attachments):
            pseudo = Signals(task_class='chat', task_class_confidence=1.0,
                             complexity=0.0, vision_needed=0.0,
                             delegate_worthy=0.0)
            decision = policy_mod.resolve(pseudo, pool_entries, band_orders=band_orders, honor_fit=fit_enabled, fit_min_confidence=fit_min_conf)
            decision.reason += sched_tag + mention_tag + breaker_tag + auto_tag
            if decision.entry is None:
                record(decision, pseudo)
                return _blocked(
                    f'fast-path: {decision.reason}', band=decision.band,
                    rule=decision.rule or 'empty')
            intended = decision.entry
            candidates = _candidates_in_band(
                pool_entries, band_orders, decision.band)
            if intended in candidates:
                candidates.remove(intended)
                candidates.insert(0, intended)
            model, served, exc = _dispatch(
                candidates, model_factory, thr, cd, capacity_check=capacity_check)
            if model is None:
                if isinstance(exc, _CapacityRejected):
                    return _blocked('Insufficient fallback capacity', rule='capacity', band=decision.band)
                reason = (f'fast-path: model factory failed ({exc}); '
                          'no eligible model available')
                record(policy_mod.Decision(None, decision.band, reason, rule='fallback'), pseudo)
                return _blocked(reason, intended_preset=intended.preset_name,
                                band=decision.band, rule='fallback')
            if served is not intended:
                reason_text = (f'{decision.reason}; factory failed for '
                               f'{intended.preset_name} -> fallback preset '
                               f'{served.preset_name} ({served.provider}/{served.model})')
                human = (f'Routed to {served.preset_name} '
                         f'({served.provider}/{served.model}): preferred '
                         f'preset {intended.preset_name} unavailable')
                decision = policy_mod.Decision(
                    served, decision.band, reason_text, compromise=True,
                    wanted=intended.preset_name, rule='band-fallback',
                    reason_human=human)
                record(decision, pseudo)
                return RouteResult(
                    model, f'fast-path: trivial message; {decision.reason}',
                    True, rule=decision.rule, reason_human=human,
                    intended_preset=intended.preset_name,
                    band=decision.band, entry=served, shadow_ids=shadow_ids(candidates, served))
            record(decision, pseudo)
            return RouteResult(
                model, f'fast-path: trivial message; {decision.reason}', False,
                rule=decision.rule, reason_human=decision.reason_human,
                band=decision.band, entry=decision.entry, shadow_ids=shadow_ids(candidates, served))

        clock = clock or (lambda: datetime.now(UTC))
        started = clock()
        deadline = None
        clean = clean.strip()
        if durable and clean.startswith('JEV-CONFIRM '):
            from usr.plugins.jev_router.helpers import preference_store as storage
            token = clean[len('JEV-CONFIRM '):]
            if (not session_id or len(token) != 32
                    or any(c not in '0123456789abcdef' for c in token)):
                return _blocked('invalid confirmation', rule='invalid_confirmation')
            try:
                db = storage.open_installed()
                proposal_delivery, revision, proposed = db.pending_global(
                    session_id, token, now=clock().timestamp())
                directive = signals_mod.RoutingIntent(
                    proposed.effect, proposed.target, 'request', 'unset')
                _, _, problem = mentions_mod.apply_request(
                    [directive], pool_entries, band_orders)
                if problem:
                    return _blocked('confirmation target unavailable', rule=problem)
                if proposed.recurrence is not None:
                    temporal.weekly_transition(started, json.loads(proposed.recurrence))
                db.apply(proposal_delivery, revision, [proposed],
                         now=clock().timestamp(), confirmation=(session_id, token))
            except Exception:
                return _blocked('invalid confirmation', rule='invalid_confirmation')
            return _blocked('global preference saved', rule='global_saved',
                            reason_human='Global preference saved. It will apply when its conditions are met.')
        # Full path: Jev batch.
        periods = cfg.get('routing_periods') or {}
        names = tuple(name for name in periods if isinstance(name, str) and name.strip() == name
                      and name.isprintable() and 0 < len(name) <= 48) if isinstance(periods, dict) else ()
        sig = await signals_mod.judge(
            delivery_id=delivery_id, classification_context=classification_context,
            credential=credential,
            period_names=names if len(names) <= 12 else (),
            message=clean,
            attachments=attachments,
            query_fn=query_fn,
            client=client,
            model=jev_model,
            timeout_s=min(float(cfg.get('jev_timeout_s', 2.0)), float(cfg.get('jev_timeout', 30))),
            deadline=signals_mod.classification_deadline(cfg, classification_context, delivery_id),
            pool_entries=pool_entries,
            interpret=True,
            aliases=mentions_mod.offered_aliases(pool_entries, cfg.get('provider_aliases')),
            fit_enabled=fit_enabled,
            agent_profile=agent_profile,
        )
        if sig is None or sig.intents is None:
            reason = 'Jev routing instructions could not be verified'
            record(policy_mod.Decision(None, 'unknown', reason, rule='clarify_intent'), None)
            return _blocked(reason, rule='clarify_intent')
        # Neither reusable project names nor conversation IDs identify these scopes.
        for op in sig.intents:
            if op.scope in ('project', 'task'):
                return _blocked('unverified scope identity', rule=f'clarify_{op.scope}')
        try:
            weekly = {}
            ends = []
            for index, op in enumerate(sig.intents):
                if durable and op.scope in ('conversation', 'global') and op.time.startswith('recurring_period:'):
                    period = periods[op.time.partition(':')[2]]
                    zone = period.get('timezone', cfg.get('timezone'))
                    if zone in (None, '', 'instance'):
                        zone = instance_zone() if instance_zone else None
                    frozen = dict(days=period.get('days', []), window=period['window'], timezone=zone)
                    active, boundary = temporal.weekly_transition(started, frozen)
                    weekly[index] = (active, frozen)
                    ends.append(boundary)
                elif op.time in ('unset', 'indefinite'):
                    ends.append(None)
                else:
                    ends.append(temporal.resolve_deadline(started, op.time, cfg.get('timezone'),
                                                          instance_zone, periods))
            deadline = min((end for end in ends if end is not None), default=None)
            if deadline is not None and clock() >= deadline:
                return _blocked('deadline elapsed', rule='clarify_time')
        except (KeyError, ValueError, TypeError, ImportError, OverflowError):
            return _blocked('unresolved deadline', rule='clarify_time')
        operations = list(sig.intents)
        preference_version = None
        pending = []
        cancel = []
        if durable:
            from usr.plugins.jev_router.helpers import preference_store as storage
            if not session_id:
                return _blocked('missing conversation', rule='clarify_scope')
            db = storage.open_installed()
            revision, saved = db.snapshot({'conversation': session_id}, now=clock().timestamp(), with_ids=True)
            preference_version = (db.owner, revision)
            for index, op in enumerate(operations):
                if op.scope in ('conversation', 'global'):
                    scope_id = db.owner if op.scope == 'global' else session_id
                    if (op.scope == 'global' and op.effect != 'cancel'
                            and (ends[index] is None or index in weekly)):
                        if len(operations) != 1 or not delivery_id:
                            return _blocked('one global instruction at a time', rule='clarify_intent')
                        recurrence = (storage.encode_recurrence(weekly[index][1])
                                      if index in weekly else None)
                        directive = signals_mod.RoutingIntent(
                            op.effect, op.target, 'request', 'unset')
                        _, _, problem = mentions_mod.apply_request(
                            [directive], pool_entries, band_orders)
                        if problem:
                            return _blocked('unresolved global target', rule=problem)
                        proposed = storage.Rule(
                            'global', db.owner, op.effect, op.target, None, recurrence)
                        delivery = hashlib.sha256(
                            repr((session_id, delivery_id)).encode()).hexdigest()
                        try:
                            token = db.propose_global(
                                session_id, delivery, revision, proposed,
                                now=clock().timestamp())
                        except Exception:
                            return _blocked('unable to stage global preference',
                                            rule='clarify_scope')
                        if recurrence:
                            window = weekly[index][1]
                            when = f"weekly {', '.join(window['days'])} {window['window']} {window['timezone']}"
                        else:
                            when = 'until cancelled'
                        text = ('Confirm this global routing preference:\n'
                                f'Effect: {op.effect}\nTarget: {op.target}\n'
                                'Scope: all conversations in this Agent Zero installation\n'
                                f'Schedule: {when}\n'
                                'This confirmation expires in 10 minutes. Reply exactly:\n'
                                f'JEV-CONFIRM {token}')
                        return _blocked('global confirmation required',
                                        rule='confirm_global', reason_human=text)
                    if not delivery_id or (op.time.startswith('recurring_period:') and index not in weekly):
                        return _blocked('unsupported preference', rule='clarify_scope')
                    if op.effect == 'cancel':
                        matches = [key for key, rule in saved if rule.scope == op.scope
                                   and rule.scope_id == scope_id and rule.target == op.target]
                        if op.time != 'unset' or len(matches) != 1 or matches[0] in cancel:
                            return _blocked('ambiguous cancellation', rule='clarify_scope')
                        cancel.append(matches[0])
                        operations[index] = None
                        continue
                    directive = signals_mod.RoutingIntent(op.effect, op.target, 'request', 'unset')
                    recurrence = None
                    expires = ends[index].timestamp() if ends[index] else None
                    if index in weekly:
                        active, window = weekly[index]
                        recurrence = storage.encode_recurrence(window)
                        expires = None
                        if not active:
                            # Future rules must still target a verified catalog entry.
                            _, _, problem = mentions_mod.apply_request([directive], pool_entries, band_orders)
                            if problem:
                                return _blocked('invalid weekly target', rule=problem)
                            directive = None
                    pending.append(storage.Rule(op.scope, scope_id, op.effect, op.target, expires, recurrence))
                    operations[index] = op if directive else None
            operations = [op for op in operations if op is not None]
            if pending or cancel:
                delivery = hashlib.sha256(repr((session_id, delivery_id)).encode()).hexdigest()
                try:
                    original = db.original_rules(delivery, now=clock().timestamp())
                except ValueError:
                    return _blocked('inactive preference delivery', rule='clarify_time')
                if original is not None and cancel:
                    return _blocked('replayed cancellation', rule='clarify_scope')
                if original is not None:
                    if len(original) != len(pending) or any(
                            (old.expires is None) != (new.expires is None)
                            for old, new in zip(original, pending)):
                        return _blocked('changed preference delivery', rule='clarify_intent')
                    pending = [storage.Rule(new.scope, new.scope_id, new.effect, new.target, old.expires, new.recurrence)
                               for old, new in zip(original, pending)]
            active_saved = []
            for key, rule in saved:
                if key in cancel:
                    continue
                if rule.recurrence is not None:
                    try:
                        active, boundary = temporal.weekly_transition(started, json.loads(rule.recurrence))
                    except (ValueError, TypeError, OverflowError):
                        return _blocked('uncertain saved window', rule='clarify_time')
                    deadline = min(deadline, boundary) if deadline else boundary
                    if not active:
                        continue
                # A saved preference may temporarily lose all eligible targets.
                # Keep the rule in storage; never skip mandatory constraints.
                if rule.effect in ('prefer', 'avoid_soft'):
                    kind, _, value = rule.target.partition(':')
                    attr = {'provider': 'provider', 'model': 'model', 'preset': 'preset_name'}.get(kind)
                    if attr and not any(getattr(e, attr) == value for e in pool_entries):
                        continue
                active_saved.append(rule)
                if rule.expires is not None:
                    end = datetime.fromtimestamp(rule.expires, UTC)
                    deadline = min(deadline, end) if deadline else end
            # Replays must not promote an older saved rule to newest.
            if pending and original is not None:
                operations = [op for op in operations if op.scope == 'request']
            operations = active_saved + operations
        if deadline is not None and clock() >= deadline:
            return _blocked('preference boundary crossed', rule='clarify_time')
        financial = [op for op in operations if op.target.startswith('billing:')]
        billing_check = None
        cost_tag = ""
        prefer_cost = False
        prefer_free = False
        if financial:
            for op in financial:
                if op.scope != 'request':
                    return _blocked('unsupported financial scope', rule='clarify')
                if op.target == 'billing:lower_cost':
                    if op.effect != 'prefer':
                        return _blocked('cost objective requires clarification', rule='clarify')
                    prefer_cost = True
                elif op.effect == 'prefer' and op.target == 'billing:free':
                    prefer_free = True
                elif op.effect != 'require':
                    return _blocked('unsupported financial instruction', rule='clarify')
            objectives = tuple(op.target.partition(':')[2] for op in financial if op.effect == 'require')
            if objectives:
                def billing_check(entry):
                    if billing_lookup is None:
                        return set(objectives) == {'free'} and billing.trusted_variant(entry, policy_path)
                    price = billing_lookup(entry)
                    now = clock().timestamp()
                    return all(billing.permits(price, goal, now=now) for goal in objectives)

            ordered_ops = operations
            operations = [op for op in operations if op not in financial]
        if operations or cancel or pending or financial:
            original_pool = pool_entries
            pool_entries, band_orders, problem = mentions_mod.apply_request(
                operations, pool_entries, band_orders, durable=durable)
            if problem:
                return _blocked('unresolved routing instruction', rule=problem)
            if not pool_entries:
                hard = sum(op.effect in ('require', 'exclude') for op in operations)
                return _blocked('no eligible model after routing restrictions',
                                rule='clarify_conflict' if hard > 1 else 'no_eligible')
            # Fit is a recommendation, not permission to bypass user ordering.
            if any(op.effect in ('prefer', 'avoid_soft') for op in operations):
                fit_enabled = False
            if billing_check:
                pool_entries = [e for e in pool_entries if billing_check(e)]
                if not pool_entries:
                    return _blocked('no verified billing path', rule='billing_unverified')
            ranks = {}
            if prefer_cost:
                totals = billing.comparable_totals(
                    pool_entries, billing_lookup, cfg.get('cost_estimate_tokens'), clock)
                cost_tag = ' [cost unavailable]'
                if totals:
                    ranks['billing:lower_cost'] = lambda name: totals.get(name, float('inf'))
                    fit_enabled = False
                    cost_tag = ' [estimated cost]'
            if prefer_free:
                def preferred(entry):
                    if billing_lookup is None:
                        return not entry.billing_ref and billing.free_variant(entry)
                    return billing.permits(billing_lookup(entry), 'free', now=clock().timestamp())

                favored = {e.preset_name for e in pool_entries if preferred(e)}
                if favored:
                    ranks['billing:free'] = lambda name: name not in favored
                    fit_enabled = False
            if ranks:
                # Replay request preferences only, in their original relative order.
                for op in ordered_ops:
                    if op.scope != 'request' or op.effect not in ('prefer', 'avoid_soft'):
                        continue
                    if op.target in ranks:
                        band_orders = {band: sorted(names, key=ranks[op.target])
                                       for band, names in band_orders.items()}
                    elif op not in financial:
                        _, band_orders, _ = mentions_mod.apply_request([op], original_pool, band_orders)
            if pending or cancel:
                revision = db.apply(delivery, revision, pending, cancel=cancel, now=clock().timestamp())
                preference_version = (db.owner, revision)
            mention_tag = ' [mention]'

        decision = policy_mod.resolve(sig, pool_entries, band_orders=band_orders, honor_fit=fit_enabled, fit_min_confidence=fit_min_conf)
        decision.reason += sched_tag + mention_tag + breaker_tag + auto_tag + cost_tag

        gate_res = gate_mod.evaluate(sig, cfg, catalog=delegation_catalog)
        auto_exec_fired = False
        if gate_res.auto_exec:
            if (session_id and delivery_id
                    and _auto_exec_claim(session_id, _digest(delivery_id))):
                auto_exec_fired = True
            else:
                # one auto-execution per message: downgrade repeats
                gate_res = gate_mod.GateResult(
                    gate_res.recommend, gate_res.profile, gate_res.reason,
                    mode=gate_res.mode, auto_exec=False)
        advice = gate_mod.compose_advice(sig, gate_res)
        delegation = ''
        if advice is not None:
            delegation = ('directed' if gate_res.mode == 'auto'
                          else 'advised')

        intended = decision.entry
        if intended is None:
            record(decision, sig)
            return _blocked(decision.reason, band=decision.band)
        ordered = _candidates_in_band(pool_entries, band_orders, decision.band)
        candidates = [intended] + [e for e in ordered if e != intended]
        model, served, failure = _dispatch(candidates, model_factory, thr, cd,
                                     sig.vision_needed > policy_mod.VISION_THRESHOLD,
                                     billing_check, capacity_check)
        if deadline is not None and clock() >= deadline:
            return _blocked('deadline elapsed', rule='clarify_time')
        if served is None:
            if isinstance(failure, _CapacityRejected):
                return _blocked('Insufficient fallback capacity', rule='capacity', band=decision.band)
            if isinstance(failure, _BillingRejected):
                reason = 'billing coverage unavailable at dispatch'
                record(policy_mod.Decision(None, decision.band, reason, rule='billing_unverified'), sig)
                return _blocked(reason, band=decision.band, rule='billing_unverified',
                                intended_preset=intended.preset_name)
            reason = 'model factory failed; no eligible model available'
            record(policy_mod.Decision(None, decision.band, reason, rule='fallback'), sig)
            return _blocked(reason, band=decision.band, intended_preset=intended.preset_name)
        # Attribute pressure to the constructed fallback, not a failed candidate.
        try:
            if not defer_pressure and served.ctx_length and served.ctx_length > 0:
                if prepared_input_tokens is None:
                    # Legacy callers without a prepared request supply only text.
                    estimated_tokens = max(1, len(clean) // 4)
                else:
                    reserve = served.output_reserve or output_reserve or 0
                    estimated_tokens = input_for(served) + reserve
                lmt_mod.record_context_pressure(
                    served.provider, served.ctx_length, estimated_tokens,
                    model=served.model, capabilities=served.capabilities)
        except Exception:
            pass  # Observability must not interrupt routing.
        changed = served != intended
        if changed:
            decision = policy_mod.Decision(served, decision.band,
                f'model factory failed; using {served.preset_name}', compromise=True,
                wanted=intended.preset_name, rule='band-fallback')
        if estimated_media:
            decision.reason += ' [estimated image tokens]'
        record(decision, sig, delegation=delegation, auto_exec=auto_exec_fired)
        return RouteResult(model, decision.reason, changed, advice=advice,
                           rule=decision.rule, reason_human=decision.reason_human,
                           intended_preset=intended.preset_name if changed else None,
                           band=decision.band, entry=served, expires_at=deadline, preference_version=preference_version,
                           shadow_ids=shadow_ids(candidates, served, sig.vision_needed > policy_mod.VISION_THRESHOLD),
                           billing_check=billing_check)
    except Exception as exc:
        return _blocked(f'router error: {type(exc).__name__}')
