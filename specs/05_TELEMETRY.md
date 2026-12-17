# E · Actual execution and telemetry

[Master](00_MASTER_SPEC.md) · [Plan](IMPLEMENTATION_PLAN.md) · [Tracker](TASK_TRACKER.md)

**Objective.** Distinguish what the router intended, what actually ran and what the provider measured. Observability must not change the outcome of a chat request. Capacity is a pre-dispatch check, not a task class.

## Contract and flow

`helpers/router.py` emits a decision with delivery ID, intended preset, rule, nullable band and disposition. The route hook instruments the real outer call. `helpers/call_tracker.py` reports a typed `CallOutcome` to the hook, which forwards it without dropping fields to `helpers/telemetry.py`. `helpers/tuning.py` consumes only real, eligible evidence. Never count a blocked, merely constructed or simulated candidate as a successful model call.

| Proposed outcome fields | Meaning |
|---|---|
| decision reference, opaque attempt ID | One attempt per actual outer invocation. Nested wrappers share a report guard; a genuine new attempt gets its own ID. |
| actual provider/model/preset, intended preset, fallback source, band | Retain both identities even when they differ. Preserve the selected band on hits; unknown is null, not empty text. |
| status, safe error category, elapsed and optional first-token milliseconds | Monotonic invocation to terminal event. Distinguish success, failure and cancellation. Never log exception payloads. |
| input/output tokens, actual cost and currency, evidence source | Validate finite, nonnegative typed values. Unknown is null; confirmed zero is zero. Never label estimates as observed charges. |
| local state, context tokens, capacity, pressure, measurement method | Separate observed from estimated quantities. Unknown locality is not evidence of a warm or cold start. |

## Task contracts

**E1 — callback compatibility.** At `helpers/call_tracker.py:124–162`, adapt callbacks once at instrumentation. Use signature binding for exact supported shapes rather than `>=9` then sending twelve. Retain five-argument legacy, known intermediate and full positional callbacks plus varargs. For 9/10/11 slots bind documented positional prefixes only when semantics are known; flag unsupported shapes once and keep inference intact. Do not retry with another arity when callback code itself raises `TypeError`. Test nested sync/async wrappers, stream completion, early close, exception and cancellation. Re-raise the original provider exception or cancellation; cancellation never trips a breaker.

**E2 — preserve values end to end.** At `extensions/python/chat_model_call_before/_10_jev_route.py:298–387`, route cached, newly selected and retained outcomes through the same adapter. Insert using existing nullable fields first; a required schema change is an approval gate, not a reason to manufacture values. Normalize unknown legacy bands on read and exclude them from band-specific rankings. Test a response carrying 11 input tokens, 7 output tokens and a true zero cost; compare with a response missing all three. Read the stored rows and report, not only the mock call. Verify fallback and instrumentation-off behavior. A storage failure must not mask a successful chat response or postpone immediate health feedback. Deduplicate one reporting callback per completed attempt, not one per message digest.

**E3 — local inference.** `helpers/local_model_tracker.py` tracks provider plus model identity from D4. Start at invocation and finish on completion or stream termination. Do not update warm history at construction. Label first observed use separately from measured load evidence. Compare a delayed factory with fast inference against a fast factory and delayed first token. Verify no warm-state leakage to a second model, and no warming on failure or cancellation. Suppress first-token values when unobservable.

**E4 — capacity.** `helpers/router.py:274–294` and `helpers/eligibility.py` use prepared input tokens for system, messages, tools, attachments and other provider-visible material. If unavailable use a documented compatible estimate, never just the latest text. Count each component once. Required capacity = prepared input plus effective output reserve. With a limit of 8,192, input 7,168 plus 1,024 fits; 7,169 plus 1,024 does not. Unknown capacity cannot certify a mandatory minimum. Recheck on fallback. A larger eligible candidate may win; otherwise return a local capacity reason. Never overwrite `task_class` or force delegation. Avoid a redundant tokenizer pass when a compatible count exists.

## Verification and release

```bash
/usr/local/bin/python -m pytest -q tests/test_call_tracker.py tests/test_telemetry_calls.py tests/test_band_threading.py tests/test_kept_model_tracking.py tests/test_observability.py tests/test_capacity.py tests/test_circuit_breaker.py tests/test_tuning.py
```

Use temporary SQLite fixtures, fake clocks and deterministic streams. Compare read-back and observed counts with the provider spy. No schema inspection per outcome after F3. No prompt, credential or unredacted error persistence. Keep legacy reads and adapters until consumers are inventoried; restore instrumentation independently of routing on regression. Done when one reported outer attempt matches one real invocation across every path, missing values remain unknown, and the measured overhead is recorded under F1.
