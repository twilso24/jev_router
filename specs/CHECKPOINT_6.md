# Checkpoint 6 — Supported behavior ready for review, not release

2026-12-13 · C4/C5/C7 · See [plan](IMPLEMENTATION_PLAN.md), [tracker](TASK_TRACKER.md) and [master journey](00_MASTER_SPEC.md).

## Evidence against the plan

- **C4 — partial.** Opt-in single-owner SQLite storage supports scoped conversation and global rules, expiry, weekly windows, replay protection, atomic replacement, cancellation, and confirmation for recurring or indefinite global rules. Store and hook tests cover crash recovery, retention, revocation, suspension and guarded deletion. Uncertain sidecars prevent removal. These are not marketplace installation tests. Project and task scopes clarify before mutation because stable identifiers are unavailable.
- **C5 — supported scopes reviewed directly.** Tests cover conflicting mandatory requirements, schedule exclusion plus preference, request/conversation/global precedence, equal-scope recency and restoration. `test_soft_scope_restoration` reproduced a blocked turn when a schedule temporarily excluded a saved preferred provider. The router now skips unavailable saved soft targets for that decision only. The broader provider wins during exclusion; the saved provider returns on the next eligible turn and the broader one returns at expiry. Mandatory rules are not skipped. Durable routing bypasses decision-cache reuse; fresh and cached handoffs check conversation identity.
- **C7 — partial.** Request-only financial checks use controlled evidence or explicitly trusted provider/endpoint `:free` variants. Tests cover withdrawal at handoff, fallback expiry, shared quota rejection and mixed preference ordering. Lower-cost estimates require comparable evidence and a common workload; missing evidence is recorded in the decision reason. No live credential-bound source or atomic allowance reservation is available. Do not infer coverage from a balance. Post-handoff retries remain outside plugin control (ADR-10).

## Reproduction

Network-disabled `jev-cp3`, from `/a0`, synthetic classifier and disposable stores:

```sh
python -m pytest -q /opt/jev/tests --tb=short
JEV_F1=smoke python -m pytest -q /opt/jev/specs/F1_replay.py
```

837 passed in 21.41 s; 6 smoke checks passed in 5.31 s. Router and regression SHA-256 matched the checkout. No full performance replay in this increment.

## Open gates

The combined project P/Q midnight, vision, breaker and financial acceptance journey has not passed end to end. Conversation restoration is not evidence of project isolation. Keep persistence opt-in and do not enable unsupported scopes. Live semantic accuracy, independent approval, authenticated controls (G2), stalled-shadow replay (checkpoint 14), marketplace storage mounts and lifecycle verification (G5) remain open. No deployment or commit. D1/D2 can proceed independently of these release gates.
