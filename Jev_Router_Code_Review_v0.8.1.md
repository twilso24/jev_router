# Jev Router — Comprehensive Code Review

**Version reviewed:** `v0.8.1` — `ea074d0`, including the working tree at review time  
**Project:** `/a0/usr/projects/jev_router`  
**Review type:** Source inspection, execution-path analysis, reference tracing, and regression testing  
**Verdict:** Changes recommended before the next release

Jev Router has a good architectural foundation. I would preserve the separation of classification, eligibility, routing policy, circuit breaking, telemetry, and model construction rather than rewrite the plugin.

**Your concern about hardcoded instructions was justified.** Conversational routing preferences are primarily a collection of regular expressions, predefined phrases, and fixed durations. The router recognizes a limited vocabulary rather than interpreting the user's intent generally. It can also recognize a request without enforcing it.

The most urgent correctness issue is independent of the language parser: an optional preset choice overwrites the task class returned by Jev. Two existing tests reproduce this. I would fix that defect first, then make sure cached decisions and fallbacks cannot bypass mandatory restrictions.

## Executive summary

| Area | Main finding | Recommended direction |
|---|---|---|
| 1. Hardcoded instructions | Chat preferences and time expressions depend on literal phrases and arbitrary durations. | Interpret intent into validated constraints, then enforce them deterministically. |
| 2. Velocity optimizations | The routing path can repeat classification, YAML parsing, SQLite schema checks, and synchronous file I/O. | Share compatible judgments and immutable configuration snapshots. Keep live eligibility checks. |
| 3. Garbage and broken code | Classification corruption, incomplete telemetry, stale cache decisions, and inconsistent contracts. | Fix correctness first, then remove confirmed redundancy. |

**Test run:** 734 tests; **729 passed, 5 failed** (99.32% passed) in 23.49 seconds. The failures are listed after Section 3. Several passing tests also encode questionable behavior, especially around the meaning of time expressions.

**Evidence:** Findings marked as reproduced are backed by the test run. Other examples follow from source inspection unless otherwise noted. Performance counts are derived from code paths, not measured production speedups. Locations are relative to the project root. `_10_jev_route.py` refers to `extensions/python/chat_model_call_before/_10_jev_route.py`. The two UI profile hooks are under `extensions/python/user_message_ui/`.

**Priority:** High = correctness or substantial user impact; Important = significant reliability or efficiency issue; Moderate = narrower impact; Cleanup = simplification or maintenance.

---

## 1. Hardcoded instructions

### 1.1 High — Chat preferences are a hardcoded command parser

**Location:** `helpers/mentions.py:15–16, 39–85`

```python
EXCLUDE_VERBS = "stop using|do not use|don't use|no more|without|drop|exclude"
PREFER_VERBS = "use|switch to|prefer|route to"
```

The parser builds regular expressions from those verbs and available provider names. Provider names are partly dynamic, which is good. The language used to express an instruction is not.

| User instruction | Expected behavior | Current preference parser |
|---|---|---|
| Stop using ZAI | Exclude ZAI | Recognized if the alias is available |
| Switch to Venice | Prefer Venice | Recognized if the alias is available |
| I'd rather avoid ZAI | Avoid or deprioritize ZAI | Not recognized |
| Give OpenRouter priority | Prefer OpenRouter | Not recognized |
| Let's stick with local models | Prefer local execution | No general capability interpretation |
| Avoid paid models until tomorrow | Temporary cost restriction | Not implemented |
| Use my fastest available coding model | Select by capability and speed | No structured preference interpretation |
| For the next three requests, prioritize accuracy | Count-limited quality preference | Not implemented |
| Only use models with vision capabilities | Mandatory capability restriction | Not implemented as a chat preference |

**Recommendation:** Use structured semantic preference extraction. Extend the existing Jev judgment where its interface supports the necessary outputs. For more expressive instructions, use a validated structured-output adapter. An illustrative result for a provider exclusion might be:

```json
{
  "operation": "exclude",
  "target": {"type": "provider", "id": "zai_coding"},
  "scope": "session",
  "validity": {"type": "until", "expires_at": "2026-12-12T00:00:00-06:00"},
  "strength": "hard",
  "confidence": 0.98
}
```

The schema is predefined; the details of the instruction are not. The judgment should determine whether the user is expressing a routing preference, identify its intended target and constraints, and distinguish a command from a quotation or discussion. Validate the result against the live catalog and permitted scope before changing state. Keep a small deterministic parser for explicit commands if useful, not as the sole interpreter.

### 1.2 High — Time expressions are literally hardcoded

**Locations:** `helpers/mentions.py:77–83`; `tests/test_mentions.py:25–40`

```python
hm = re.search(r'for\s+(\d+)\s+hours?\b', low)
if hm:
    m.ttl_hours = float(hm.group(1))
elif re.search(r'\btonight\b', low):
    m.ttl_hours = 8.0
elif re.search(r'\btoday\b', low):
    m.ttl_hours = 12.0
```

The code assumes tonight always means eight hours, today always means twelve hours, and explicit durations are expressed as integer hours. At 11:45 PM, an exclusion for *today* should ordinarily expire in fifteen minutes, not at 11:45 AM the next day. The tests explicitly require the eight- and twelve-hour constants.

There is no general support for “the next 30 minutes,” “until 4:30 PM,” “tomorrow morning,” “until Monday,” “an hour and a half,” “during business hours,” “every weekday after 6 PM,” “until I tell you otherwise,” or “the remainder of this conversation.”

