import os
import asyncio
import json
import hashlib
from copy import deepcopy
from collections import deque, OrderedDict
from threading import Lock
import time
from dataclasses import dataclass
from pathlib import Path


DEBUG_LOG = Path(os.environ.get('JEV_ROUTER_DEBUG_LOG') or '/a0/tmp/jev_router_debug.log')


def _dbg(msg, level: str = 'debug') -> None:
    """Opt-in debug log; checks the gate before building payloads."""
    try:
        from . import router_logging as _rl
        _rl.debug('signals', msg, level, path=DEBUG_LOG)
    except Exception:
        pass


@dataclass(frozen=True)
class RoutingIntent:
    effect: str
    target: str
    scope: str
    time: str


@dataclass
class Signals:
    task_class: str
    task_class_confidence: float
    complexity: float          # 0..2 score
    vision_needed: float       # noul 0..1
    delegate_worthy: float     # noul 0..1
    preset_fit: str | None = None        # Jev's best-fit preset, if asked
    preset_fit_confidence: float = 0.0   # 0.0 when absent/invalid
    profile_match: float | None = None   # noul: active profile fits the task
    intents: tuple[RoutingIntent, ...] | None = ()


TASK_CLASSES = {
    'coding': 'Writing, debugging, refactoring or reviewing code and software architecture',
    'research': 'Information gathering, web research, data analysis, summarizing sources',
    'security': 'Penetration testing, vulnerability analysis, security auditing',
    'testing': 'Designing or writing tests, coverage analysis, verification planning',
    'writing': 'Documents, reports, emails, presentations, copywriting, summarization',
    'ops': 'DevOps, deployment, configuration, infrastructure, system administration',
    'chat': 'Casual conversation, greetings, simple questions with no task',
    'other': 'Anything not matching the above categories',
}


def build_questions(pool_entries: list | None = None,
                    agent_profile: str = '') -> dict:
    # Standalone callers receive self-contained criteria. The combined SDK
    # request already carries descriptions in state and uses references.
    criteria = {}
    for entry in pool_entries or ():
        name = entry.preset_name
        if name and name.strip():
            desc = (getattr(entry, 'description', '') or '').strip()
            criteria.setdefault(name, desc or 'no description provided')
    return _questions(criteria, agent_profile)


def _questions(criteria: dict, agent_profile: str) -> dict:
    questions = {
        'task_class': {
            'type': 'choice',
            'instructions': 'Classify the primary nature of the user message.',
            'criteria': dict(TASK_CLASSES),
        },
        'complexity': {
            'type': 'score',
            'instructions': 'How complex is the task in the message?',
            'criteria': [
                'Trivial: greeting, single-fact question, no multi-step work',
                'Medium: needs a few steps or moderate domain knowledge',
                'Hard: multi-step, multi-file, architectural or high-stakes work',
            ],
        },
        'vision_needed': {
            'type': 'noul',
            'instructions': 'Does the task require understanding images, screenshots or other visual content?',
        },
        'delegate_worthy': {
            'type': 'noul',
            'instructions': 'Would a dedicated specialist agent with a fresh context handle this task better than a generalist continuing this chat?',
        },
    }
    if len(criteria) >= 2:
        questions['preset_fit'] = {
            'type': 'choice',
            'instructions': (
                'Which available preset fits this message best? '
                'Match the plain-text description of each preset to the '
                'nuance and needs of this message.'),
            'criteria': criteria,
        }
    profile = str(agent_profile or '').strip()
    if profile:
        questions['profile_match'] = {
            'type': 'noul',
            'instructions': (
                f'Is the active agent profile {profile!r} a good match for '
                'this message and its task?'),
        }
    return questions


def build_state(message: str, attachments: list,
                pool_entries: list | None = None,
                agent_profile: str = '') -> dict:
    note = ('Routing judgment for one incoming user message in an AI '
            'assistant chat.')
    state = {
        'message': message,
        'attachments': list(attachments or []),
        'note': note,
        'agent_profile': str(agent_profile or ''),
    }
    available = []
    seen = set()
    for entry in pool_entries or ():
        name = entry.preset_name
        if not name or not name.strip() or name in seen:
            continue
        seen.add(name)
        row = {'preset': name, 'provider': entry.provider,
               'model': entry.model, 'vision': bool(entry.vision),
               'ctx_length': entry.ctx_length}
        desc = (getattr(entry, 'description', '') or '').strip()
        if desc:
            row['description'] = desc
        available.append(row)
    if available:
        state['available_models'] = available
        state['note'] = (note + ' available_models lists the presets '
                         'eligible for this call in real time, '
                         'including ctx_length for context-window awareness.')
    return state


