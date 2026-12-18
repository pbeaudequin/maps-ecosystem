"""Demand-driven persistent snapshots for the single Maps worker."""
import json
import logging
import os
from pathlib import Path
from threading import Lock, Thread
from time import time


class SourceUnavailable(OSError):
    pass


class SnapshotCache:
    ttl = 3600
    refresh_ahead = 600
    retry_delay = 60

    def __init__(self, directory, loader, clock=time):
        self.directory = Path(directory)
        self.loader = loader
        self.clock = clock
        self.lock = Lock()
        self.failed_at = None

    def _read(self, filename):
        try:
            value = json.loads((self.directory / filename).read_text())
            return value if isinstance(value, dict) else None
        except (OSError, ValueError):
            return None

    def _write(self, filename, value):
        self.directory.mkdir(parents=True, exist_ok=True)
        target = self.directory / filename
        temporary = target.with_suffix('.tmp')
        with temporary.open('w') as stream:
            os.chmod(temporary, 0o600)
            json.dump(value, stream, separators=(',', ':'))
        os.replace(temporary, target)

    def _valid_data(self, data):
        return isinstance(data, dict) and bool(data)

    def _expires_at(self, snapshot):
        return snapshot['fetched_at'] + self.ttl

    def _snapshot(self):
        value = self._read('snapshot.json')
        if (not value or not isinstance(value.get('fetched_at'), (int, float)) or
                not self._valid_data(value.get('data'))):
            return None
        return value

    def _fresh(self, snapshot):
        return snapshot and snapshot['fetched_at'] <= self.clock() < self._expires_at(snapshot)

    def _needs_refresh(self, snapshot):
        return not snapshot or self.clock() >= self._expires_at(snapshot) - self.refresh_ahead

    def _load(self):
        return self.loader()

    def _refresh(self):
        if self.failed_at is not None and self.clock() - self.failed_at < self.retry_delay:
            raise SourceUnavailable('Snapshot source retry deferred')
        try:
            data = self._load()
            if not self._valid_data(data):
                raise ValueError('Invalid source snapshot')
            snapshot = {'fetched_at': self.clock(), 'data': data}
            self._write('snapshot.json', snapshot)
            self.failed_at = None
            return snapshot
        except (OSError, ValueError, KeyError, TypeError, TimeoutError) as error:
            self.failed_at = self.clock()
            raise SourceUnavailable('Snapshot source unavailable') from error

    def _refresh_background(self):
        try:
            # Another consultation may have finished publishing after our read.
            if self._needs_refresh(self._snapshot()):
                self._refresh()
        except SourceUnavailable:
            logging.getLogger(__name__).warning('Snapshot refresh failed; keeping local snapshot')
        finally:
            self.lock.release()

    def get(self):
        snapshot = self._snapshot()
        if snapshot:
            retry_ready = self.failed_at is None or self.clock() - self.failed_at >= self.retry_delay
            if self._needs_refresh(snapshot) and retry_ready and self.lock.acquire(blocking=False):
                try:
                    Thread(target=self._refresh_background, daemon=True).start()
                except RuntimeError:
                    self.lock.release()
                    raise
        else:
            # Concurrent first consultations share the first successful download.
            with self.lock:
                snapshot = self._snapshot()
                if not snapshot:
                    snapshot = self._refresh()
        age = max(0, self.clock() - snapshot['fetched_at'])
        return {**snapshot['data'], 'cache': {
            'fetched_at': snapshot['fetched_at'], 'age_seconds': int(age),
            'stale': not self._fresh(snapshot),
        }}