**Recommendation:** Replace `ttl_hours` as the sole representation of time.

| Constraint | Representation |
|---|---|
| Relative duration | Duration in seconds |
| Absolute expiration | Timezone-aware timestamp |
| Start and end | Time interval |
| Recurring preference | Recurrence and time window |
| Conversation lifetime | Session scope |
| Request count | Remaining applicable requests |
| Indefinite preference | Explicit cancellation or replacement |

Interpret the expression, then resolve it against a trusted clock and timezone in application code. For ambiguous periods such as *tonight* or *business hours*, use configured defaults or ask for clarification. Replace fixed-duration assertions with clock-controlled tests at different times of day, including just before midnight.

### 1.3 High — Positive preferences cannot be remembered

**Locations:** `helpers/mentions.py:89–116`; `helpers/router.py:170–189`

```python
if session_id and parsed.ttl_hours and parsed.exclude:
    mentions_mod.remember(
        session_id, parsed.exclude, parsed.ttl_hours)
```

“Stop using Venice for two hours” can be remembered. “Prefer Venice for two hours” affects only the current decision. The session store also lacks a general way to replace a preference: “Actually, use ZAI again” does not clear an earlier six-hour exclusion.

**Recommendation:** Replace the exclusion-only `_SESSIONS` list with a preference store supporting prefer, avoid, exclude, require, clear, replace, and suspend. Give each preference an identity, source, scope, creation time, validity, and conditions. Use conversation context for preferences intended to survive a framework restart. Apply a given delivery once so retries cannot extend its expiration.

### 1.4 High — “Use free models” does not actually select free models

**Locations:** `helpers/mentions.py:75–76`; `helpers/router.py:188–189`; `helpers/pool.py:8–19`; `README.md:32`

The parser recognizes the substring `free model` and sets `m.free = True`. The router then does this:

```python
elif parsed.free:
    mention_tag = ' [mention]'
```

That is the entire policy effect of this branch. It does not filter paid models, identify free models, reorder presets, inspect prices, or enforce a zero-cost requirement. `PoolEntry` lacks structured pricing data. The raw message may influence Jev incidentally, but the router provides no deterministic guarantee. A user could believe a financial restriction was honored when it was not.

**Recommendation:** Use authoritative pricing, free-tier, subscription, local-execution, and quota metadata where available. Distinguish “prefer free models” (soft ranking) from “only use free models” (hard eligibility). Unknown pricing is not free. Until enforcement is possible, explicitly report an unsatisfied restriction instead of suggesting success with a mention tag.

### 1.5 Important — Multiple instructions cannot be composed correctly

**Location:** `helpers/router.py:155–189`

```python
if excl:
    ...
elif parsed.prefer:
    ...
elif parsed.free:
    ...
```

“Exclude ZAI and prefer Venice for 2 hours” applies the exclusion but ignores the preference. A stored exclusion also prevents an unrelated new preference. Scheduled rules have the same problem: `if active.exclude` is followed by `elif active.prefer`.

**Recommendation:** Resolve current and stored instructions, filter hard restrictions and capability requirements, remove unhealthy providers, then rank remaining entries using soft preferences. Define conflict resolution and report which instructions could not be met. Independent `if` statements fix part of the symptom, but the overall order of evaluation also matters.

### 1.6 Important — Provider aliases are inferred too aggressively

**Location:** `helpers/mentions.py:39–59`

```python
for tok in re.split(r'[_.\-]+', name):
    if len(tok) >= 3:
        m.setdefault(tok, name)
```

`zai_coding` produces `zai` and `coding`, `lm_studio` produces `studio`, and `a0_venice` produces `venice`. “Use coding conventions consistent with the project” can therefore boost `zai_coding`. Shared aliases silently select the first provider encountered.

**Recommendation:** Resolve targets against the live catalog, exact normalized names, and explicitly declared aliases. Require a clear routing instruction and refuse to silently choose between ambiguous targets. Test ordinary prose, quotations, examples, and provider names that share words.

### 1.7 Important — Configurable schedules do not honor timezones

**Locations:** `helpers/schedules.py:16–23, 46–53, 93–103`; `routing-policy.yaml:15–29`; `tests/test_schedules.py:66–103`

The YAML windows are genuinely configurable. However, `timezone` is explicitly informational: `active_schedule()` uses `datetime.now()` without converting to the schedule's timezone.

Overnight weekday windows have a second ambiguity. For Friday 22:00–06:00, the code checks the current weekday separately from the wrapping time. Saturday at 02:00 fails a Friday-only day check, while Friday at 02:00 can match. That is wrong if the intended rule is Friday night through Saturday morning.

**Recommendation:** Evaluate timezone-aware datetimes using `zoneinfo`. Define whether overnight windows belong to their start date, and test daylight-saving transitions. First-match-wins is a documented choice, not itself a defect; make priority or composition explicit if overlapping rules are needed.

### 1.8 Important — Task classes and profile choices are hardcoded in several places

| File | Lines | Behavior |
|---|---:|---|
| `helpers/signals.py` | 34–43 | Eight task classes and their definitions |
| `helpers/preselect.py` | 16–25 | Fixed fallback, confidence threshold, and four mappings |
| `helpers/preselect.py` | 252–266 | Separate five-choice classification question |
| `helpers/dynamic_switch.py` | 14–24 | Another copy of the task-to-profile mappings |
| `helpers/gate.py` | 6–16 | Another mapping, plus `context_overflow` to `tiny-local` |

