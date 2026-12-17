# F · Routing performance and resource use

[Master](00_MASTER_SPEC.md) · [Plan](IMPLEMENTATION_PLAN.md) · [Tracker](TASK_TRACKER.md)

**Objective.** Reduce elapsed time from trusted message ingress to provider dispatch, including preselection. Measure dispatch separately from answer generation. Do not speed up one hook by moving its work to another hook or by skipping restrictions.

## F1 · Benchmark before editing

Proposed fixture `tests/test_routing_performance.py`: reuse the fake framework pattern in `tests/test_route_wiring.py`. Use fixed catalogs of 3 and 30 synthetic models, short and long histories, a temporary policy/DB, fixed clock for rule decisions, monotonic timing for elapsed work and a deterministic judge stub. Never call a paid endpoint. Capture checkout revision, changed paths, Python/SDK versions, host limits, concurrency, seed and cache status. Keep raw measurements out of tracked source.

| Scenario | Independent oracle |
|---|---|
| Greeting; short substantive non-English task | No unnecessary question for safe greeting; substantive message still evaluated |
| First message with preselection; later switching | Count total classifier calls across hooks for a compatible delivery |
| Duplicate callback; new delivery with identical text | First may share; second is independent |
| Warm hit followed by policy edit, image, breaker trip or expiry | Compare with uncached eligibility and actual provider IDs |
| Timeout, unavailable SDK, cancellation | Deadline spans all attempts, no unauthorized fallback, cancellation propagates |
| Writes, panel polls and saturated shadow queue during traffic | Measure loop lag, queue drops and primary latency separately |

Proposed repeatable protocol: 20 warm-ups, then 200 measured deliveries per warm scenario per run, three runs at concurrency 1 and 8. For cold measurements recreate caches and connections for each of 30 trials, and label them separately. Use synthetic time for long timeout tests; do not mix synthetic time with wall-clock measurements. Record p50/p95 in ms using sorted nearest rank, operation counts per delivery, errors and maximum event-loop heartbeat delay. Keep live numbers separate. Compare identical inputs and record changes in intended behavior explicitly.

**Proposed engineering gate, not a measured gain:** on the same machine each modified warm path should stay within 5% or 1 ms of baseline p95, whichever allowance is larger, across median runs. A speedup claim needs repeatable lower p95 or documented lower operation counts, identified separately. Review noisy results before accepting them. Require zero new eligibility violations, irrespective of speed. Set tighter service budgets only after F1 review.

## Changes and objective checks

| ID | Source boundary and implementation | Pass condition |
|---|---|---|
| F2 | `helpers/policy.py`, `helpers/pool.py`, `helpers/auto_wire.py`, route hook. Resolve one immutable policy/catalog snapshot per revision. Publish on validated writes, invalidate on external changes including atomic same-size replacement. Trigger B5 on catalog/configuration maintenance, not inference. | Zero warm reparses, wire assessments and unchanged writes. Cold parse once per revision. Manual repair works. Same config across a time boundary rechecks live eligibility. |
| F3 | `helpers/telemetry.py:49–80`, `hooks.py`. After approval, serialize migration on creation, replacement and version change. Inspect each table once during migration, use transactional versioning and verify file identity. Detect replacement under the same path and initialize again. | Fresh, legacy, concurrently opened and replaced DBs preserve rows; zero per-column `PRAGMA table_info` checks on warm reads/writes. Failed migration rolls back; disable affected telemetry rather than breaking inference. |
| F4 | `helpers/tuning.py:67–122,247–284`. Fetch band-only evidence when in band mode. Cache by database identity, evidence revision, window, pins, policy and candidate set. Precompute stable positions and eligibility once if profiling supports it. | No global query on band-only path, even for empty band evidence; preserve configured order with insufficient data. A new outcome or pin change invalidates affected rankings. |
| F5 | `helpers/jev.py:150–212`, `helpers/signals.py:229–278` and UI hooks. One monotonic classification deadline starts with the first consumer. Bound each SDK call to remaining time and existing HTTP cap. Permit at most one transient retry within that time. | No timeout reset between hooks. No retry after cancellation, permanent failure or exhausted budget. Loop-safe clients reuse compatible configuration and close on eviction or shutdown. |
| F6 | `helpers/signals.py`, UI hooks and route hook. Share compatible fields per A5 delivery. Coalesce concurrent requests with one in-flight owner; evict failed/cancelled entries and remove at delivery end. | At most one successful judgment for compatible questions with no retries. Recheck changed alternatives, not unrelated answers. No sharing across owners, loops, credentials or separate deliveries. |
| F7 | `helpers/signals.py`, `helpers/preselect.py`, route hook and proposed `helpers/router_logging.py`. One opt-in logger checks level before building payloads. Bound retained bytes and files; redact before queuing. | Zero routine debug file writes on import or dispatch by default. Rotation works, secrets absent, unwritable destinations do not affect decisions. |

## Cache and compatibility rules

Catalog keys include technical capabilities, descriptions and explicit aliases. Judgment keys include owner scope, delivery, content/attachment digest, relevant context and profile revision, offered options, model, question schema and enabled outputs. Credential identity is an opaque configuration revision, not the secret. Policy caches hold rules, not evaluated times. Cap entry count and lifetime; bypass reuse when trustworthy keys are unavailable. Do not hold locks over network I/O. A canceled waiter must not leave shared work orphaned or invalidate other valid waiters.

Keep `jev_timeout` as HTTP cap. Do not silently reinterpret `jev_timeout_s` from per-attempt to total: propose a distinct total budget, document defaults and migration before rollout. Test with an injected 500 ms total and 350 ms consumed: all subsequent work has at most 150 ms, not a fresh budget. Evaluate fallback through B2; skip optional questions rather than exhausting the budget. No extra telemetry batching, database daemon or new library without evidence.

## Commands and exit

```bash
/usr/local/bin/python -m pytest -q -s tests/test_routing_performance.py
/usr/local/bin/python -m pytest -q tests/test_route_wiring.py tests/test_auto_wire.py tests/test_telemetry_calls.py tests/test_tuning.py tests/test_jev.py tests/test_signals.py tests/test_debug_log_isolation.py
```

The first test file is a planned F1 artifact, not present in the review baseline. Publish scenario, revision, p50/p95, loop delay, counts, correctness and limitations for before/after. If an optimization regresses results, disable that reuse layer and retest fresh decisions, retaining B2 enforcement. Done when all count gates and measured comparisons are recorded, including degraded service and F1 controls.
