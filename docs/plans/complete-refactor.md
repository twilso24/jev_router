# Implementation plan: Jev refactor (five workstreams)

**Status:** T0–T5 DONE (per-checkpoint reviews accepted). T6–T11 remain unstarted. Core framework prerequisite landed: `api/message.py` forwards optional `message_id` into `user_message_ui` (commit `42768ad8` on `v3`, framework repo, not pushed). Governing spec: `docs/specs/complete-refactor-draft.md` (R1–R5). Scope excludes new custom observables, new retrieval infrastructure, and unrelated refactors. Apply test-first RED → implementation → GREEN on each remaining task.

## Discovery and design decisions (source evidence, not runtime proof)

- **Identity has two namespaces.** The only settings input labeled Jev model binds `config.jev_model` (`webui/config.html:40-45`). The before-call hook reads that effective setting with `jev-latest` fallback and passes it to both client and router (`extensions/python/chat_model_call_before/_10_jev_route.py:243-258,309-318`); `helpers/router.py:226-236` passes it to judgment; `helpers/jev.py:87-109,112-129` keys cached clients by key/model/timeout and sends the model to `system_one`. Provider/model in pool entries is a different identity (`helpers/signals.py:119-130`); the routed model is assigned only in the before-call hook (`extensions/python/chat_model_call_before/_10_jev_route.py:263-283`). **Proposed Model ID contract:** treat `jev_model` as the judge-model ID, saved in the framework's scoped plugin config; keep it distinct from routed provider/model/preset. Explicit nonempty string round-trips unchanged (no alias rewrite); omitted/empty uses `jev-latest` only as an *effective request fallback*, not a write-back. Config is per-project and per-agent as declared by `plugin.yaml:10-13`; exact framework merge/save behavior needs boundary tests. `helpers/jev.py:69-80` validates `api_key/model/timeout`, not the `jev_model` UI config directly; do not assume save validation or state-loss reproduction. The source fallback does not imply a persisted reset. An actual reported loss and the spec's literal `[complete the missing condition/requirement]` remain unresolved.
- **Built-in judgment keys, not user-defined schema:** `task_class`, `complexity`, `vision_needed`, `delegate_worthy` are always requested; `preset_fit` only for 2+ presets, `profile_match` when active profile supplied (`helpers/signals.py:23-31,46-106`). The first four are required by parser (`helpers/signals.py:143-162`); optional fields default to absent/neutral (`helpers/signals.py:163-194`). `helpers/jev.py:26-57,121-127` validates request shape and exact returned answer keys. Routing consumes task/complexity/vision and fit (`helpers/policy.py:148-233`); delegation consumes `delegate_worthy` (`helpers/gate.py:67-119`), while `profile_match` is recorded/displayed (`helpers/telemetry.py:83-125`, `helpers/webui_data.py:25-37`) rather than controlling profile selection. Preserve routing-required questions; optional question omission must not fabricate a zero-valued measurement.
- **Exactly three existing `obs_*` settings:** `obs_fallback_enabled`, `obs_session_enabled`, `obs_shadow_enabled` are boolean/default-true in existing settings tests (`tests/test_settings_ui.py:88-99`) and rendered in `webui/config.html:118-134`. They are *telemetry/presentation controls*, not Jev question switches. The hook forwards all three (`extensions/python/chat_model_call_before/_10_jev_route.py:237-258`). `obs_shadow` gates `shadow_target` *if supplied* to `record_decision` (`helpers/telemetry.py:83-124`), but the inspected router calls neither supply a target nor pass any `obs_*` argument to `_record_safe` (`helpers/router.py:218-245,292-324`). `obs_fallback` and `obs_session` are accepted by `helpers/router.py:55-70,104-106` but are not used to control the corresponding writes. This makes shadow collection apparently inert on the inspected route; verify any other producer before promising it works. APIs hide their respective views when off (`api/routing_fallback.py:13-22`, `api/routing_session.py:13-22`, `api/routing_shadow.py:13-22`); `report.py:163-182,229-255` still reads historical rows. `helpers/webui_data.py:250-304` computes session aggregates from decisions rather than storing a separate aggregate. **Proposed disable semantics:** false is a genuine boolean at effective-config boundary, never coerce via `or`; fallback false omits new `fallback_from_preset` attribution but retains real-call outcomes/breaker/tuning; shadow false omits new `shadow_target` only; session false hides session aggregate view, not primary decision records (no redundant collection to disable). Historical rows remain intact; explicitly label historical records where a view is enabled later. Missing keys keep existing true default for compatibility. Recommend removing/relabeling `obs_session_enabled` only in a separately approved UI/config compatibility slice because it does not control collection. No `obs_*` switch changes Jev judgments or routing authority.
- **Profile pipeline:** preselect maps task class to profiles and falls back to `agent0` (`helpers/preselect.py:16,60-88,107-125`); API/start-hook explicit selection wins (`extensions/python/_functions/initialize/initialize_agent/start/_10_jev_preselect.py:64-109`), UI hook swaps through `initialize_agent` (`extensions/python/user_message_ui/_10_jev_preselect.py:94-151`). Dynamic switch requires configured prerequisites and checks streak/cooldown (`helpers/dynamic_switch.py:37-52,92-134`); its UI hook checks manual lock, deduplicates per-context message digest, then persists successful switch (`extensions/python/user_message_ui/_20_jev_dynamic_switch.py:100-110,141-170,220-255`). `config.html:62-104` exposes delegation mode/auto-execution, preselect, dynamic switching, and fit switches; selection, recommendation, actual context mutation, and subordinate execution need distinct outcomes. No claim that all UI/API entry paths are working until tests.
- **Reasoning parity is partial:** Jev helper checks LiteLLM metadata but invokes reference `get_state` with a stub before its registry probe; any exception yields unsupported (`helpers/reasoning.py:28-71`). It reads only model-matched chat override and resolves override > band (`helpers/reasoning.py:74-110`); applies kwargs on routed result only (`helpers/reasoning.py:152-185`). Reference implementation represents available/effective/preset/source and can discover provider metadata (`/a0/usr/plugins/a0_reasoning_effort/helpers/reasoning_effort.py:226-277`); contrast state, capability provenance and user controls before claiming parity. Reject unknown vs explicitly unsupported conflation. No new competing override store; review reset contract with human before changing behavior.
- **Current Jev information path:** last human text + wrapper extraction excludes text of image/file parts but detects image presence (`helpers/messages.py:4-53,60-92`), routing uses only that text and image marker (`extensions/python/chat_model_call_before/_10_jev_route.py:194-197,242-251`), builds one-message state plus candidate metadata (`helpers/signals.py:109-134`), retries timeouts (`helpers/signals.py:199-252`), validates complete returned answer IDs (`helpers/jev.py:112-138`), and caches routed models by digest/pool/session excludes/profile (`extensions/python/chat_model_call_before/_10_jev_route.py:218-233,263-270`). That cache key visibly omits judge-model/config and policy revisions; a cache hit bypasses subsequent attribution/advice refresh. There is no external evidence retrieval in this inspected path; treat `available_models` as candidate metadata, not a retrieval system. Any optimization must benchmark quality and preserve explicit constraints/negation. **Source-level regression candidate, not yet reproduced:** `helpers/signals.py:150-156,165-186` reuses `choice` for the optional `preset_fit` answer before assigning `Signals.task_class`; T8/T9 must test that a valid fit cannot replace the task class, including when fit is malformed or omitted.

