# jev_router

Jev Router **0.9.3** selects Agent Zero model presets per message using TypeSafe Jev judgments and routing policies. Mandatory restrictions can block dispatch; routing instructions that cannot be verified ask for clarification instead of guessing.

No other plugins are required: the plugin bundles its own Jev helper, and its lifecycle hook installs `typesafe-sdk==0.6.0` into the framework Python environment.

## Setup

1. **Install** the plugin through the Agent Zero Plugin Manager. On install, `hooks.py:install()` restores live runtime files first, then runs `pip install typesafe-sdk==0.6.0` (safe to rerun; `uninstall()` keeps the shared package).
2. **Open Settings**: Agent Zero **Settings → External → Jev Router → Settings**. Project- and agent-profile-scoped overrides are supported.
3. **Add your TypeSafe API key** (one of):
   - Paste it into the **TypeSafe API key** field (masked input with show/hide), or
   - Leave the field blank and set `TYPESAFE_API_KEY` in Agent Zero's secrets or environment — the blank field falls back to it.
   - Need a key? Use the **Get API key** link in the settings UI or visit <https://console.typesafe.ai/>.
4. Done. The first routed chat message confirms it in the debug log and telemetry DB.

**Routing on/off** has two levels: the master `enabled` setting, and a per-chat switch shown in the chat's model strip. Global off wins everywhere; a per-chat off affects that chat only.

**Without a key:** on a fresh install routing simply stays inactive and chats use the framework model normally — nothing is blocked. Once a key has been configured, removing it (or an unusable key) fails closed: routing blocks the turn until the key is restored or the plugin is disabled.

## Architecture

- **Hook**: intercepts `chat_model_call_before` to route the model per message.
- **Jev judgment**: classifies message complexity, task class, vision needs, delegation worthiness, preset fit, and explicit routing instructions.
- **Policy engine**: maps signals to presets using complexity bands, schedules, chat mentions and health overrides.
- **Telemetry**: logs every decision and real API-call outcome to SQLite.

## Features

### Core routing
- **Band → preset**: every preset is first-class in every band. `routing-policy.yaml` `band_orders` is the ranking truth and is re-read on every call; unknown names fall back to the built-in default orders.
- **Fast path**: only standalone greetings (hi, hello, hey, ok thanks, … up to 64 characters, no attachments) skip the Jev judgment.
- **Routing instructions**: a chat message may express a provider/preset/model or billing restriction or preference. Task and tool parameters — such as "wait 8 seconds" — are not routing directives. Instructions that cannot be verified block dispatch (`clarify_intent`).
- **Shared judgment budget**: `jev_total_budget_s` bounds profile pre-selection, routing and retries for one delivery. A finished routing call releases its deadline, so a later model call in the same message starts with a fresh budget.
- **Schedules**: time-based provider exclude/prefer (first matching window wins, midnight wrap supported).
- **Chat mentions**: per-message dials (`stop using zai`, `use venice`, `use free models`) with optional TTL (`tonight`, `today`, `for N hours`). Quoted content (fenced code blocks, comment lines, blockquotes, inline backtick spans) is stripped before parsing, so pasted policy examples or tool output cannot trigger dials.
- **Circuit breaker**: auto-excludes providers after `breaker_threshold` real failures; recovers on success or cooldown expiry.
- **Reasoning effort**: the band maps to a reasoning effort (light→low, medium→medium, heavy→high) for models whose provider accepts it; an explicit `a0_reasoning_effort` override is honored.

### Preset rate limits

Set **Requests per minute**, **Input tokens per minute**, and **Output tokens per minute** in the chat model preset editor. Jev carries those limits into the routed model, including when a routing decision is cached. Presets that point to the same provider and model share a quota bucket and use the strictest nonzero value for each limit. A value of `0` leaves that dimension uncapped unless another preset sharing the bucket sets a cap.

On Agent Zero builds with per-attempt rate-limit admission, retries also reserve capacity, and local subagents and swarm workers in the same process wait on their selected model when its bucket is full. Jev does not switch models while waiting. Per-attempt admission is an Agent Zero framework feature; updating the plugin alone does not add it to older framework builds.

### Dynamic profile switching (opt-in)
- **New-chat pre-selection**: with `chat_preselect: true` (default) Jev suggests the agent profile for a new chat. Coding, research, security and testing map to their subordinate profiles; chat, low confidence, failures, timeouts and malformed answers fall back to `agent0`.
- **Mid-chat switching**: with `dynamic_switch_enabled: true`, one Jev judgment per user message (while the chat is idle) checks the task class from message 2. A switch needs confidence ≥ `dynamic_switch_threshold`, `dynamic_switch_consecutive` matching judgments in a row, and respect for the `dynamic_switch_cooldown_seconds` per-profile cooldown.
- **Respects the user**: manual profile choices always win; only the main chat profile is switched.
- **Fail-safe**: any error keeps the current profile; decisions are logged under the `[dynamic-switch]` tag in the debug log.

