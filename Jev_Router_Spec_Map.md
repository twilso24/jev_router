# Jev Router — proposed specs and task breakdown

**Status:** Seven proposed specs, 39 candidate tasks (5 + 5 + 7 + 4 + 4 + 7 + 7). For review only; no implementation or scheduling authorized.
**Source:** [v0.8.1 code review](Jev_Router_Code_Review_v0.8.1.md) — 41 numbered findings. Numbers in the Review column refer to that document. A finding may require more than one task.

## Start here

**Goal:** A user can express a routing preference in their own words, know whether it was honored, and rely on the same restrictions during retries and provider failures. Reduce the time to dispatch without weakening those guarantees.

**Assumptions:** Preserve the existing plugin, presets, rate limits, reasoning overrides, global and per-chat controls. Keep preferences scoped to one chat by default. The judge interprets language; application code validates targets and enforces restrictions. Do not treat every review recommendation as an approved behavior change.

**Recommended structure:** Seven independently reviewable specs, each with one behavioral contract. One large rewrite would couple policy decisions to performance work. A fixes-only release is faster, but would leave the original chat-preference request unresolved. The first milestone below isolates the regressions so they do not have to wait for the larger design.

**First milestone:** A1–A3 plus G1 account for the five earlier test failures. A4–A5 cover input errors not proven by those failures. Start B1 early to establish whether Agent Zero can actually prevent an ineligible dispatch. Capture F1 before any changes so the performance comparison is meaningful.

**Decision 1 — Approved: Option A, strict enforcement (B1–B3, C5, C7).** If no model meets all active mandatory restrictions, stop the request before inference and explain which restriction could not be met. Do not offer a one-time exception, silently relax a rule, or automatically retry the blocked request. Keep the restriction in force for its original scope and duration. The user may change or cancel their own rule. Chat instructions cannot override administrator rules or provider health blocks. Soft preferences may fall back only to an otherwise eligible model.

**Acceptance check:** With “only free models” active and only paid or unverified-price models available, assert zero chat-model calls on normal, cached, retry and framework-fallback paths. Show the reason without calling a model to generate it. A subsequent request remains subject to the rule. As a control, “prefer free models” may select an eligible paid model with disclosure.

**Decision 2 — Approved: Option C, context-aware scope and persistence (C1, C3–C5, B3).** Infer where a preference applies from the user's intent and trusted context: one request, an identifiable task, the current conversation, a project, or all of that user's conversations. If scope is unspecified, use the configurable default, initially the current conversation. Scope and duration are independent: an expiry does not imply global scope. Ask for confirmation before creating an ambiguous global or indefinite rule. If the intended task or project cannot be identified, ask rather than broadening the rule. Do not apply or save an unconfirmed change.

**Acceptance check:** A request-only choice ends with that request. A conversation rule survives reopening that chat without affecting a sibling chat. A project rule follows the user into another chat in the same project, not into a different project. A global rule follows the same user across projects, never another user. Restore active rules after restart with their original expiry; expired, canceled or superseded rules stay inactive. Recheck applicable rules on cache hits and preserve Decision 1 across scopes.

**Decision 3 — Approved: Option C, hybrid temporal interpretation (C1, C3–C5, B3).** Jev identifies the intended time constraint. Deterministic code validates and resolves it using a trusted clock, the applicable timezone and calendar rules. Honor explicit dates, times and durations. For contextual periods, use the user's definitions where available and reliable context otherwise. Do not assign arbitrary durations to phrases such as “today,” “tonight” or “a little while.” If plausible interpretations would materially change routing, ask a focused question before applying or saving the change. Keep existing restrictions in force while awaiting clarification.

**Acceptance check:** Support absolute deadlines, elapsed durations, recurring local windows, conditions with verifiable boundaries and explicit “until revoked” rules within the approved scope. At 23:45 local, “today” expires at midnight; “for 30 minutes” expires at 00:15. A recurring work-hours rule follows the user's defined local hours across daylight-saving changes and restarts. With no reliable definition of an ambiguous period, ask rather than invent one. Re-evaluate active windows before dispatch, including cache hits, without asking Jev to reinterpret the rule each time.

