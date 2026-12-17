# G · WebUI, shadow comparisons and cleanup

[Master](00_MASTER_SPEC.md) · [ADR-09](ARCHITECTURAL_DECISIONS.md) · [Tracker](TASK_TRACKER.md)

**Objective.** Show what happened without disturbing routing. A comparison predicts a different selection, not a better answer. The experiment never controls the active path.

## G1–G2 · Panel contract

**G1.** Trace runtime references and packaging inputs for `webui/config.html`, `webui/jev-router-panel.html` and legacy `plugin/webui/`. The nested tree is ignored by default; a missing copy is not proof that the running UI is broken. Keep root `webui/` authoritative. If a distribution consumer needs a snapshot, generate it as a packaging artifact and verify its content against canonical bytes. Otherwise verify discovery and real panel rendering in `tests/test_panel_consistency.py` instead of requiring unused duplicate resources. Document the evidence before changing any assertion. Do not delete user or packaging assets automatically.

**G2 / ADR-13 - Data & Storage.** Show persistence opt-in, health, bytes and record count, retained-data notice and keep-on-uninstall default. Explain deletion scope and allow revocation. Provide portable credential-free export, validated atomic import, clear rules, recovery reset and permanent removal as distinct actions. Confirm destructive actions; cancellation changes nothing. Require authentication, CSRF protection for writes and clear error feedback. Never silently reactivate retained rules.

**G2.** In `webui/jev-router-panel.html`, use one refresh generation and at most one in-flight cycle per panel. Fetch independent reads concurrently; never replace dirty state on blur or with an older response. Suppress hidden refresh and refresh on visibility return. Invalidate preset data on revision change. Cancel timers and stale operations on teardown. Keep manual refresh, save, reset and error feedback independent. A stale policy response prompts reload/merge, not silent overwrite. Maintain keyboard controls, accessible labels, focus, announced error states and narrow-screen layout.

## G3a–G3c · Optional shadow system

**G3a — comparison.** Proposed `helpers/shadow.py` accepts a read-only snapshot: opaque decision reference, active and alternative policy revisions, eligible stable IDs, validated scores/metadata needed by the named ranking, actual selected ID and optional band. The alternative must be an allowlisted policy, not arbitrary code or a model wrapper. It can rank only the same eligible candidates. A deterministic alternate ordering of two eligible presets is a sufficient test; echoing the primary result is not. Skip a blocked request, empty evidence or unavailable alternative with a reason. Reuse existing signals; no second chat inference and no paid classification without separate authorization. Never update learning, caches of live decisions, provider health or configuration.

**G3b — bounded execution.** After primary selection, enqueue only a sampled compact snapshot without awaiting queue space, a worker or storage. Validate finite sampling fractions 0–1 and a bounded queue capacity. Disabled means no worker, classifier, enqueue or write. Require fresh explicit opt-in when upgrading a legacy inert flag, including when an old config defaulted to true. A full queue increments a drop counter; worker errors increment a separate counter. No retry storm. Start and stop resources through the plugin lifecycle, cancel outstanding work on disable and discard results for superseded jobs. Store minimal scoped comparison metadata only. No raw text, account information or credentials. Validate separation from normal telemetry writes and benchmark saturation under F1.

**G3c — reporting.** Preserve authenticated POST `/api/plugins/jev_router/routing_shadow` and existing `ok`, `shadow`, `total`, `matches`, `match_rate` compatibility fields. `api/routing_shadow.py` must resolve authorized scope even without an attached agent; missing context cannot imply enablement or unrestricted reads. Default query `{"limit":200}`; proposed bounds 1–1000, excluding booleans. Return a safe `{"ok":false,"error":"invalid_limit"}` for invalid input. Use an explicit historical view for authorized past data while collection is off. Keep legacy aggregate semantics separate from new valid-pair metrics. Existing rows with unknown provenance are historical, not fresh comparisons. Preserve CSRF protection. No state changes on report reads.

Proposed additive summary for a fixed policy-version pair and window:

```json
{"valid_pairs":10,"disagreements":3,"disagreement_rate":0.3,"skipped":2,"dropped":1,"errors":0}
```

Only valid pairs form the denominator. Show 30% here and “No data” for zero valid pairs (`null` rate). Distinguish skipped comparisons, unsampled requests, drops and worker errors. Separate measured primary outcomes from predicted alternative values. Do not show a simulated price as a charge or an agreement rate as accuracy. No promotion action. Test legacy reads, unauthorized scope, invalid input and disabled state.

## G4–G5 · Retirement and release

**G4.** Review §3.17 of the original report against current consumers. F2 owns the wiring guard, F5 deadline ownership, F7 logging, D1 mappings and E3 local state. Check remaining hook locals (`advice_pending`), `by_preset`, duplicated `migrate` and the tilde fence marker individually. Verify `~~~` blocks before simplifying. Trace `result_cards`, tuple adapters and wrapper callbacks through dynamic discovery, packaging and external APIs before retiring any; retain uncertain interfaces with a named compatibility reason. Do not combine behavior changes with dead-code removals.

**G5 / ADR-13 marketplace matrix.** Verify fresh install, later opt-in, update, disable/re-enable, container recreation with persistent storage, uninstall with default keep, explicit keep, revoked and confirmed deletion, reinstall after retention and clean removal. Test missing, corrupt and unsupported databases, denied permissions, symlinks, busy writers and unrelated sentinel files. Verify export/import round trip and invalid import rollback. Document storage, backup, recovery, deletion limits and uninstall behavior.

**G5.** Update `README.md` and release notes to match verified switching, auto-wiring, scope, cost, deadlines, real telemetry and shadow limitations. Remove stale performance-dial claims. Publish only observed speed results, separate estimates and document how to disable experiments. Run the master journey on an authorized matching runtime. Revert a faulty panel independently, disable shadow collection and preserve historical reads; never roll back active restrictions for UI convenience.

## Verification

```bash
/usr/local/bin/python -m pytest -q tests/test_panel_consistency.py tests/test_settings_ui.py tests/test_webui_data.py tests/test_routing_policy_api.py tests/test_observability.py tests/test_report.py tests/test_fastpath.py tests/test_dial_removal.py
/usr/local/bin/python -m pytest -q tests/test_shadow.py
```

The second command targets a new G3a test file. In a real browser compare requests during equal visible and hidden intervals, throttle one response past an edit, close and reopen the panel, and verify fresh values without lost edits, overlap or console errors. Check disabled, 0% and 100% sampling, a stalled worker, failed storage and shutdown. Done when the panel artifact loads, sampling never changes primary calls, reports use correct denominators and cleanup preserves consumer behavior.
