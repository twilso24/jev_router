# Jev Router Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Restore trustworthy classification and dispatch, then deliver conversational rules, accurate measurement and faster routing without weakening restrictions.

**Architecture:** Keep policy and validation in typed helpers, side effects in the existing Agent Zero adapters, and experimental comparisons separate from primary routing. Interpret a delivery once where compatible; recheck mutable facts before every actual attempt.

**Tech Stack:** Python 3.12+, Agent Zero extensions, existing TypeSafe SDK, YAML, SQLite, Alpine.js, pytest.

---

**For review only.** [Master and boundaries](00_MASTER_SPEC.md) · [Decisions](ARCHITECTURAL_DECISIONS.md) · [Task status, sizes and prerequisites](TASK_TRACKER.md). The seven specs are the task-level file and acceptance contracts. This plan schedules no work. Human approval of the written scope and first checkpoint precedes implementation. Do not commit, migrate or deploy on the strength of this plan.

## How to run one approved task

- [ ] Read its tracker dependencies, spec entry, tests and all applicable `AGENTS.md` files. Check the current owner by symbol; source lines refer to the review snapshot.
- [ ] Record one independent observable expectation from its spec. Reuse a failing test where valid; otherwise write the smallest boundary test, run it, and record the intended failure before editing production code. Measurement and discovery tasks use a reproducible baseline instead.
- [ ] Make the smallest change at the owner. Split work exceeding five files into reversible test/adapter slices under the same ID; do not ship a partially enforced feature.
- [ ] Run the exact failing case again, then its specification's focused command. Confirm the expected output, sibling cases and failure paths. Record skips, test counts and reasons. Run the full suite and inspect both tracked changes and newly created files.
- [ ] Attach evidence to the tracker; stop for review at each numbered checkpoint. Keep task status separate from checkpoint approval. Ask before committing a reviewed change.

## 0 · Reproduce before product edits — A1, F1

Use a matching isolated checkout with no live credentials, network calls or production database. Capture the original working tree, not merely its latest commit. If a sandbox is unavailable, record the blocker; do not substitute the live system for benchmarks. Verify the interpreter resolves the intended checkout rather than a separately installed plugin.

```bash
cd /a0/usr/projects/jev_router
export PYTHONDONTWRITEBYTECODE=1
export PYTEST_ADDOPTS='-p no:cacheprovider'
git status --short
git rev-parse HEAD
/usr/local/bin/python -V
/usr/local/bin/python -m pytest --version
/usr/local/bin/python -m pytest -q -ra
```

- [ ] **A1** — Archive sanitized node IDs and failure messages. Historical evidence: 734 collected, 729 passed, 5 failed. Investigate differences, including improvements. Missing imports are not reproduction. Keep the original test corpus fixed when comparing.
- [ ] **F1** — In a separate isolated copy add the measurement fixture described in [F](06_PERFORMANCE.md), then run its command. Record judgment count, config parses, schema probes, event-loop lag and p50/p95. Replay the same inputs after each relevant change. Instrumentation is test-only, never a production edit.
- [ ] **Review:** confirm reproducible conditions and approved performance thresholds. No performance claim before comparative evidence.

## 1 · Resolve the reported regressions — A2, A3, G1

```bash
/usr/local/bin/python -m pytest -v tests/test_signals.py::test_parse_reads_valid_fit_and_profile tests/test_signals.py::test_parse_rejects_fit_outside_options
/usr/local/bin/python -m pytest -q tests/test_pool.py tests/test_router.py tests/test_panel_consistency.py
```

- [ ] **A2** — In `helpers/signals.py` check `_parse` at the fit branch. The existing first command historically shows two wrong class values. Keep the validated class separate from the optional fit local. Repeat for two passes. Proposed local replacement for the inner choice validation, preserving the confidence block underneath:

```python
fit_choice = fa.get('choice')
opts = [str(o) for o in (fit_options or [])]
if isinstance(fit_choice, str) and fit_choice and (not opts or fit_choice in opts):
    fit = fit_choice
    c = _num(fa.get('confidence'))
    fit_conf = c if c is not None and 0.0 <= c <= 1.0 else 0.0
```

