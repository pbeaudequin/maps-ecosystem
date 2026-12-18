"""Shared AQX credential registry. Telemetry history belongs to Prometheus."""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import secrets
import sqlite3
import threading

DB_PATH = Path(os.environ.get('AQX_ACCESS_DB', '/data/aqx/access.sqlite'))
_connections = threading.local()


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


@contextmanager
def connect():
    # Never silently recreate a missing production registry: fail closed instead.
    if not DB_PATH.is_file():
        raise sqlite3.OperationalError('AQX registry unavailable')
    key = str(DB_PATH)
    if getattr(_connections, 'path', None) != key:
        previous = getattr(_connections, 'db', None)
        if previous is not None:
            previous.close()
        db = sqlite3.connect(f'file:{DB_PATH}?mode=rw', uri=True, timeout=10)
        db.row_factory = sqlite3.Row
        _connections.db, _connections.path = db, key
    db = _connections.db
    try:
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise


def initialize():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DB_PATH, timeout=10) as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.executescript('''
        CREATE TABLE IF NOT EXISTS accesses (
          id INTEGER PRIMARY KEY, name TEXT NOT NULL, token_hash TEXT UNIQUE NOT NULL,
          created_at TEXT NOT NULL, first_used_at TEXT, last_used_at TEXT,
          enabled INTEGER NOT NULL DEFAULT 1);
        ''')
        columns = {row[1] for row in db.execute('PRAGMA table_info(accesses)')}
        if 'last_ip' not in columns:
            db.execute('ALTER TABLE accesses ADD COLUMN last_ip TEXT')
        if 'application' not in columns:
            db.execute("ALTER TABLE accesses ADD COLUMN application TEXT NOT NULL DEFAULT 'unknown'")
            # Cartograph first shipped on 2026-11-16; earlier keys were AQX only.
            db.execute("UPDATE accesses SET application='alpinequest' WHERE created_at < '2026-11-16'")
    os.chmod(DB_PATH, 0o600)


def import_legacy(token):
    with connect() as db:
        db.execute('INSERT OR IGNORE INTO accesses(name,token_hash,created_at) VALUES(?,?,?)',
                   ('Imported device', digest(token), now()))


class DuplicateName(ValueError):
    pass


def clean_name(name):
    name = name.strip()
    if not 1 <= len(name) <= 80 or any(ord(c) < 32 or ord(c) == 127 for c in name):
        raise ValueError('invalid access name')
    return name


def name_key(name):
    return ' '.join(name.split()).casefold()


def check_name_available(db, name, exclude_id=None):
    for row in db.execute('SELECT id,name FROM accesses'):
        if row['id'] != exclude_id and name_key(row['name']) == name_key(name):
            raise DuplicateName('access name already used')


def rename(access_id, name):
    name = clean_name(name)
    with connect() as db:
        # Serialize with issuance so concurrent requests cannot claim one name.
        db.execute('BEGIN IMMEDIATE')
        if db.execute('SELECT id FROM accesses WHERE id=?', (access_id,)).fetchone() is None:
            return False
        check_name_available(db, name, exclude_id=access_id)
        db.execute('UPDATE accesses SET name=? WHERE id=?', (name, access_id))
    return True


def issue(name, application='unknown'):
    name = clean_name(name)
    if application not in ('alpinequest', 'cartograph', 'unknown'):
        raise ValueError('Unsupported application')
    token = secrets.token_urlsafe(32)
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        check_name_available(db, name)
        db.execute('INSERT INTO accesses(name,token_hash,created_at,application) VALUES(?,?,?,?)',
                   (name, digest(token), now(), application))
    return token


def lookup_details(token):
    with connect() as db:
        row = db.execute('SELECT id,enabled,application FROM accesses WHERE token_hash=?', (digest(token),)).fetchone()
    return dict(row) if row and row['enabled'] else None


def lookup(token):
    row = lookup_details(token)
    return row['id'] if row else None


def record_uses(pending):
    with connect() as db:
        db.executemany('UPDATE accesses SET first_used_at=COALESCE(first_used_at,?),last_used_at=?,last_ip=? WHERE id=?',
                       [(first, last, ip, key) for key, (first, last, ip) in pending.items()])


def set_enabled(access_id, enabled):
    with connect() as db:
        return db.execute('UPDATE accesses SET enabled=? WHERE id=?', (int(enabled), access_id)).rowcount > 0


def delete(access_id):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        return db.execute('DELETE FROM accesses WHERE id=?', (access_id,)).rowcount > 0


def list_accesses():
    with connect() as db:
        return [dict(row) for row in db.execute(
            'SELECT id,name,created_at,first_used_at,last_used_at,last_ip,enabled,application FROM accesses ORDER BY id DESC')]