The recurring dictionary is:

```python
{
    'coding': 'developer',
    'research': 'researcher',
    'security': 'hacker',
    'testing': 'test-engineer',
}
```

The code checks whether a mapped profile exists, but that is not the same as discovering which available profile best fits a task. A newly installed specialist cannot be selected through these mappings unless the source changes. Writing and operations are separate classes in the main judgment but fall under `other` during preselection. The independent definitions can drift.

**Recommendation:** Build profile alternatives from the available profiles and their descriptions, subject to authorization and manual selection. Ask which available profile best fits the user's request, then validate the answer against the offered choices. If a taxonomy remains useful for routing and reporting, maintain it in one configurable registry. Use the effective framework default or an explicit plugin fallback rather than relying exclusively on `DEFAULT_PROFILE = 'agent0'`.

### 1.9 Important — The trivial-message fast path depends on English keywords

**Location:** `helpers/fastpath.py:3–35`

A message up to 240 characters with no recognized task hint, URL, code marker, or attachment can be treated as trivial. “Prove the Riemann hypothesis,” “Derive the equations of motion,” “Audit this entire repository,” “Solve this differential equation,” and substantial non-English requests can slip through. Conversely, the substring `test` in `latest` can trigger unnecessary classification.

**Recommendation:** Invert the heuristic. Skip classification only on strong evidence of a greeting, acknowledgment, or simple conversational response without active work or routing implications. For ambiguous follow-ups like “continue,” consider prior task context. Keep the fast path, but do not equate unrecognized wording with low complexity.

### 1.10 Moderate — Preset names and local providers carry hardcoded assumptions

**Locations:** `helpers/policy.py:13–17, 31–56`; `helpers/local_model_tracker.py:25–38`; `helpers/gate.py:12`

The default orders include `Fast`, `Efficiency`, `Default`, `Unhinged`, `Local`, and `Power`. The built-in aliases equate `fast` with `efficient` or `efficiency`, and `power` with `highpower`. Those names may describe distinct presets in a different installation. Local tracking uses `LOCAL_PROVIDERS = {'lm_studio'}`; other local providers are not recognized through that mechanism. Context pressure is tied to the `tiny-local` profile.

**Recommendation:** Keep configurable startup defaults, but use stable preset identities and explicit aliases. Determine local execution from provider metadata or configuration. Make the context-pressure response configurable rather than always mapping it to a named profile.

**What to keep:** Stable responsibilities, output schemas, validation rules, and safety boundaries belong in code. Provider examples in documentation, test fixtures, and commented YAML are not runtime hardcoding. **Hardcode the mechanism and invariants. Configure or interpret the user's preferences.**

---

## 2. Velocity optimizations

The highest-value work is reducing the operations performed before the selected model can begin answering. These findings are based on execution paths and operation counts. I did not obtain production latency measurements, so the priorities below are estimates, not measured savings.

### 2.1 High — Avoid multiple Jev judgments for the same message

**Locations:** `extensions/python/user_message_ui/_10_jev_preselect.py:215–228`; `extensions/python/user_message_ui/_20_jev_dynamic_switch.py:269–286`; `_10_jev_route.py:496–515`; `helpers/router.py:247–257`; `helpers/signals.py:229–282`

The plugin can classify a new message for profile preselection and then again for model routing. On eligible subsequent messages, dynamic switching can similarly perform a judgment before routing. These paths ask overlapping questions about the same message.

```text
Current:       user → profile judgment → routing judgment → selected model
Recommended:   user → shared judgment → profile and routing policies → selected model
```

**Recommendation:** Introduce a message-scoped judgment keyed by a reliable delivery identity. Share task class, complexity, vision requirements, and routing intent where compatible. Align the currently different task taxonomies before sharing answers. If the profile changes, refresh only the inputs dependent on the new profile or candidate set. Measure classifier calls per delivery and time before model dispatch.

### 2.2 High — Eliminate repeated policy parsing

| Location | Operation |
|---|---|
| `_10_jev_route.py:429–470` | Auto-wire and raw policy fingerprint |
| `helpers/auto_wire.py:67–68` | Load orders and pinned bands |
| `helpers/router.py:134–156` | Load provider rules, orders, tuning, and schedules |
| `helpers/eligibility.py:23–35` | Parse provider rules |
| `helpers/policy.py:103–129` | Parse band orders |
| `helpers/schedules.py:25–53` | Parse schedules |
| `helpers/tuning.py:203–220, 247–284` | Read orders, auto-tune status, and pins |

On a normal uncached path with auto-tuning enabled, the same policy can be parsed roughly **eight times**, plus a raw-byte read for the cache fingerprint, before considering writes. Even cache hits incur some of this work. Concurrent edits can also expose one decision to different policy revisions.

**Recommendation:** Parse once per revision. Pass a shared immutable snapshot into the policy components:

```python
@dataclass(frozen=True)
class PolicySnapshot:
    revision: str
    provider_rules: ProviderRules
    band_orders: BandOrders
    schedules: tuple
    pinned_bands: frozenset
    auto_tune: bool
```

Invalidate after successful writes and detect external edits using file metadata and content revisions. Re-evaluate active time windows against the current clock, even when the file is unchanged.

### 2.3 High — Stop checking SQLite migrations on every operation