**Decision 4 — Approved: Option C, hierarchical conflict resolution (B2–B3, C4–C5).** First enforce administrator policy, provider health and technical eligibility, then all applicable mandatory user restrictions together. Neither specificity nor recency can relax a restriction. Only an explicit, unambiguous change by the user can revoke or replace their own rule before it expires. If mandatory rules leave no eligible model, stop and explain the conflict per Decision 1. Ask for clarification when the intended change is unclear; do not guess or alter stored rules.

Combine compatible preferences. For conflicting soft preferences, rank **request → task → conversation → project → global → default routing policy and automatic tuning**. Use the newest instruction only to break a conflict at equal specificity. If a genuine contradiction remains, ask which preference should apply. A narrower preference does not erase a broader one; the broader rule resumes automatically when the narrower one ends, provided it is still active.

**Acceptance check:** An older project preference outranks a newer conflicting global preference. The newer of two conflicting project preferences wins within the same project. A one-request preference temporarily takes priority; on the next request, the project preference resumes even on a cache hit. Compatible preferences still apply. A request to prefer an excluded provider never lifts its exclusion. Contradictory mandatory rules result in zero chat-model calls; ambiguous revocation leaves both rules intact.

**Decision 5 — Approved: Option C, configurable cost intelligence (C6–C7, B3).** Interpret the user's financial intent separately from billing facts. Use structured model, provider and account-plan data from provider information, framework metadata or explicit user configuration. Track source and freshness, rates, coverage, quota and overage terms where relevant. Distinguish genuinely free, subscription-covered, metered, prepaid, allowance-backed and unknown usage. Local execution is independent of billing. Never infer cost from names, examples or locality alone.

**Acceptance check:** A verified subscription-covered request can satisfy “no additional charges” without qualifying as “genuinely free.” Prepaid use consumes credit and must not qualify as free. A limited allowance qualifies for no additional charges only when coverage for the request is verified and paid overage is prevented. Recheck before dispatch, including retries and cached routes. Test exhausted quota, stale or conflicting evidence, and the same model on different plans. If compliance cannot be verified, exclude that candidate under a mandatory rule; if none remain, apply Decision 1. Rank soft cost preferences only among eligible candidates. No new external pricing service is authorized by this decision.

**Decision 6 — Approved: Option C, hybrid dynamic profile selection (D1–D3, F6).** Discover installed profiles and filter them by availability and administrative permissions before matching the work to their descriptions and declared capabilities. Task labels describe work; they do not dictate profile IDs. Respect manual selections, explicit user preferences and optional configuration overrides within the permitted set. Keep a capable current profile unless there is a clear reason to switch. For automatic selection with no suitable specialist, use the configured, permitted default. Reuse compatible model-routing judgments without trusting stale profile choices.

**Acceptance check:** Add a permitted specialist with a new name and relevant capabilities; it becomes selectable without a source edit. Change its description, remove it or revoke permission and verify that stale judgments cannot select it. Verify that manual selection survives a competing recommendation, automatic selection does not create a manual lock, and a suitable current profile remains stable across equivalent follow-ups. Verify the configured fallback and count judgment calls for compatible inputs.

**Decision 7 — Approved: Option B, independent profile switching and delegation (D2–D3).** Give users separate controls for automatic main-profile switching and subordinate delegation. Enabling either must not enable the other. Switching still respects manual profile locks, permissions and existing stability checks. On upgrade, initialize the independent switching setting once from the previous effective behavior: on only if switching was enabled and delegation was automatic. Preserve delegation mode. Never recompute the switching setting from delegation mode after migration.

**Acceptance check:** With switching enabled and delegation advisory, a qualifying profile change can occur without starting a subordinate. With switching disabled and delegation automatic, delegation remains available without changing the main profile. A manual profile stays locked in every combination. Verify all four legacy settings combinations, including switching previously enabled but suppressed by advisory mode. Confirm that saving, restarting or repeating the upgrade preserves subsequent independent user choices and that the UI reflects actual behavior.

