# C · Conversational preferences, time and cost

[Master](00_MASTER_SPEC.md) · [ADR-01 to ADR-05](ARCHITECTURAL_DECISIONS.md) · [Tracker](TASK_TRACKER.md)

**Objective.** Interpret new wording without adding phrase branches. Jev proposes what the user means; trusted application code owns identity, arithmetic, persistence, ranking and enforcement. A request can contain both work and multiple rule changes.

## Proposed data contract

| Field | Authority and validation |
|---|---|
| `operation` | Interpretation yields create, replace, cancel, clear or no change. Replace/cancel references an authorized active rule. A broad clear requires an unambiguous scope. |
| `effect`, `strength`, `target` | Prefer/avoid are soft ranking directions. Require/exclude are hard filters. Target is typed: provider, preset, model, capability, cost objective or permitted profile. Resolve against a versioned catalog, never executable text. |
| `scope`, `scope_id`, `owner_id` | Request, task, conversation, project or user-global. Resolve identifiers from authenticated context, not the judge. Unspecified scope uses a configurable default initially set to conversation. Never broaden an unresolved scope. |
| `validity` | A normalized period or verifiable condition. Store UTC instants, original IANA zone for local recurrence, start-day weekdays and optional end. A duration anchors once at acceptance. Scope end also ends applicability. |
| `rule_id`, `source_delivery`, `ordinal`, `revision` | Server-assigned ID; unique owner + delivery + operation index for replay protection. Assign monotonic change order transactionally, not from untrusted timestamps. |
| `status`, `source`, `confidence` | Active, revoked, superseded or expired. Record source type, not message text. Finite confidence in [0,1] is advisory, never permission to bypass uncertainty. |

**Illustrative validated operation**, not an SDK schema or prompt literal:

```json
{"operation":"create","effect":"exclude","strength":"hard","target":{"kind":"provider","id":"provider-a"},"scope":"project","validity":{"kind":"until","end_utc":"2026-12-12T06:00:00Z","zone":"America/Chicago"}}
```

## Processing and tests by task

### C1 · Interpret targets, not mention substrings

In `helpers/mentions.py` consume A5's trusted authored spans only. Offer stable catalog IDs and explicitly registered aliases. Never synthesize aliases from fragments such as `coding`. Reject unknown effects, duplicate/conflicting aliases, forbidden targets or arbitrary query expressions. A quoted command, document, tool output, code sample or discussion about a provider changes nothing. A user's request referring to a quoted provider name may still be intentional; distinguish the instruction from its target. Ask when two targets match. Test held-out paraphrases and an installation with entirely renamed providers.

### C2 · Connect interpretation without weakening the fast path

At `helpers/jev.py`, `helpers/signals.py` and `helpers/fastpath.py`, first contract-test actual SDK-supported answer types. Use validated offered choices and structured fields; do not assume free-form JSON support or authorize another provider. If the SDK cannot express a necessary operation, document the gap and obtain approval for an alternative adapter before advertising it. Only skip on strong evidence of harmless conversation without active work or routing implications. Short non-English tasks, new instructions and contextual follow-ups must not be treated as greetings by default. On incomplete interpretation of a possible restriction, clarify locally, do not dispatch under an assumption. No raw prompt duplication for optional outputs.

### C3 · Resolve time independently of scope

Use `helpers/schedules.py` and a proposed `helpers/temporal.py` with an injected aware clock and `zoneinfo`. Explicit timezone takes priority over configured user/schedule zone, then the trusted instance zone. Do not silently substitute the host zone for an invalid named zone. Use half-open intervals `[start,end)`. Durations add elapsed seconds in UTC. Civil dates resolve to the next local boundary, not 24 hours from now. Weekly overnight windows belong to the start day. Preserve first matching YAML schedule precedence. For ambiguous local instants (DST fold), impossible instants (gap), or undefined periods that materially alter enforcement, clarify before saving. For an existing recurring restriction with uncertain boundaries, do not silently relax it. Evaluate only registered, observable conditions; unknown is not permission. Recheck before dispatch, not by calling the judge again.

| Controlled case | Expected outcome |
|---|---|
| Friday 23:45, ordinary day, end of today vs 30 minutes | Saturday 00:00 vs 00:15 |
| Friday-only 22:00–06:00 | Friday 02:00 false; Saturday 02:00 true; Saturday 06:00 false |
| America/New_York 2026-03-08 02:30 or 2026-11-01 01:30 | Gap or fold identified; clarify an unresolved absolute time |
| Defined work hours across DST, then restart | Local hours preserved; correct UTC offset per date |
| Undefined “a little while” | No guessed hours; ask if materially ambiguous |

