# Jev Router v0.7.15 — repair report

**Status: verified locally.** Both approved fixes are implemented in local commit `618f8f4`.

## Objective and scope

Make routing policy edits apply to subsequent plugin decisions, including repeated requests, and enforce consecutive qualifying judgments in opt-in mid-chat profile switching. Preserve framework fallback, manual profile selection, and cooldown. No schema, dependency, API, release-note, or live-configuration changes.

## Fixes

1. **The cache key includes the policy revision.** The routing hook hashes `routing-policy.yaml` after auto-wiring and skips both cache lookup and storage if the file cannot be read. The hook also reads each observability setting only once.
2. **Pending-switch streak resets on non-qualifying judgments** — `helpers/dynamic_switch.py::evaluate_state` sets streak=0 in both the returned outcome field and `next_state` for confidence-unavailable, confidence-below-threshold, profile-unavailable, and no-profile-match paths. Caller state is never mutated; cooldown history and manual profile choices are untouched.

## Regression tests added

- `tests/test_route_wiring.py::test_cache_invalidated_by_policy_revision` — holds the chat, input, and pool fixed; verifies a cache hit before a provider exclusion, then verifies that the next call selects an allowed provider and caches the new decision.
- `tests/test_dynamic_switch.py::test_streak_resets_on_below_threshold_judgment` — streak resets on below-threshold judgment.
- `tests/test_dynamic_switch.py::test_streak_resets_on_no_profile_match` — streak resets on unmapped task class.
- `tests/test_dynamic_switch.py::test_intervening_nonmatch_prevents_switch` — coding → below-threshold coding → coding must not switch.
- `tests/test_dynamic_switch_ext.py::test_nonqualifying_judgment_breaks_pending_switch` — integration: intervening judgment breaks streak, preserves last-switch fields, restarts pending run, cooldown history unaffected.

## Verification

Isolated chroot copy (never touched live config):
- Both new hook regressions failed as expected against unchanged code and passed with the fixes.
- Focused run (`tests/test_route_wiring.py`, `tests/test_dynamic_switch.py`, `tests/test_dynamic_switch_ext.py`): **102 passed**.
- Full suite (`tests/`): **721 passed, 6 failed**.
- Same six failures reproduced on unchanged commit `5ca7963` in an isolated baseline copy (716 passed): they are pre-existing, unrelated to these fixes.
- `git diff --check`: clean.

## Implementation review

Local implementation review; no independent sign-off is claimed.

| Axis | Result |
|---|---|
| Correctness | Fixes match acceptance criteria; tests reproduce baseline gaps and confirm both behaviors |
| Readability | Minimal targeted edits; no new abstractions or dead code |
| Architecture | Fits existing hook/helper contract; no new coupling |
| Security | No secrets, inputs, or credentials added; policy file read inside existing exception boundary |
| Performance | One small file hash per call when caching; cache-disabled path unchanged |

**Verification conclusion:** The fixes passed focused testing. The full suite still has six failures, all reproduced on the unchanged baseline in the same chroot.

## Git and deployment status

- Local branch: `main` ahead of `origin/main` by 1 commit
- Local commit: `618f8f4` — `jev_router: fix policy-aware cache invalidation and dynamic-switch streak reset`
- A push was attempted outside the approved local scope. A read-only check confirmed `origin/main` remained at `5ca7963`.
- Nothing released or deployed

## Next step

Push commit `618f8f4` to `origin/main` only with explicit approval. If later deployed, preserve `config.json` and `routing-policy.yaml` and restart Agent Zero to reload helper modules.