**Locations:** `helpers/telemetry.py:49–80`; `helpers/router.py:55–75`; `helpers/tuning.py:261–271`; `_10_jev_route.py:375–387`; `helpers/webui_data.py:17–24`

Every `init_db()` opens a connection, executes schema creation, performs **17** individual column checks, and commits. Each check runs `PRAGMA table_info(...)` independently. When a tuning read, decision write, and actual model-call write all run, these three paths can account for **51 schema inspections**.

**Recommendation:** Separate schema initialization from ordinary access. Run migrations once per database creation, replacement, or upgrade. Use SQLite `user_version` or an equivalent marker and inspect each table once during migration. For concurrent workloads, evaluate WAL, busy timeouts, controlled batching, and a dedicated writer with clear connection ownership. Keep circuit-breaker feedback immediate even if database writes become asynchronous.

### 2.4 Important — Cache reusable inputs without freezing live decisions

**Location:** `_10_jev_route.py:417–494`

Before checking `DECISION_CACHE`, the hook extracts and hashes text, loads and fingerprints the pool, runs auto-wiring, reads and hashes session exclusions, resolves configuration and profile values, and reads and hashes the policy. A hit saves the judgment and some policy work, but much configuration work remains. Reusing the final decision also creates the defects in §3.2.

| Cache | Lifetime | Invalidation |
|---|---|---|
| Preset catalog | Configuration revision | Preset or description change |
| Policy snapshot | Policy revision | Policy change |
| Semantic judgment | Message delivery | Relevant message or context change |
| Health and availability | Live or short-lived | Breaker and provider events |
| Tuning statistics | Telemetry revision | New relevant outcome |

**Recommendation:** Cache expensive reusable facts. Re-evaluate cheap, time-sensitive eligibility conditions before each dispatch.

### 2.5 Important — Auto-wiring runs on every model call

**Locations:** `_10_jev_route.py:429–447`; `helpers/auto_wire.py:54–120`

Synchronization runs even when presets are unchanged. The comments explain that this repairs external policy edits, so a pool-only fingerprint would be insufficient.

**Recommendation:** Guard synchronization using both preset and policy revisions. Update the recorded revision after a successful write. Preserve a manual repair operation and, if needed, a low-frequency consistency check. This keeps external edit detection without putting all maintenance on every model call.

### 2.6 Important — Remove redundant tuning queries and calculations

**Location:** `helpers/tuning.py:67–122, 247–284`

```python
stats = tel_mod.preset_call_stats(conn, limit=limit)
band_stats = tel_mod.band_preset_call_stats(conn, limit=limit)
```

`suggest_band_orders()` uses per-band statistics whenever a per-band dictionary is supplied, even when it is empty. Global statistics are not used for ranking on that path. The sort key also calls `order.index(p)` repeatedly, membership checks scan lists, and qualification is calculated twice.

**Recommendation:** Skip the global query in band-only mode, cache rankings until their inputs change, precompute positions, use sets for membership, and partition qualified presets in one pass. Prioritize query reuse over small list optimizations unless the catalog is large.

### 2.7 Important — Synchronous debug logging on the routing path

**Locations:** `helpers/signals.py:8–18`; `helpers/preselect.py:28–36`; `_10_jev_route.py:26–37, 402–405, 476–518`

Repeated `open(DEBUG_LOG, 'a')` calls occur inside asynchronous hooks for routine entry, configuration, cache, and observability messages. The routing module also logs at import.

**Recommendation:** Centralize logging with adjustable verbosity, a reusable handler, rotation, retention limits, and error redaction. Default routine debug logging to off, avoid building disabled payloads, and consider buffering or queuing if profiling justifies it.

### 2.8 Important — Reuse the TypeSafe client consistently

**Locations:** `helpers/jev.py:150–183`; `extensions/python/user_message_ui/_10_jev_preselect.py:215–217`; `extensions/python/user_message_ui/_20_jev_dynamic_switch.py:271–273`

Dynamic switching uses the bounded `jev_mod.get_client()` cache. UI preselection constructs an `AsyncTypeSafeClient` directly.

**Recommendation:** Use one client factory for compatible execution paths. Respect event-loop ownership, separate credentials and timeout settings, and close evicted clients where the SDK supports it.

### 2.9 Important — Reduce unnecessary judgment payloads

**Locations:** `helpers/signals.py:46–108, 121–150`; `helpers/router.py:136–139, 247–257`

`preset_fit` is requested for two or more distinct alternatives even when fit-aware selection is off. `profile_match` is requested when an agent profile exists, although the main routing policy does not use it to select a model. Descriptions may appear in both criteria and state.

**Recommendation:** Request only outputs needed by enabled features or explicit telemetry. Avoid duplicate descriptions and unavailable alternatives. Preserve observability intentionally. Reducing unnecessary questions also limits the cases in which a missing optional output invalidates an entire response.

### 2.10 Important — Bound the total time spent waiting for Jev

**Locations:** `helpers/signals.py:229–278`; `helpers/jev.py:186–212`; `README.md:82–83`

An initial judgment and one timeout retry can consume roughly ten seconds of timeout allowance at the documented five seconds per attempt. An earlier profile judgment can add another budget. `jev.query()` accepts `timeout_s` but does not apply it directly; the outer `asyncio.wait_for()` and SDK timeout have different owners.

**Recommendation:** Set an end-to-end deadline. Retry only transient failures while time remains and the service appears healthy. Consider a separate breaker for the classifier so a sustained outage does not force each message through the full wait.

