"""Demand-driven cache behavior, including slow/offline sources and restarts."""
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from vigilance_cache import SourceUnavailable, VigilanceCache


def snapshot(version='first'):
    return {'type': 'FeatureCollection', 'features': [{'type': 'Feature', 'properties': {'name': version}}],
            'updated_at': version}


def test_no_startup_fetch_and_one_hour_from_successful_download(tmp_path):
    now = [10000]
    calls = []
    cache = VigilanceCache(tmp_path, lambda: calls.append(now[0]) or snapshot(), lambda: now[0])
    assert calls == []
    assert not list(tmp_path.iterdir())
    assert cache.get()['cache'] == {'fetched_at': 10000, 'age_seconds': 0, 'stale': False}
    now[0] += 2999
    assert cache.get()['cache']['stale'] is False
    assert len(calls) == 1
    # A new worker reads the persistent cache without contacting the source.
    restarted = VigilanceCache(tmp_path, lambda: pytest.fail('source must not be called'), lambda: now[0])
    assert restarted.get()['updated_at'] == 'first'


def test_expiry_returns_old_data_without_waiting_and_only_one_refresh(tmp_path):
    now = [10000]
    started, release = Event(), Event()
    calls = []

    def load():
        calls.append(1)
        if len(calls) > 1:
            started.set()
            assert release.wait(5)
        return snapshot(str(len(calls)))

    cache = VigilanceCache(tmp_path, load, lambda: now[0])
    cache.get()
    now[0] += 3600
    try:
        assert cache.get()['cache']['stale'] is True
        assert started.wait(2)
        with ThreadPoolExecutor(max_workers=16) as pool:
            values = list(pool.map(lambda _: cache.get(), range(32)))
        assert all(value['updated_at'] == '1' for value in values)
        assert len(calls) == 2
    finally:
        release.set()
    with cache.lock:
        pass
    assert cache.get()['updated_at'] == '2'
    assert cache.get()['cache']['stale'] is False


def test_concurrent_first_consultations_share_one_download(tmp_path):
    started, release = Event(), Event()
    calls = []

    def load():
        calls.append(1)
        started.set()
        assert release.wait(5)
        return snapshot()

    cache = VigilanceCache(tmp_path, load)
    with ThreadPoolExecutor(max_workers=12) as pool:
        pending = [pool.submit(cache.get) for _ in range(12)]
        assert started.wait(2)
        release.set()
        assert all(future.result()['updated_at'] == 'first' for future in pending)
    assert len(calls) == 1


def test_failed_refresh_preserves_disk_snapshot_and_retries_on_demand(tmp_path):
    now = [10000]
    calls = []

    def load():
        calls.append(1)
        if len(calls) == 2:
            raise TimeoutError('slow source')
        return snapshot(str(len(calls)))

    cache = VigilanceCache(tmp_path, load, lambda: now[0])
    cache.get()
    old = (tmp_path / 'snapshot.json').read_bytes()
    now[0] += 3600
    assert cache.get()['cache']['stale'] is True
    with cache.lock:
        pass
    assert (tmp_path / 'snapshot.json').read_bytes() == old
    for _ in range(5):
        assert cache.get()['updated_at'] == '1'
    assert len(calls) == 2
    now[0] += 60
    cache.get()
    with cache.lock:
        pass
    assert cache.get()['updated_at'] == '3'


@pytest.mark.parametrize('loader', [lambda: (_ for _ in ()).throw(OSError('503')), lambda: {'type': 'invalid'}])
def test_cold_source_failure_or_malformed_data_does_not_publish(tmp_path, loader):
    cache = VigilanceCache(tmp_path, loader)
    with pytest.raises(SourceUnavailable):
        cache.get()
    assert not (tmp_path / 'snapshot.json').exists()


def test_corrupt_snapshot_is_replaced_after_success(tmp_path):
    (tmp_path / 'snapshot.json').write_text('broken')
    cache = VigilanceCache(tmp_path, snapshot)
    assert cache.get()['updated_at'] == 'first'
    assert json.loads((tmp_path / 'snapshot.json').read_text())['data'] == snapshot()


def test_department_geometry_persists_and_is_not_downloaded_again(tmp_path):
    cache = VigilanceCache(tmp_path, snapshot)
    assert cache.geometry(snapshot) == snapshot()
    restarted = VigilanceCache(tmp_path, snapshot)
    assert restarted.geometry(lambda: pytest.fail('geometry must stay local')) == snapshot()


def test_consultation_ten_minutes_before_expiry_refreshes_without_marking_stale(tmp_path):
    now = [10000]
    started, release = Event(), Event()
    calls = []

    def load():
        calls.append(1)
        if len(calls) > 1:
            started.set()
            assert release.wait(5)
        return snapshot(str(len(calls)))

    cache = VigilanceCache(tmp_path, load, lambda: now[0])
    cache.get()
    now[0] += 2999
    assert cache.get()['cache']['stale'] is False
    assert len(calls) == 1
    now[0] += 1
    try:
        result = cache.get()
        assert result['updated_at'] == '1'
        assert result['cache'] == {'fetched_at': 10000, 'age_seconds': 3000, 'stale': False}
        assert started.wait(2)
        for _ in range(10):
            assert cache.get()['updated_at'] == '1'
        assert len(calls) == 2
        # Expiration is still one hour if this refresh remains blocked.
        now[0] += 600
        assert cache.get()['cache']['stale'] is True
    finally:
        release.set()
    with cache.lock:
        pass
    assert cache.get()['updated_at'] == '2'
    assert cache.get()['cache']['age_seconds'] == 0
    assert cache.get()['cache']['stale'] is False
    assert len(calls) == 2


def test_department_geometry_expires_after_one_year(tmp_path):
    import os
    import time
    calls = []
    cache = VigilanceCache(tmp_path, snapshot)
    load = lambda: calls.append(1) or snapshot()
    cache.geometry(load)
    path = tmp_path / 'departements-2025-1000m.json'
    recent = time.time() - 364 * 86400
    os.utime(path, (recent, recent))
    cache.geometry(load)
    assert len(calls) == 1
    expired = time.time() - 366 * 86400
    os.utime(path, (expired, expired))
    cache.geometry(load)
    assert len(calls) == 2
