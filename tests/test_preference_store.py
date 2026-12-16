import sqlite3
import pytest
from usr.plugins.jev_router.helpers import preference_store as store


def test_restart_scope_and_replay(tmp_path):
    path = tmp_path / 'rules.db'
    db = store.initialize(path, single_owner=True)
    a = store.Rule('conversation', 'a', 'exclude', 'provider:x', 100)
    b = store.Rule('project', 'p', 'prefer', 'model:y', 200)
    assert db.apply('first', 0, [a, b], now=10) == 1
    reopened = store.Store(path, db.owner)
    assert reopened.snapshot({'conversation':'b', 'project':'p'}, now=20) == (1, [b])
    assert reopened.snapshot({'conversation':'a'}, now=100) == (1, [])
    assert reopened.apply('cancel', 1, [], cancel=[1], now=50) == 2
    assert db.apply('first', 0, [a, b], now=55) == 1
    assert db.snapshot({'conversation':'a'}, now=55) == (2, [])
    assert store.initialize(path, single_owner=True).owner == db.owner
    assert store.initialize(tmp_path/'other.db', single_owner=True).owner != db.owner


def test_atomic_replace_and_conflict(tmp_path):
    db = store.initialize(tmp_path/'prefs', single_owner=True)
    a = store.Rule('task','t','require','preset:x',90)
    db.apply('a', 0, [a], now=10)
    with pytest.raises(ValueError):
        db.apply('bad', 1, [a], cancel=[1,999], now=20)
    assert db.snapshot({'task':'t'}, now=21) == (1,[a])
    b = store.Rule('task','t','exclude','preset:x',100)
    assert db.apply('replace', 1, [b], cancel=[1], now=22) == 2
    with pytest.raises(ValueError):
        db.apply('stale', 1, [a], now=23)
    assert db.snapshot({'task':'t'}, now=25) == (2,[b])


def test_owner_and_storage_failure(tmp_path):
    path = tmp_path/'prefs'
    with pytest.raises(PermissionError):
        store.initialize(path, single_owner=False)
    assert not path.exists()
    db = store.initialize(path, single_owner=True)
    assert path.stat().st_mode & 0o077 == 0
    with pytest.raises(PermissionError):
        store.Store(path, 'other').snapshot({}, now=5)
    path.unlink()
    with pytest.raises(sqlite3.Error):
        db.snapshot({}, now=5)
    assert not path.exists()