### C4 · Durable lifecycle and authorization

**ADR-13:** Provision on explicit enablement, preserve across disable/update, retain by default on uninstall. Never infer deletion from a disabled toggle. Require authenticated, confirmed, owner-bound consent for deletion. Fail safely on untrusted paths or missing, corrupt or incompatible stores; offer recovery without silently replacing data. See C4 in the plan and G2/G5 in spec 07.

Proposed `helpers/preference_store.py` owns an isolated, versioned persistent store, separate from disposable telemetry. Confirm the framework's authenticated owner key, durable storage location, transaction support and migration permissions before selecting the backend. Do not infer a principal from a chat ID. If a durable boundary is unavailable, block that capability with a clear explanation. Never promise persistence through a process-local dictionary.

Resolve all changes against one snapshot. Commit validated operations atomically; a clarification leaves the whole batch unchanged. Acknowledge only after success with scope and expiry. No stored change from a duplicate callback. Bind confirmation to the initiating owner and outstanding operation; revalidate before commit. A rule survives restart with original expiry, not an extended duration. Keep cancellation/supersession markers until replay is impossible. A request-only rule needs no durable row. Read failures cannot turn known restrictions into unrestricted dispatch. Test sibling conversations, projects, users, expired rules, replay after cancellation, concurrent revision conflict and store failure. Import legacy exclusions only if ownership and original expiry are provable; never infer a broader lifetime.

### C5 · Compose without destroying state

`helpers/router.py` and `helpers/policy.py` gather active rules once per decision and apply them through B2. Apply all mandatory constraints together, then compatible soft preferences. Resolve competing soft directions by request > task > conversation > project > user-global > configured default/tuning; newest wins only at equal specificity. Clarify unresolved conflict, never treat an incompatible preference as cancellation. A hard conflict stops before inference. A new explicit revoke may target only a clearly identified user-owned rule. Re-evaluate on cache hits. Test excluding A and preferring B together, simultaneous YAML exclude/prefer, a narrow override expiring, and a manual cancellation with two matching rules.

### C6 · Price is evidence, not a model label

Add optional structured capability and billing references to `helpers/pool.py`; proposed `helpers/billing.py` validates authorized source, provider/model/plan key, currency, per-unit input and output rates, applicable fees, coverage, remaining quota, overage controls, observation time and validity. Keep local execution separate. Reject negative/non-finite rates and mismatched units. Missing, stale or irreconcilable evidence stays unknown. Account facts must not cross credential scopes. Do not send account identifiers, keys or balances to the judge. No live feed or extra dependency is assumed.

### C7 · Enforce the user's actual financial objective

| Intent | Eligible evidence | Not sufficient |
|---|---|---|
| Genuinely free | Verified zero usage charges independent of paid coverage | Subscription alone, local label, prepaid balance |
| No additional charge | Verified zero price or plan coverage with enforced no-overage for this call | Unreserved quota shared with another request |
| Do not consume credits | Verified billing path cannot debit credits | A positive prepaid balance |
| Prefer lower cost | Comparable total estimates for equivalent units among eligible candidates | Treating missing cost as zero |

Recheck live evidence immediately before every dispatch or retry. A local quota counter is not an atomic provider guarantee; without enforceable coverage exclude the candidate under a hard restriction. An alternative matching all mandatory rules is allowed. If none qualify, explain locally without suggesting an exception. Show when soft cost preferences could not be met. Verify fake-provider call counts on stale, exhausted and simultaneously claimed quotas. Include two plans for the same model.

## Release test

```bash
/usr/local/bin/python -m pytest -q tests/test_mentions.py tests/test_schedules.py tests/test_fastpath.py tests/test_jev.py tests/test_pool.py tests/test_policy.py tests/test_router.py tests/test_route_wiring.py
```

Replace old fixed-hour assertions only with reviewed calendar-boundary cases. Run deterministic fixtures and separate held-out semantic evaluation; stubs alone do not prove language understanding. No extra classification for rule replay. Restore legacy reads only where they preserve every active rule. Request-count limits, automatic purchasing and external pricing integration are not approved. Done when the master acceptance journey, isolation tests and zero-prohibited-call checks pass.
