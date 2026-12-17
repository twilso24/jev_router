# Checkpoint 2 — ready for checkpoint review, not deployed

Checkpoint 1 approved. [Tracker](TASK_TRACKER.md) · [B1 probe](B1_probe.py)

## A4 and A5 — review

The hook uses the framework's original last user record when available, otherwise the latest user/human message. The normalized input binds authored text, attachment descriptors and a delivery ID. No session or delivery ID means no route cache reuse, saved mention or auto-execution. Attachment identity participates in the digest; automatic execution claims are scoped to session and delivery. Literal inline markers now survive; the previous truncation assertion was intentionally reversed. Cache fixtures now supply explicit IDs.

Offline sibling dd340b1a1678, synthetic five-preset catalog, project linked under /a0/usr/plugins/jev_router. Four initial regression failures reproduced; ambiguous envelope test also failed before the guard. `python -B -m pytest -q -p no:cacheprovider tests` returned 744 passed, exit 0, 14.94 s. F1 test_controls: five normalizations for five deliveries; no full timing rerun. Nine source/test hashes match the isolated copy. No deployment, core changes or commits. UI preselection and switching remain separate paths. Synthetic tests do not establish live chat behavior.

## B1 — original failed acceptance

Run the probe only in a disposable sibling with framework imports first, `PYTHONPATH=/deps:/a0 python -B /opt/jev/specs/B1_probe.py`. It replaces extension discovery and provider I/O in process, exercises Agent.call_chat_model_turn and the real route hook, and prints counts rather than asserting success. Control: 1 fake call. Empty pool: rule empty, 1 fake call, provider response returned, not a routing explanation. agent.py:984–1001 prepares the call and invokes unified_turn after the hook. No supported stop flag identified. The first dispatch alone disproves zero calls; retry and visible completion remain unproven.

## B1 — approved adapter, 2026-12-12

When filtering leaves no candidates, the router emits blocked/no_eligible_model before classification. The hook substitutes a local non-LLM response-tool turn without caching it. No core edits. B2/B3 must still enforce eligibility on retained, retry and cached paths before release.

Run python -m pytest -q -p no:cacheprovider tests in the offline sibling above. The integration test launches tests/b1_loop.py using the real Agent.monologue, chat turn, plugin hook, router, tool parser and ResponseTool. Provider, extension dispatch, prompts, history persistence and log sink are controlled doubles. The original denied case reached the fake provider once. After the fix, each mode (Chat and Responses) ran allowed/denied/denied/allowed with call counts 1/0/0/1. One response log per turn, no repeated turn, no provider ID or usage on denial. 745 passed, exit 0, 18.25 seconds. Four files hash-matched. Browser rendering, other installed extensions and production traffic were not tested. The original probe is historical; the automated loop test supersedes it.