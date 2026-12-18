from datetime import date

from test_routes import maps_app as routes_app


maps_app = routes_app


def test_coordinates_preserve_separate_track_segments():
    import ski_archive

    lines = ski_archive._coordinates({
        'type': 'MultiLineString',
        'coordinates': [[[0, 0], [1000, 0]], [[0, 1000], [1000, 1000]]],
    })
    assert len(lines) == 2
    assert lines[0][0] == [0, 0]
    assert lines[1][0][1] > lines[0][0][1]


def test_two_year_archive_is_split_into_capped_windows(monkeypatch):
    import ski_archive

    windows = []
    def fetch(start, end):
        windows.append((start, end))
        return ([{'id': str(len(windows)), 'date': start.isoformat(), 'lines': [], 'grade': None}],
                len(windows) == 1)

    monkeypatch.setattr(ski_archive, '_fetch_window', fetch)
    result = ski_archive.fetch_archive(24, today=date(2026, 12, 11))
    assert len(windows) == 2
    assert windows[0][0] == date(2024, 12, 11)
    assert windows[-1][1] == date(2026, 12, 11)
    assert all((end - start).days <= 365 for start, end in windows)
    assert result['truncated'] is True
    assert len(result['outings']) == 2


def test_archive_endpoint_rejects_unsupported_period(maps_app):
    assert maps_app.app.test_client().get('/api/ski-track-archive?months=6').status_code == 400


def test_twelve_month_filter_reuses_two_year_nvme_snapshot(maps_app, monkeypatch):
    from datetime import datetime
    from types import SimpleNamespace
    from zoneinfo import ZoneInfo
    import ski_archive

    today = datetime.now(ZoneInfo('Europe/Paris')).date()
    start = ski_archive.period_start(today, 12).isoformat()
    older = ski_archive.period_start(today, 24).isoformat()
    snapshot = {'outings': [{'id': 'new', 'date': start}, {'id': 'old', 'date': older},
                            {'id': 'unknown', 'date': None}],
                'truncated': False, 'from': older, 'to': today.isoformat(),
                'cache': {'fetched_at': 1, 'age_seconds': 2, 'stale': False}}
    reads = []
    monkeypatch.setattr(maps_app, 'ski_archive_cache', SimpleNamespace(get=lambda: reads.append(True) or snapshot))
    response = maps_app.app.test_client().get('/api/ski-track-archive?months=12')
    assert response.status_code == 200
    assert [item['id'] for item in response.json['outings']] == ['new']
    assert response.json['from'] == start
    assert reads == [True]