- [ ] **A3** — Keep parser compatibility above distinct from the production boundary. In `helpers/router.py` and `helpers/signals.py`, separate available catalog state from question options. If no options were offered, accept no unsolicited fit. Exercise empty, single, partial and complete pools in `tests/test_pool.py`, `tests/test_router.py` and the SDK fixture. Preserve prior valid technical metadata.
- [ ] **G1** — In `tests/test_panel_consistency.py` reproduce the missing snapshot. Trace the installed and packaged resource paths from [G](07_WEBUI_AND_SHADOW_MODE.md). Validate the published bytes and rendered panel before changing the assertion or removing a duplicate.
- [ ] **Review:** the five historical failures each have an evidence-backed disposition. No expectation weakened or skipped; refresh baseline if the checkout has changed.

## 2 · Establish the dispatch boundary and delivery — B1, A4, A5

- [ ] **B1** — Run the [B](02_ROUTING_INTEGRITY.md) framework stop probe with a fake provider and `tests/test_extension_behavior.py`. Permit a control call, then remove all eligible models. Verify zero actual calls with a visible reason. Start this investigation immediately after A1 if possible. Do not treat an unset model as a stop.
- [ ] **A4** — Add authored-envelope cases to `tests/test_messages.py`; change the extractor in `helpers/messages.py`. Compare decoded text to explicit fixture strings, not another call to the extractor.
- [ ] **A5** — Extend `tests/test_route_wiring.py` and `tests/test_auto_execute.py` for image-only turns and duplicate texts. Thread one normalized view through the route hook and `helpers/router.py` per [A](01_CLASSIFICATION.md).
- [ ] **Review:** only the current user delivery creates state. If B1 fails, block every dependent release; unrelated fixes may continue.

## 3 · Protect dispatch and policy — B2, B3, B4

- [ ] **B2** — Move retained and fallback candidates through the same eligibility owner as fresh routes. Check `tests/test_eligibility.py` and `tests/test_kept_model_tracking.py` for both permitted and prohibited controls.
- [ ] **B3** — In `tests/test_route_wiring.py` and `tests/test_band_threading.py`, compare hits against forced fresh decisions across health, time and attachment changes. Verify the selected band as well as the provider spy.
- [ ] **B4** — Exercise malformed edits and synchronized pin/exclusion writers in `tests/test_routing_policy_api.py`. Route mutations through the locked update procedure in B. Require original bytes on rejected updates and both independent fields on success.
- [ ] **Review:** privileged configuration survives concurrent and invalid requests. Re-run the stop probe on all dispatch variants.

## 4 · Wire from evidence, not model calls — C6, B5, F2

- [ ] **C6** — Exercise two account plans on one model, partial capability metadata and contradictory prices in `tests/test_pool.py`. Establish the verified evidence contract in [C](03_CONVERSATIONAL_INTELLIGENCE.md) before using it for band membership.
- [ ] **B5** — In `tests/test_auto_wire.py`, snapshot user-controlled assignments and compare them after add, edit, remove, pin and repeated sync. Keep incomplete evidence unassigned rather than adding a preset everywhere.
- [ ] **F2** — Make validated catalog changes trigger maintenance; replace the previous call-time wiring expectation in `tests/test_route_wiring.py` with both a real maintenance-trigger test and zero hot-path evaluations. Test external replacement and cache invalidation.
- [ ] **Review:** release B5 and F2 together. No manual choices lost, no repeated warm parsing, no wiring from chat dispatch.

## 5 · Interpret language and time — C1, C2, C3

- [ ] **C1** — `tests/test_mentions.py`: paraphrases resolve identically; quoted tool instructions, ambiguous aliases and unknown targets make zero mutations.
- [ ] **C2** — `tests/test_jev.py`, `tests/test_fastpath.py`: prove supported SDK payloads and contrast safe greetings with short multilingual tasks. If the SDK cannot express the contract, stop integration and document the missing capability.
- [ ] **C3** — `tests/test_schedules.py`, `tests/test_mentions.py`: inject the time matrix in C. Demonstrate the former fixed-hour defect before replacing fixed-hour assertions.
- [ ] **Review:** no example-specific command branches. Confirm material ambiguity produces one focused question without changing old rules.

## 6 · Persist and enforce rules — C4, C5, C7

