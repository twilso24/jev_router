# Checkpoint 0 · Regression and performance controls

2026-12-12 · `ea074d0d50cf66083c821e22624f663cb9d2f8ca` · Agent Zero · Awaiting human review. [A1 evidence and environment](TASK_TRACKER.md#checkpoint-0-preflight) · [F1 requirements](06_PERFORMANCE.md) · [Replay fixture](F1_replay.py)

**The five historical failures are reproducible.** The ten other failures on the initial collected run came from an absent presets file. With a five-entry synthetic catalog, the unchanged suite returned 729 passed and five failed (exit 1). A second sanitized sibling used the same 109-file manifest, Python, SDK and image. No product fix, deployment, or speedup is claimed.

## Correctness observations before optimization

`extensions/python/chat_model_call_before/_10_jev_route.py` returns a cached selection before the fresh checks in `helpers/router.py`. For each isolated probe, populate the cache, change one input, call again, then clear only the decision cache and repeat. IDs below are the provider selected at the hook boundary. `p0` is first in each band and lacks vision. `p1` has vision. No provider actually executed.

| Change | Before | Cached path | Fresh | Interpretation |
|---|---|---|---|---|
| Policy file excludes p0 | p0 | p1 | p1 | Revision invalidation worked |
| Image added, same text | p0 | p0 | p1 | Cached choice lacks vision |
| Circuit breaker trips for p0 | p0 | p0 | p1 | Cached choice ignores provider health |
| Scheduled exclusion starts at 13:00 | p0 | p0 | p1 | Cached choice ignores active restriction |
| Exclusion expires at 14:00 | p1 | p1 | p0 | Old choice remains eligible but ranking is stale |

- A new delivery of identical text in the same conversation reused the prior choice just like a duplicate callback. Both skipped classification. Track under A5/B3; the hook currently receives text and session, not independent delivery identity in this probe.
- `Corrige el error.` bypassed classification as did `Hello!`. The greeting is a control; the Spanish task is a miss for C2. In separate first-message and later-message flows the UI hook and model hook each requested a judgment (two total). F6 should only reuse compatible answers.
- With `framework` explicitly excluded, a stub raising `TimeoutError` twice or `ImportError` once left that framework selection in place. This is a B1/B2 risk at hook return, not evidence of a live disallowed call. Cancellation propagated after one attempt. An injected exception is not a missing-package startup test.
- Separate **synthetic** deadline probe: after 350 ms simulated prior work, two 500 ms attempt budgets yielded 1,350 ms total, versus the proposed 500 ms end-to-end target. This demonstrates per-attempt budgeting in `helpers/signals.py`; it is not observed elapsed latency.

## F1 timing results

4 measurement tests passed in 219.48 s, exit 0. This verifies collection of the controls, **not** correctness of all the behavior they observed. 82 records comprise 120 cold trials plus 15,600 measured warm deliveries. All timed deliveries chose expected `p0`; zero timed selection errors. All 109 original files passed checksum verification after the run. On the F-spec focused command, 191 passed and only the two known signal assertions failed (exit 1). With the fixture staged but not enabled, 729 passed, the same five failed and four opt-in measurements skipped (exit 1).

Times in ms. Each warm cell is **p50 / p95 / max loop lag**. Percentiles use nearest rank per run, then the median of three runs; lag is the largest observed overshoot of a 1 ms heartbeat across runs. Each run has 20 warm-ups then 200 measured deliveries. Concurrency 8 uses a common start for each batch of eight and includes queue wait. Depth counts prior human messages. Cold trials reset the routing cache, breaker, wire state and temporary database per delivery, not the Python interpreter or OS file cache.

| Models | Depth | Path | Concurrency 1 | Concurrency 8 |
|---:|---:|---|---:|---:|
| 3 | 0 | Cold (30) | 45.732 / 51.941 / 52.479 | — |
| 3 | 100 | Cold (30) | 45.675 / 47.852 / 47.076 | — |
| 30 | 0 | Cold (30) | 59.282 / 62.213 / 62.366 | — |
| 30 | 100 | Cold (30) | 60.262 / 65.813 / 67.179 | — |
| 3 | 0 | New route | 10.264 / 11.711 / 17.353 | 62.455 / 80.354 / 89.532 |
| 3 | 100 | New route | 10.379 / 11.444 / 16.245 | 64.430 / 82.227 / 94.340 |
| 30 | 0 | New route | 24.295 / 26.833 / 54.650 | 182.372 / 209.683 / 273.372 |
| 30 | 100 | New route | 23.930 / 26.491 / 51.875 | 177.966 / 201.472 / 244.249 |
| 3 | 0 | Cached duplicate | 1.580 / 2.013 / 2.024 | 6.712 / 12.593 / 13.323 |
| 3 | 100 | Cached duplicate | 1.610 / 2.137 / 2.019 | 7.450 / 12.511 / 14.474 |
| 30 | 0 | Cached duplicate | 8.064 / 9.012 / 41.774 | 38.781 / 64.899 / 88.249 |
| 30 | 100 | Cached duplicate | 7.975 / 8.635 / 43.622 | 34.149 / 62.998 / 84.038 |
| 3 | 0 | Greeting | 10.135 / 11.452 / 15.082 | 48.215 / 81.950 / 100.182 |
| 3 | 0 | Spanish task | 10.111 / 11.422 / 13.082 | 46.049 / 83.358 / 98.570 |
| 3 | 0 | Preselection + route | 10.556 / 12.492 / 15.380 | 64.139 / 81.062 / 124.878 |
| 3 | 0 | Switching check + route | 10.084 / 11.483 / 17.146 | 64.109 / 81.018 / 93.487 |
| 3 | 0 | Write, poll and saturation control | 10.343 / 16.252 / 16.819 | 69.997 / 87.521 / 96.187 |

### Mean operations per delivery

| Path | Routing judgments | Profile judgments | YAML loads | SQLite opens | `PRAGMA table_info` |
|---|---:|---:|---:|---:|---:|
| Cold route | 1 | 0 | 9 | 1 | 17 |
| Warm new route | 1 | 0 | 9 | 2 | 34 |
| Cached duplicate | 0 | 0 | 3 | 0 | 0 |
| Greeting or short Spanish input | 0 | 0 | 9 | 2 | 34 |
| Preselection or switching plus route | 1 | 1 | 9 | 2 | 34 |
| Pressure including side work | 1 | 0 | 9 | 2.25 | 38.25 |

YAML counts include the synthetic catalog, not nine parses of one file. The pressure case adds a real temporary telemetry write and panel stats query per eight requests and one rejected test-queue insertion per request. The saturated one-slot queue is a harness control only: no real shadow producer exists yet. At concurrency 1 side work can finish after primary selection. Recheck real queue drops and isolation under G3b. These counts nominate F2 and F3 for optimization; they do not prove the speedup of either change.

## Reproduction and limits

Run A1 first without adding any Python test to `tests/`. For F1 use a **separate**, network-disabled Linux sibling, with the checkout at `/a0/usr/projects/jev_router` and `/a0/usr/plugins/jev_router` a symlink to that copy only. Use the same image and measured dependency versions in the tracker; provision packages from approved offline artifacts, not by executing commands in live Agent Zero. No credentials, production DB or host bind mounts. The F1 copy saw 16 logical CPUs, no explicit cgroup CPU or memory cap, and shared host resources. The archived fixture is outside normal test discovery. SHA-256 `7e3f728fe2bcb2919ee35a8a865400e589f12e3bab06e80b03c1a4adca03a888`.

```bash
cd /a0/usr/projects/jev_router
export PYTHONDONTWRITEBYTECODE=1 PYTHONHASHSEED=0 PYTEST_ADDOPTS='-p no:cacheprovider'
test ! -e tests/test_routing_performance.py && cp specs/F1_replay.py tests/test_routing_performance.py || exit 1
JEV_F1=full /usr/local/bin/python -m pytest -q -s tests/test_routing_performance.py
```

Use `JEV_F1=smoke` for a short wiring check, not a comparison. Real routing, policy, cache, auto-wire, telemetry and selected UI hooks run against temporary state. Timings include tracing and debug I/O; exclude actual SDK/network, model construction and preparation, framework dispatch, generation, and browser rendering. Fixed schedule/breaker clocks do not replace the monotonic elapsed timer. Repeat on the same host. No post-change data yet. Proposed gate: median warm p95 increase at most the larger of 5% or 1 ms per path, investigate noise, and accept **no new eligibility violations**. Explicitly account for corrected behavior that previously skipped required work.