**Decision 8 — Approved: Option C, intelligent automatic preset wiring (B5, C6, F2).** Evaluate newly discovered or materially changed presets using their descriptions, verified capabilities, available pricing and relevant performance evidence. Assign each preset to the appropriate Light, Medium and/or Heavy bands, not automatically to every band. Do not invent missing capabilities or prices. Preserve pinned bands, manual assignments, exclusions and intentional omissions. Distinguish automatic placements from user choices so later evaluations respect overrides. Reconcile deleted presets without rewriting pins: remove obsolete automatic placements, flag stale manual references and never route to a missing preset.

**Acceptance check:** Verify single-band and multi-band assignments, sparse metadata, a manual removal followed by a metadata update, and deletion from both pinned and unpinned bands. Repeating maintenance with unchanged inputs produces no new assessment or policy write. A relevant change triggers reassessment of affected presets outside the inference path. Repeated model calls do not run assignment logic. Band membership never bypasses live eligibility or financial restrictions.

**Decision 9 — Approved: Option C, complete optional shadow routing (G3a–G3c).** Disabled by default. On a configurable sample of requests, evaluate a named alternative policy against the same eligible candidates and constraints as the active policy. Reuse compatible classification results. Compare decisions without executing another chat-model request. Enabling shadow mode does not authorize paid classification calls. Without separate authorization, skip comparisons requiring such calls. Shadow results must never change active selection, tuning, provider health or routing policy, or automatically promote an experiment.

**Acceptance check:** The primary route never waits for shadow work. A bounded background queue drops excess samples rather than blocking. Compare dispatch timings with F1 and verify identical primary choices and provider call counts with shadow mode off, on, saturated and failing. Report policy versions, comparable pairs, disagreements, skipped samples and errors separately. Disagreement rate is disagreements divided by valid pairs, not all requests. Display no data for zero pairs. Label predictions separately from measured outcomes; disagreement alone does not show which policy was better.

## How to read this map

Tasks are candidates for one focused session, not assignments. **S** = one or two likely files; **M** = three to five, including tests. Split larger changes before implementation. Dependencies indicate required outputs, not approval to begin. The last column is the observable check for completion. Each spec's file list identifies likely owners and focused tests. New tests may be added alongside them.

Run checks from the project root. The original review recorded **729 passed, 5 failed**; that is historical evidence, not a current test run. Compare failure identities, not just totals.

```bash
cd /a0/usr/projects/jev_router
PYTHONDONTWRITEBYTECODE=1 /usr/local/bin/python -m pytest -q -p no:cacheprovider
```

Use the same command with the listed `tests/test_*.py` paths appended for focused checks. Use an isolated test environment with fake clients, temporary policies and databases, and controllable clocks. No real credentials or paid requests are needed for regression cases. A live integration check is a separate gate when framework or browser behavior matters.

**Implementation conventions for all seven specs:** Python 3.12+, Agent Zero hooks, TypeSafe SDK, YAML policy, SQLite telemetry, Alpine.js UI and pytest. Keep current dependency versions. Preserve typed helper interfaces, e.g. `def _parse(result: dict, fit_options: list | None = None) -> Signals | None:` in `helpers/signals.py`. Use `snake_case` for Python functions and variables. Put decision logic in `helpers/`, integration in `extensions/python/`, handlers in `api/`, UI in `webui/`, regressions in `tests/` and user instructions in `README.md`.

## A · Correct classification and message identity

**Contract:** The current delivery supplies its own authored text and attachments. Task class, model fit, and confidence are independent. Metadata availability does not depend on every preset having a description.