- [ ] **C4** — Apply accepted ADR-12 and ADR-13. Create `tests/test_preference_store.py` with isolated principals, restored clocks, replayed cancellation and a failing transaction; run `/usr/local/bin/python -m pytest -q tests/test_preference_store.py`. Require zero partial commits.
- [ ] **C4 / ADR-13 marketplace lifecycle** - Inspect supported user-data helpers, persistence mounts, enablement callbacks and uninstall confirmation support on the target framework. Replace the fixed root without orphaning existing stores. Use shared lifecycle provisioning at install and later opt-in without reinstall, terminal commands or inference-time setup. Verify ownership and schema before reuse.
- [ ] **C4 / retention** - In `tests/test_hooks.py` and `tests/test_preference_store.py`, first reproduce missing lifecycle cases. Persist confirmed uninstall consent independently of disposable settings; honor revocation. Distinguish updates from removal. Coordinate writers, close SQLite, remove only verified owned files and sidecars, refuse symlinks or uncertain ownership, preserve unrelated files and report failures. Test repeated cleanup and interrupted recovery.
- [ ] **C5** — In `tests/test_policy.py` and `tests/test_router.py`, combine schedules with hard restrictions and conflicting soft scopes. Confirm the underlying broader preference returns on the next delivery.
- [ ] **C7** — In `tests/test_route_wiring.py`, change verified allowance coverage between selection and dispatch. Check zero disallowed calls on fresh, cached and retry paths, and disclosed fallback for a soft control.
- [ ] **Review:** run the primary routing and restoration portions of the master journey. Do not enable new preference semantics unless restoration and local explanations work. Repeat the full journey with outcome reporting and a stalled shadow worker at checkpoint 14.

## 7 · Preserve profile intent — D1, D2

- [ ] **D1** — In `tests/test_gate.py` and `tests/test_preselect.py`, rename and revoke a specialist. Replace duplicate mappings with the [D](04_PROFILE_SELECTION.md) catalog contract.
- [ ] **D2** — In `tests/test_preselect_ext.py`, `tests/test_preselect_ui.py` and `tests/test_dynamic_switch_ext.py`, distinguish explicit manual selection from automatic selection across initialization, UI and restore.
- [ ] **Review:** no stale specialist can win. Check that a duplicated delivery does not advance the streak.

## 8 · Upgrade settings and identities — D3, D4

- [ ] **D3** — After approval, run the four-row migration matrix in D with `tests/test_hooks.py`, `tests/test_dynamic_switch.py` and `tests/test_settings_ui.py`. Repeat upgrade after editing each setting separately.
- [ ] **D4** — Use `tests/test_policy.py` and `tests/test_gate.py` to distinguish similarly named presets and a newly configured local model. Retain only verified aliases.
- [ ] **Review:** confirm a switch does not create a subordinate, and automatic delegation cannot unlock the main profile.

## 9 · Verify real outcomes — E1, E2

- [ ] **E1** — In `tests/test_call_tracker.py`, count exact callback deliveries for each supported signature, stream, failure and cancellation case in [E](05_TELEMETRY.md).
- [ ] **E2** — In `tests/test_telemetry_calls.py` and `tests/test_band_threading.py`, read real temporary SQLite rows for routed, retained and cached fake calls. Verify null versus zero.
- [ ] **Review:** no double counting and no new failure from instrumentation. Require schema approval if the current row cannot encode the facts.

## 10 · Measure local work and capacity — E3, E4

- [ ] **E3** — `tests/test_observability.py`: delay the model factory and first token separately. Confirm only invocation updates inference statistics, scoped by model.
- [ ] **E4** — `tests/test_capacity.py`: vary prepared input from 7,168 to 7,169 tokens with 1,024 reserved against 8,192. Verify candidate eligibility changes without changing task class.
- [ ] **Review:** include full-history and fallback cases, cancellation and an unknown context limit.

## 11 · Reduce database work — F3, F4

- [ ] **F3** — `tests/test_telemetry_calls.py`: count SQL statements on fresh, replaced and warm databases. Use an approved version transition and verify rollback in a disposable copy.
- [ ] **F4** — `tests/test_tuning.py`: count global and band queries separately. Preserve the existing no-evidence user-order test. Check immediate invalidation after a new outcome.
- [ ] **Review:** compare F1 operation counts and full ranking outputs with baseline, not only runtime.

## 12 · Remove repeated classification and logging — F5, F6, F7

