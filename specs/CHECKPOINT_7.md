# Checkpoint 7 — Preserve profile intent

Review status: partial, not release approval. The [plan](IMPLEMENTATION_PLAN.md#7--preserve-profile-intent--d1-d2) assigns D1–D2 here and D3–D4 to Checkpoint 8. See the [contract](04_PROFILE_SELECTION.md) and [tracker](TASK_TRACKER.md).

## Evidence

- **D1:** Controlled tests cover differently named specialists, project-scoped offers, catalog changes, revoked choices and ambiguous delegation. Live classifier quality and installed permission changes have not been established.
- **D2:** Initialization and UI hooks record automatic origin. A changed live profile is reconciled on the next delivery. Selecting the same profile again cannot be inferred from a mismatch. A manual record for the default is tested; reliably capturing every manual selection is not established.
- A disposable framework save/restore preserved the user log ID and streak. A separate Message.communicate probe observed the active HTTP ID before logging. Hook tests distinguished a logged retry from identical text with a new ID. This is not a combined browser run. Without IDs, text fallback is best effort. The underscore-prefixed UI seen cache is not durable.

## Reproduction

In network-disabled `jev-cp3`, run the eight-file exit command in [spec 04](04_PROFILE_SELECTION.md#exit-check) from `/opt/jev`: 175 passed on review. Prior verification on this implementation: `python -m pytest -q tests` (880 passed), then from `/a0`, `JEV_F1=smoke python -m pytest -q /opt/jev/specs/F1_replay.py` (6 passed). Counts overlap. Smoke is not a performance benchmark.

## Before sign-off

Exercise initialization and both UI hooks together across save/restart with manual and automatic origins. Check same-profile edits, revoked manual profiles, retries, distinct identical messages and compatible judgment counts. Do not assume uncertain manual selections can be unlocked. Measure catalog reads and judgments under F1.

## Checkpoint 8 handoff — not approval

- **D3:** Four legacy combinations and two simulated upgrade cycles with reload have test coverage. Verify both directions of independent edits, interrupted persistence, inherited settings and downgrade recovery. The UI reads the raw switching flag; compare with effective behavior for unversioned partial settings.
- **D4:** Existing regressions cover exact names, ambiguous aliases, explicit stable IDs, editor and auto-wiring preservation, custom locality and separation of capacity pressure from specialist selection. Recheck these alongside the full transition matrix. Demonstrate that switching alone never creates a subordinate and automatic delegation cannot unlock a manual main profile.