| ID | Review | Candidate task | Needs | Acceptance and verification |
|---|---|---|---|---|
| A1 · S | 3.1, 3.15, 3.16 | Reproduce the baseline | — | Record exact failing tests, revision, runtime and fixture assumptions. Investigate any difference from the five historical failures. |
| A2 · S | 3.1 | Separate task class from fit choice | A1 | Both `Default` and invalid `Ghost` leave `coding` intact. Invalid fit is absent; missing optional fit cannot corrupt class confidence. |
| A3 · M | 3.15, 2.9 | Separate catalog data from the comparative fit question | A1 | Test zero, one, partially described and fully described pools. Useful metadata survives partial descriptions; disabled fit or fewer than two distinct alternatives produces no comparison. Validate SDK payloads. |
| A4 · S | 3.4 | Extract the authored message from actual framework envelopes | A1 | Plain, voice, leading/trailing protocol, literal marker and tool-result fixtures return the intended text or no user instruction. Confirm fixture shapes against the hook. |
| A5 · M | 3.5, 2.12 | Bind attachments and digest to the same delivery | A4 | Image-only messages never inherit old text. Old images do not silently mark unrelated deliveries. A new image with repeated text changes routing inputs. |

**Owners:** `helpers/signals.py`, `helpers/messages.py`, `helpers/router.py`, chat-model hook. **Checks:** `tests/test_signals.py`, `tests/test_jev.py`, `tests/test_pool.py`, `tests/test_router.py`, `tests/test_messages.py`, `tests/test_route_wiring.py`.

## B · Eligibility, fallback and policy integrity

**Contract:** With routing enabled, all dispatch paths honor the same validated restrictions. A cached result is not permission to call a provider. A failed policy edit cannot silently remove existing restrictions.

| ID | Review | Candidate task | Needs | Acceptance and verification |
|---|---|---|---|---|
| B1 · S | 3.3 | Prove the no-dispatch boundary | A1 | With a fake model and empty eligible set, demonstrate a supported framework path that makes zero inference calls and surfaces the reason. If unavailable, document the blocker; returning `None` alone is not a pass. |
| B2 · M | 1.5, 3.3 | Apply one eligibility rule to normal, trivial and fallback paths | B1, A5 | Test timeout, empty pool, model-build error and retained model. An excluded or tripped model is never called. With one eligible alternative, it can serve the request. |
| B3 · M | 2.4, 3.2, 3.6 | Revalidate live inputs on cache hits | B2, A2, A3 | Repeat the same text across schedule boundaries, breaker trips, description edits, fit setting changes and image changes. Results match a fresh routing decision; equivalent hits preserve band and attribution. |
| B4 · M | 3.13 | Validate and serialize policy edits | A1 | Invalid lists, malformed YAML and string booleans cause no write. Concurrent pin and exclusion edits preserve both. A valid partial document retains unrelated keys. |
| B5 · M | 3.14, 2.5 | Assign presets to suitable bands while preserving user choices | B4, C6 | Verify Decision 8 with new, changed, incomplete and deleted presets. Preserve pins and intentional subsets. Repeat maintenance without rewriting unchanged policy. |

**Owners:** `helpers/eligibility.py`, `helpers/router.py`, `helpers/pool.py`, `helpers/auto_wire.py`, `helpers/tuning.py`, `helpers/webui_data.py`, `api/routing_policy.py`, chat-model hook. **Checks:** `tests/test_eligibility.py`, `tests/test_route_wiring.py`, `tests/test_kept_model_tracking.py`, `tests/test_routing_policy_api.py`, `tests/test_auto_wire.py`.

## C · Conversational preferences, time and cost

**Contract:** Interpret intent, not a list of sample phrases. An instruction can contain several constraints. Each has a validated target, strength, scope, validity and source delivery. No persistent state change occurs from quoted examples, tool text, an ambiguous target or a failed interpretation.