def _num(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return float(value)
    except OverflowError:
        return None


def _parse(result: dict, fit_options: list | None = None) -> Signals | None:
    try:
        answers = result['answers']
        tc = answers['task_class']
        cx = answers['complexity']
        vn = answers['vision_needed']
        dw = answers['delegate_worthy']
        if tc.get('type') != 'choice' or not isinstance(tc.get('choice'), str):
            return None
        choice = tc['choice']
        if choice not in TASK_CLASSES:
            # Out-of-options value: keep the batch, degrade to neutral chat
            # instead of trusting arbitrary strings from the judgment.
            choice = 'chat'
        conf = _num(tc.get('confidence'))
        comp = _num(cx.get('score'))
        vis = _num(vn.get('noul'))
        dele = _num(dw.get('noul'))
        # Strict answer path: required answers fail closed, optional answers
        # remain absent when missing. Out-of-range/non-finite values are
        # invalid.
        if conf is None or not 0.0 <= conf <= 1.0:
            return None
        if comp is None or not 0.0 <= comp <= 2.0:
            return None
        if vis is None or not 0.0 <= vis <= 1.0:
            return None
        if dele is None or not 0.0 <= dele <= 1.0:
            return None
        fit, fit_conf = None, 0.0
        fa = answers.get('preset_fit')
        if isinstance(fa, dict) and fa.get('type') == 'choice':
            fit_choice = fa.get('choice')
            if (isinstance(fit_choice, str) and fit_choice.strip()
                    and (fit_options is None or fit_choice in fit_options)):
                fit = fit_choice
                c = _num(fa.get('confidence'))
                if c is not None and 0.0 <= c <= 1.0:
                    fit_conf = c
        prof = None
        try:
            pa = answers.get('profile_match') or {}
            if isinstance(pa, dict) and pa.get('type') == 'noul':
                p = _num(pa.get('noul'))
                if p is not None and 0.0 <= p <= 1.0:
                    prof = p
                else:
                    prof = None
        except Exception:
            prof = None
        return Signals(
            task_class=choice,
            task_class_confidence=conf,
            complexity=comp,
            vision_needed=vis,
            delegate_worthy=dele,
            preset_fit=fit,
            preset_fit_confidence=fit_conf,
            profile_match=prof,
        )
    except (KeyError, TypeError, AttributeError):
        return None


_budget_lock = Lock()


class _AnonymousQueue:
    """Pair staged budgets with anonymous log entries in append order."""
    def __init__(self, marker, cursor):
        self.marker = marker
        self.cursor = cursor
        self.staged = None
        self.ready = deque(maxlen=8)
        self.skipped = 0

    def advance(self, logs):
        stop = len(logs)
        for index in range(self.cursor, stop):
            item = logs[index]
            if getattr(item, 'type', None) != 'user' or getattr(item, 'id', None):
                continue
            # Dropping an old budget must not shift every later claim.
            if len(self.ready) == self.ready.maxlen:
                self.skipped += 1
            self.ready.append(self.staged)
            self.staged = None
        self.cursor = stop


def _anonymous_queue(context, create=False):
    log = getattr(context, 'log', None)
    logs = getattr(log, 'logs', None)
    if logs is None:
        return None
    marker = (id(logs), getattr(log, 'guid', None))
    queue = vars(context).get('_jev_anonymous')
    if queue and (queue.marker != marker or len(logs) < queue.cursor):
        vars(context).pop('_jev_anonymous', None)
        queue = None
    if queue:
        queue.advance(logs)
    elif create:
        queue = context._jev_anonymous = _AnonymousQueue(marker, len(logs))
    return queue


def stage_anonymous(context, end):
    with _budget_lock:
        queue = _anonymous_queue(context, create=True)
        if queue is not None:
            # Multiple hooks before one log share the earliest unexpired budget.
            if queue.staged is not None and queue.staged > time.monotonic():
                end = min(end, queue.staged)
            queue.staged = end
    return end


def _claim_anonymous(context, deadline, message_id):
    queue = _anonymous_queue(context)
    if not queue or not queue.ready:
        return deadline
    logs = context.log.logs
    if any(getattr(x, 'type', None) == 'user' and getattr(x, 'id', None) == message_id
           for x in reversed(logs)):
        return deadline
    if queue.skipped:
        queue.skipped -= 1
        return deadline
    end = queue.ready.popleft()
    if not queue.ready and queue.staged is None:
        vars(context).pop('_jev_anonymous', None)
    return min(deadline, end) if end is not None else deadline


def classification_deadline(cfg, context=None, message_id='', *, claim=True):
    """Keep process-local deadlines off the serialized conversation state."""
    total = cfg.get('jev_total_budget_s', cfg.get('jev_timeout_s', 5.0))
    if type(total) not in (int, float) or not 0 < total <= 30:
        total = 5.0
    deadline = time.monotonic() + total
    if context is None or not message_id:
        return deadline
    with _budget_lock:
        deadlines = vars(context).setdefault('_jev_deadlines', {})
        if claim and message_id not in deadlines:
            deadline = _claim_anonymous(context, deadline, message_id)
        deadline = deadlines.setdefault(message_id, deadline)
        if len(deadlines) > 64:
            deadlines.pop(next(iter(deadlines)), None)
        return deadline


def profile_budget(cfg, context, delivery):
    mid = delivery[1] if delivery[0] == 'message_id' else ''
    end = classification_deadline(cfg, context, mid, claim=False)
    if not mid and context is not None:
        end = stage_anonymous(context, end)
    return max(0.0, min(float(cfg.get('jev_timeout_s', 2.0)),
                        float(cfg.get('jev_timeout', 30)), end - time.monotonic()))


_inflight = {}
_inflight_lock = Lock()

_ANSWER_CACHE_MAX = 512
_ANSWER_TTL_S = 60.0
_answer_cache = OrderedDict()
_answer_lock = Lock()


def credential_digest(api_key):
    """Return an opaque cache identity without exposing the credential."""
    if not isinstance(api_key, str) or not api_key:
        return ''
    return hashlib.sha256(
        b'jev-router-classification-v1' + b'\x00' + api_key.encode('utf-8')
    ).hexdigest()


def _json_digest(value):
    payload = json.dumps(value, sort_keys=True, separators=(',', ':'),
                         allow_nan=False, default=str)
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def _question_subject(name, state):
    content = {'message': state.get('message', ''),
               'attachments': state.get('attachments', [])}
    if name in {'task_class', 'complexity', 'vision_needed',
                'delegate_worthy'} or name.startswith('intent_'):
        return content
    if name == 'preset_fit':
        return {**content, 'available_models': state.get('available_models', [])}
    if name == 'profile_match':
        return {**content, 'agent_profile': state.get('agent_profile', '')}
    return state


def _cacheable_answer(question, answer):
    if not isinstance(answer, dict):
        return False
    kind = question.get('type')
    if answer.get('type', kind) != kind:
        return False
    confidence = answer.get('confidence')
    if confidence is not None and (isinstance(confidence, bool)
            or not isinstance(confidence, (int, float))
            or not 0 <= confidence <= 1):
        return False
    if kind == 'choice':
        value = answer.get('choice')
        criteria = question.get('criteria')
        return (isinstance(value, str) and bool(value.strip())
                and isinstance(criteria, dict) and value in criteria)
    value = answer.get('score' if kind == 'score' else 'noul')
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return 0 <= value <= (2 if kind == 'score' else 1)


def clear_delivery(context, delivery):
    """Release answers and the shared deadline when the routing call finishes."""
    if context is None or not delivery:
        return
    # A later model call can reuse the message ID. Expiry alone must not
    # restart the budget shared by profile selection, routing and retries.
    with _budget_lock:
        getattr(context, '_jev_deadlines', {}).pop(delivery, None)
    with _answer_lock:
        for key in list(_answer_cache):
            if key[1] == id(context) and key[2] == delivery:
                _answer_cache.pop(key, None)


async def shared_answers(context, delivery, query, client, state, questions,
                         model, remaining, credential, attempt=1):
    """Reuse valid answers only within one identified delivery.

    Every field is keyed by its exact schema and only the state that field
    depends on. A changed alternative re-asks that choice while unrelated
    answers remain reusable. No raw message or credential is a dict key.
    """
    if context is None or not delivery or not credential or client is None:
        return await asyncio.wait_for(
            query(client, state, questions, model), remaining)
    try:
        loop = asyncio.get_running_loop()
        entries = {}
        for name, question in questions.items():
            entries[name] = (
                loop, id(context), delivery, credential, model,
                _json_digest(_question_subject(name, state)),
                _json_digest(question),
            )
    except (TypeError, ValueError):
        return await _shared_query(context, delivery, query, client, state,
                                   questions, model, remaining, attempt, credential)
    cached = {}
    now = time.monotonic()
    with _answer_lock:
        for name, key in entries.items():
            item = _answer_cache.get(key)
            if item is None:
                continue
            expires, answer, _owner = item
            if expires <= now:
                _answer_cache.pop(key, None)
                continue
            _answer_cache.move_to_end(key)
            cached[name] = deepcopy(answer)
    pending = {name: question for name, question in questions.items()
               if name not in cached}
    if not pending:
        return {'answers': cached}
    result = await _shared_query(
        context, delivery, query, client, state, pending, model, remaining,
        attempt, credential)
    if not isinstance(result, dict) or not isinstance(result.get('answers'), dict):
        return result
    answers = result['answers']
    with _answer_lock:
        for name, question in pending.items():
            answer = answers.get(name)
            if not _cacheable_answer(question, answer):
                continue
            key = entries[name]
            _answer_cache[key] = (now + _ANSWER_TTL_S, deepcopy(answer), context)
            _answer_cache.move_to_end(key)
            while len(_answer_cache) > _ANSWER_CACHE_MAX:
                _answer_cache.popitem(last=False)
    merged = dict(cached)
    merged.update(deepcopy(answers))
    combined = dict(result)
    combined['answers'] = merged
    return combined



async def _shared_query(context, delivery, query, client, state, questions, model, remaining, attempt, credential=''):
    # Share only identical live requests, never cached or failed answers.
    try:
        payload = json.dumps((state, questions), allow_nan=False)
    except (TypeError, ValueError):
        return await asyncio.wait_for(query(client, state, questions, model), remaining)
    loop = asyncio.get_running_loop()
    identity = credential or (id(client), id(query))
    key = (loop, id(context), delivery, identity, model, payload, attempt)
    with _inflight_lock:
        entry = _inflight.get(key)
        if entry is None:
            task = loop.create_task(query(client, state, questions, model))
            task.add_done_callback(lambda t: t.cancelled() or t.exception())
            # Keep references so ids cannot be reused while in flight.
            entry = _inflight[key] = [task, 0, context, client, query]
        entry[1] += 1
    task = entry[0]
    try:
        return await asyncio.wait_for(asyncio.shield(task), remaining)
    finally:
        with _inflight_lock:
            entry[1] -= 1
            if entry[1] <= 0:
                _inflight.pop(key, None)
                if not task.done():
                    task.cancel()


async def judge(
    message: str,
    attachments: list,
    query_fn,
    client,
    model: str,
    timeout_s: float = 2.0,
    pool_entries: list | None = None,
    retries: int = 1,
    agent_profile: str = '',
    fit_enabled: bool = True,
    interpret: bool = False,
    aliases: dict | None = None,
    period_names: tuple = (),
    deadline: float | None = None,
    delivery_id: str = '',
    classification_context=None,
    credential: str = '',
) -> Signals | None:
    """Run the routing batch. Returns Signals or None on any failure.

    A hung Jev request never returns (observed in production), so a
    TimeoutError permits at most one retry within the deadline; all other
    exceptions fail fast without retry.
    """
    start = time.monotonic()
    total = 2 if retries > 0 else 1
    for attempt in range(1, total + 1):
        try:
            state = build_state(message, attachments, pool_entries, agent_profile)
            rows = state.get('available_models', []) if fit_enabled else []
            criteria = {row['preset']: f'See available_models[{i}] in state.'
                        for i, row in enumerate(rows)}
            questions = _questions(criteria, agent_profile)
            if interpret:
                targets = {f'{kind}:{row[kind]}' for row in state.get('available_models', ())
                           for kind in ('provider', 'model', 'preset') if row.get(kind)}
                offered = {key: target for key, target in (aliases or {}).items()
                           if key.startswith('alias:') and target in targets}
                from . import temporal
                batch = intent_questions(targets | set(offered) | {'billing:free', 'billing:no_extra_charge', 'billing:no_credit', 'billing:lower_cost'}, temporal.choices(message) + ['period:' + name for name in period_names] + ['recurring_period:' + name for name in period_names])
                questions.update(batch)
            fit_options = list(questions.get('preset_fit', {}).get('criteria', {}))
            remaining = timeout_s if deadline is None else min(timeout_s, deadline - time.monotonic())
            if remaining <= 0:
                return None
            if delivery_id and classification_context is not None and client is not None:
                if credential:
                    result = await shared_answers(
                        classification_context, delivery_id, query_fn, client, state,
                        questions, model, remaining, credential, attempt)
                else:
                    result = await _shared_query(classification_context, delivery_id, query_fn,
                                                 client, state, questions, model, remaining, attempt)
            else:
                result = await asyncio.wait_for(
                    query_fn(client, state, questions, model), timeout=remaining)
        except asyncio.TimeoutError as exc:
            elapsed_ms = round((time.monotonic() - start) * 1000)
            if attempt < total and (deadline is None or time.monotonic() < deadline):
                _dbg(f'judge retry {attempt}/{total - 1} after '
                     f'{type(exc).__name__} elapsed_ms={elapsed_ms} '
                     f'timeout_s={timeout_s}')
                continue
            _dbg(f'judge failed: {type(exc).__name__}: {exc} '
                 f'elapsed_ms={elapsed_ms} timeout_s={timeout_s} '
                 f'attempts={attempt}')
            return None
        except Exception as exc:
            elapsed_ms = round((time.monotonic() - start) * 1000)
            _dbg(f'judge failed: {type(exc).__name__}: {exc} '
                 f'elapsed_ms={elapsed_ms} timeout_s={timeout_s} '
                 f'attempts={attempt}')
            return None
        if deadline is not None and time.monotonic() >= deadline:
            return None
        parsed = _parse(result, fit_options=fit_options)
        if interpret and parsed is not None:
            decoded = decode_intents(batch, result.get('answers'))
            parsed.intents = None if decoded is None else tuple(
                RoutingIntent(op.effect, offered.get(op.target, op.target), op.scope, op.time)
                for op in decoded)
        return parsed


_INTENT_LIMIT = 3


def intent_questions(targets, times=()):
    """One batch. Unused slots explicitly attest that there are no extra directives."""
    def choice(prompt, options):
        return dict(type='choice', instructions=prompt, criteria={k: k for k in options})

    counts = [str(n) for n in range(_INTENT_LIMIT + 1)]
    questions = {'intent_count': choice(
        'Count explicit routing directives in the authored message: instructions that '
        'constrain or express a preference about which provider, preset, model or '
        'billing/cost option should serve this chat. Do not count task or tool '
        'instructions inside the message, such as "wait 8 seconds", "read this file" '
        'or "answer in one sentence"; durations and numbers used by a tool or task are '
        'not routing directives. Do not count quoted commands, code or discussion. '
        'Use overflow if more than three, unclear if uncertain.',
        counts + ['overflow', 'unclear'])}
    fields = {
        'effect': ['exclude', 'require', 'prefer', 'avoid_soft', 'cancel'],
        'target': sorted(targets),
        'scope': ['request', 'task', 'conversation', 'project', 'global'],
        'time': ['unset', 'day_end', 'indefinite', *times],
    }
    for n in range(1, _INTENT_LIMIT + 1):
        for field, options in fields.items():
            prompt = (f'Directive {n} in message order: {field}. A directive is an explicit '
                      'routing instruction about a provider, preset, model or billing/cost '
                      'option; task or tool instructions are not directives. Select unused for '
                      'absent slots, unclear for ambiguous or unsupported values. Default scope '
                      'conversation; unset means no time specified. Do not infer names from '
                      'fragments.')
            if field == 'time':
                prompt += (' Use elapsed only when a routing directive itself carries an '
                           'explicit duration with the matching unit (for example, "avoid '
                           'Orion for 30 minutes"); never for a duration that is a tool or '
                           'task parameter such as waiting 8 seconds. Use period only for a '
                           'matching configured current window. Use recurring_period for an '
                           'explicit future repetition of a configured window. Use the named '
                           'day_end for explicit zones. Never substitute an implicit zone or '
                           'an unrelated number; choose unclear if not representable.')
            questions[f'intent_{n}_{field}'] = choice(prompt, ['unused', 'unclear', *options])
    return questions


def decode_intents(questions, answers):
    """None requires clarification. An empty tuple means no directive."""
    if not isinstance(answers, dict) or {k for k in answers if str(k).startswith('intent_')} != set(questions):
        return None
    values = {}
    for key, question in questions.items():
        item = answers[key]
        if not isinstance(item, dict) or item.get('type') != 'choice':
            return None
        value, confidence = item.get('choice'), item.get('confidence')
        if (not isinstance(value, str) or value not in question['criteria']
                or value in ('overflow', 'unclear') or type(confidence) not in (float, int)
                or not 0.0 <= confidence <= 1):
            return None
        values[key] = (value, confidence)
    count, count_conf = values['intent_count']
    if count_conf <= 0.5:
        return None
    used = int(count)
    result = []
    for n in range(1, _INTENT_LIMIT + 1):
        row = [values[f'intent_{n}_{field}'] for field in ('effect', 'target', 'scope', 'time')]
        if n > used:
            # Unused placeholders only attest absence: no confidence floor.
            if any(v != 'unused' for v, _ in row[:3]) or row[3][0] not in ('unused', 'unset'):
                return None
        elif any(v == 'unused' or c <= 0.5 for v, c in row):
            return None
        else:
            result.append(RoutingIntent(*(v for v, _ in row)))
    return tuple(result)