## Proposed lifecycle and observable contracts (subject to checkpoint review)

| Judge Model ID transition | Configured `jev_model` | Effective request ID | Evidence still required |
| --- | --- | --- | --- |
| Valid scoped save → refresh/reconnect/restart | Preserve literal ID in its project/agent scope | Saved ID | Framework save/merge/read and restart tests; no state-loss reproduction yet. |
| Empty/omitted legacy value | Preserve absence/blank unless user explicitly saves a different ID | `jev-latest` fallback | UI and hook behavior after reload; distinguish intent from resolved value. |
| Preset/profile switch or routed-model fallback | Do not mutate judge-model setting | Scoped configured ID, or fallback if absent | Test effective scope and captured SDK call separately; check cache invalidation. |
| Invalid save or failed persistence; stale concurrent response | Retain last accepted value; report failure/conflict | Last accepted resolved ID | Framework adapter and multi-tab tests; any framework-owner change needs permission. |

| Existing setting / layer | Source consumer | Proposed false behavior; missing-key policy |
| --- | --- | --- |
| `obs_fallback_enabled` (bool, default true) / call attribution | Hook forwards flag (`extensions/python/chat_model_call_before/_10_jev_route.py:237-259`); `helpers/call_tracker.py:22-79` writes fallback attribution; `api/routing_fallback.py:13-22` gates view. | Suppress new `fallback_from_preset` only, not real-call records, breaker, or historical rows. Missing key retains true. Current forwarding alone does **not** prove write suppression. |
| `obs_session_enabled` (bool, default true) / derived view | `helpers/webui_data.py:250-304` derives aggregates from primary decisions; `api/routing_session.py:13-22` gates view. | Hide aggregate view without deleting decisions. Missing key retains true. Collection label is misleading; consider removal only with explicit UI/config compatibility approval. |
| `obs_shadow_enabled` (bool, default true) / comparison metadata | `helpers/telemetry.py:83-125` gates a supplied `shadow_target`; `api/routing_shadow.py:13-22` gates view. The inspected route does not supply independent prediction (`helpers/router.py:55-70,218-245,292-324`). | Suppress new comparison metadata if any meaningful producer exists; otherwise expose unavailable and propose deprecation/relabeling, not fabricated predictions. Missing key retains true; retain historical rows. |