| ID | Review | Candidate task | Needs | Acceptance and verification |
|---|---|---|---|---|
| C1 · M | 1.1, 1.6 | Validate intent against the live catalog | A5 | Two paraphrases resolve to the same operation. A newly named provider needs no code edit. Ambiguous aliases, “use coding conventions,” quotes and tool output cause no mutation. |
| C2 · M | 1.1, 1.9 | Keep substantive short messages out of the greeting shortcut | C1 | Check supported judge outputs first. Test unseen paraphrases, short non-English tasks, “continue” during active work, and real greetings. If an apparent restriction cannot be interpreted, request clarification rather than claiming compliance. |
| C3 · M | 1.2, 1.7 | Resolve precise and contextual time constraints | C1 | Use an injected clock to verify Decision 3. Test user-defined periods, elapsed versus calendar time, invalid zones, missing or repeated local times, and clarification without state changes. |
| C4 · M | 1.3 | Persist, cancel and replace scoped preferences | C1, C3 | Persist rules that outlive one request. Verify scope isolation and restart recovery per Decision 2. Replayed deliveries never extend expiry. Cancellation and replacement affect only the intended rule and scope. |
| C5 · M | 1.5, 1.7 | Compose YAML schedules with recurring and conditional chat rules | C2, C4, B3 | Verify Decision 4 on fresh and cached routes, including simultaneous exclusion and preference. Preserve first-match priority among YAML schedules. Friday 22:00–06:00 includes Saturday 02:00 under start-day semantics. |
| C6 · M | 1.4, 1.10 | Establish configurable billing and capability evidence | A3 | Verify plan-specific rates, quota, coverage and freshness per Decision 5. Test unknowns and contradictory sources. Keep locality independent of price. |
| C7 · M | 1.4, 1.5 | Enforce financial intent and explain unmet rules | C5, C6 | Verify actual fake-client calls for genuinely free, no additional charges, credit preservation and soft cost preferences. Recheck quota on hits and retries. A soft preference may fall back with disclosure; mandatory rules never do so outside their constraints. |

**Owners:** `helpers/mentions.py`, `helpers/schedules.py`, `helpers/fastpath.py`, `helpers/pool.py`, `helpers/signals.py`, `helpers/router.py`, `helpers/policy.py`. **Checks:** `tests/test_mentions.py`, `tests/test_schedules.py`, `tests/test_fastpath.py`, `tests/test_pool.py`, `tests/test_policy.py`, `tests/test_router.py`.

**Scope:** C1 resolves scope per Decision 2; C3 resolves time independently per Decision 3; C4 preserves deadlines, recurrence definitions, timezones and revocation state; C5 combines applicable rules without weakening mandatory restrictions. Keep existing YAML schedules. Request counts and external pricing services remain separate decisions. An unsupported scope must never silently become permanent or global.

## D · Profile selection and switching

**Contract:** The router uses available, permitted profiles. It distinguishes manual choice from automatic selection. Switching a main profile is distinct from delegating a task.

| ID | Review | Candidate task | Needs | Acceptance and verification |
|---|---|---|---|---|
| D1 · M | 1.8, 3.17 | Discover permitted profiles and match capabilities | A2 | Verify Decision 6 across preselection, switching and delegation. Test catalog changes, preference and configuration overrides, permission checks and default fallback without fixed task-to-profile mappings. |
| D2 · M | 3.11 | Carry profile provenance across hooks | D1 | An automatically preselected specialist can later switch after the required streak. A manual choice remains locked, including after chat restore. |
| D3 · M | 3.12, 1.8 | Decouple profile switching from delegation | D2 | Verify Decision 7 across switching on/off × delegation advise/auto × manual/automatic selection. Test upgrade defaults, repeat migration, independent edits and UI/runtime agreement. |
| D4 · M | 1.10, 3.17 | Retire name-based assumptions safely | D1, C6 | Two similarly named presets remain distinct. Explicit legacy aliases still resolve. A configured local provider works without a provider-name branch. |

**Owners:** `helpers/preselect.py`, `helpers/dynamic_switch.py`, `helpers/gate.py`, `helpers/policy.py`, `helpers/local_model_tracker.py`, UI message hooks. **Checks:** `tests/test_preselect_ui.py`, `tests/test_dynamic_switch_ext.py`, `tests/test_gate.py`, `tests/test_policy.py`, `tests/test_settings_ui.py`.

## E · Accurate execution and telemetry

**Contract:** One real outer model call produces one accurately attributed outcome. Missing data is not zero. Instrumentation cannot break inference. Context capacity is independent of task semantics.