def test_competing_writers(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    db = store.initialize(tmp_path / 'prefs', single_owner=True)
    barrier = Barrier(2)

    def write(name):
        barrier.wait(timeout=5)
        try:
            return db.apply(name, 0, [store.Rule('project', 'p', 'prefer', name, None)], now=1)
        except ValueError as exc:
            return str(exc)

    with ThreadPoolExecutor(2) as pool:
        assert set(pool.map(write, ['provider:a', 'provider:b'])) == {1, 'Stale preference revision'}
    revision, rules = db.snapshot({'project':'p'}, now=2)
    assert revision == 1 and len(rules) == 1


def test_crash_before_commit(tmp_path, monkeypatch):
    import subprocess
    import sys
    monkeypatch.setattr(store, 'DATA_DIR', tmp_path / 'private')
    db = store.provision()
    rule = store.Rule('conversation', 'c', 'exclude', 'provider:x', 200)
    db.apply('one', 0, [rule], now=1)
    script = '''
import os, sqlite3, sys
conn = sqlite3.connect(sys.argv[1])
conn.execute('PRAGMA cache_size=2')
conn.execute('BEGIN IMMEDIATE')
conn.execute('DELETE FROM rules')
conn.execute('CREATE TABLE spill AS SELECT zeroblob(1048576) AS content')
os._exit(17)
'''
    assert subprocess.run([sys.executable, '-c', script, str(db.path)], timeout=10).returncode == 17
    journal = db.path.with_name(db.path.name + '-journal')
    assert journal.stat().st_size > 512
    recovered = store.open_installed()
    assert recovered.owner == db.owner
    assert recovered.snapshot({'conversation':'c'}, now=2) == (1, [rule])
    assert not journal.exists()


@pytest.mark.parametrize('suffix', ['-wal', '-shm', '-journal'])
def test_unsafe_sidecar_rejected_before_sqlite(tmp_path, monkeypatch, suffix):
    monkeypatch.setattr(store, 'DATA_DIR', tmp_path / 'private')
    db = store.provision()
    sentinel = tmp_path / 'sentinel'
    sentinel.write_text('preserve')
    link = db.path.with_name(db.path.name + suffix)
    link.symlink_to(sentinel)
    with pytest.raises(PermissionError):
        store.open_installed()
    with pytest.raises(PermissionError):
        db.snapshot({}, now=1)
    assert link.is_symlink() and sentinel.read_text() == 'preserve'


def test_recurring_rule_and_v1_migration(tmp_path):
    from datetime import UTC, datetime
    from contextlib import closing
    import hashlib, json
    path = tmp_path / 'prefs'
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('CREATE TABLE installation(owner TEXT PRIMARY KEY NOT NULL)')
        db.execute("INSERT INTO installation VALUES ('owner1')")
        db.execute('''CREATE TABLE batches(revision INTEGER PRIMARY KEY,
                    delivery TEXT NOT NULL UNIQUE, digest TEXT NOT NULL)''')
        db.execute('''CREATE TABLE rules(id INTEGER PRIMARY KEY,
                    revision INTEGER NOT NULL REFERENCES batches, ordinal INTEGER NOT NULL,
                    scope TEXT NOT NULL, scope_id TEXT NOT NULL, effect TEXT NOT NULL,
                    target TEXT NOT NULL, expires REAL, revoked INTEGER REFERENCES batches,
                    UNIQUE(revision,ordinal))''')
        legacy = json.dumps([[['conversation','a','exclude','provider:x',None]], []]).encode()
        db.execute("INSERT INTO batches VALUES (1,'old',?)", (hashlib.sha256(legacy).hexdigest(),))
        db.execute("INSERT INTO rules VALUES (1,1,0,'conversation','a','exclude','provider:x',NULL,NULL)")
        db.execute('PRAGMA user_version=1')
    path.chmod(0o600)
    db = store.initialize(path, single_owner=True)
    assert db.owner == 'owner1'
    with closing(sqlite3.connect(path)) as raw:
        assert raw.execute('PRAGMA user_version').fetchone() == (2,)
    at = lambda d, h: datetime(2026, 3, d, h, tzinfo=UTC).timestamp()
    old = store.Rule('conversation', 'a', 'exclude', 'provider:x', None)
    assert db.apply('old', 0, [old], now=10) == 1
    rec = store.encode_recurrence({'days': ['fri'], 'window': '22:00-06:00', 'timezone': 'America/New_York'})
    weekly = store.Rule('conversation', 'a', 'exclude', 'provider:y', None, rec)
    assert db.apply('rec', 1, [weekly], now=at(7, 2)) == 2
    reopened = store.Store(path, db.owner)
    # Recurring rules stay visible for cancellation even outside their window.
    assert reopened.snapshot({'conversation': 'a'}, now=at(15, 2)) == (2, [old, weekly])
    assert reopened.apply('stop', 2, [], cancel=[2], now=at(15, 2)) == 3
    assert reopened.snapshot({'conversation': 'a'}, now=at(15, 3)) == (3, [old])
    assert reopened.apply('rec', 1, [weekly], now=at(15, 3)) == 2
    bad = store.Rule('conversation', 'a', 'exclude', 'provider:z', None, 'not json')
    with pytest.raises(ValueError):
        reopened.apply('bad', 3, [bad], now=at(15, 3))
    gap = store.encode_recurrence({'days': ['sun'], 'window': '02:30-04:00', 'timezone': 'America/New_York'})
    with pytest.raises(ValueError):
        reopened.apply('gap', 3, [store.Rule('conversation', 'a', 'exclude', 'provider:z', None, gap)], now=at(8, 6))


def test_global_confirmation_binding(tmp_path):
    db = store.initialize(tmp_path/'prefs', single_owner=True)
    weekly = store.encode_recurrence(dict(days=['fri'], window='22:00-06:00', timezone='UTC'))
    rule = store.Rule('global', db.owner, 'exclude', 'provider:x', None, weekly)
    token = db.propose_global('a', 'delivery', 0, rule, now=10)
    assert db.snapshot({}, now=11) == (0, [])
    reopened = store.Store(db.path, db.owner)
    assert reopened.propose_global('a', 'delivery', 0, rule, now=11) == token
    for chat, key in [('b', token), ('a', 'wrong')]:
        with pytest.raises(ValueError):
            reopened.pending_global(chat, key, now=12)
    assert reopened.pending_global('a', token, now=13) == ('delivery', 0, rule)
    wrong = store.Rule('global', db.owner, 'exclude', 'provider:y', None)
    with pytest.raises(ValueError):
        reopened.apply('delivery', 0, [wrong], now=14, confirmation=('a', token))
    assert reopened.apply('delivery', 0, [rule], now=15, confirmation=('a', token)) == 1
    assert reopened.snapshot({'conversation':'b'}, now=16) == (1, [rule])
    with pytest.raises(ValueError):
        reopened.pending_global('a', token, now=16)
    other = db.propose_global('a', 'next', 1, wrong, now=20)
    with pytest.raises(ValueError):
        db.pending_global('a', other, now=620)
    db.apply('cancel', 1, [], cancel=[1], now=21)
    with pytest.raises(ValueError):
        db.apply('next', 1, [wrong], now=22, confirmation=('a', other))


def test_global_confirmation_cannot_be_bypassed(tmp_path):
    db = store.initialize(tmp_path/'prefs', single_owner=True)
    rule = store.Rule('global', db.owner, 'prefer', 'provider:x', None)
    with pytest.raises(ValueError):
        db.apply('direct', 0, [rule], now=1)
    first = db.propose_global('chat', 'one', 0, rule, now=2)
    second = db.propose_global('chat', 'two', 0, rule, now=3)
    with pytest.raises(ValueError):
        db.pending_global('chat', first, now=4)
    with pytest.raises(ValueError):
        db.propose_global('chat', 'one', 0, rule, now=4)
    with pytest.raises(PermissionError):
        store.Store(db.path, 'other').pending_global('chat', second, now=4)
    with pytest.raises(ValueError):
        db.apply('two', 0, [rule], now=603, confirmation=('chat', second))
    assert db.snapshot({}, now=604) == (0, [])