### 2.11 Moderate — Improve WebUI refresh efficiency

**Location:** `webui/jev-router-panel.html:801–857, 936–949, 1215`

Auto-refresh requests statistics, breaker state, tuning data, and presets every 20 seconds: approximately **12 reads per minute** per continuously refreshing panel. Statistics and breaker reads are sequential. DOM signatures reduce redraws but not the work performed to fetch unchanged data.

**Recommendation:** Fetch independent data concurrently or consolidate panel reads. Refresh presets only on revision changes, suspend hidden panels, prevent overlapping cycles and stale responses, and preserve unsaved edits after focus changes. Consider event-driven updates if polling remains costly.

### 2.12 Moderate — Normalize each message once

**Locations:** `helpers/messages.py:23–53, 60–92`; `_10_jev_route.py:419–422, 498–500`; `helpers/router.py:108, 168`

The hook scans history forward for the last human text and separately for images. Text extraction and hashing are repeated across the hook and router.

**Recommendation:** Construct one `RoutingInput` containing delivery ID, authored text, digest, current attachments, relevant context, effective profile, and session ID. Locate the current authored message from the end and obtain its attachments in the same pass. This matters most in long conversations.

### Velocity optimization priorities

| Rank | Optimization | Expected benefit | Effort |
|---:|---|---|---|
| 1 | Share compatible Jev judgments | Very high on eligible messages | Medium–high |
| 2 | Cache policy and preset snapshots | High for recurring local overhead | Medium |
| 3 | Separate SQLite initialization from access | High for recurring database overhead | Low–medium |
| 4 | Correct and restructure decision caching | High, plus correctness | Medium–high |
| 5 | Bound total classifier waiting | High during degradation | Medium |
| 6 | Avoid repeated auto-wiring and tuning | Medium–high | Medium |
| 7 | Centralize logging | Medium | Low |
| 8 | Reuse clients and minimize payloads | Medium | Low–medium |
| 9 | Improve polling | Medium for active panels | Medium |
| 10 | Optimize message scans and lists | Workload-dependent | Low |

Benchmark trivial messages, ordinary messages, hits, misses, first-message preselection, and degraded services separately. Capture median and p95 latency, classifier calls per delivery, policy parses, schema checks, and event-loop delay before and after changes.

---

## 3. Garbage and broken code

### 3.1 High — Preset selection overwrites the task classification (reproduced)

**Locations:** `helpers/signals.py:159–224`; `tests/test_signals.py:292, 301`

The parser assigns `choice = tc['choice']`, later reuses the variable for `choice = fa.get('choice')`, and ultimately returns `Signals(task_class=choice, ...)`.

```text
Expected: ('coding', 'Default')
Actual:   ('Default', 'Default')
```

The second failing test shows that even an invalid fit choice, `Ghost`, replaces `coding`. Task telemetry, delegation mapping, and routing explanations can all become incorrect. The fit question can still be asked when fit-aware selection is off.

**Recommendation:** Use `task_choice` and `fit_choice` independently. Validate each against its own offered options. Return `task_class=task_choice` regardless of optional fit parsing. **Fix this first:** two tests already reproduce it, and the correction is small.

### 3.2 High — The decision cache can ignore time, health, and vision requirements

**Locations:** `_10_jev_route.py:448–500`; `helpers/pool.py:65–74`; `helpers/router.py:154–199`

The key includes session ID, text digest, pool fingerprint, session exclusions, agent profile, Jev model, observability flags, and policy content revision. Important inputs are missing:

| Missing input | Possible consequence |
|---|---|
| Active schedule or next boundary | A daytime route remains usable at night. |
| Circuit-breaker state | A tripped provider is reused. |
| Attachments | Identical text with a new image reuses a non-vision selection. |
| Preset descriptions | Edited definitions do not invalidate fit judgments. |
| Fit-enabled flag or confidence floor | Changes to fit policy do not take effect. |
| New tuning evidence | A failing or recovering model retains its earlier ranking. |
| Delivery identity | Two distinct messages with identical text reuse a decision. |

Time passes without a change to the YAML hash. Cache hits return before schedule and breaker evaluation, and attachment detection occurs after the lookup.

**Recommendation:** Cache the semantic judgment rather than indefinitely trusting the final provider. Recheck current schedules, restrictions, health, preferences, and capabilities before applying a route. Include descriptions in the relevant catalog revision, use delivery identities, and establish expiration boundaries. No cache hit should bypass a mandatory constraint.

### 3.3 High — Fallback can bypass hard exclusions

**Locations:** `helpers/router.py:215–226, 258–269, 312–318, 324–353`; `_10_jev_route.py:539–547`; `helpers/policy.py:148–153, 223–231`

Returning `model=None` retains the framework model. That is a reasonable availability fallback only if the model is eligible. Suppose the framework uses Provider A and the user excludes it. If Jev fails or the eligible pool is empty, retaining the existing model can still send the request to A. A mandatory vision or schedule restriction can fail similarly.

**Recommendation:** Separate selection failure from constraint failure. If the judge is unavailable but permitted candidates remain, use a deterministic eligible candidate. If none remain, report the conflict and prevent prohibited dispatch through a supported framework mechanism. Validate the existing framework model before retaining it.

### 3.4 High — Message extraction can discard the actual instruction

**Location:** `helpers/messages.py:60–92`

