"""Opt-in, off-path shadow comparisons. No access to model or request objects."""
from pathlib import Path
from queue import Queue, Empty, Full
from threading import Event, Lock, Thread
import os
import random
import re
import sqlite3
import time

from . import shadow


def settings(cfg):
    if cfg.get('shadow_collection') is not True or cfg.get('obs_shadow_enabled', True) is not True:
        return None
    fraction = cfg.get('shadow_fraction', .1)
    capacity = cfg.get('shadow_capacity', 64)
    if (type(fraction) in (int, float) and 0 < fraction <= 1
            and type(capacity) is int and 1 <= capacity <= 256):
        return fraction, capacity
    return None


def history_path(primary):
    return Path(primary).with_name('jev_router_shadow.db')


class Worker:
    def __init__(self, path, fraction, capacity):
        if not settings(dict(shadow_collection=True, shadow_fraction=fraction,
                             shadow_capacity=capacity)):
            raise ValueError('invalid shadow settings')
        self.path = Path(path)
        self._db = None
        self.fraction = fraction
        self.queue = Queue(capacity)
        self.closed = Event()
        self.gate = Lock()
        self.errors = self.dropped = self.unsampled = 0
        self.thread = Thread(target=self._run, name='jev-shadow', daemon=True)
        self.thread.start()

    def offer(self, scope, snap):
        with self.gate:
            if self.closed.is_set():
                return False
            if random.random() >= self.fraction:
                self.unsampled += 1
                return False
            try:
                # Only band-order inputs cross threads. Never retain evidence or caller state.
                if len(snap.eligible_ids) > 256 or len(snap.alternative_order) > 256:
                    self.dropped += 1
                    return False
                detached = shadow.Snapshot(
                    snap.decision_ref, snap.active_revision, snap.alternative_revision,
                    tuple(snap.eligible_ids), tuple(snap.alternative_order),
                    snap.actual_id, snap.band, blocked=snap.blocked)
                self.queue.put_nowait((time.time(), scope, detached))
                return True
            except Full:
                self.dropped += 1
                return False

    def stop(self):
        with self.gate:
            self.closed.set()
            while True:
                try:
                    self.queue.get_nowait()
                except Empty:
                    return
                self.queue.task_done()

    def _run(self):
        try:
            while not self.closed.is_set():
                try:
                    ts, scope, snap = self.queue.get(timeout=.1)
                except Empty:
                    continue
                try:
                    result = shadow.compare(snap, 'band_order')
                    if not self.closed.is_set():
                        self._save(ts, scope, result)
                except Exception:
                    self.errors += 1
                finally:
                    self.queue.task_done()
        finally:
            self._close_db()

    def _ensure_db(self):
        if self._db is not None:
            try:
                info = self.path.lstat()
                if (info.st_dev, info.st_ino, info.st_nlink) == self._identity:
                    return self._db
            except FileNotFoundError:
                pass
            self._close_db()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            info = os.fstat(fd)
            self._identity = info.st_dev, info.st_ino, 1
            if info.st_nlink != 1:
                raise ValueError('shared database')
        finally:
            os.close(fd)
        db = sqlite3.connect(self.path, timeout=.1, isolation_level=None)
        try:
            info = self.path.lstat()
            if (info.st_dev, info.st_ino, info.st_nlink) != self._identity:
                raise ValueError('database replaced during open')
            # Keep per-comparison durability without repeatedly creating rollback journals.
            if db.execute('PRAGMA journal_mode=WAL').fetchone() != ('wal',):
                raise sqlite3.OperationalError('shadow history requires WAL')
            db.execute('PRAGMA synchronous=FULL')
            db.execute("CREATE TABLE IF NOT EXISTS comparisons (ts REAL, scope TEXT, decision_ref TEXT, active_revision TEXT, alternative_revision TEXT, method TEXT, band TEXT, actual TEXT, predicted TEXT, status TEXT)")
        except BaseException:
            db.close()
            raise
        self._db = db
        return db

    def _close_db(self):
        if self._db is not None:
            self._db.close()
            self._db = None

    def _save(self, ts, scope, result):
        refs = (scope, result['decision_ref'], result['active_revision'],
                result['alternative_revision'])
        if not all(re.fullmatch('[0-9a-f]{32,64}', ref) for ref in refs):
            raise ValueError('invalid references')
        ids = (result['actual'], result['predicted'])
        if any(uid is not None and not re.fullmatch('id:[a-zA-Z0-9_.-]{1,128}', uid)
               for uid in ids) or result['band'] not in ('', 'light', 'medium', 'heavy'):
            raise ValueError('invalid metadata')
        status = result['reason'] or ('match' if result['match'] else 'disagreement')
        db = self._ensure_db()
        db.execute('BEGIN IMMEDIATE')
        try:
            db.execute('INSERT INTO comparisons VALUES (?,?,?,?,?,?,?,?,?,?)',
                       (ts, *refs, 'band_order', result['band'], *ids, status))
            db.execute("DELETE FROM comparisons WHERE rowid <= (SELECT rowid FROM comparisons ORDER BY rowid DESC LIMIT 1 OFFSET 10000)")
            if self.closed.is_set():
                db.execute('ROLLBACK')
            else:
                db.execute('COMMIT')
        except BaseException:
            if db.in_transaction:
                db.execute('ROLLBACK')
            raise

_worker = None
_control = Lock()


def shutdown():
    global _worker
    with _control:
        old, _worker = _worker, None
        if old:
            old.stop()


def configure(cfg, primary):
    global _worker
    options = settings(cfg) if cfg.get('enabled') is True else None
    with _control:
        if (options and _worker and _worker.thread.is_alive()
                and _worker.path == history_path(primary)
                and (_worker.fraction, _worker.queue.maxsize) == options):
            return
        old, _worker = _worker, None
        if old:
            old.stop()
        if options:
            _worker = Worker(history_path(primary), *options)


def submit(cfg, session, result, revision):
    import hashlib
    import uuid
    if not session:
        return
    options = settings(cfg) if cfg.get('enabled') is True else None
    # A late request must never resurrect a retired worker.
    worker = _worker
    if not worker or options != (worker.fraction, worker.queue.maxsize):
        return
    order = cfg.get('shadow_orders', {}).get(result.band, [])
    if (not isinstance(order, list) or len(order) > 256 or
            any(not isinstance(x, str) or not re.fullmatch(r'id:[A-Za-z0-9_.-]{1,128}', x) for x in order)):
        return
    def digest(value):
        return hashlib.sha256(value.encode()).hexdigest()
    snap = shadow.Snapshot(uuid.uuid4().hex, digest(repr(revision)),
                           digest(repr((result.band, order))), result.shadow_ids,
                           tuple(order), 'id:' + result.entry.preset_id, result.band)
    worker.offer(digest('session:' + session), snap)
