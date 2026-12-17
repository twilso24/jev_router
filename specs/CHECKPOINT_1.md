# Checkpoint 1 · A2, A3, G1

Base `ea074d0` · [Plan](IMPLEMENTATION_PLAN.md#1--resolve-the-reported-regressions--a2-a3-g1) · [Tracker](TASK_TRACKER.md)

## G1 · Evidence before changing the test

`git archive HEAD` includes `webui/config.html`, `webui/jev-router-panel.html`, the right-canvas wrapper and surface registrar. Both `extensions/webui/right-canvas-panels/jev-router-panel.html` and `extensions/webui/right_canvas_register_surfaces/register-jev-router.js` resolve `/plugins/jev_router/webui/jev-router-panel.html`. No tracked distribution step or runtime consumer requires `plugin/webui/jev-router-panel.html`; the nested tree is ignored apart from a tracked config snapshot. The installed plugin also has only config in that nested location. The checkout, installed root panel and archive resolve to Git blob `c6f5aa622db101b574f7f4ad6630884b4a0d5e4a`. No external release was fetched or published.

Before replacing the mandatory snapshot assertion, an offline Chromium 149.0.7827.3 test executed the archived registrar, verified the canvas path and opened the archived panel at that URL with a stub for `/js/api.js`. It rendered one panel, the Jev Router heading, the empty decision state and the synthetic preset description with no page errors. This is a component check, not a live authenticated WebUI session. Require the actual entry points to resolve the same canonical asset and retain byte checks on optional legacy files. No UI files are removed.

## A2 and A3 · Implementation and verification

- A2: `helpers/signals.py` keeps fit and task class separate, validates offered choices, and handles numeric overflow. Two original and two new parser cases failed before editing; 40 signal tests passed after A2.
- A3: `helpers/router.py` passes the fit setting; `helpers/signals.py` keeps eligible catalog rows independent of comparison. Technical fields remain visible even without descriptions. Fit criteria reference the same rows rather than repeating descriptions. `helpers/jev.py` permits absent optional routing answers and drops unsolicited optional answers without relaxing the required answer set. The SDK boundary test caught the previous all-or-nothing rejection before the adapter fix. Actual provider interpretation of the references is unmeasured.
- `tests/test_signals.py`, `tests/test_jev.py`, `tests/test_router.py`, `tests/test_panel_consistency.py`: replaced the contradictory single-model omission contract with checks for empty, single, duplicate, mixed and disabled cases, including captured `system_one` arguments. Original pool and router regressions are green. Both panel entry points are checked; legacy drift checks remain.
- Offline Agent Zero image `dd340b1a1678`, Python 3.12.16, synthetic five-preset fixture. Reused existing `msgspec` and `typesafe_sdk` files and version metadata by read-only Docker copy into isolated test imports, without live exec, installation or deployment. `python -B -m pytest -q -p no:cacheprovider tests`: 729 passed / 5 failed before; 739 passed twice after, final exit 0 in 23.46 s. Five new tests. Seven files matched the tested worktree, Git whitespace check clean, structural diagnostics zero. Independent scoped review: approved, no blockers. No commits.

## F1 · Timing investigation

Full [F1 replay](F1_replay.py): 4 passed, 15,720 timed deliveries, 283.87 s. The original fixed-baseline comparison exceeded the greater of 5% or 1 ms in 13 of 26 warm cells. Cold p95 also varied widely (46.244–165.531 ms); cold runs were not paired. No new divergence observed; image, breaker and schedule cache defects, framework fallback and simulated 1,350 ms deadline behavior remain outside this checkpoint.

All 13 warm outliers were retested in the same isolated environment. Six fresh pytest processes used the same `measure` routine, alternating original A and candidate B in ABBAAB order, 200 deliveries per cell per run (15,600 more). Median p95 in ms; width is concurrent requests. No warm overrun reproduced against the contemporaneous baseline. This does not establish a speedup or explain the original variation. The fixture excludes network and model inference.

| Case | Models / depth / width | Baseline A | Candidate B |
|---|---|---:|---:|
| Route | 3 / 100 / 1 | 11.495 | 11.348 |
| Route | 3 / 100 / 8 | 79.508 | 80.418 |
| Route | 30 / 0 / 1 | 27.420 | 26.767 |
| Route | 30 / 0 / 8 | 222.160 | 195.305 |
| Route | 30 / 100 / 1 | 29.403 | 25.648 |
| Route | 30 / 100 / 8 | 211.682 | 194.478 |
| Duplicate | 30 / 0 / 8 | 70.654 | 63.676 |
| Preselection | 3 / 0 / 1 | 12.735 | 11.227 |
| Preselection | 3 / 0 / 8 | 82.084 | 79.316 |
| Switching | 3 / 0 / 1 | 11.744 | 12.004 |
| Switching | 3 / 0 / 8 | 89.308 | 82.184 |
| Pressure | 3 / 0 / 1 | 16.020 | 15.438 |
| Pressure | 3 / 0 / 8 | 85.340 | 85.053 |

Status: awaiting human review. Next: B1, A4 and A5 only after approval.