| ID | Review | Candidate task | Needs | Acceptance and verification |
|---|---|---|---|---|
| E1 · S | 3.10 | Define callback compatibility | A1 | Test legacy five-argument, intermediate and full callbacks plus varargs. Adapt supported shapes once; flag unsupported ones explicitly. No nested double count or cancellation-as-failure. |
| E2 · M | 3.7, 3.6 | Preserve usage through the SQLite write | E1, B3 | Fake routed, cached and retained responses produce the expected token, cost, band and fallback values. Unknown stays unknown. Verify rows and reporting switches. |
| E3 · M | 3.8, 1.10 | Measure real local calls | E2, D4 | Delaying wrapper creation alone does not count as inference. Delayed first response, failure and cancellation are distinguishable. Warm state is isolated by model. |
| E4 · M | 3.9 | Evaluate full-request capacity | A5, B2 | Long history plus “continue” triggers the correct capacity response. Include output reserve and avoid double-counting. Task class stays unchanged. |

**Owners:** `helpers/call_tracker.py`, `helpers/telemetry.py`, `helpers/local_model_tracker.py`, `helpers/router.py`, chat-model hook. **Checks:** `tests/test_call_tracker.py`, `tests/test_telemetry_calls.py`, `tests/test_band_threading.py`, `tests/test_observability.py`, `tests/test_capacity.py`.

## F · Routing speed and resource use

**Contract:** Remove repeated work, not eligibility checks. Require before/after evidence. A faster path that changes a mandatory decision fails acceptance.

| ID | Review | Candidate task | Needs | Acceptance and verification |
|---|---|---|---|---|
| F1 · S | 2.1–2.12 | Capture reproducible performance baselines | — | Hold fixtures, machine and concurrency fixed. Record warm/cold p50 and p95, judgment count, YAML reads, SQL schema checks and loop delay for greetings, normal, repeated and degraded requests. Separate stubbed and live measurements. |
| F2 · M | 2.2, 2.4, 2.5 | Reuse policy and catalog snapshots; keep wiring off the inference path | F1, B3, B5 | Verify zero assignment evaluations during model calls and no repeat parse for an unchanged warm revision. External edits invalidate correctly. Time and breaker changes still take effect without a file edit. |
| F3 · M | 2.3 | Separate SQLite migration from normal access | F1, E2 | Fresh, legacy and replaced databases initialize correctly. Warm reads/writes perform zero per-column migration probes. Verify simultaneous initialization and old-row preservation. |
| F4 · M | 2.6 | Remove unused tuning reads | F3 | Band-only mode skips the global aggregate. Pins and evidence floors remain intact. A new outcome invalidates reused rankings. Compare SQL counts and outputs. |
| F5 · M | 2.8, 2.10 | Bound classifier time and client lifetime | F1, B2 | Compatible callers reuse clients; credentials and event loops stay isolated. Timeout and retry share one deadline. Cancellation propagates and fallback remains eligible. |
| F6 · M | 2.1, 2.9, 2.12 | Share compatible judgments per delivery | F5, C2, D1 | One compatible successful delivery makes at most one judgment across hooks. Changed profile-dependent inputs force only necessary refreshes. Concurrent duplicates coalesce; failure cannot poison the next delivery. |
| F7 · M | 2.7, 3.17 | Consolidate opt-in logging | F1 | Routine routing performs no debug file writes with debug off. Tests verify redaction, bounded retention and nonfatal I/O failure. |

**Owners:** `helpers/jev.py`, `helpers/signals.py`, `helpers/telemetry.py`, `helpers/tuning.py`, `helpers/auto_wire.py`, routing and UI hooks. **Checks:** `tests/test_jev.py`, `tests/test_route_wiring.py`, `tests/test_tuning.py`, `tests/test_telemetry_calls.py`, `tests/test_debug_log_isolation.py`. Repeat F1 after each relevant change. Set numerical latency targets from the baseline, not from the review's estimated operation counts.

## G · Panel, packaging and cleanup

