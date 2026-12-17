# Jev Router | Architecture decision records

[Master specification](00_MASTER_SPEC.md) · [Task index](TASK_TRACKER.md) · [Decision source](../Jev_Router_Spec_Map.md)

**Status for ADR-01 through ADR-09:** Accepted by the project owner. **Record date:** 2026-12-11. **Recorder:** Agent Zero. These records describe desired behavior, not verified implementation. To change a decision, preserve its ID and add a superseding record, rationale and affected acceptance cases.

## ADR-10 · C — Defer framework-internal retry enforcement

**Accepted 2026-12-12.** Keep Jev standalone. Revalidate mandatory rules on every Jev-controlled dispatch, fallback and retry. Agent Zero and provider transports can repeat a previously authorized call without re-entering Jev. A restriction activated after handoff may therefore not affect those attempts. This qualifies ADR-01 and the B2/B3/C7 acceptance criteria; it does not authorize bypassing any restriction Jev can check.

Do not change core or disable framework retries. Revisit when upstream exposes a supported per-attempt hook. Then test policy changes between attempts in both API modes, including recovery paths, counting actual provider calls.

## ADR-01 · A — Stop when mandatory restrictions cannot be satisfied

**Context.** A selection failure can leave the framework's current model active. A reason string does not stop a charge or a disclosure.

**Choice and alternatives.** Stop before chat inference and explain locally. Do not offer a one-time exception or make enforcement optional. Those choices improve availability but weaken the promise of a mandatory rule. Soft preferences may fall back within the eligible set with disclosure.

**Consequences.** Lower availability is deliberate. No automatic retry of a blocked request. A user may explicitly change their own rule; admin and health blocks cannot be lifted by chat. Prove zero calls in B1–B3 and C7, including cached and retained paths.

## ADR-02 · C — Context-aware scope and persistence

**Context.** A conversation-only store cannot express project policy; a global default can surprise users in unrelated work.

**Choice and alternatives.** Rather than forcing either, resolve request, identifiable task, conversation, project or user-global scope. With no scope, use the configured default, initially conversation. Duration is independent. Seek confirmation for ambiguous global or indefinite changes and missing task/project identity.

**Consequences.** Rules that outlive a request must survive restart without leaking between users or extending expiry. C1/C4 verify isolation, replay and cancel; B3/C5 verify restored state on repeated requests. More storage and identity checks are required.

## ADR-03 · C — Semantic time, deterministic calculation

**Context.** Fixed hours misrepresent calendar periods. Asking about every phrase adds friction; unrestricted inference invents precision.

**Choice and alternatives.** Use semantic interpretation for intent, a clock and timezone rules for calculations, and configured user periods or reliable context for ambiguous terms. Ask only when remaining uncertainty changes behavior. Support durations, deadlines, recurring windows, verifiable conditions and explicit revocation.

**Consequences.** C3–C5 cover DST, overnight windows, restoration and ambiguity. At 23:45, local day-end is fifteen minutes away on an ordinary day, not twelve hours. Waiting for clarification changes no active rule.

## ADR-04 · C — Compose before resolving conflicts

**Context.** Newest-only resolution lets broad instructions override precise work. Specificity alone does not distinguish two updates in one scope.

**Choice and alternatives.** Intersect all mandatory rules with administrator, health and technical eligibility. Combine compatible soft preferences. For conflicts use request, task, conversation, project, global, then default policy/tuning. Use recency only at equal specificity; ask about unresolved contradictions.

**Consequences.** No destructive replacement by a narrow preference. Restore still-active lower priorities after expiry. An unambiguous user-owned cancellation is a separate operation. Conflicting hard rules stop dispatch. See B2–B3 and C4–C5.

## ADR-05 · C — Interpret financial intent against verified evidence

**Context.** A zero list price, no additional charge and no credit consumption are different promises. Neither a free-only definition nor an incremental-cost-only definition covers all three.

**Choice and alternatives.** Use structured billing evidence from authorized configuration, framework or provider sources. Keep execution location independent of billing. Track price, coverage, quota, overage and freshness for the applicable plan.

**Consequences.** No external price feed is implied. Unknown, stale or contradictory evidence cannot satisfy an applicable mandatory restriction. C6–C7 and B3 exercise prepaid, subscription, no-overage and quota changes. Conservative exclusions can reduce availability.

## ADR-06 · C — Discover specialists, validate selection

**Context.** Static task mappings exclude new specialists; unconstrained semantic selection can recommend nonexistent or unauthorized profiles.

**Choice and alternatives.** Offer only permitted installed profiles. Match stated capabilities and descriptions; respect user choices and overrides. Retain a capable profile when switching adds no value. Use the configured permitted default if automatic matching finds no specialist.

**Consequences.** D1–D3 track manual versus automatic selection; F6 invalidates changed alternatives. Catalog maintenance replaces duplicated mappings. A new custom specialist needs no source edit.

## ADR-07 · B — Make switching and delegation independent

**Context.** Users may want a new main profile without a subordinate. Keeping the switches coupled prevents this; asking before every switch defeats automatic operation.

**Choice and alternatives.** Give each setting its own effect. Preserve the previous effective switching behavior once on upgrade, then never recompute it from delegation. Keep manual profile locks, permissions, confidence, streak and cooldown checks.

