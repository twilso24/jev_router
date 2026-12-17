# B · Routing eligibility and policy integrity

[Master](00_MASTER_SPEC.md) · [ADR-01, 04, 08](ARCHITECTURAL_DECISIONS.md) · [Tracker](TASK_TRACKER.md)

**Objective.** Every enabled route must prove the candidate is permitted at invocation time. No implicit framework fallback. A failed configuration edit cannot remove working protections.

## Enforcement boundary (ADR-10)

Every dispatch, fallback or retry below means one that passes through Jev. Framework-internal retries and transport recovery after handoff may not see newly activated restrictions. Their enforcement is deferred pending a supported upstream hook. An initially blocked turn must still make zero provider calls.

## Dispatch contract

Extend the `helpers/router.py` result contract without changing the meaning of existing `model=None`. Add a distinct disposition (`dispatch`, `retain`, `blocked`, `clarify`), a stable reason code, intended preset, actual candidate identity if known, optional band, policy revision and applied rule IDs. Adapt older output only after independently validating the candidate. Keep raw restrictions and identities out of public errors. Return a local actionable explanation for stops, e.g. “No eligible model has verified zero pricing. Your restriction is still active.”

| ID | Implementation boundary | Required proof |
|---|---|---|
| B1 | `extensions/python/chat_model_call_before/_10_jev_route.py`, `tests/test_extension_behavior.py` | Trace the real caller past the hook. Exercise a framework-supported stop with a counting fake chat provider, including any retry layer. Require zero calls, one visible reason and no retry loop. A hook return, swallowed exception or `None` alone is not evidence. If no supported stop exists, block B2 and request approval for an adapter; do not patch core. |
| B2 | `helpers/eligibility.py`, `helpers/router.py`, `helpers/policy.py`, route hook | Intersect enabled chat presets with provider allow/deny lists, schedule exclusions, active hard rules, availability, health, modality, capacity and required billing evidence. Apply the same check to trivial, judged, retained, model-construction failure, timeout and retry paths. Exhausted candidates mean `blocked`. A verified allowed alternative may serve a selection failure. |
| B3 | Route hook `:417–547`, `helpers/pool.py`, `helpers/router.py` | Cache reusable facts, never an unconditional authorization. Include delivery, attachments, context, effective profile, judge/settings, fit flag/floor, descriptions and revisions in relevant keys. Re-evaluate elapsed windows, health, quota, capacity and ranking evidence. Same inputs preserve nonempty band, preset and attribution. Changed inputs match a fresh decision. |
| B4 | `api/routing_policy.py`, `helpers/webui_data.py`, `helpers/tuning.py`, proposed `helpers/policy_store.py` | One update operation locks before read through validation and atomic replacement. A concurrent pin and exclusion both survive. Malformed YAML, a missing exclusion list, string booleans and unknown bands never produce a write. Partial valid policy retains unrelated keys. |
| B5 | `helpers/auto_wire.py`, `helpers/policy.py`, `api/routing_policy.py`, `helpers/tuning.py` | After C6, evaluate new/changed presets by band with structured evidence. Preserve explicit assignments, omissions and pins. A preset suitable for two bands belongs to both, not necessarily the third. Repeating an unchanged sync makes zero writes. |

## Policy write and maintenance protocol

Keep authenticated JSON POST `/api/plugins/jev_router/routing_policy`, existing action names and CSRF. Proposed additive contract: `{"action":"read"}` returns `ok`, `policy` and `revision`; `{"action":"write","exclude":["provider-a"],"revision":"r1"}` returns `ok` and new revision. An explicit empty list clears only that field. Validate `set_pin`, `set_auto_tune` and `write_band_orders` before conversion. Return `{"ok":false,"error":"stale_revision"}` for a stale supplied revision, `invalid_input` for bad types, `invalid_policy` for corrupt documents and `write_failed` for storage failures. Preserve the existing response envelope and reload before retry. Support old clients without a revision only for validated updates against a newly locked read; prevent stale full replacements.

All writers, including manual `wire_sync`, must use the same lock domain. Account for multiple processes; use a stable lock file if needed, not the replaced inode. Write a complete same-directory temporary file, preserve access mode, flush, replace and publish a new snapshot only on success. Invalidate reader caches after external changes. Unknown policy state on a protected dispatch is not an empty policy. Never silently repair malformed input by writing defaults.

For wiring, track automatic membership and the last applied revision in the existing `wire-state.json` sidecar. Treat legacy assignments without provenance as manual, not permission to rewrite. A manually removed automatic entry becomes an omission. Reconcile stale automatic entries after deletion; flag but do not rewrite pinned references. Missing or inconsistent sidecar after interrupted writes requires conservative reconciliation. Sparse evidence yields an unassigned item with a visible reason, not invented suitability. Do not hold the policy lock across classification. Check revisions before applying a proposal. F2 owns moving triggers outside inference. Release B5 with F2, not in isolation on the old per-call sync path.

## Verification and recovery

```bash
/usr/local/bin/python -m pytest -q tests/test_extension_behavior.py tests/test_eligibility.py tests/test_kept_model_tracking.py tests/test_route_wiring.py tests/test_band_threading.py tests/test_routing_policy_api.py tests/test_auto_wire.py tests/test_tuning.py
```

Repeat the same delivery immediately before/after schedule expiry and a breaker trip, then after price and image changes. Count calls, not tags. Inject write interruption and two coordinated writers; verify parseable bytes and no lost updates. Restore the reviewed policy and matching sidecar together only with permission. Done when normal/failure paths all enforce the same restrictions and F2 shows no hot-path wiring.