**Contract:** One authoritative UI source; no misleading controls; no dropped edits. Retire code only after checking runtime discovery, packaging and compatibility.

| ID | Review | Candidate task | Needs | Acceptance and verification |
|---|---|---|---|---|
| G1 · M | 3.16 | Resolve the panel snapshot contract | A1 | Trace packaging and runtime consumers. Verify the actual rendered panel and required artifact contents. Generate snapshots only if required; replace contradictory assertions with equivalent coverage, not a skipped check. |
| G2 · M | 2.11 | Reduce panel refresh work | G1, F1 | Count requests over a fixed interval. Hidden panels stop, refresh cycles never overlap, stale responses cannot overwrite newer state, and unsaved edits survive blur and refresh. |
| G3a · M | 3.18 | Compare an alternative policy without executing it | B3, C7, F6 | Using fixed eligible candidates and shared signals, test agreement, disagreement and insufficient evidence. Assert no extra chat inference, unauthorized classification, policy mutation or tuning feedback. |
| G3b · M | 3.18 | Sample and record comparisons off the primary path | G3a, E2, F1 | Test default-off behavior, zero and full sampling, a stalled worker, queue saturation and storage failure. Verify Decision 9 timing and isolation checks. Store only comparison metadata, not prompts or credentials. |
| G3c · M | 3.18 | Expose shadow controls and comparison reports | G3b, G1 | Verify opt-in controls, sampling and historical reads. Three disagreements in ten valid pairs display 30% even with additional skipped samples. No valid pairs displays no data. Separate predictions from measured outcomes. |
| G4 · M | 3.17 | Remove verified dead paths | B3, F2, F7 | Check remaining consumers for each candidate in review §3.17. Remove unused locals, duplicate hint and obsolete guard; test tilde fences. Leave public adapters intact without compatibility evidence. |
| G5 · M | 3.19 | Reconcile docs and run release checks | All other approved release tasks | README matches tested settings, availability, temporal scope, cost, tuning and telemetry. Full suite has no unexplained failures. Record browser and integration results separately from unit tests. |

**Owners:** `webui/jev-router-panel.html`, `webui/config.html`, `plugin/webui/`, `helpers/fastpath.py`, routing hook, `README.md`. Shadow mode: `helpers/router.py`, `helpers/telemetry.py`, `helpers/webui_data.py`, `api/routing_shadow.py`. **Checks:** `tests/test_panel_consistency.py`, `tests/test_settings_ui.py`, `tests/test_fastpath.py`, `tests/test_dial_removal.py`, `tests/test_report.py`, `tests/test_observability.py` and new shadow isolation tests; run a browser smoke test against a confirmed target before claiming UI success.

## Review checkpoints and boundaries

- **After each two or three related tasks:** run focused checks and the full suite, compare failure identities against A1, and review the diff and remaining risks. No test weakening to obtain a green result.
- **Before enabling new preference semantics:** exercise paraphrases, quoted text, ambiguous identity, temporal boundaries, stale caches, empty pools and judge outages together. Check actual selected and called providers, not only explanations.
- **Before claiming a speedup:** repeat F1 with identical inputs and publish both latency and operation counts, including degraded-service cases.
- **Parallel work:** A1 and F1 are independent read-only measurements. After A1, parser, panel-contract, callback and policy-write investigations can proceed independently. Coordinate edits to shared hooks, routing and telemetry; dependencies do not imply simultaneous changes to the same file.
- **Always:** preserve secrets, auth, CSRF, manual controls, rate limits and unrelated settings. Use small reversible diffs with tests. Follow existing typed Python helpers and separate policy logic from hook side effects.
- **Ask first:** new dependencies, framework changes, schema or persistence changes, destructive cleanup, real provider spending, commits, deployment or task-board publication. Never silently loosen mandatory rules or erase existing policy on an error.
- **Not authorized by this draft:** code changes, database migration, rollout, a new pricing service, paid classification calls or activation of shadow mode on a live instance. Each spec needs human review before detailed implementation planning.