**Consequences.** D2–D3 need a versioned transition and truthful controls. Old switching-on plus advisory delegation migrates to switching-off; later enabling switching does not enable delegation. Test repeat upgrades and manual selections.

## ADR-08 · C — Maintain bands from evidence outside inference

**Context.** Universal insertion can assign an unsuitable model to every band; manual-only registration slows discovery.

**Choice and alternatives.** Evaluate new or materially changed presets for appropriate Light, Medium and Heavy memberships using available evidence. Do not manufacture missing facts. Preserve pins, deliberate omissions and manual assignments. Reconcile deletions; flag stale human references instead of rewriting them.

**Consequences.** B5 depends on C6. F2 moves evaluation out of model calls. Record which placements were automatic, detect changed inputs and refuse stale writes. Membership is never permission to dispatch.

## ADR-09 · C — Complete opt-in shadow comparisons

**Context.** Removing the unfinished control reduces maintenance; deferring it preserves historical reports but yields no comparisons.

**Choice and alternatives.** Evaluate a named alternate ranking on sampled, immutable eligible sets, disabled by default. Do not run second chat inference or authorize paid judgments by enabling the feature. Drop samples rather than delaying the primary path. Never promote an experiment or feed it into active tuning.

**Consequences.** G3a–G3c separate comparison, bounded execution and reporting. Historical reads remain possible. Disagreement measures different selections, not answer quality; no valid comparisons means no data. Isolation and timing gates apply before activation.

## ADR-11 · A — Structured TypeSafe adapter (accepted 2026-12-13)

TypeSafe 0.6.0 has no operations answer type. Use bounded groups of offered choices in the existing judgment, not another language model or interpreter call. Separate operation, target, effect, scope and temporal meaning. Resolve identities and time locally. If any operation is ambiguous, incomplete, unsupported or exceeds capacity, clarify before dispatch or mutation; never apply a partial batch. No language-specific command dictionaries.

## ADR-12 · A — Dedicated SQLite preference store (accepted 2026-12-13)

Keep versioned durable rules separate from disposable telemetry. Use atomic batches and owner-bound replay protection instead of shared telemetry or configuration files. Do not enable persistence without trusted ownership, durable storage and migration validation. A conversation ID is not a principal.

Single-owner mode approved for this private installation. Authentication controls access, not preference identity. Use an installation UUID independent of login credentials. All clients share that owner; conversation, task and project scopes remain separate. Never infer this mode on other installations.

## ADR-13 - Option C: User-controlled marketplace retention (accepted 2026-12-13)

Keep durable preferences outside plugin source. Persistence is opt-in; retention on uninstall defaults to keep. Updates and disabling never erase preferences. Unlike unconditional retention or deletion, this protects against accidental loss while permitting permanent removal. Offer confirmed immediate deletion and a reversible delete-on-uninstall choice. If consent is missing, invalid or unverifiable, retain. On reinstall disclose retained data and require opt-in before reuse. No Agent Zero core changes. C4 owns lifecycle and safety, G2 controls, G5 marketplace evidence.

**Option 2 approved (2026-12-14).** Use installation-wide settings for immediate deletion and reversible uninstall consent. After reinstall, offer Restore, Keep inactive or Permanently delete before reuse. The owner confirms backups cover `/a0/usr/`, including `jev_router/preferences.sqlite3`. Deleting the working database does not erase backup copies. Verify restoration separately under G5.

## ADR-14 — Option C: Transactional telemetry migration (accepted 2026-12-15)

Read SQLite user_version on each telemetry connection rather than trusting a cached path. For version 0, acquire BEGIN IMMEDIATE, recheck the version, inspect each table once and add missing supported columns. Commit version 1 with the schema after checking file identity. Roll back failures and reject unknown versions without downgrading. Version 1 skips schema inspection and DDL. Routing and outcome recording tolerate unavailable telemetry. This transition does not modify the preferences database.

## ADR-15 — Total classification budget (accepted 2026-12-15)

Use `jev_total_budget_s` (5 seconds on fresh installs). On upgrade copy an explicit valid `jev_timeout_s` of 0.5–30 seconds once, preserving existing total settings and inherited values. Keep `jev_timeout_s` per attempt and `jev_timeout` as the HTTP cap. Share a monotonic deadline from the first classification consumer; allow at most one transient retry within the remaining time. Do not retry cancellation or permanent errors. Block locally if mandatory restrictions cannot be verified.

## ADR-16 — Option A: Separate shadow history (accepted 2026-12-15)

Store the latest 10,000 comparisons per installation in a separate SQLite file alongside telemetry. This avoids sharing its writer lock and, unlike in-memory history, survives restarts while the file remains. Require fresh installation-wide `shadow_collection` consent; legacy `obs_shadow_enabled` alone is not consent. Default to 10% sampling and 64 queued jobs. Count drops rather than waiting; disabling cancels pending work and preserves history.

Persist only timestamps, opaque scope and decision references, revisions, method, band, stable actual and predicted IDs and status. Never store prompts, credentials, account details or model responses. Authorize report scope independently of stored identifiers. Comparisons never trigger inference or change primary routing.