All three are existing built-in reporting controls, not user-definable Jev questions. For the questions `task_class`, `complexity`, `vision_needed`, `delegate_worthy`, `preset_fit`, and `profile_match`, retain the conditional inclusion and missing-answer rules in `helpers/signals.py:46-106,143-194`; do not introduce per-question toggles without a separate approved requirement. Config is scoped by `plugin.yaml:10-13`; validate actual merge precedence before asserting when toggles take effect. No schema/retention or public-response shape is approved yet.

## Contract matrix and dependency order

Dependency graph: baseline/identity contract (T0–T1) → reasoning identity/capabilities (T2–T3) and profile decision events (T4–T5) → observability semantics (T6–T7) → input/response evaluation and cache correctness (T8–T10) → review/release gate (T11). Workstreams retain spec order at approval, but model identity foundation precedes reasoning implementation. No shared schema migration until separately approved. Each checkpoint requires targeted tests before next phase. Do not parallelize slices editing the same hook or telemetry schema.

### T0 — Baseline and parity matrix (no production change)
**Status:** DONE 2026-11-30. Residual baseline: 3 failed / 532 passed (2 genuine `helpers/signals.py` defects, 1 live-data mismatch). `helpers/reasoning.py` is **unwired** in the live path. See *T0 results* below.
**Dependencies:** none. **Files:** `docs/plans/complete-refactor.md` plus isolated sandbox artifacts (outside repo). **Acceptance:** capture current source fingerprint/dirty list without copying secrets; identify reasoning capability/status/source, override/default/reset and transport matrix; inventory mirrored `plugin/` files as *noncanonical* against root before edits; record test baselines/failures separately. **Verify:** isolated existing-suite baseline below (chroot fallback because the sandbox is broken), with exact command/exit and per-failure attribution, not presumed green. **Scope:** S.

### T1 — Judge Model ID contract and reported state-loss reproducer
**Status:** DONE 2026-11-30 (code) — R3.1–R3.5 exercised in the chroot; R3.6 still open pending the clause below. Defect found and fixed. See *T1 results*.
**Dependencies:** T0. **Files:** `tests/test_jev.py`, `tests/test_settings_ui.py`, `helpers/jev.py`, `webui/config.html` (max 4). **Acceptance:** prove or falsify a concrete `jev_model` persistence failure across scoped save/read/reload using framework-adapter fixtures; preserve valid literal ID, never persist fallback as intent, reject invalid save without replacing prior state; API response, UI value, effective model and captured SDK model distinguish configured/resolved/actual. If a framework setting owner must change, STOP and re-scope with permission. **Verify:** failing focused reproduction first, then targeted tests and sandboxed UI fixture; test project/agent scope, blank and invalid types, and two-tab stale response. **Scope:** M. **Gate:** missing clause in spec blocks complete R3 sign-off; no speculative fix.

#### T1 results (2026-11-30)

Genuine defect found, so a fix was warranted rather than a falsification report. Two owners disagreed about a blank model: `helpers/jev.py:74-76` raised `ValueError: Set a nonempty model name…` while the live hook treated blank as `jev-latest` (`extensions/python/chat_model_call_before/_10_jev_route.py:310`). Nothing asserted persistence; `tests/test_settings_ui.py` only checked key presence, which passes while a value is lost.

RED (`/tmp/jev-router-t0-chroot/t1-red.log`), before any production edit — 8 failed, 27 passed:

```
E  AttributeError: module 'helpers.jev' has no attribute 'resolve_model'      (x8)
E  ValueError: Set a nonempty model name in TypeSafe AI settings.
FAILED tests/test_jev.py::test_resolve_model_preserves_valid_literal
FAILED tests/test_jev.py::test_resolve_model_blank_or_missing_uses_fallback
FAILED tests/test_jev.py::test_config_accepts_blank_model_via_fallback
FAILED tests/test_jev.py::test_invalid_model_rejects_without_mutating_last_accepted_state
FAILED tests/test_jev.py::test_client_capture_uses_resolved_id_not_raw_config_value   (+3 resolve_model)
```