### Fit-aware model selection
- With `fit_enabled: true`, Jev judges a `preset_fit` choice over the live pool (preset/provider/vision are in the judgment state). A confident fit (≥ `fit_min_confidence`, default 0.6) wins the call with a `[fit]` tag — but only when the pick is in the judged band's order, present in the filtered pool, and vision-capable. Every other case keeps the configured band decision.
- **Profile-aware judgments**: the active agent profile enters the judgment state and joins the per-session decision cache key, so cached decisions never leak across profiles.
- **Telemetry**: every decision row records `preset_fit`, `fit_confidence`, `profile_match`, and `fit_used`.

### Telemetry, auto-tune and auto-wiring
- **Real-call tracking**: every routed model is instrumented at build time. Real API outcomes (ok/fail, duration, error) feed the circuit breaker and persist to the `calls` table.
- **State-aware auto-tune**: `auto_tune` in `routing-policy.yaml`. An explicit boolean wins; a readable file with the key absent defaults **on**; a missing or malformed file fails safe to off. When on, the router ranks band orders from live call outcomes on every call (`[auto-tune]` tag in reasons).
- **Band pins**: pin a band in the panel (`pinned_bands`) to freeze its file order against auto-tune and auto-wire. There is no performance dial: band orders are the sole ranking truth.
- **Automatic wiring**: on the next routed call the router compares the live pool fingerprint with `routing-policy.yaml`, appends new presets to the **tail of every complexity band**, and prunes names no longer in the pool. One fingerprint change triggers one sync.
- **Names stay opaque**: a new preset starts as a fallback candidate; promote it in the panel or the live policy to give it a useful position. There is no task-class matching by name.
- **Idempotent and never-raise**: an unchanged policy is not rewritten, and a failed sync never breaks routing.
- **Panel visibility**: the Band Tuning card shows `+ added` / `- pruned` chips plus any presets still unwired.
- **State sidecar**: `wire-state.json` records the last applied sync and is git-ignored runtime state.
- **Delegation gate**: when `delegate_worthy >= delegation_threshold`, `advise` mode suggests and `auto` mode directs a hand-off (`JEVDIALOG` data block). Opt-in `delegation_auto_execute` (off by default) upgrades confident delegations above `delegation_auto_execute_floor` (0.8) to first-action directives, once per message. Decision rows carry `advised` / `directed` chips.
- **Shadow comparisons (opt-in)**: requires `obs_shadow_enabled` and `shadow_collection`, sampled by `shadow_fraction` (0.10) up to `shadow_capacity` (64) per band, with optional `shadow_orders`. Read-only per-chat reports; disagreement measures different choices, not answer quality.
- **Fallback and session aggregates**: `obs_fallback_enabled` and `obs_session_enabled` gate the corresponding panel reports.

### Saved preferences and storage
- `single_owner_preferences` enables remembering routing preferences (per-chat restrictions and schedules) for single-owner installations. The preference database lives in Agent Zero's user data directory.
- **Data & Storage** in settings: storage status, **Export rules (JSON)** (unencrypted — keep `jev-preferences.json` private), **Restore preferences** for retained rules, **Keep inactive**, **Permanently delete saved preferences now**, and **Delete on uninstall** / **Keep on uninstall** scheduling.
- Export produces a checksummed JSON inventory only; it cannot restore preferences.

### WebUI

- **Settings modal** (`Settings → External → Jev Router`): routing on/off, TypeSafe API key (masked, env fallback), Jev model, HTTP timeout, total judgment budget, judgment attempt, delegation threshold/mode/auto-execution/floor, new-chat profile pre-selection, dynamic profile switching (toggle, confidence, streak, cooldown), fit-aware selection (toggle, floor), circuit breaker threshold/cooldown, fallback/session/shadow observation toggles with shadow collection, fraction, capacity and per-band comparison orders, and the Data & Storage box.
- **Per-chat switch**: routing on/off for the current chat in the model strip.
- **Right-canvas panel** (`Jev Router`): Recent Decisions, Shadow comparisons · current chat, Circuit Breaker, Band Tuning, Excluded Providers, Model presets.
- **State-aware chips**: provider chips show live state (⛔ tripped / excluded / failing / healthy) with actions to reset the breaker or toggle exclusion.
- **Panel refresh**: pauses automatic polling in hidden tabs and protects unsaved drafts.
- **Endpoints**: `/api/plugins/jev_router/` `routing_stats`, `routing_breaker`, `routing_policy` (read/write/tuning/wire_sync), `routing_presets`, `routing_shadow`, `routing_kill`, `routing_key_status`, `routing_session`, `routing_fallback`, `routing_storage`.

## Configuration

### Settings (`config.json`)

