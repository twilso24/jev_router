"""Private single-installation SQLite store for locally validated routing rules."""
from contextlib import closing, contextmanager
from dataclasses import astuple, dataclass
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
from datetime import UTC, datetime
from uuid import uuid4
from . import temporal


@dataclass(frozen=True)
class Rule:
    scope: str
    scope_id: str
    effect: str
    target: str
    expires: float | None
    recurrence: str | None = None  # canonical JSON: days, window, timezone


def encode_recurrence(period):
    return json.dumps(period, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _validate_recurrence(value, now):
    try:
        data = json.loads(value)
    except (TypeError, ValueError) as exc:
        raise ValueError('Invalid recurrence') from exc
    if not isinstance(data, dict) or set(data) != {'days', 'window', 'timezone'}:
        raise ValueError('Invalid recurrence')
    temporal.weekly_transition(datetime.fromtimestamp(_time(now), UTC), data)
    return encode_recurrence(data)


def _time(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError('Invalid UTC timestamp')
    return value


def _transaction(path, write):
    return _connect(path, 'BEGIN IMMEDIATE' if write else 'BEGIN')


@contextmanager
def _connect(path, begin):
    # Runtime access must never silently recreate a lost database.
    uri = Path(path).absolute().as_uri() + '?mode=rw'
    path = Path(path)
    with _directory_lock(path.parent, exclusive=False):
        _check_storage(path)
        with closing(sqlite3.connect(uri, uri=True, timeout=1)) as db, db:
            db.execute('PRAGMA foreign_keys=ON')
            db.execute(begin)
            yield db


def _check_storage(path):
    # SQLite must handle valid hot journals itself. Never follow links or
    # allow recovery to modify a file shared with another path.
    _private(path.parent, directory=True)
    for suffix in ('', '-journal', '-wal', '-shm'):
        candidate = path.with_name(path.name + suffix)
        try:
            info = candidate.lstat()
        except FileNotFoundError:
            if not suffix:
                raise sqlite3.OperationalError("Missing preference database")
            continue
        if info.st_nlink != 1:
            raise PermissionError('Unexpected SQLite file links')
        _private(candidate)


def _owner(db):
    if db.execute('PRAGMA user_version').fetchone() not in ((1,), (2,)):
        raise ValueError('Unsupported preference schema')
    rows = db.execute('SELECT owner FROM installation').fetchall()
    if len(rows) != 1 or not rows[0][0]:
        raise ValueError('Missing installation identity')
    return rows[0][0]


def _migrate(db):
    version = db.execute('PRAGMA user_version').fetchone()[0]
    if version == 2:
        return
    if version != 1:
        raise ValueError('Unsupported preference schema')
    columns = [r[1] for r in db.execute('PRAGMA table_info(rules)')]
    if 'recurrence' not in columns:
        db.execute('ALTER TABLE rules ADD COLUMN recurrence TEXT')
    db.execute('PRAGMA user_version=2')


def initialize(path, *, single_owner):
    """Explicit provisioning only. Caller supplies a private durable directory."""
    if single_owner is not True:
        raise PermissionError('Single-owner mode required')
    path = Path(path)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        if path.is_symlink() or not path.is_file() or path.stat().st_mode & 0o077:
            raise PermissionError('Expected private preference database')
        create = False
    else:
        os.close(fd)
        create = True
    with _transaction(path, True) as db:
        if create:
            db.execute('CREATE TABLE installation(owner TEXT PRIMARY KEY NOT NULL)')
            db.execute('INSERT INTO installation VALUES (?)', (uuid4().hex,))
            db.execute('''CREATE TABLE batches(revision INTEGER PRIMARY KEY,
                        delivery TEXT NOT NULL UNIQUE, digest TEXT NOT NULL)''')
            db.execute('''CREATE TABLE rules(id INTEGER PRIMARY KEY,
                        revision INTEGER NOT NULL REFERENCES batches, ordinal INTEGER NOT NULL,
                        scope TEXT NOT NULL, scope_id TEXT NOT NULL, effect TEXT NOT NULL,
                        target TEXT NOT NULL, expires REAL, recurrence TEXT, revoked INTEGER REFERENCES batches,
                        UNIQUE(revision,ordinal))''')
            db.execute('CREATE INDEX active_scope ON rules(scope,scope_id) WHERE revoked IS NULL')
            db.execute('PRAGMA user_version=2')
        else:
            _migrate(db)
        return Store(path, _owner(db))


@dataclass(frozen=True)
class Store:
    path: Path
    owner: str

    def _revision(self, db):
        if _owner(db) != self.owner:
            raise PermissionError('Installation identity mismatch')
        if _retained(db):
            raise PermissionError('Confirm reuse of retained preferences')
        return db.execute('SELECT coalesce(max(revision),0) FROM batches').fetchone()[0]

    def snapshot(self, scopes, *, now, with_ids=False):
        with _transaction(self.path, False) as db:
            revision = self._revision(db)
            rows = db.execute('''SELECT scope,scope_id,effect,target,expires,recurrence,id FROM rules
                WHERE revoked IS NULL AND (expires IS NULL OR expires>?) ORDER BY id''', (_time(now),))
            active = [(row[6], Rule(*row[:6])) for row in rows
                      if row[0] == 'global' or scopes.get(row[0]) == row[1]]
            return revision, active if with_ids else [rule for _, rule in active]

    def original_rules(self, delivery, *, now):
        """Recover committed deadlines without renewing expired or revoked rules."""
        with _transaction(self.path, False) as db:
            self._revision(db)
            batch = db.execute('SELECT revision FROM batches WHERE delivery=?', (delivery,)).fetchone()
            if not batch:
                return None
            rows = db.execute("SELECT scope,scope_id,effect,target,expires,recurrence,revoked FROM rules WHERE revision=? ORDER BY ordinal", batch).fetchall()
            if not rows or any(row[6] is not None or (row[4] is not None and row[4] <= _time(now)) for row in rows):
                raise ValueError('Inactive preference delivery')
            return [Rule(*row[:6]) for row in rows]

    def propose_global(self, chat, delivery, expected, rule, *, now):
        """Stage one unbounded installation-wide change without activating it."""
        _time(now)
        if (not chat or not delivery or rule.scope != 'global' or rule.scope_id != self.owner
                or rule.expires is not None or rule.effect not in ('prefer','avoid_soft','require','exclude')):
            raise ValueError('Invalid global proposal')
        if rule.recurrence is not None:
            _validate_recurrence(rule.recurrence, now)
        payload = json.dumps(astuple(rule), allow_nan=False)
        with _transaction(self.path, True) as db:
            if self._revision(db) != expected or db.execute(
                    'SELECT 1 FROM batches WHERE delivery=?', (delivery,)).fetchone():
                raise ValueError('Stale proposal')
            db.execute("""CREATE TABLE IF NOT EXISTS proposals(
                delivery TEXT PRIMARY KEY, chat TEXT NOT NULL, revision INTEGER NOT NULL,
                payload TEXT NOT NULL, token TEXT UNIQUE, until REAL NOT NULL)""")
            prior = db.execute('SELECT chat,revision,payload,token,until FROM proposals WHERE delivery=?',
                               (delivery,)).fetchone()
            if prior:
                if prior[:3] != (chat, expected, payload) or not prior[3] or now >= prior[4]:
                    raise ValueError('Inactive or changed proposal')
                return prior[3]
            # Keep delivery tombstones so retries cannot renew an expired prompt.
            db.execute("UPDATE proposals SET token=NULL, payload='' WHERE token IS NOT NULL AND (chat=? OR until<=? OR revision<>?)",
                       (chat, now, expected))
            token = uuid4().hex
            db.execute('INSERT INTO proposals VALUES (?,?,?,?,?,?)',
                       (delivery, chat, expected, payload, token, now + 600))
            return token

    def _proposal(self, db, chat, token, now):
        revision = self._revision(db)
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='proposals'").fetchone():
            raise ValueError('No pending proposal')
        row = db.execute('SELECT delivery,payload FROM proposals WHERE chat=? AND token=? AND revision=? AND until>?',
                         (chat, token, revision, _time(now))).fetchone()
        if not row:
            raise ValueError('Invalid or stale confirmation')
        rule = Rule(*json.loads(row[1]))
        if rule.scope_id != self.owner or rule.scope != 'global':
            raise ValueError('Invalid proposal owner')
        return row[0], revision, rule

    def pending_global(self, chat, token, *, now):
        with _transaction(self.path, False) as db:
            return self._proposal(db, chat, token, now)

    def apply(self, delivery, expected, rules, *, cancel=(), now, confirmation=None):
        """Commit a complete authorized batch; duplicates return the original receipt."""
        _time(now)
        rules, cancel = tuple(rules), tuple(cancel)
        if not isinstance(delivery, str) or not delivery.strip() or not (rules or cancel):
            raise ValueError('Missing delivery or changes')
        normalized = []
        for rule in rules:
            recurrence = _validate_recurrence(rule.recurrence, now) if rule.recurrence is not None else None
            if recurrence is not None and rule.expires is not None:
                raise ValueError('Invalid persistent rule')
            normalized.append(Rule(rule.scope, rule.scope_id, rule.effect, rule.target, rule.expires, recurrence))
        rules = tuple(normalized)
        values = [astuple(r) for r in rules]
        # Preserve v1 delivery receipts for non-recurring operations.
        receipt = [row[:-1] if row[-1] is None else row for row in values]
        payload = json.dumps([receipt, cancel], allow_nan=False).encode()
        digest = hashlib.sha256(payload).hexdigest()
        with _transaction(self.path, True) as db:
            current = self._revision(db)
            if confirmation is not None:
                proposal = self._proposal(db, *confirmation, now)
                if cancel or len(rules) != 1 or proposal != (delivery, expected, rules[0]):
                    raise ValueError('Confirmation mismatch')
                db.execute("UPDATE proposals SET token=NULL, payload='' WHERE delivery=?", (delivery,))
            elif any(r.scope == 'global' and r.expires is None for r in rules):
                raise ValueError('Explicit confirmation required')
            prior = db.execute('SELECT revision,digest FROM batches WHERE delivery=?', (delivery,)).fetchone()
            if prior:
                if prior[1] != digest:
                    raise ValueError('Conflicting delivery')
                return prior[0]
            if current != expected:
                raise ValueError('Stale preference revision')
            rev = current + 1
            db.execute('INSERT INTO batches VALUES (?,?,?)', (rev, delivery, digest))
            for key in cancel:
                if type(key) is not int or db.execute('''UPDATE rules SET revoked=? WHERE id=?
                        AND revoked IS NULL AND (expires IS NULL OR expires>?)''', (rev,key,now)).rowcount != 1:
                    raise ValueError('Inactive or missing rule')
            for ordinal, r in enumerate(rules):
                if (r.scope not in ('conversation','task','project','global') or not r.scope_id.strip()
                        or (r.scope == 'global' and r.scope_id != self.owner)
                        or r.effect not in ('prefer','avoid_soft','require','exclude')
                        or r.target.partition(':')[0] not in ('provider','model','preset','billing')
                        or not r.target.partition(':')[2].strip()
                        or (r.expires is not None and _time(r.expires) <= now) or isinstance(r.recurrence, str) and len(r.recurrence) > 512):
                    raise ValueError('Invalid persistent rule')
                db.execute('''INSERT INTO rules(revision,ordinal,scope,scope_id,effect,target,expires,recurrence)
                              VALUES (?,?,?,?,?,?,?,?)''', (rev, ordinal, *values[ordinal]))
            return rev


from ..storage_paths import DATA_DIR


def _private(path, directory=False):
    info = path.lstat()
    if (path.is_symlink() or info.st_uid != os.geteuid() or info.st_mode & 0o077
            or not (path.is_dir() if directory else path.is_file())):
        raise PermissionError('Unsafe preference storage')


def open_installed():
    """Read only an existing installation. Never initialize from a routing turn."""
    _private(DATA_DIR, directory=True)
    path = DATA_DIR / 'preferences.sqlite3'
    _private(path)
    with _transaction(path, False) as db:
        if db.execute('PRAGMA user_version').fetchone() == (2,):
            return Store(path, _owner(db))
    with _transaction(path, True) as db:
        _migrate(db)
        return Store(path, _owner(db))


def provision():
    """A retained directory with no database requires manual recovery."""
    try:
        DATA_DIR.mkdir(mode=0o700)
    except FileExistsError:
        return open_installed()
    return initialize(DATA_DIR / 'preferences.sqlite3', single_owner=True)


@contextmanager
def _directory_lock(directory, *, exclusive):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        fcntl.flock(fd, mode | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def _identity(path):
    _private(DATA_DIR, directory=True)
    _private(path)
    info = path.lstat()
    if info.st_nlink != 1:
        raise PermissionError('Unexpected preference database links')
    return f'{info.st_dev}:{info.st_ino}'


def set_retention(owner, *, keep, confirmed=False, version=None):
    """Internal API for an authenticated settings action, not ordinary config saves."""
    if type(keep) is not bool or (not keep and confirmed is not True):
        raise PermissionError('Explicit confirmation required')
    path = DATA_DIR / 'preferences.sqlite3'
    identity = _identity(path)
    with _transaction(path, True) as db:
        if version is not None:
            _verify_view(db, path, version)
        if _owner(db) != owner or _identity(path) != identity:
            raise PermissionError('Preference owner changed')
        db.execute('CREATE TABLE IF NOT EXISTS uninstall_consent(owner TEXT, identity TEXT)')
        db.execute('DELETE FROM uninstall_consent')
        if not keep:
            db.execute('INSERT INTO uninstall_consent VALUES (?, ?)', (owner, identity))


def remove_if_confirmed(*, immediate_version=None):
    """Default to retention; never glob, remove unverified sidecars or recurse."""
    path = DATA_DIR / 'preferences.sqlite3'
    try:
        identity = _identity(path)
    except FileNotFoundError:
        return False
    if any(os.path.lexists(str(path) + suffix) for suffix in ('-wal', '-shm', '-journal')):
        raise PermissionError('Database sidecars require recovery before removal')
    with _directory_lock(DATA_DIR, exclusive=True):
        with closing(sqlite3.connect(path.as_uri() + '?mode=rw', uri=True, timeout=1)) as db:
            db.execute('BEGIN EXCLUSIVE')
            owner = _owner(db)
            has_consent = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='uninstall_consent'").fetchone()
            if immediate_version is not None:
                _verify_view(db, path, immediate_version)
            elif not has_consent or db.execute('SELECT owner, identity FROM uninstall_consent').fetchall() != [(owner, identity)]:
                db.execute('CREATE TABLE IF NOT EXISTS retained_preferences(owner TEXT PRIMARY KEY)')
                db.execute('INSERT OR IGNORE INTO retained_preferences VALUES (?)', (owner,))
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='proposals'").fetchone():
                    db.execute('UPDATE proposals SET token=NULL, payload=\'\'')
                db.commit()
                return False
            if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
                raise ValueError('Preference database requires recovery')
        if _identity(path) != identity:
            raise PermissionError('Preference file changed')
        path.unlink()
    if not any(DATA_DIR.iterdir()):
        DATA_DIR.rmdir()
    return True


def _retained(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='retained_preferences'").fetchone())


def resume_retained(owner, *, confirmed=False, version=None):
    """Only the dedicated confirmation action may restore retained rules."""
    if confirmed is not True:
        raise PermissionError('Explicit confirmation required')
    path = DATA_DIR / 'preferences.sqlite3'
    identity = _identity(path)
    with _transaction(path, True) as db:
        if version is not None:
            _verify_view(db, path, version)
        if _owner(db) != owner or _identity(path) != identity or not _retained(db):
            raise PermissionError('Retained installation mismatch')
        if db.execute('SELECT owner FROM retained_preferences').fetchall() != [(owner,)]:
            raise PermissionError('Invalid retention state')
        db.execute('DROP TABLE retained_preferences')


def _view(db, path):
    identity = _identity(path)
    owner = _owner(db)
    retained = _retained(db)
    if retained and db.execute('SELECT owner FROM retained_preferences').fetchall() != [(owner,)]:
        raise PermissionError('Invalid retention marker')
    consent = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='uninstall_consent'").fetchone()
    delete = bool(consent and db.execute('SELECT owner, identity FROM uninstall_consent').fetchall() == [(owner, identity)])
    revision = db.execute('SELECT max(revision) FROM batches').fetchone()[0]
    info = path.stat()
    binding = [owner, identity, revision, retained, delete, info.st_mtime_ns]
    return dict(state='retained' if retained else 'active', retained=retained,
                records=db.execute('SELECT count(*) FROM rules').fetchone()[0],
                delete_on_uninstall=delete, size_bytes=info.st_size,
                version=hashlib.sha256(json.dumps(binding).encode()).hexdigest())


def _verify_view(db, path, version):
    if _view(db, path)['version'] != version:
        raise PermissionError('Refresh storage status')


def storage_status(*, versioned=False):
    if not os.path.lexists(DATA_DIR):
        return dict(state='absent', records=0, retained=False, delete_on_uninstall=False, size_bytes=0)
    path = DATA_DIR / 'preferences.sqlite3'
    with _transaction(path, False) as db:
        result = _view(db, path)
        if not versioned:
            del result['version']
        return result
