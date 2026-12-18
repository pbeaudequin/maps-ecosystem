from datetime import datetime
from threading import Event
from zoneinfo import ZoneInfo

from bra_cache import LatestBraCache


def stamp(value):
    return datetime.fromisoformat(value).replace(tzinfo=ZoneInfo('Europe/Paris')).timestamp()


def bulletin(day=14):
    return {'bulletin': {'issued_at': f'2026-11-{day}T16:00:00',
                         'published_at': f'2026-11-{day}T16:05:00',
                         'valid_until': f'2026-11-{day + 1}T18:00:00', 'risk_max': 3}}


def test_refresh_anchors_to_bulletin_not_morning_download(tmp_path):
    now = [stamp('2026-11-15T09:00:00')]
    calls = []
    started, release = Event(), Event()

    def load():
        calls.append(1)
        if len(calls) > 1:
            started.set()
            assert release.wait(5)
        return bulletin(14 if len(calls) == 1 else 15)

    cache = LatestBraCache(tmp_path, load, lambda: now[0])
    cache.get()
    now[0] = stamp('2026-11-15T15:49:59')
    assert cache.get()['cache']['stale'] is False
    assert len(calls) == 1
    now[0] += 1
    try:
        old = cache.get()
        assert old['bulletin']['issued_at'] == '2026-11-14T16:00:00'
        assert old['cache']['stale'] is False
        assert started.wait(2)
        for _ in range(10):
            cache.get()
        assert len(calls) == 2
    finally:
        release.set()
    with cache.lock:
        pass
    assert cache.get()['bulletin']['issued_at'] == '2026-11-15T16:00:00'
    restarted = LatestBraCache(tmp_path, lambda: (_ for _ in ()).throw(AssertionError('no source')), lambda: now[0])
    assert restarted.get()['bulletin']['issued_at'] == '2026-11-15T16:00:00'


def test_expired_same_bulletin_is_not_freshened_or_refetched_every_visit(tmp_path):
    now = [stamp('2026-11-15T19:00:00')]
    calls = []
    cache = LatestBraCache(tmp_path, lambda: calls.append(1) or bulletin(), lambda: now[0])
    assert cache.get()['cache']['stale'] is True
    for _ in range(10):
        assert cache.get()['cache']['stale'] is True
    assert len(calls) == 1
    now[0] += 1800
    cache.get()
    with cache.lock:
        pass
    assert len(calls) == 2


def test_no_replacement_or_source_error_preserves_last_bulletin(tmp_path):
    now = [stamp('2026-11-15T09:00:00')]
    cache = LatestBraCache(tmp_path, bulletin, lambda: now[0])
    first = cache.get()['bulletin']
    old = (tmp_path / 'snapshot.json').read_bytes()
    now[0] = stamp('2026-11-15T19:00:00')
    cache.loader = lambda: {'bulletin': None}
    assert cache.get()['bulletin'] == first
    with cache.lock:
        pass
    assert (tmp_path / 'snapshot.json').read_bytes() == old
    assert cache.get()['cache']['stale'] is True


def test_validity_can_end_before_expected_daily_publication(tmp_path):
    now = [stamp('2026-11-15T09:00:00')]
    data = bulletin()
    data['bulletin']['valid_until'] = '2026-11-15T12:00:00'
    cache = LatestBraCache(tmp_path, lambda: data, lambda: now[0])
    cache.get()
    now[0] = stamp('2026-11-15T12:00:00')
    assert cache.get()['cache']['stale'] is True
    with cache.lock:
        pass