UI RED (`t1-ui-red2.log`) — 2 failed, description named no fallback and never separated intent from effective:

```
E  AssertionError: field must state that blank is the fallback
E  AssertionError: the bound value is configured intent, never the resolved fallback
```

GREEN: `t1-jev-full.log` 36 passed; `t1-ui-green2.log` 16 passed; both files `t1-both-final.log` 54 passed; full suite `t1-full-final.log` 3 failed / 546 passed, exactly the pre-existing T0 trio (2 signals, 1 live preset count) with +14 passing over the 532 baseline.

Files changed: `helpers/jev.py` +84/−7 (230 lines), `tests/test_jev.py` +143/−39 (327 lines), `tests/test_settings_ui.py` +22/−0 (121 lines), `webui/config.html` +1/−1 (141 lines). Added `DEFAULT_MODEL`, `resolve_model()`, `captured_model()`, `_capture()` and a bounded `_CAPTURED_CLIENT_MODEL` registry; `validate_config()` now accepts blank/omitted and rejects non-string types; `get_client()` resolves before caching and stamps the resolved ID; the field description documents blank-is-effective-not-saved; one superseded expectation was renamed to `test_config_blank_model_resolves_to_fallback`.

Scope note: `plugin/webui/config.html` also needed a resync (5th path) because `tests/test_panel_consistency.py:39-41` hashes that mirror; two regressions were caught and fixed before GREEN (mirror drift, and an attribute-less `typesafe_sdk` stand-in that made the capture `AttributeError` only in full runs).

R3.6 remains **open**. Proposed clause wording for approval:

> **R3.6:** A blank or omitted judge Model ID is valid configuration that resolves to the documented default at read time only; the resolved default is never written back as configured intent. A configured ID is used verbatim apart from surrounding-space trimming. A rejected save (wrong type, or a failed write) leaves the previously accepted value intact and reports the failure. The check must hold independently for project scope and agent scope.

### T2 — Reasoning capability/precedence core — DONE (accepted helper `40c9e9f2…`, reviewer-approved)
**Dependencies:** T1 and approved parity/reset matrix. **Files:** `tests/test_reasoning_effort.py`, `helpers/reasoning.py`, `tests/test_reasoning_effort_wiring.py` (3). **Acceptance:** actual routed provider/model capability is tri-state supported/unsupported/unknown with provenance; compatible effort only, preserve unrelated kwargs; precedence proposed chat/model override > explicit preset > enabled band > provider default, with reset result agreed before BUILD. Reference-plugin absence/failure does not masquerade as confirmed unsupported or emit unvalidated effort. **Verify:** RED/GREEN matrix fixtures for metadata/probe errors, custom values, stale model, reset, chat isolation, provider-specific path. **Scope:** M. **Status:** helper-only slice accepted after reviewer REQUEST CHANGES on the `a8e930c4…` snapshot (rejected/absent selection left existing `reasoning_effort` in kwargs) resolved in final helper.

### T3 — Outgoing request and routed/fallback effort integration — DONE (Checkpoint A accepted)
**Dependencies:** T2. **Files:** `tests/test_route_wiring.py`, `tests/test_reasoning_effort_wiring.py`, `extensions/python/chat_model_call_before/_10_jev_route.py`, `helpers/reasoning.py` (4). **Acceptance:** captured outgoing Chat/Responses parameters match routed or retained actual model and source on fresh/cache/fallback; no override crosses model/chat; next-turn settings changes do not mutate an in-flight request; capture emitted parameters without claiming upstream honored them. **Verify:** failing integration tests then targeted transport fixtures under framework-compatible global runtime only for exact framework API checks; normal tests sandboxed. **Scope:** M. **Status:** Checkpoint A accepted. Three review blockers resolved with RED/GREEN evidence: fast-path cache identity (router returns `entry=decision.entry`; hook caches `_actual_entry`), bounded read-only provider-catalog peek preserving unknown preset effort, and validated winning selection attribution (preset vs cleared vs retained/unchanged). Hashes verified against tested chroot copies.