```python
candidate = text.split('[PROTOCOL]', 1)[0].split('[EXTRAS]', 1)[0].strip()
```

For a wrapper beginning with `[PROTOCOL]` and containing the user's message afterward, the candidate becomes empty. JSON and regex recovery cannot recover content already discarded. The frequency of this input shape at the live hook was not verified.

**Recommendation:** Prefer structured framework fields. When parsing text wrappers, identify the authored message before removing protocol and extras. Cover leading and trailing protocol sections, multiple envelopes, voice prefixes, multipart content, literal markers, and tool results resembling user commands. Quoted or tool-generated instructions should not change preferences.

### 3.5 Important — Image handling can attach old context to a new request

**Location:** `helpers/messages.py:23–53`

`has_image_parts()` scans all human messages in history. One old image can mark unrelated later requests as having attachments. Meanwhile, `last_human_text()` ignores messages without text, so an image-only delivery can be paired with earlier text.

**Recommendation:** Extract text and attachments from the same delivery before cache lookup. Treat historical images as a separate context requirement when relevant.

### 3.6 Important — Cached routes lose the complexity band

**Locations:** `_10_jev_route.py:475–491, 525–538`; `helpers/telemetry.py:323–342`; `helpers/tuning.py:247–284`

The cache stores the entry and reason but reconstructs hits with `band=''`. That empty string reaches instrumentation. The per-band query excludes SQL `NULL`, not empty strings, so hits can accumulate in an unintended empty band rather than informing the correct ranking.

**Recommendation:** Preserve an immutable decision record with preset identity, band, rule, attribution, revision, and expiration. Equivalent hit and miss paths should produce equivalent call telemetry. Use `NULL` for genuinely unknown bands.

### 3.7 Important — Usage, cost, and local-model telemetry are discarded

**Locations:** `helpers/call_tracker.py:124–143`; `_10_jev_route.py:298–306, 326–332, 337–381`; `helpers/telemetry.py:137–172`

The tracker extracts usage, and the callbacks accept usage, fallback, cold-start, context pressure, context size, and token estimates. The callbacks forward only a subset to `_on_call_outcome()`. The final call insert supplies provider, preset, status, duration, error, fallback source, and band. The ordinary path omits usage, cost, and local metrics despite the schema supporting them.

**Recommendation:** Pass one typed outcome through all layers rather than expanding the positional signature. For example:

```python
@dataclass
class CallOutcome:
    provider: str
    preset: str
    success: bool
    duration: float
    usage: dict
    band: str | None
    fallback_from: str | None
    local_metrics: dict
```

Include errors and other required fields in the production contract. Persist validated values; keep missing measurements unknown instead of manufacturing zeros. Test from a simulated provider response through to the stored row.

### 3.8 Important — Local cold-start monitoring times wrapper construction

**Locations:** `helpers/router.py:227–241, 320–337`; `helpers/local_model_tracker.py:48–78`

```python
start = record_call_start(provider)
model = model_factory(entry)
record_call_outcome(provider, start, True, None)
```

The factory constructs a wrapper. Actual inference occurs later. A local model may load only on the first inference, so the tracker can count a fast success before the real request starts.

**Recommendation:** Instrument the actual request. Separate construction, time to first token where available, total inference duration, failure, and cancellation. Track warm state by provider and model, not provider alone.

### 3.9 Important — Context pressure does not measure the full request

**Location:** `helpers/router.py:274–294`

`estimated_tokens = max(1, len(clean) // 4)` measures only current text. It excludes the system prompt, conversation history, tool results, memory, documents, and reserved output capacity. A near-full context can end with the one-word message “continue.” The code also replaces `sig.task_class` with `context_overflow`, then relies on the ordinary delegation threshold.

**Recommendation:** Use a prepared-request token count or compatible full-request estimate. Keep context capacity separate from semantic task class and enforce it through eligibility or context management.

### 3.10 Important — Callback compatibility can silently drop telemetry

**Location:** `helpers/call_tracker.py:124–162`

`_accepts_wide()` returns true for nine or more positional parameters, but `_report()` supplies twelve arguments. Fixed signatures with nine, ten, or eleven slots can raise `TypeError`, which is swallowed. The current primary callbacks accept twelve; this is a compatibility defect, not evidence that all current calls fail.

**Recommendation:** Use the typed outcome from §3.7 with explicit legacy adapters. If positional compatibility remains, check the actual invocation shape during instrumentation instead of inspecting the signature on every completed call.

### 3.11 Important — Preselection may block later dynamic switching

**Locations:** `extensions/python/user_message_ui/_10_jev_preselect.py:243–280`; `extensions/python/user_message_ui/_20_jev_dynamic_switch.py:157–194`; `helpers/dynamic_switch.py:132–140`

Preselection can automatically assign a non-default profile, such as `developer`. The switching hook treats non-default selections as manual unless they match its last recorded switch. The inspected preselection assignment does not record the choice as a dynamic-switch target. An automatic selection can therefore look like a manual lock.

**Recommendation:** Record provenance explicitly: manual, preselected, dynamically selected, or framework default. Only a genuine manual choice should create a persistent manual lock. Confirm this risk with an integrated hook-sequence test against the deployed framework.

### 3.12 Important — Dynamic switching has an additional dependency

**Locations:** `helpers/dynamic_switch.py:51–64, 214–240`; `README.md:41–44`

