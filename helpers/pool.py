# jev_router pool loader: parse _model_config presets.yaml into typed entries.
from dataclasses import dataclass, field
from pathlib import Path

import re
import yaml


@dataclass
class PoolEntry:
    preset_name: str
    role: str          # chat | utility | embedding | vision
    provider: str
    model: str
    api_base: str = ''
    ctx_length: int | None = None
    vision: bool = False
    # Optional plain-language note the user writes in presets.yaml; flows
    # into Jev's preset_fit question so it can judge nuance, not just names.
    description: str = ''
    bands: tuple[str, ...] = ()
    billing_ref: str = field(default='', repr=False)
    # Optional structured technical evidence from routing.capabilities.
    # Partial metadata is preserved as-is; it never invents missing facts
    # and is never sent to the judge.
    capabilities: dict = field(default_factory=dict)
    preset_id: str = ''
    output_reserve: int | None = None
    output_reserve_unverified: bool = False


@dataclass
class Pool:
    entries: list[PoolEntry] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _capabilities(value) -> dict:
    """Preserve partial structured capability metadata.

    Only string-keyed primitive/list evidence is retained. Nested mappings,
    non-string keys and non-finite numbers are ignored rather than becoming
    invented or unsafe routing facts.
    """
    if not isinstance(value, dict):
        return {}
    out = {}
    for key, item in value.items():
        if not isinstance(key, str) or not key.strip():
            continue
        key = key.strip()
        if isinstance(item, (str, bool)) or type(item) is int:
            out[key] = item
        elif isinstance(item, float) and item == item and abs(item) != float('inf'):
            out[key] = item
        elif isinstance(item, list) and all(isinstance(v, str) for v in item):
            out[key] = list(item)
    return out


REPLY_LIMIT_KEYS = ('max_completion_tokens', 'max_tokens', 'max_output_tokens')


def _reply_limit(cfg: dict) -> tuple[int | None, bool]:
    """Declared per-preset reply limit, or whether it is unverifiable.

    A malformed or conflicting declaration cannot certify capacity, so it
    returns unverified and the candidate is rejected rather than defaulted.
    """
    sources = [cfg]
    kwargs = cfg.get('kwargs')
    if isinstance(kwargs, dict):
        sources.append(kwargs)
        body = kwargs.get('extra_body')
        if isinstance(body, dict):
            sources.append(body)
    declared = [source[key]
                for source in sources
                for key in REPLY_LIMIT_KEYS
                if key in source]
    if not declared:
        return None, False
    values = set()
    for value in declared:
        if isinstance(value, str) and value.isdigit():
            value = int(value)
        if type(value) is not int or value <= 0:
            return None, True
        values.add(value)
    if len(values) != 1:
        return None, True
    return values.pop(), False


def load_pool(path: Path) -> Pool:
    from copy import deepcopy
    return deepcopy(_catalog(Path(path).read_bytes()))


from functools import lru_cache


@lru_cache(maxsize=8)
def _catalog(raw):
    pool = Pool()
    data = yaml.safe_load(raw) or []
    if not isinstance(data, list):
        pool.warnings.append('presets.yaml root is not a list')
        return pool
    seen_ids = set()
    duplicates = set()
    for item in data:
        if not isinstance(item, dict):
            pool.warnings.append(f'skipping non-dict preset entry: {item!r}')
            continue
        name = str(item.get('name') or '').strip()
        if not name:
            pool.warnings.append('skipping preset without name')
            continue
        routing = item.get('routing')
        routing = routing if isinstance(routing, dict) else {}
        uid = routing.get('preset_id', '')
        if not isinstance(uid, str) or not re.fullmatch(r'[a-zA-Z0-9_-][a-zA-Z0-9_.-]{0,127}', uid):
            if 'preset_id' in routing:
                pool.warnings.append(f'ignoring invalid preset_id for {name}')
            uid = ''
        elif uid in seen_ids:
            duplicates.add(uid)
        else:
            seen_ids.add(uid)
        bands = routing.get('bands')
        if not isinstance(bands, list) or not all(b in ('light', 'medium', 'heavy') for b in bands):
            bands = []
        ref = routing.get('billing_ref')
        capabilities = _capabilities(routing.get('capabilities'))
        for role in ('chat', 'utility', 'embedding', 'vision'):
            cfg = item.get(role)
            if not isinstance(cfg, dict):
                continue
            provider = str(cfg.get('provider') or '').strip()
            model = str(cfg.get('name') or '').strip()
            if not provider or not model:
                pool.warnings.append(
                    f'skipping {name}/{role}: missing provider or model')
                continue
            reserve, unverified = _reply_limit(cfg)
            if unverified:
                pool.warnings.append(
                    f'unverifiable reply limit for {name}/{role}')
            pool.entries.append(PoolEntry(
                preset_name=name, preset_id=uid,
                role=role,
                bands=tuple(dict.fromkeys(bands)),
                billing_ref=ref.strip() if isinstance(ref, str) else '',
                capabilities={k: (list(v) if isinstance(v, list) else v)
                              for k, v in capabilities.items()},
                provider=provider,
                model=model,
                api_base=str(cfg.get('api_base') or ''),
                ctx_length=cfg.get('ctx_length'),
                vision=bool(cfg.get('vision', False)),
                output_reserve=reserve,
                output_reserve_unverified=unverified,
                description=str(item.get('description') or '').strip(),
            ))
    # Resolve collisions before any eligibility filters remove one contender.
    for entry in pool.entries:
        if entry.preset_id in duplicates:
            pool.warnings.append(f'ignoring duplicate preset_id for {entry.preset_name}')
            entry.preset_id = ''
    return pool


def pool_fingerprint(entries: list[PoolEntry]) -> str:
    """Stable digest over pool content; changes whenever presets change."""
    import hashlib
    rows = sorted(
        (e.preset_name, getattr(e, 'preset_id', ''), e.role, e.provider, e.model, e.api_base,
         str(e.ctx_length), str(e.vision), str(getattr(e, 'output_reserve', '')),
         str(getattr(e, 'output_reserve_unverified', False)), str(getattr(e, 'description', '') or ''),
         repr(getattr(e, 'bands', ())), str(getattr(e, 'billing_ref', '')),
         repr(sorted((k, tuple(v) if isinstance(v, list) else v)
                     for k, v in (getattr(e, 'capabilities', {}) or {}).items())))
        for e in entries
    )
    blob = chr(10).join('|'.join(r) for r in rows)
    return hashlib.sha256(blob.encode('utf-8', 'replace')).hexdigest()[:16]