| Key | Shipped default | Meaning |
| --- | --- | --- |
| `enabled` | `true` | Master on/off. |
| `jev_api_key` | `""` | TypeSafe API key; blank falls back to `TYPESAFE_API_KEY`. |
| `jev_model` | `jev-latest` | Pin a Jev version available to your account. |
| `jev_timeout` | `30` | Per-TypeSafe HTTP attempt, seconds (1–300). |
| `jev_total_budget_s` | `5.0` | Total judgment budget for one delivery, including retries (0.5–30). Unverified mandatory rules block dispatch. |
| `jev_timeout_s` | `5.0` | Maximum per judgment attempt, subject to the remaining budget and HTTP timeout. |
| `delegation_threshold` | `0.6` | Worthiness needed to recommend a hand-off. |
| `delegation_mode` | `advise` | `advise` or `auto`. |
| `delegation_auto_execute` | `false` | Opt-in first-action directives. |
| `delegation_auto_execute_floor` | `0.8` | Minimum confidence for auto-execution. |
| `chat_preselect` | `true` | Jev suggests the agent profile for new chats. |
| `fit_enabled` | `true` | Fit-aware model selection. |
| `fit_min_confidence` | `0.6` | Fit confidence floor (0–1). |
| `dynamic_switch_enabled` | `false` | Opt-in mid-chat profile switching. |
| `dynamic_switch_threshold` | `0.7` | Minimum confidence for a judgment to count. |
| `dynamic_switch_consecutive` | `2` | Matching judgments in a row required to switch. |
| `dynamic_switch_cooldown_seconds` | `30` | Minimum time between switches to the same profile. |
| `breaker_threshold` | `3` | Failures before a provider is excluded. |
| `breaker_cooldown_hours` | `1.0` | Cooldown before a tripped provider is retried. |
| `obs_fallback_enabled`, `obs_session_enabled`, `obs_shadow_enabled` | `true` | Panel report toggles. |
| `shadow_collection`, `shadow_fraction`, `shadow_capacity`, `shadow_orders` | off / `0.10` / `64` / — | Opt-in shadow sampling and its limits. |
| `single_owner_preferences` | unset | Enable remembered routing preferences. |

Optional advanced keys read from the same config: `routing_periods` (named periods offered to the judge, e.g. `{night: {window: '22:00-06:00', days: [fri], timezone: America/New_York}}`), `provider_aliases`, and `timezone`.

### `routing-policy.yaml`
- `provider_rules`: include/exclude lists.
- `band_orders`: complexity-band preference orders over presets.
- `schedules`: time-based rules.
- `auto_tune`: boolean flag for state-aware band ranking.
- `pinned_bands`: bands frozen against auto-tune and auto-wire.

### `presets.yaml`
- Re-read from disk on **every** chat model call; no server-side pool cache.
- Jev receives the eligible chat-role presets as `available_models`.
- Decision cache keys include a pool fingerprint: editing presets invalidates cached decisions immediately.

## Inspect decisions

```bash
/usr/local/bin/python /a0/usr/plugins/jev_router/report.py 20
```

Inside Agent Zero, reports use the same telemetry database as the routing hook. Outside the Agent Zero tree, pass the database path after the row limit: `python report.py 20 /path/to/jev_router_telemetry.db`.

Subcommands: `dial` (evidence summary of auto-tune, pins and preset outcomes), `percentile`, `fallback`, `session [session_id]`, `shadow`.

## Tests

```bash
cd /a0/usr/projects/jev_router && /usr/local/bin/python -B -m pytest -q tests
```

At v0.9.3 the suite is 995 passing tests. `tests/conftest.py` isolates each test file's import environment so a full run matches per-file runs.

## Safety boundaries

- The hook **never raises**.
- Embedding models are NOT routed (vector consistency).
- Disabled config (globally or for one chat) = no routing and no block.
- Dynamic switching is opt-in and never overrides a manually chosen profile.
- Two switches: the master `enabled` setting and the per-chat switch. Global off wins.
- A key that was configured and is now missing fails closed; a fresh install with no key stays inactive and does not block.

## Development

- **TDD**: failing test first, watch it fail, implement, watch it pass.
- **Helper hot reload**: the plugin registers its own watchdog on `helpers/*.py` and purges `usr.plugins` plus the plugins/extensions/API caches when a helper changes, so edits take effect without restarting Agent Zero. Extensions hot-load per chat.
- **Test isolation**: `tests/conftest.py` isolates each test file's import environment so `python -m pytest tests/` matches per-file runs (the framework `helpers` namespace package is shadowed by the plugin's regular `helpers` package once the project root is on `sys.path`).
- **Sync rule**: this canonical workspace syncs to deployed `/a0/usr/plugins/jev_router` only after tests pass. Runtime files (`routing-policy.yaml`, `config.json`) are excluded from syncs to preserve live edits; `hooks.py` backs them up and restores them across plugin updates.
