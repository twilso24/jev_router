import sys
from pathlib import Path
from threading import Event
import sqlite3
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from helpers import shadow


def test_worker_available():
    import importlib.util
    assert importlib.util.find_spec('helpers.shadow_worker') is not None


def test_settings():
    from helpers.shadow_worker import settings
    assert settings({'obs_shadow_enabled': True}) is None
    cfg = dict(shadow_collection=True)
    assert settings(cfg) == (0.1, 64)
    for bad in (True, -1, 1.2, float('nan'), float('inf'), '1'):
        assert settings(dict(cfg, shadow_fraction=bad)) is None
    for bad in (True, 0, 257, 3.5):
        assert settings(dict(cfg, shadow_capacity=bad)) is None
    assert settings(dict(cfg, shadow_fraction=0)) is None


def sample():
    return shadow.Snapshot('a'*32, 'b'*64, 'c'*64, ('id:a','id:b'),
                           ('id:b','id:a'), 'id:a', 'light')


def test_stall(tmp_path, monkeypatch):
    from helpers import shadow_worker as w
    started, release = Event(), Event()
    def slow(*args):
        started.set()
        assert release.wait(3)
        return {'ok': True}
    monkeypatch.setattr(shadow, 'compare', slow)
    worker = w.Worker(tmp_path/'s.db', 1, 1)
    try:
        assert worker.offer('d'*64, sample()) and started.wait(2)
        assert worker.offer('d'*64, sample())
        assert not worker.offer('d'*64, sample()) and worker.dropped == 1
        worker.stop()
        assert not worker.offer('d'*64, sample())
    finally:
        release.set()
        worker.thread.join(2)
    assert not worker.thread.is_alive() and not worker.path.exists()


def test_history(tmp_path):
    from helpers import shadow_worker as w
    primary = tmp_path/'normal.db'
    primary.write_bytes(b'untouched')
    worker = w.Worker(w.history_path(primary), 1, 64)
    try:
        assert worker.offer('d'*64, sample())
        worker.queue.join()
        assert worker.errors == 0
        with sqlite3.connect(worker.path) as db:
            assert db.execute('select scope, actual, predicted from comparisons').fetchone() == ('d'*64,'id:a','id:b')
            db.executemany('insert into comparisons select * from comparisons limit 1', [()] * 10000)
        assert worker.offer('e'*64, sample())
        worker.queue.join()
        with sqlite3.connect(worker.path) as db:
            assert db.execute('select count(*) from comparisons').fetchone() == (10000,)
            assert db.execute('select scope from comparisons order by rowid desc').fetchone() == ('e'*64,)
        assert primary.read_bytes() == b'untouched'
    finally:
        worker.stop()
        worker.thread.join(2)


def test_write_failure(tmp_path):
    from helpers.shadow_worker import Worker
    worker = Worker(tmp_path, 1, 1)
    try:
        assert worker.offer('d'*64, sample())
        worker.queue.join()
        assert worker.errors == 1 and worker.dropped == 0
    finally:
        worker.stop()
        worker.thread.join(2)


def test_snapshot_is_detached_and_sampling_is_strict(tmp_path, monkeypatch):
    from helpers import shadow_worker as w
    started, release = Event(), Event()
    compare = shadow.compare
    def stalled(*args):
        started.set()
        assert release.wait(3)
        return compare(*args)
    monkeypatch.setattr(shadow, 'compare', stalled)
    worker = w.Worker(tmp_path/'s.db', .1, 64)
    snap = sample()
    try:
        monkeypatch.setattr(w.random, 'random', lambda: .1)
        assert not worker.offer('d'*64, snap) and worker.unsampled == 1
        monkeypatch.setattr(w.random, 'random', lambda: .09)
        assert worker.offer('d'*64, snap) and started.wait(2)
        snap.actual_id = 'id:b'
        release.set()
        worker.queue.join()
    finally:
        release.set()
        worker.stop()
        worker.thread.join(2)
    with sqlite3.connect(worker.path) as db:
        assert db.execute('select actual, status from comparisons').fetchone() == ('id:a', 'disagreement')
    assert worker.path.stat().st_mode & 0o777 == 0o600



def test_worker_reuses_one_connection(tmp_path, monkeypatch):
    from helpers import shadow_worker as w
    real = w.sqlite3.connect
    calls = []
    def counting(*args, **kw):
        calls.append(1)
        return real(*args, **kw)
    monkeypatch.setattr(w.sqlite3, 'connect', counting)
    worker = w.Worker(tmp_path/'s.db', 1, 64)
    try:
        for _ in range(5):
            assert worker.offer('d'*64, sample())
        worker.queue.join()
        assert worker.errors == 0
    finally:
        worker.stop()
        worker.thread.join(2)
    assert len(calls) == 1
    with sqlite3.connect(worker.path) as db:
        assert db.execute('select count(*) from comparisons').fetchone() == (5,)


def test_submit_revalidates_consent(tmp_path):
    from types import SimpleNamespace
    from helpers import shadow_worker as w
    primary = tmp_path/'normal.db'
    result = SimpleNamespace(band='light', shadow_ids=('id:a', 'id:b'),
                             entry=SimpleNamespace(preset_id='a'))
    cfg = {'enabled': True, 'shadow_collection': True, 'shadow_fraction': 1.0,
           'shadow_orders': {'light': ['id:b', 'id:a']}}
    try:
        w.configure(cfg, primary)
        assert w._worker is not None
        worker = w._worker
        w.submit({}, 'sess', result, ('rev',))
        w.submit(dict(cfg, shadow_collection=False), 'sess', result, ('rev',))
        assert w._worker is worker  # Scoped callers cannot manage global consent.
        w.submit(cfg, 'sess', result, ('rev',))
        worker.queue.join()
        assert worker.errors == 0
        w.shutdown()
        w.submit(cfg, 'sess', result, ('rev',))
        assert w._worker is None
        with sqlite3.connect(w.history_path(primary)) as db:
            assert db.execute('select count(*) from comparisons').fetchone() == (1,)
    finally:
        w.shutdown()


def test_history_replaced(tmp_path):
    from helpers.shadow_worker import Worker
    worker = Worker(tmp_path/'history', 1, 2)
    try:
        for i in range(2):
            assert worker.offer('d'*64, sample())
            worker.queue.join()
            assert not worker.errors
            if not i:
                worker.path.rename(tmp_path/'old')
        assert worker.path.exists()
    finally:
        worker.stop()
        worker.thread.join(2)


def test_shadow_writer_journal(tmp_path, monkeypatch):
    from helpers.shadow_worker import Worker
    original = Worker._ensure_db
    modes = []

    def inspect(worker):
        db = original(worker)
        modes.append((db.execute('PRAGMA journal_mode').fetchone()[0],
                      db.execute('PRAGMA synchronous').fetchone()[0]))
        return db

    monkeypatch.setattr(Worker, '_ensure_db', inspect)
    worker = Worker(tmp_path/'history.db', 1, 2)
    try:
        assert worker.offer('d'*64, sample())
        worker.queue.join()
        assert not worker.errors
        assert modes == [('wal', 2)]
        for suffix in ('-wal', '-shm'):
            assert (tmp_path / ('history.db' + suffix)).stat().st_mode & 0o077 == 0
    finally:
        worker.stop()
        worker.thread.join(2)
