"""Read-only, anonymized preference inventory, not a restore format."""
import hashlib
import json
import re
import time

from . import preference_store as store


def _encode(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def export_rules(version):
    path = store.DATA_DIR / 'preferences.sqlite3'
    rules, groups = [], {}
    with store._transaction(path, False) as db:
        db.execute('PRAGMA query_only=ON')
        store._verify_view(db, path, version)
        owner = store._owner(db)
        now = time.time()
        rows = db.execute('''SELECT scope,scope_id,effect,target,expires,recurrence
            FROM rules WHERE revoked IS NULL AND (expires IS NULL OR expires>?)
            ORDER BY id LIMIT 10001''', (now,))
        for scope, key, effect, target, expires, period in rows:
            if (len(rules) >= 10000 or scope not in ('conversation', 'global', 'project', 'task')
                    or not isinstance(key, str) or not key.strip() or len(key) > 512
                    or (scope == 'global' and key != owner)
                    or effect not in ('prefer', 'exclude', 'avoid_soft', 'require')
                    or not isinstance(target, str) or owner in target
                    or not re.fullmatch(r'(provider|preset|model|billing):[\w./:+ -]{1,256}', target)
                    or not target.partition(':')[2].strip() or '://' in target):
                raise ValueError('Unsupported preference')
            recurrence = None
            if period is not None:
                if expires is not None or not isinstance(period, str) or len(period) > 512:
                    raise ValueError('Invalid recurrence')
                recurrence = json.loads(store._validate_recurrence(period, now))
            group = groups.setdefault((scope, key), len(groups) + 1)
            rules.append(dict(scope=scope, group=group, effect=effect, target=target,
                              expires=None if expires is None else store._time(expires),
                              recurrence=recurrence))
    payload = dict(format='jev-router-preferences', version=1, rules=rules)
    payload['sha256'] = hashlib.sha256(_encode(payload).encode()).hexdigest()
    archive = _encode(payload)
    if len(archive) > 2 * 1024 * 1024:
        raise ValueError('Export too large')
    return archive