- [ ] **F5** — `tests/test_jev.py`: run deterministic elapsed-time, retry, cancellation, loop and credential-isolation cases from F. Check client close on eviction.
- [ ] **F6** — `tests/test_route_wiring.py` and `tests/test_preselect_ui.py`: count SDK judgments across preselection, switching and routing for concurrent duplicates and changed profile choices.
- [ ] **F7** — `tests/test_debug_log_isolation.py`: count writes with debug off and inspect bounded redacted output with debug on. Test unwritable paths.
- [ ] **Review:** repeat F1. Check semantic parity on the same corpus and no cross-session data reuse.

## 13 · Prepare panel and independent comparison — G2, G3a

- [ ] **G2 / ADR-13** - After C4, implement Data & Storage per spec 07. Verify authenticated controls, cancel/confirm, retention changes across restarts and safe recovery in browser and API tests. Use plugin settings if the marketplace lacks a supported uninstall prompt.
- [ ] **G2** — `tests/test_settings_ui.py` plus the browser protocol in G. Hold a refresh response across an edit, change panel visibility and inspect network activity.
- [ ] **G3a** — Create `tests/test_shadow.py`. Supply two eligible IDs with opposite rankings. Assert actual disagreement without a second inference or state mutation. Run `/usr/local/bin/python -m pytest -q tests/test_shadow.py`.
- [ ] **Review:** no active shadow control until the comparison, worker and report contracts are all satisfied.

## 14 · Isolate and display samples — G3b, G3c

- [ ] **G3b** — Extend `tests/test_shadow.py` for overflow, failed persistence, shutdown and opt-in migration. Replay F1 at zero and full sampling while the worker stalls.
- [ ] **G3c** — `tests/test_webui_data.py`, `tests/test_report.py` and `tests/test_settings_ui.py`: verify historical reads, authorization, zero denominator and three disagreements out of ten despite dropped samples.
- [ ] **Review:** compare primary provider identities and call counts with shadow disabled and saturated. Confirm no promotion or tuning side effects.

## 15 · Remove debris and review release — G4, G5

- [ ] **G4** — Run `git grep -n -E 'result_cards|advice_pending|_LAST_WIRE_FP|by_preset' -- helpers extensions api tests` and inspect untracked files, dynamic entry points and external contracts separately. Keep uncertain public APIs. Run `tests/test_fastpath.py` and the G focused command after cleanup.
- [ ] **G5 / ADR-13 release gate** - Run the spec 07 matrix via the actual marketplace lifecycle in disposable installations. Record framework version, storage layout, user-visible results and before/after file inventory. Block publication on failures or missing evidence.
- [ ] **G5** — Only after all 38 preceding tasks are evidenced, align `README.md` and `CHANGELOG.md`, run the full regression, browser, upgrade, rollback and performance matrix. Record exact target and anything not tested. Do not publish automatically.
- [ ] **Review:** require no unexplained failures or unresolved mandatory-rule bypasses. Separate human approval is required for a release.

## Coordination, checkpoints and recovery

A1 and F1 can run independently on identical isolated snapshots, without competing for benchmark resources. After A1, B1, G1 and E1 investigations may proceed independently. Serialize shared hook, profile registry, policy-writer, schema and telemetry edits. The tracker gives hard dependencies; checkpoint order is the recommended integration order. Do not let an earlier isolated prototype become an enabled feature before its downstream safeguards exist.

At each checkpoint run from the project root:

```bash
PYTHONDONTWRITEBYTECODE=1 /usr/local/bin/python -m pytest -q -ra -p no:cacheprovider
git diff --check
git status --short
```

Inspect the actual diff, untracked deliverables and changed failure identities. Before a storage transition, obtain approval, take a consistent restorable snapshot, replay twice on disposable copies, verify old reads and simulate interruption. On a regression first stop new writes or experiments. Revert only the affected change after preserving user edits and post-upgrade restrictions. A rollback that loses an active rule is unsafe: keep protected dispatch blocked until state reconciliation. Verify local stop behavior, an eligible control, restored preferences and historical reports before resuming.

**Decisions still needed at implementation boundaries:** B1 if no supported stop exists; C2 if SDK outputs require a different adapter; C4 for the authenticated principal and approved durable store; D3/F3/G3b for persistence transitions; F1/F5 for measured budgets and setting compatibility. Record the evidence and proposed change, then seek approval rather than silently changing scope.
