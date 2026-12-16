"""Immutable offers built from scope-filtered Agent Zero registry rows."""
from dataclasses import dataclass
from hashlib import sha256
import json
from typing import NamedTuple


class Entry(NamedTuple):
    name: str
    description: str
    capabilities: tuple[str, ...]


@dataclass(frozen=True)
class Catalog:
    scope: str | None
    default: str | None
    entries: tuple[Entry, ...]

    @property
    def revision(self) -> str:
        payload = json.dumps((self.scope, self.default, self.entries))
        return sha256(payload.encode()).hexdigest()

    def __contains__(self, name):
        return any(entry.name == name for entry in self.entries)

    def accept(self, name, current):
        return name if self == current and name in self else None

    def match(self, task):
        matches = [e.name for e in self.entries if task in e.capabilities]
        return matches[0] if len(matches) == 1 else None


def snapshot(rows, *, scope, default, capabilities):
    entries = {}
    seen = set()
    for row in rows:
        name = getattr(row, 'name', None)
        if not isinstance(name, str) or not name or name.strip() != name:
            continue
        if name in seen:
            entries.pop(name, None)
            continue
        seen.add(name)
        if getattr(row, 'enabled', None) is not True:
            continue
        declared = capabilities.get(name, ())
        if not isinstance(declared, (list, tuple)):
            declared = ()
        caps = tuple(sorted({c for c in declared if isinstance(c, str) and c}))
        entries[name] = Entry(name, row.description, caps)
    return Catalog(scope, default if default in entries else None,
                   tuple(sorted(entries.values())))