### T4 — Profile decision outcome contract — DONE (helper-only, reviewer-approved)
**Dependencies:** T0. **Files:** `tests/test_preselect.py`, `tests/test_dynamic_switch.py`, `helpers/preselect.py`, `helpers/dynamic_switch.py` (4). **Acceptance:** flags (delegation mode/auto-execute, chat preselect, dynamic enabled/threshold/consecutive/cooldown, fit) have explicit defaults, prerequisites, scope, reason codes, and no-op/error outcomes; suggestions do not claim application or subordinate execution; manual selection wins. **Verify:** RED/GREEN disabled, prerequisites, confidence, timeout, manual-lock, duplicate and cross-chat fixtures. **Scope:** M. **Status:** submitted for independent read-only review; APPROVE (no Critical/Important findings), hashes matched. Preselect 34 + dynamic 30 = 64 targeted passed; root 655 passed with only the three established baseline failures. Decision records are additive (`PreselectOutcome`/`DynamicSwitchOutcome`); `applied`/`switched`/`executed` deliberately reserved for T5.

### T5 — Profile application and inspectable decisions — DONE (Chk B-passed; core prerequisite landed)
**Dependencies:** T4. **Files:** `tests/test_preselect_ui.py`, `tests/test_dynamic_switch_ext.py`, `extensions/python/user_message_ui/_10_jev_preselect.py`, `extensions/python/user_message_ui/_20_jev_dynamic_switch.py` (4). **Acceptance:** observed selected/retained/switched/failed outcome reflects context after application, with stable ID, previous/current profile, effective flags, confidence or unknown, and reason; no same transition twice. API start-hook coverage requires a *separate* at-most-3-file follow-up (`tests/test_preselect_ext.py`, start hook, shared helper) if change needed. Add read-only authenticated panel/API presentation only as a later small slice after agreeing contract, never imply actions ran from a badge. **Verify:** hook regression suites and state assertion, then browser/API check only when authorized. **Scope:** M. **Status:** done. TDD RED→GREEN; focused suites 107 passed; root 670 passed with only three established baseline failures. Per-chat gate regression found and fixed during T5 (`routing_allowed_agent` gate now used for flag metadata and disabled-gate branch). Both hooks emit one inspectable `profile_decision` debug event at the real application boundary (`_dbg`, accepted plugin hook-trace mechanism), with stable decision ID, delivery identity source, deduplication scope, outcome (applied/retained/failed/no-op), prior/current/effective profile, confidence/reason, flags/prerequisites; `switched` only after verified assignment/persist. `message_id` from the committed framework change is used as delivery identity when present; absent-ID callers keep legacy best-effort context+text fallback. Residual gaps: no live runtime deployment/restart; no WebUI/browser e2e; API start-hook coverage deferred to separate follow-up.

### T6 — Observability false/true write semantics
**Dependencies:** T0. **Files:** `tests/test_observability.py`, `helpers/router.py`, `helpers/telemetry.py`, `helpers/call_tracker.py`, `extensions/python/chat_model_call_before/_10_jev_route.py` (5). **Acceptance:** boolean-only effective switches; fallback false suppresses new attribution without suppressing calls/breaker; shadow false suppresses comparison metadata only if an independent prediction exists, otherwise reports unavailable; session false affects view only and preserves decisions. Historical rows remain intact and failures stay diagnosable. Trace both routing decision and real-call callback boundaries; if a meaningful independent shadow prediction is unavailable, do not invent one—seek approval to deprecate/relabel the inert control in a later slice. **Verify:** RED/GREEN field-level writes on fresh/legacy DB and idempotent instrumentation; no migration by default. **Scope:** M.

### T7 — Reporting contract and config explanation
**Dependencies:** T6. **Files:** `tests/test_settings_ui.py`, `tests/test_webui_data.py`, `webui/config.html`, `helpers/webui_data.py`, `api/routing_session.py` (5). **Acceptance:** setting labels distinguish collection from derived views; API reports disabled/unavailable/empty separately, preserves auth/CSRF and old configs; shadow/fallback API counterparts handled in separately scoped 3-file slice if needed. Recommend keeping `obs_session_enabled` as a backward-compatible visibility flag, or seek explicit approval before removing key/UI. **Verify:** RED/GREEN UI bindings and APIs on disabled/historical data; manual browser verification in later authorized stage. **Scope:** M. **Checkpoint C:** report semantics reviewed.

### T8 — Labeled corpus and baseline Jev signal measures
**Dependencies:** T0, T6. **Files:** `tests/test_signals.py`, `tests/test_messages.py`, `tests/test_jev.py` (3; fixtures adjacent only if replacing one test path). **Acceptance:** labeled fixtures for short/long/wrapped/negated/attachment/conflicting-evidence inputs; baseline correctness, serialized request bytes, duplicate-field ratio, call count and latency on deterministic stubs; explicit thresholds set before an optimization is accepted. No raw secrets/prompts persisted to logs. **Verify:** frozen fixture expectations independent of implementation; run baseline in sandbox and archive aggregate metrics. **Scope:** M.