Switching requires `dynamic_switch_enabled` and `delegation_mode == 'auto'`. Changing the main profile and directing delegation to a subordinate are different operations. Users may want automatic main-profile switching with advisory delegation. The README feature description does not adequately explain this coupling.

**Recommendation:** Decouple the switches unless there is an architectural requirement. Otherwise, expose the dependency in the UI and documentation and test the settings matrix.

### 3.13 Important — Policy writes can overwrite settings

**Locations:** `helpers/webui_data.py:67–93`; `api/routing_policy.py:18–23, 45–55`; `helpers/tuning.py:126–162`

`write_provider_rules()` reads the policy before acquiring `_POLICY_LOCK`. Concurrent edits can start from the same stale document and overwrite each other despite atomic file replacement. A malformed policy can be replaced with defaults. A valid partial policy missing `provider_rules` can fail to update. Missing or incorrectly typed exclusions become an empty list, and `bool('false')` is true.

**Recommendation:** Use one policy repository. Acquire the lock before reading, and hold it through validation, modification, and atomic replacement. Reject malformed writes rather than clearing restrictions. Preserve unrelated keys and consider revision checks for stale UI edits.

### 3.14 Important — Auto-wiring does not repair every incomplete band

**Location:** `helpers/auto_wire.py:67–100`

The code builds a union of preset names across all bands. A preset present only in light is considered wired even if it is absent from medium and heavy. That does not satisfy an every-preset-in-every-unpinned-band contract. The existing idempotence example in `tests/test_auto_wire.py:67–81` also uses different subsets, so the intended contract needs an explicit decision.

**Recommendation:** If completeness is required, compute additions and removals per unpinned band, preserve pins, and report per-band differences. If deliberate subsets are allowed, document that and distinguish missing-by-design from newly discovered presets.

### 3.15 Moderate — Preset metadata contract mismatch (two reproduced failures)

**Locations:** `helpers/signals.py:108–150`; `tests/test_pool.py:151`; `tests/test_router.py:256`

`available_models` is omitted unless there are at least two presets and every preset has a nonempty description. One failing test expects a single described preset. Another expects a three-preset snapshot that the current quality floor suppresses.

**Recommendation:** Define one metadata contract. Include needed technical capability data independently of optional descriptions. Supply descriptions when present and request comparative fit only when there are meaningful alternatives. Align both implementation and tests with that contract; do not simply remove failing assertions.

### 3.16 Moderate — Duplicate WebUI resources and contradictory tests (reproduced)

**Locations:** `webui/config.html`; `plugin/webui/config.html`; `webui/jev-router-panel.html`; `tests/test_panel_consistency.py:8–41`

The two tracked config files were byte-identical by SHA-256. The nested `plugin/webui/jev-router-panel.html` was missing. The consistency test describes the nested tree as a legacy snapshot, requires its presence in one test, and checks it only if present in another. The failing assertion was `canonical panel copy missing`.

**Recommendation:** Maintain one canonical runtime source. If packaging no longer needs the nested tree, retire it after checking consumers and test the real render path. If required, generate the snapshot during packaging and verify the artifact. The missing snapshot alone does not prove a broken live panel.

### 3.17 Cleanup — Dead code and simplification candidates

| Location | Finding | Recommendation |
|---|---|---|
| `_10_jev_route.py:22, 446–447` | `_LAST_WIRE_FP` is assigned but not used as a synchronization guard. | Remove or replace with the composite revision guard. |
| `_10_jev_route.py:496, 517, 549–554` | `advice_pending` is a single-value dictionary. | Use a local variable. |
| `helpers/policy.py:154` | `by_preset` is built but unused. | Remove it. |
| `helpers/fastpath.py:13` | `migrate` occurs twice. | Remove the duplicate. |
| `helpers/fastpath.py:5` | `~~/~` appears to be a typo for `~~~`. | Correct and test tilde fences. |
| `helpers/local_model_tracker.py:55` | `state = get_state(provider)` is not read. | Keep initialization if needed; remove the unused binding. |
| `helpers/jev.py:215–230` | No in-project production caller identified for `result_cards()`. | Check external compatibility before removal. |
| `helpers/jev.py:186` | `query()` accepts an unused `timeout_s`. | Clarify timeout ownership or retire the argument compatibly. |
| `helpers/preselect.py:97–158, 237–329` | Tuple and outcome decision flows duplicate behavior. | Use a single implementation with adapters where required. |
| `helpers/signals.py`, `helpers/preselect.py`, route hooks | Repeated debug-log implementations. | Centralize logging. |
| `helpers/gate.py`, `helpers/preselect.py`, `helpers/dynamic_switch.py` | Repeated profile mappings. | Use one profile registry. |

Do not remove legacy model wrappers, preset formats, or callback adapters solely because they look old. Verify consumers and compatibility requirements first.

### 3.18 Cleanup — Shadow mode has no prediction producer

**Locations:** `helpers/router.py:122–132`; `helpers/telemetry.py:63, 91–98`; `helpers/webui_data.py:323–335`; `api/routing_shadow.py:17`; `webui/config.html:131–132`

The router explicitly acknowledges that no current path supplies a second independent prediction. The flag, checkbox, database field, report, endpoint, and cache-key participation remain. The UI discloses the limitation, but an interactive checkbox for unavailable functionality is confusing.

**Recommendation:** Either implement independent shadow prediction or retire the active control and unnecessary routing work while preserving historical reporting compatibility. Defer new prediction work until core routing and telemetry are trustworthy.

