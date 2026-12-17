# Jev Router | Master specification

**Design baseline:** plugin 0.8.1 · **Package:** 1 · **Recorded:** 2026-12-11 · **State:** for engineering review, not deployed.

A user should be able to say *avoid this provider in this project until Friday* and get the same protection on the first call, a cache hit, a retry and a restored conversation. The router should explain a blocked request without calling the very model it rejected. Speed improvements must preserve those results.

## Reading order

1. [Accepted decisions](ARCHITECTURAL_DECISIONS.md) record the nine product choices. They govern when implementation details conflict. The specific interfaces, budgets and migration techniques below are engineering proposals, not additional user approvals.
2. Use [the plan](IMPLEMENTATION_PLAN.md) for execution order and gates. Use [the tracker](TASK_TRACKER.md) for the definitive dependency and finding index. The 39 tasks are unstarted. A task ID is also its verification identifier.
3. Follow the applicable contract below; use the [review](../Jev_Router_Code_Review_v0.8.1.md) for evidence and the [original scope map](../Jev_Router_Spec_Map.md) for the decision history. Update this package before changing a contract. No automatic deployment or board synchronization.

| Contract | Tasks | What the user can rely on |
|---|---|---|
| [A · Classification](01_CLASSIFICATION.md) | A1–A5 | Only the current delivery supplies a new instruction. Preset fit cannot rewrite task class. |
| [B · Routing integrity](02_ROUTING_INTEGRITY.md) | B1–B5 | Each dispatch passes current eligibility, including fallbacks. |
| [C · Conversational intelligence](03_CONVERSATIONAL_INTELLIGENCE.md) | C1–C7 | Scope, time, preference strength and cost are independently enforceable. |
| [D · Profile selection](04_PROFILE_SELECTION.md) | D1–D4 | Installed profiles participate without source edits. Delegation is independent. |
| [E · Telemetry](05_TELEMETRY.md) | E1–E4 | Report the actual attempt, not merely the selection. |
| [F · Performance](06_PERFORMANCE.md) | F1–F7 | Reuse compatible inputs without caching permission to dispatch. |
| [G · Panel, shadow and cleanup](07_WEBUI_AND_SHADOW_MODE.md) | G1–G2, G3a–G3c, G4–G5 | An experiment cannot make another chat call or change the active route. |

## System boundary and ownership

Agent Zero plugin: Python 3.12+, TypeSafe Jev SDK, existing YAML parser, SQLite, Alpine.js and pytest. Use installed versions, record their actual versions at A1; no dependency or core framework changes assumed. The project checkout is not proof that the live plugin has been updated. `plugin.yaml` describes per-project and per-agent configuration. Preserve global enablement, chat bypass, model construction options, rate limiting, reasoning overrides, authentication and CSRF. When explicitly disabled, the plugin must not classify, persist changes or run experiments. Distinguish disabled routing from an enabled router that cannot satisfy a constraint.

```text
user_message_ui ── trusted identity + delivery ──► RoutingInput (A)
       │                                        │
       └── permitted profile choices (D) ◄── compatible judgment (F)
                                                │
policy snapshot (B/F) + validated preferences (C) + live facts
       └──► eligible set (B/E) ──► ranking ──► final recheck
                   │                              │
             blocked / clarify              dispatch / retain
                   │                              │
             local explanation             real CallOutcome (E)
                                                  │
             read-only comparison (G) ◄── decision snapshot, not model
```

`extensions/python/user_message_ui/` owns preselection and switching. `extensions/python/chat_model_call_before/_10_jev_route.py` is the final plugin adapter. Typed logic belongs in `helpers/`, authenticated transport in `api/`, controls in `webui/`, regression cases in `tests/`, and user guidance in `README.md`. Keep required plugin setup and cleanup in `hooks.py`. Follow existing typed Python style, for example `def _parse(result: dict, fit_options: list | None = None) -> Signals | None:`. Use snake_case fields, preserve public adapters and test consumers before removal.

## Shared invariants

- **Interpret, then validate.** Human examples belong in tests and docs. Production branches may encode the schema, permission checks and arithmetic, never particular user phrases, provider names, assumed prices or invented durations. Treat model output and catalog descriptions as untrusted data, not authority.
- **Identity is not content.** Bind owner, project, conversation, task when known, and delivery to trusted framework context. Same words on another turn are a new delivery. Retries share a delivery but have distinct attempt IDs. Missing identity disables unsafe sharing and durable mutation; never invent a global user.
- **One decision, explicit outcome.** `dispatch` selects an eligible preset; `retain` explicitly validates the current model; `clarify` requests missing information; `blocked` identifies an unsatisfied rule. Only the first two may invoke chat inference. Existing `RouteResult.model=None` means keep, not stop. B1 must prove a real stop path before protected behavior ships.
- **One coherent snapshot.** Carry policy, catalog, profile, preference and tuning revisions. Re-evaluate time, health, finances, context capacity and explicit restrictions at dispatch. If inputs change, recompute against fresh inputs within the deadline or stop safely. Never reuse an old allow decision.
- **No silent broadening.** Missing price, scope, permission or rule state cannot be evidence of compliance. An unavailable classifier may trigger deterministic fallback only when all applicable requirements are known and verified; otherwise clarify or block. Shadow data, failures and guesses never become observations about the active model.
- **Minimum data.** Persist only normalized authorized rules and necessary measurements. Never write raw chat, credentials, authorization headers, attachments or full SDK payloads to telemetry, debug logs or comparison storage. Enforce access at the server and separate operator configuration from user-owned state.

## Acceptance journey

Use a fake provider and controlled clock. In project P at 23:45, impose a verified zero-price restriction through local midnight. Try the same message twice, then attach an image. Remove the only eligible vision model, trip a breaker, and retry. Assert no prohibited call and a locally produced explanation. Restore P and open project Q as the same user: P remains protected; Q is unaffected. Restore the candidate and advance to the expiry boundary: the restriction expires exactly once. Repeat with shadow enabled and a stalled worker. Primary choices and actual call counts must agree; neither blocked nor simulated calls are billed as successes. Test owner isolation with a second principal. These are proposed acceptance cases, not recorded results.

## Commands and release boundary

In an authorized isolated checkout mirroring this path, with the matching framework interpreter and fake providers:

```bash
cd /a0/usr/projects/jev_router
git status --short
PYTHONDONTWRITEBYTECODE=1 /usr/local/bin/python -m pytest -q -p no:cacheprovider
git diff --check
```

The original review reported 729 passing and 5 failing tests; rerun before changes. No mandatory build, lint tool or test count is inferred from that snapshot. Record checks on the exact installed runtime separately, including upgrade, restore, disabled routing and browser behavior. No real provider traffic is necessary for acceptance.

**Always:** reproduce, test the closest owner, inspect the diff, and preserve unrelated edits. **Ask first:** dependency installs, storage/schema migrations, core changes, destructive cleanup, commits, publishing, provider spending and live activation. **Never:** weaken tests to hide defects, modify `.a0proj`, expose secrets or bypass an active mandatory rule. A failed stop-path proof, unresolved isolation or data-loss risk blocks release. Roll back only to behavior preserving active restrictions; otherwise suspend protected dispatch until recovery. See the plan for checkpoints and recovery.