### T9 — Minimal request and strict answer path
**Dependencies:** T8, built-in question contract. **Files:** `tests/test_signals.py`, `tests/test_jev.py`, `helpers/signals.py`, `helpers/jev.py` (4). **Acceptance:** retain intent/negation/constraints and attachment presence, avoid redundant candidate metadata only if quality floor holds; request only supported built-in questions; missing required answers fail closed, missing optional answers remain absent, out-of-range/non-finite values invalid. Never add arbitrary custom observables. **Verify:** RED/GREEN corpus comparisons, malformed/timeout/retry tests and no-regression checks; no unverifiable claim of retrieval improvement. **Scope:** M.

### T10 — Cache freshness and diagnostics
**Dependencies:** T1, T7, T9. **Files:** `tests/test_route_wiring.py`, `tests/test_jev.py`, `extensions/python/chat_model_call_before/_10_jev_route.py`, `helpers/jev.py` (4). **Acceptance:** effective judge ID, relevant effective config/policy, candidate pool, profile, input and observable-set revision invalidate cached decisions; failures do not cache, reuse does not skip required per-call instrumentation; redacted reason/metrics expose hit/miss/retry without raw prompts/keys. **Verify:** RED/GREEN invalidation cases and repeated-request benchmark against T8, fallback recovery and concurrent chats. **Scope:** M. **Checkpoint D:** quality, cost and latency thresholds compared to baseline; review regressions before T11.

### T11 — Cross-workstream review and proposed release
**Dependencies:** T3, T5, T7, T10; R3 missing clause and thresholds resolved. **Files:** `docs/plans/complete-refactor.md`, `docs/specs/complete-refactor-draft.md` (2; implementation docs separately as needed). **Acceptance:** map R1–R5 to test evidence/exclusions, verify security, performance, migration and rollback with reviewer/test engineer; no acceptance claim for blocked criteria. **Verify:** sandbox full suite, integration/browser tests after authorization, source/deployed diff and staged smoke plan. **Scope:** S.

## T0 results — executed isolated baseline (2026-11-30)

Sandbox feature is broken (`OSError: [Errno 95] Cannot grant sandbox binding access`), so the baseline ran in a **host-side chroot under `/tmp/jev-router-t0-chroot`** (outside the repo). Nothing was written into the checkout; `git status --porcelain` stayed at 119 entries. Copied `config.json` carried no API key value (`jev_api_key` length 0); live `presets.yaml` was copied because two tests read it; `.a0proj/secrets.env`, telemetry DB and logs were not copied.

Harness recipe (reproducible, `run-baseline.sh` stored in the chroot root):

```sh
R=/tmp/jev-router-t0-chroot; mkdir -p $R/rootfs/tmp; chmod 1777 $R/rootfs/tmp
LD_LIBRARY_PATH=/usr/local/lib JEV_ROUTER_DEBUG_LOG=/tmp/jev_test_debug.log \
  chroot $R/rootfs /bin/sh -c 'cd /workspace/jev_router && exec /usr/local/bin/python3.12 -m pytest -q -p no:cacheprovider <targets>'
```

Required harness fixes, each proved by re-run: `/usr/local/bin/python` resolves to 3.13 without 3.12 shared libs, so call `python3.12` with `LD_LIBRARY_PATH=/usr/local/lib`; `/dev/{null,urandom,zero}` were missing (git and tempfile failures); chroot `/tmp` had to exist and be 1777; the copied tree lacked `hooks.py`, `plugin/` and live `presets.yaml` (test-only failures). `/proc` could not be bind-mounted in this container (permission denied) and is not required by these suites.

Outcomes, in order (each log kept in the chroot root):

| Run | Command target | Result |
| --- | --- | --- |
| `full-baseline-t0.log` | `tests` | 46 failed, 485 passed, 4 errors — pre-fix harness (no `/dev` nodes, no `hooks.py`, no `presets.yaml`, no `plugin/`) |
| `full-baseline-t0b.log` | `tests` | 13 failed, 518 passed, 4 errors — after `/dev` + `python3.12` fixes |
| `full-baseline-t0c.log` | `tests` | **3 failed, 532 passed, 0 errors** — after restoring `hooks.py`, `plugin/`, `presets.yaml` |
| `focused-baseline-t0b.log` | 13 workstream suites | 2 failed, 210 passed |
| `pure-baseline-t0.log` | `tests/test_signals.py` alone | 2 failed, 98 passed |

Residual failures, attributed:

1. `tests/test_signals.py::test_parse_reads_valid_fit_and_profile` and `::test_parse_rejects_fit_outside_options` — **genuine source defect**, not harness. `helpers/signals.py:169` reassigns the shared `choice` variable from the optional `preset_fit` answer, so `Signals(task_class=choice)` at `:186` yields `'Default'`/`'Ghost'` instead of `'coding'`. Reproduced in a pristine single-file run and reachable without any chroot-specific state. This is the T8/T9 regression candidate.
2. `tests/test_pool.py::test_loads_real_presets_chat_role` — **live-data mismatch**, not code: the test requires ≥5 presets in live `presets.yaml` and the user's file currently defines 4 (`Default`, `Efficiency_2`, `Power_2`, `Uncensored`).

No TypeSafe live call was made; no key value was read into output. Framework Python (`/usr/local/bin/python`) was used only for exact source probes, not as proof of deployed behavior.

### T0 reasoning matrix (source facts)

| Aspect | jev_router today | Reference `a0_reasoning_effort` 0.4.3 |
| --- | --- | --- |
| Wiring | `helpers/reasoning.py` has **zero non-test callers**; `grep -c reasoning` on the hook returns 0 in both the project and the deployed `/a0/usr/plugins/jev_router` copy. `apply_for_route()` is exercised only by `tests/test_reasoning_effort_wiring.py`. Effort is therefore **dead code in the live path**. | Active: `extensions/python/_functions/agent/Agent/get_chat_model/end/_50_reasoning_effort.py` writes `model.kwargs` right after model creation; plus `connector_controls/_50_reasoning_effort.py`, `commands/effort.py`, `api/reasoning_effort.py`. |
| Hook position | None; closest hook is `chat_model_call_before` (`_10_jev_route.py:174`) which runs before a governed post-creation step for the routed model. | `get_chat_model/end` — after the model exists, so `model.kwargs` is mutable there. |
| Capability | `supports_reasoning()` returns a bare `bool`; absent plugin, stub failure, or registry exception all collapse to `False` (`helpers/reasoning.py:28-71`), so unknown is indistinguishable from confirmed unsupported. | Tri-state `support` (`supported`/`unknown`/`unsupported`) with `option_source` provenance (`litellm`/`compatibility`/`provider`/`none`). |
| Override source | Reads shared context key `a0_reasoning_effort_override`, model-matched (`helpers/reasoning.py:74-92`); never writes. | Owns the key; `get_state()` reports `selected`; `get_override()` = `get_state()['selected']`. |
| Default / reset | No default or reset concept; band map only (`light/medium/heavy` → `low/medium/high`). | Explicit `default` argument and empty-value reset: `context.set_data(CONTEXT_KEY, {"model":…, "effort":…} if effort else None)`. |
| User surface | None (no CLI command, connector control, or API in this plugin). | `/effort [<level>|default|custom <value>]`, connector control `a0_reasoning_effort`, `api/reasoning_effort.py` get/set with 400/404/409 guards. |
| Transport coverage | None emitted at all today. | Mutates `model.kwargs` pre-call, so Chat and Responses inherit it; no per-transport branching. |
| Model-key staleness | Model-matched compare only. | Same idea plus 409 `model_key` conflict guard from the UI. |

Consequence for T2/T3: parity is not a refinement of a working path but **wiring a dead helper into the routed-model path**, which also needs a post-creation-style hook (or equivalent) so kwargs exist. The band map, GLM-5.3 `extra_body` ladder, and override read are reusable; capability provenance, default/reset, and a user surface are missing.

### T0 mirror inventory (noncanonical `plugin/`)

`plugin/` mirrors root but is stale: 52 same, **22 different**, **10 root-only**, 0 plugin-only. Divergent files include `helpers/{call_tracker,gate,jev,preselect,router,signals,telemetry}.py`, the `_10_jev_route.py` hook, two `user_message_ui` hooks, and many `tests/*`. Root-only includes `helpers/reasoning.py`, `helpers/local_model_tracker.py`, `api/routing_kill.py`, `tests/test_{reasoning_effort,reasoning_effort_wiring,hooks,debug_log_isolation,routing_kill_api}.py`, plus two WebUI assets. **Rule confirmed for BUILD:** edit root only; `tests/test_panel_consistency.py::test_canonical_panel_copies_are_byte_identical` only enforces the two `webui/*.html` panel files, so treat the rest of `plugin/` as a snapshot, not a second source.

## Baseline execution/isolation (procedure, as now executed)

