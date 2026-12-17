# A · Classification and message integrity

[Master](00_MASTER_SPEC.md) · [Task dependencies](TASK_TRACKER.md) · [Execution](IMPLEMENTATION_PLAN.md)

**Objective.** A model recommendation is not a task classification. A historical message is not a new instruction. Resolve these two boundaries before sharing judgments. Requirements below extend the master contracts; paths are relative to the checkout.

## Proposed interfaces

`RoutingInput` is one immutable, request-local view: authenticated owner, project/task if known, conversation, delivery ID, authored text, current attachment descriptors, digest, effective profile and relevant context revision. Use a stable framework delivery ID, not a text digest. Where absent, mint one at trusted ingress and propagate it for that delivery only; if propagation cannot be proven, skip reuse and non-idempotent mutations. Keep prior context separate from newly authored text. A digest includes attachment identity and type, never only an image-present flag. Never retain binary content or raw text in persisted keys.

`Signals` keeps task class, its confidence, complexity, vision requirement, delegation suitability, optional preset fit, fit confidence and profile match as independent fields. Preserve required ranges: complexity 0–2, other numeric signals 0–1, finite and non-boolean. Reject malformed required fields. Preserve neutral behavior for unknown classes, not as evidence of a trivial greeting. Ignore an absent or invalid optional result without invalidating unrelated results.

## Work and verification

| ID | Owner and exact acceptance case |
|---|---|
| A1 | `tests/test_signals.py`, `tests/test_pool.py`, `tests/test_router.py`, `tests/test_panel_consistency.py`: record revision, dirty paths, environment and failing node IDs. Distinguish assertion failures from collection or fixture problems. Do not edit tests during baseline. |
| A2 | `helpers/signals.py:159–224` `_parse`: keep separate class and fit locals. For class `coding` with confidence 0.9, a valid `Default` at 0.8 returns both unchanged; `Ghost` outside options returns no fit and zero fit confidence. Test malformed, non-finite and missing answers. |
| A3 | `helpers/signals.py:108–150`, `helpers/router.py:136–139,247–257`: pass eligible `available_models` independent of ability to compare. Include technical fields and nonblank descriptions only once; empty pool has no candidates. One described entry and a three-entry mixed pool must remain visible. Request fit only if enabled with at least two distinct eligible alternatives. Reject choices not offered. Verify the SDK request, not only intermediate state. |
| A4 | `helpers/messages.py:60–92`: prefer structured user roles and fields. Decode known envelope boundaries before extracting `user_message`; never split a literal marker inside authored text. Test leading protocol, trailing extras, voice, multipart, malformed envelopes, plain text and tool messages impersonating users. Unknown envelope provenance cannot mutate state. |
| A5 | `helpers/messages.py:23–53`, `helpers/router.py`, `extensions/python/chat_model_call_before/_10_jev_route.py`: bind text and attachments in one reverse lookup before cache access. Image-only after text returns empty authored text with the new image. Old images do not mark later independent text. Equal text on separate deliveries cannot collide in deduplication or auto-execution. |

**Existing regression oracle:** run in `tests/test_signals.py` fixture context. Do not duplicate its two existing tests.

```python
def test_fit_cannot_replace_task_class():
    for candidate, expected in [('Default', 'Default'), ('Ghost', None)]:
        parsed = signals._parse(_fit_result(fit=candidate), fit_options=['Fast', 'Default'])
        assert parsed is not None
        assert (parsed.task_class, parsed.task_class_confidence) == ('coding', 0.9)
        assert parsed.preset_fit == expected
```

## Handoff and exit

Keep legacy message helpers as adapters until callers migrate. Verify the real hook shape with synthetic deliveries on a matching instance before relying on wrapper behavior. No repeated history scan, raw-prompt logging or extra judgment for optional metadata. If SDK state fields are unsupported, record an integration blocker rather than falsely asserting they were sent. G1 owns the separate fifth historical failure.

```bash
/usr/local/bin/python -m pytest -q tests/test_signals.py tests/test_pool.py tests/test_router.py tests/test_messages.py tests/test_route_wiring.py tests/test_auto_execute.py tests/test_jev.py
```

Done when the four classification/metadata failures are accounted for, the above boundaries pass, and F1 operation counts show a single normalization per delivery. Record any unrelated baseline failures separately.