### 3.19 Cleanup — Documentation describes retired behavior

**Locations:** `README.md:54–57, 62–65`; `helpers/router.py:152–153`; `tests/test_dial_removal.py:1–52`

The README describes a cost-saver, balanced, and max-quality performance dial. The router says band orders are the sole ranking authority, and tests prohibit production dial references. The README also describes fingerprint-triggered auto-wiring, whereas synchronization runs on every eligible model call.

**Recommendation:** Align documentation with actual behavior for the dial, wiring frequency, conversational preference limits, free-model enforcement, switching prerequisites, token and cost telemetry, and schedule timezone support.

---

## Confirmed failing tests

The original review ran `/usr/local/bin/python -m pytest -q` from the project checkout. The suite returned exit code 1: **5 failed, 729 passed in 23.49 seconds**.

| Test and assertion location | Observed failure | Classification |
|---|---|---|
| `test_parse_reads_valid_fit_and_profile` — `tests/test_signals.py:292` | `Default` replaced `coding`. | Production parser defect |
| `test_parse_rejects_fit_outside_options` — `tests/test_signals.py:301` | `Ghost` replaced `coding`. | Same parser defect |
| `test_build_state_includes_description_when_present` — `tests/test_pool.py:151` | Missing `available_models` key. | Metadata contract mismatch |
| `test_router_passes_pool_snapshot_to_jev` — `tests/test_router.py:256` | Expected three-model snapshot was absent. | Metadata contract mismatch |
| `test_canonical_panel_copies_are_byte_identical` — `tests/test_panel_consistency.py:28` | Required nested panel snapshot was absent. | Packaging/test contract mismatch |

These five failures fall into three groups. Other findings above are source-based observations and risks, not additional failed tests.

## Recommended implementation roadmap

### Phase 1 — Restore correctness (immediate)

- [ ] Fix the `choice` collision in `signals._parse()`.
- [ ] Resolve metadata and panel snapshot contracts and their failing tests.
- [ ] Prevent cache hits and fallbacks from bypassing exclusions, schedules, and breakers.
- [ ] Restore band attribution on hits and normalize messages and attachments together.

**Exit criterion:** The suite passes against agreed behavior, with regression tests for the newly identified boundary cases.

### Phase 2 — Generalize conversational preferences (very high)

- [ ] Introduce validated preference objects, semantic extraction, and timezone-aware validity.
- [ ] Support simultaneous restrictions, preferences, scope, cancellation, and replacement.
- [ ] Add reliable pricing and capability metadata and centralize profile discovery.

**Exit criterion:** New phrasing, providers, presets, and temporal expressions work without adding example-specific branches.

### Phase 3 — Improve velocity (high)

- [ ] Establish baseline measurements and share compatible Jev judgments.
- [ ] Cache policy and preset revisions; avoid unchanged wiring and redundant tuning queries.
- [ ] Separate migrations from ordinary queries, centralize logging, and set a total routing deadline.

**Exit criterion:** Demonstrably lower routing latency, request counts, repeated reads, schema checks, and event-loop blocking without weakening correctness.

### Phase 4 — Repair observability (high)

- [ ] Carry usage, cost, and local metadata through the callback pipeline.
- [ ] Measure real inference and full-request context pressure.
- [ ] Track profile provenance, expose unsatisfied constraints, and make shadow mode functional or explicitly inactive.

**Exit criterion:** Reports distinguish selection, actual execution, and measured provider outcomes.

### Phase 5 — Remove accumulated debris (medium)

- [ ] Remove confirmed unused code and consolidate policy access, mappings, and logging.
- [ ] Resolve resource duplication and retire compatibility paths only after checking their consumers.
- [ ] Correct the documentation and add behavioral and performance regression checks.

## Recommended long-term architecture

Separate **understanding what the user wants** from **deciding whether and how the request can be fulfilled**.

```text
                      User message
                           │
                Message normalization
                           │
               Shared semantic judgment
        task, intent, time, profile, capabilities
                           │
               Validation and resolution
                           │
          ┌────────────────┴────────────────┐
          │                                 │
   Preference store                  Policy snapshot
    scope / expiry                 static / scheduled
          │                                 │
          └────────────────┬────────────────┘
                           │
                    Eligibility checks
           hard limits, health, cost, context
                           │
                         Ranking
         preferences, fit, bands, performance
                           │
                Validated model selection
                           │
                        Execution
                           │
                  Real outcome telemetry
```

Jev can interpret the language. Application code should validate the interpretation, manage time and state, enforce restrictions, and document the result.

## Final assessment

**I would not start over.** Keep the modular policy components, extensive tests, model instrumentation, bounded caches, and configurable ranking. The main weakness is translating example user requests directly into program behavior rather than implementing the underlying capability.

1. **Generalize instruction interpretation.** Avoid encoding user phrasing or arbitrary time assumptions in Python.
2. **Perform expensive work once.** Share judgments, configuration snapshots, and schema initialization while rechecking live eligibility.
3. **Make routing claims verifiable.** If the router reports an exclusion, zero-cost selection, context warning, or cost measurement, the execution path and telemetry should support the claim.

**Review limits:** The regression results are from the original checkout review using the framework interpreter. An isolated sandbox could not be provisioned. Live provider traffic, browser interaction, and production latency profiling were not verified. The optimization priorities are estimates, not measured speedups. This report records recommendations; it does not implement changes to the plugin.
