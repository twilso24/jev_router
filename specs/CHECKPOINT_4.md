# Checkpoint 4 — Billing evidence, preset wiring, snapshots

## Status: Review (not deployed, not committed)

| Task | Result |
|---|---|
| C6 Billing/capability evidence | Structured capabilities preserved (partial metadata, nested/non-string-key dropped); billing resolve isolates provider/model/plan/scope, rejects stale/contradictory/non-finite evidence, supports free/subscription/metered/prepaid/allowance and local flag. Unknown never treated as free. |
| B5 Intelligent preset wiring | Bands assigned only from structured routing.bands evidence. Manual ownership is per-band; pinned bands frozen; omissions remembered; sparse evidence -> unassigned with reason, never invented suitability. No writes when unchanged. |
| F2 Snapshot/off-dispatch wiring | Content-keyed immutable snapshots for pool and policy; zero warm YAML reparses in smoke replay; wiring triggered by catalog/policy maintenance APIs, never on inference. Sidecar written before policy publish so a sidecar failure leaves policy bytes unchanged (rollback); default sidecar path when none supplied. |

## Verification (offline Docker sibling jev-cp3, network none)

- Full suite: 780 passed, 0 failed.
- F1 smoke replay: 6 passed (run from /a0 so framework helpers resolve).
- New regression tests: capabilities partial metadata, two-plan billing + local execution, per-band manual ownership, sparse reason + default state, sidecar-failure rollback.
- Local checkout run showed 4 failures solely from import-path context (live usr.plugins resolution, spawn module); same tests pass in sibling. Do not use local checkout counts as evidence.

## Limits / remaining

- Full F1 benchmark not rerun this checkpoint; smoke replay only. Warm p95 regression acceptance still to be confirmed with paired full run if required.
- Independent code-review re-review not yet performed for the final auto_wire ordering change.
- Billing evidence source/credential scope supplied by caller; no live pricing feed. Financial-intent enforcement remains C7.
- Nothing deployed to live plugin; no commits; no Agent Zero core changes.
