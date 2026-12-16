"""Validated, content-revisioned policy snapshots and serialized field edits."""
import fcntl
import hashlib
import os
import stat
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import yaml

from .policy import BANDS

_POLICY_LOCK = threading.Lock()


class PolicyError(Exception):
    """Only stable, public error codes cross the API boundary."""


@dataclass(frozen=True)
class Snapshot:
    policy: dict
    revision: str


class _Loader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        # PyYAML otherwise silently discards earlier rules on duplicate keys.
        keys = [self.construct_object(k) for k, _ in node.value
                if k.tag != 'tag:yaml.org,2002:merge']
        if len(keys) != len(set(keys)):
            raise PolicyError('invalid_policy')
        return super().construct_mapping(node, deep)


def _names(value):
    return isinstance(value, list) and all(isinstance(v, str) and v.strip() for v in value)


def _orders(value):
    return isinstance(value, dict) and all(
        band in BANDS and names and _names(names) for band, names in value.items())


def _validate(data):
    if not isinstance(data, dict):
        raise PolicyError('invalid_policy')
    rules = data.get('provider_rules', {})
    pins = data.get('pinned_bands', {})
    schedules = data.get('schedules', [])
    if (not isinstance(rules, dict)
            or not all(_names(rules.get(k, [])) for k in ('include', 'exclude'))
            or not isinstance(pins, dict)
            or not all(k in BANDS and isinstance(v, bool) for k, v in pins.items())
            or not isinstance(data.get('auto_tune', True), bool)
            or not _orders(data.get('band_orders', {}))
            or not isinstance(schedules, list)
            or not all(isinstance(rule, dict) for rule in schedules)):
        raise PolicyError('invalid_policy')


from functools import lru_cache
from copy import deepcopy


@lru_cache(maxsize=16)
def _parsed(raw):
    return yaml.load(raw, Loader=_Loader)


def read_fields(path):
    """Tolerant field readers only; dispatch and writes require read_policy."""
    return deepcopy(_parsed(Path(path).read_bytes()))


@lru_cache(maxsize=16)
def _snapshot(raw):
    data = _parsed(raw)
    _validate(data)
    return Snapshot(data, hashlib.sha256(raw).hexdigest())


def read_policy(path) -> Snapshot:
    """Read fresh bytes; missing or corrupt documents are never empty policies."""
    try:
        raw = Path(path).read_bytes()
        return deepcopy(_snapshot(raw))
    except FileNotFoundError as exc:
        raise PolicyError('invalid_policy') from exc
    except OSError as exc:
        raise PolicyError('write_failed') from exc
    except (yaml.YAMLError, ValueError, TypeError, RecursionError, OverflowError) as exc:
        raise PolicyError('invalid_policy') from exc


def _publish(path: Path, data: dict) -> Snapshot:
    mode = stat.S_IMODE(path.stat().st_mode)
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, suffix='.yaml.tmp',
                                      mode='w', encoding='utf-8', delete=False)
    try:
        with tmp:
            yaml.safe_dump(data, tmp, sort_keys=False)
            tmp.flush()
            os.fchmod(tmp.fileno(), mode)
            os.fsync(tmp.fileno())
        try:
            snapshot = read_policy(tmp.name)
        except PolicyError as exc:
            raise PolicyError('write_failed') from exc
        if snapshot.policy != data:
            raise PolicyError('write_failed')
        os.replace(tmp.name, path)
        return snapshot
    except BaseException:
        Path(tmp.name).unlink(missing_ok=True)
        raise


def update_policy(path, mutate: Callable[[dict], bool], *, revision=None) -> Snapshot:
    """Run a short in-memory edit under lock. False means no publication."""
    path = Path(path)
    try:
        with _POLICY_LOCK:
            # The containing directory is stable across replace. On Linux flock
            # survives sibling writers, with no lock file to unlink or race.
            fd = os.open(path.parent, os.O_DIRECTORY | os.O_RDONLY)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                current = read_policy(path)
                if revision is not None and revision != current.revision:
                    raise PolicyError('stale_revision')
                if not mutate(current.policy):
                    return current
                _validate(current.policy)
                return _publish(path, current.policy)
            finally:
                os.close(fd)
    except PolicyError:
        raise
    except Exception as exc:
        raise PolicyError('write_failed') from exc


def edit_policy(path, action, *, revision=None, **fields) -> Snapshot:
    """Field-scoped updates only; clients never replace the whole document."""
    def apply(data):
        if action == 'write':
            raw = fields.get('exclude')
            if not _names(raw):
                raise PolicyError('invalid_input')
            names = list(dict.fromkeys(name.strip() for name in raw))
            data['provider_rules'] = {**data.get('provider_rules', {}), 'exclude': names}
        elif action == 'set_auto_tune':
            if not isinstance(fields.get('enabled'), bool):
                raise PolicyError('invalid_input')
            data['auto_tune'] = fields['enabled']
        elif action == 'set_pin':
            band = fields.get('band')
            if band not in BANDS or not isinstance(fields.get('pinned'), bool):
                raise PolicyError('invalid_input')
            data['pinned_bands'] = {**data.get('pinned_bands', {}), band: fields['pinned']}
        elif action == 'write_band_orders':
            orders = fields.get('band_orders')
            if not orders or not _orders(orders):
                raise PolicyError('invalid_input')
            merged = dict(data.get('band_orders', {}))
            for band, names in orders.items():
                merged[band] = [name.strip() for name in names]
            data['band_orders'] = merged
        else:
            raise PolicyError('invalid_input')
        return True

    return update_policy(path, apply, revision=revision)


def try_edit(path, action, **fields) -> bool:
    """Compatibility for non-API callers that expect a boolean."""
    try:
        edit_policy(path, action, **fields)
        return True
    except PolicyError:
        return False
