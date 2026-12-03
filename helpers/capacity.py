"""Quota identity and preset limit normalization for routed chat models."""
from __future__ import annotations

from collections.abc import Iterable

LIMIT_FIELDS = ('rl_requests', 'rl_input', 'rl_output')


def quota_key(provider: object, model: object) -> str:
    """Match Agent Zero's process-wide provider\\model limiter identity."""
    return f'{provider or ""}\\{model or ""}'


def normalize_limit(value: object) -> int:
    """A non-negative integer cap; missing, malformed, or negative is 0."""
    try:
        number = int(value)
        return number if number >= 0 else 0
    except (TypeError, ValueError, OverflowError):
        return 0


def effective_limits(cfg: dict, peers: Iterable[dict] = ()) -> dict[str, int]:
    """Compute the minimum finite cap per dimension for one quota key."""
    result = {field: normalize_limit(cfg.get(field)) for field in LIMIT_FIELDS}
    for peer in peers:
        for field in LIMIT_FIELDS:
            cap = normalize_limit(peer.get(field))
            if cap and (not result[field] or cap < result[field]):
                result[field] = cap
    return result


def wait_snapshot() -> list[dict]:
    """Read live waiters on supported frameworks without creating buckets."""
    try:
        from models import rate_limit_wait_snapshot
        return rate_limit_wait_snapshot()
    except Exception:
        # Observability must not prevent older runtimes from serving stats.
        return []
