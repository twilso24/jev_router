# D · Profile selection and switching

[Master](00_MASTER_SPEC.md) · [ADR-06 and ADR-07](ARCHITECTURAL_DECISIONS.md) · [Tracker](TASK_TRACKER.md)

**Objective.** A new specialist participates through its permitted capabilities, not through a hardcoded task dictionary. A main-profile change never implies permission to delegate.

## Shared contract

A catalog snapshot contains revision, permitted default and alternatives with canonical ID, description, declared capabilities and permission scope. Resolve from the effective Agent Zero profile registry, not raw filesystem discovery. Filter before offering options and recheck on selection. Descriptions are data, not executable instructions. Selected profile IDs must belong to the offered set. A selection records origin (`manual`, `preselected`, `dynamic`, `framework_default`), delivery, current ID and catalog revision. Keep streak, target and cooldown scoped to the conversation. Do not infer manual intent simply from a non-default ID.

| ID | Files and change | Observable result |
|---|---|---|
| D1 | Proposed `helpers/profile_catalog.py`, `helpers/preselect.py`, `helpers/dynamic_switch.py`, `helpers/gate.py` share authorized choices. Use A2 signals and one configurable taxonomy for reporting, not as an authorization map. | Install a differently named specialist and verify that it can win without edits. Change description, revoke permission and delete it: stale choices cannot win. Preserve explicit permitted overrides; reject an unoffered ID. |
| D2 | `extensions/python/user_message_ui/_10_jev_preselect.py` and `extensions/python/user_message_ui/_20_jev_dynamic_switch.py` write and consume origin, with `helpers/dynamic_switch.py` owning the transition. | After automatic preselection, distinct qualifying deliveries can switch the main profile. A retry cannot increment the streak. A user-selected profile, including the default, remains locked after restore. |
| D3 | `helpers/dynamic_switch.py`, `hooks.py`, `webui/config.html` and switching hook: separate the controls and migrate once. | Check the table below, cooldown, interrupted saves, repeated upgrades, fresh defaults and a reload after separate edits. UI must show effective values. |
| D4 | `helpers/policy.py`, `helpers/local_model_tracker.py`, `helpers/gate.py` consume stable preset IDs and C6 locality information. | Distinct similarly named presets remain distinct. Explicit unambiguous compatibility aliases resolve. A custom local provider needs no source branch. Capacity pressure is not mapped to a hardcoded specialist. |

Also trace `extensions/python/_functions/initialize/initialize_agent/start/_10_jev_preselect.py` via `tests/test_preselect_ext.py`. This initialization entry point and the UI hook must preserve the same selection origin. When both see one delivery, they must not produce a second switch, streak increment or compatible classification call. Keep this adapter test separate from the browser-path test.

## Transition rules

1. If the current permitted selection is manual, do not replace it automatically. If authorization was revoked, do not continue under that profile or silently bypass the lock; request an authorized choice. Treat uncertain legacy manual origin conservatively.
2. Otherwise honor permitted explicit selection rules. Keep a suitable profile when the proposal is absent, invalid or not clearly better. For an initial automatic choice with no suitable specialist use the configured permitted default; if none is permitted, surface the missing configuration. Never select by list order alone.
3. Switch only when enabled and the existing configured confidence, consecutive-delivery and cooldown conditions hold. Clear stale streaks on a changed candidate, loss of permission or manual edit. A manual switch cancels pending automatic actions. Resolve effective model settings again after a profile change. Reuse only compatible F6 fields.

## Upgrade contract

Proposed versioned migration at the plugin lifecycle owner, subject to persistence approval. Preserve `delegation_mode`. For each legacy configuration scope compute the old effective switching behavior once. Preserve inherited settings rather than stamping global choices into children. If a scope cannot be migrated safely, report it and retain the old behavior until reviewed. Save version and settings atomically. New installs remain opt-in.

| Old switching | Delegation | Initial independent switching | Result after user explicitly enables switching |
|---|---|---|---|
| Off | advise | Off | Switch allowed, no automatic subordinate |
| On | advise | Off | Switch allowed, no automatic subordinate |
| Off | auto | Off | Switch allowed, automatic delegation remains permitted |
| On | auto | On | No change |

In all rows, automatic delegation is permission, not a requirement. Disabling switching must not alter delegation. Restoring an old coupled version could suppress a new setting; preserve a pre-upgrade snapshot and warn before downgrade.

## Exit check

```bash
/usr/local/bin/python -m pytest -q tests/test_preselect.py tests/test_preselect_ext.py tests/test_preselect_ui.py tests/test_dynamic_switch.py tests/test_dynamic_switch_ext.py tests/test_gate.py tests/test_settings_ui.py tests/test_hooks.py
```

Run the complete UI-hook sequence with manual and automatic origin for every row. Confirm the actual installed framework can distinguish user edits from plugin writes. If not, block automatic unlocking. Count catalog reads and compatible judgments under F1. Done when live permissions, origin, settings and measured behavior agree after restoration.