1. *Executed deviations:* the default sandbox is broken, so a chroot replaced it; the project copy carried `config.json` but its `jev_api_key` value was empty (`length 0`), so no key material entered the chroot. No dependency was installed — `pytest 9.2.0`, `pyyaml 6.0.3` and `pytest_asyncio` were already present in the copied framework site-packages at `python3.12.16`. `/opt/venv-a0` **does not exist in this container** (`ls -d` fails) although the project instruction names it, confirming `/usr/local/bin/python3.12` (pytest 9.2.0, pyyaml 6.0.3) as the runtime. The default sandbox was re-probed after the baseline and still fails with the same binding error, so the chroot remains the baseline path until it is fixed. `tests/conftest.py` already redirects `JEV_ROUTER_DEBUG_LOG`; telemetry DB use is per-test `tmp_path` (e.g. `tests/test_route_wiring.py:95`).
2. *Executed:* the 13-file focused list and full `tests` both ran; exact commands, counts and escalation path are in *T0 results*. Framework `/usr/local/bin/python` was used only for source probes.
3. *Standing rule for BUILD:* add the failing test first, watch it fail in the chroot runner, implement, rerun the same test plus neighbors, then the focused list. Compare payload/context state independently of UI claims; never weaken preexisting expectations.

### T0 artifacts (outside the repo, all under `/tmp/jev-router-t0-chroot`)

| Artifact | Content |
| --- | --- |
| `git-status.txt` (3682 B) | Dirty checkout snapshot, 119 entries |
| `source-sha256.txt` (8090 B) | Per-file SHA-256 of copied source, `config.json` excluded |
| `mirror-inventory.txt` (2897 B) | Root vs `plugin/` divergence (52 same / 22 different / 10 root-only) |
| `{pure,focused,full}-baseline-t0*.log` | Raw pytest output for each stage |
| `run-baseline.sh` | Reproducible host-side runner |
| `project/`, `rootfs/workspace/jev_router/` | Pre-copy staging and the chroot working tree |

### What T1 needs from T0

1. Write the RED reproducer against the chroot runner before touching `helpers/jev.py` or `webui/config.html`; the baseline is stable at 3 failed / 532 passed, so any new failure is attributable.
2. Build framework-adapter fixtures for the scoped save/read/reload path, since nothing in the suite currently asserts `jev_model` persistence. `tests/test_settings_ui.py` only checks key presence in `config.json` and HTML bindings — it can pass while a value is lost.
3. Note that the project `config.json` carries no key value, so copying it is already secret-safe for further fixtures.
4. Still blocked for full R3 sign-off: the missing clause and a concrete state-loss reproduction (review gate 1). T1 may characterize reported behavior meanwhile.
5. The two `test_signals.py` failures and the ≥5-preset mismatch are pre-existing; do not fix them inside T1 unless a chosen file overlaps.

## Release and rollback proposal (not authorization)

After human approval and all checkpoints: stage tested canonical source → compare with deployed `/a0/usr/plugins/jev_router` before synchronizing, preserving live `config.json` and `routing-policy.yaml`; back up deployed code and any SQLite DB before a separately approved schema change. Prefer additive compatibility with old configs and historic records. Enable/smoke with controlled chats: preselect/manual override, routed/cache/fallback, effort emitted, three obs toggles, no raw-secret exposure. If helper modules change, schedule a framework restart (extensions alone hot-load, helpers do not), only with explicit authorization and maintenance window. Roll back code from verified snapshot plus compatible config; for additive DB changes retain old columns or supply tested rollback migration, never overwrite live runtime files. No deploy/restart/install/commit/push under current instruction.

## Review gates / genuine open decisions

1. **Required from user:** What is the missing phrase after the Model ID requirement's “or”, and a concrete state-loss reproduction (where, sequence, expected/actual)? Until supplied, T1 can characterize existing behavior but R3.6 cannot be signed off.
2. **Required at checkpoint:** approve reasoning core parity/explicit exclusions and reset precedence when automatic band policy is on; no silent reset-to-band change. Decide whether reference UI/connector/`/effort` must reflect routed model or are intentionally excluded.
3. **Required before T8/T9 acceptance:** approve labeled corpus/quality floor and allowed regression plus request-size/redundancy/p95 budget; without actual baseline, no invented numerical threshold. If no retrieval component exists, mark R5.3 not applicable by explicit review.
4. **Approval for side effects:** any persistent DB migration, public API/panel semantic change, framework-owned setting modification, dependency installation, deployment/restart/commit remains separately gated. Three observability disable semantics above are proposed for review, not silently activated.

**Human checkpoint:** Please review this concrete plan and the three product decisions above. Approval of the spec for planning does not itself approve BUILD. T0 test results are recorded above from the isolated chroot only; no live-runtime or deployed behavior is asserted, and no production code has changed.
