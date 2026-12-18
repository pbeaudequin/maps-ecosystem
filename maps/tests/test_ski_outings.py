"""Contract checks for the two upstream ski outing formats."""
import json
from types import SimpleNamespace

from test_routes import maps_app as routes_app


maps_app = routes_app


def test_catalogue_keeps_source_cotation_and_point_only_outings(maps_app, monkeypatch):
    def feed(source, *, partner=False):
        items = [{
            'id': f'{source}:123',
            'title': 'Course',
            'date': '2026-12-10',
            'rating': {'raw': '3.2'},
            'geometry': {'geom': '{"type":"Point","coordinates":[700000,5700000]}'},
        }] if partner else [{
            'document_id': 456,
            'locales': [{'title': 'Sortie Camptocamp'}],
            'date_end': '2026-12-10',
            'ski_rating': '3.3',
            'condition_rating': 'good',
            'geometry': {'geom': '{"type":"Point","coordinates":[700000,5700000]}',
                         'has_geom_detail': True},
        }]
        return items

    from ski_outings import catalogue
    monkeypatch.setattr(maps_app, 'ski_caches', {
        source: SimpleNamespace(get=lambda source=source: {
            'outings': catalogue(source, feed(source, partner=source == 'skitour')),
            'cache': {'fetched_at': 10, 'stale': False},
        }) for source in ('c2c', 'skitour')
    })
    response = maps_app.app.test_client().get('/api/ski-outings')
    assert response.status_code == 200
    outings = {item['id']: item for item in response.json['outings']}
    assert outings['skitour:123']['ski_rating'] == '3.2'
    assert outings['skitour:123']['has_track'] is False
    assert outings['skitour:123']['url'] == 'https://skitour.fr/sorties/123'
    assert outings['c2c:456']['ski_rating'] == '3.3'
    assert outings['c2c:456']['has_track'] is True
    assert outings['c2c:456']['condition_rating'] == 'good'
    assert 5 < outings['c2c:456']['point'][0] < 7


def test_native_track_keeps_segments_and_partner_preview_keeps_attribution(maps_app, monkeypatch):
    import ski_outings

    coordinates = [[[700000, 5700000], [700100, 5700100]],
                   [[701000, 5701000], [701100, 5701100]]]
    expected = [[[6.0, 45.0], [6.1, 45.1]], [[6.2, 45.2], [6.3, 45.3]]]

    def read(path, params=None):
        if path == '/outings/456':
            return {'geometry': {'geom_detail': json.dumps({
                'type': 'MultiLineString', 'coordinates': coordinates})}, 'author': {'name': 'Alice'}}
        assert path == '/partner-outings/skitour:123/track'
        return {'geometry': {'type': 'MultiLineString', 'coordinates': expected},
                'properties': {'author': 'Bob', 'licence': 'CC BY-NC-ND', 'simplified': True}}

    monkeypatch.setattr(ski_outings, 'get_json', read)
    client = maps_app.app.test_client()
    c2c = client.get('/api/ski-outings/c2c:456/track').json
    assert c2c['geometry']['type'] == 'MultiLineString'
    assert [len(line) for line in c2c['geometry']['coordinates']] == [2, 2]
    assert c2c['attribution'].startswith('Alice')
    skitour = client.get('/api/ski-outings/skitour:123/track').json
    assert skitour['geometry']['coordinates'] == expected
    assert skitour['simplified']
    assert skitour['attribution'].startswith('Bob')


def test_unavailable_source_keeps_other_catalogue(maps_app, monkeypatch):
    def unavailable():
        raise OSError('offline')

    monkeypatch.setattr(maps_app, 'ski_caches', {
        'skitour': SimpleNamespace(get=unavailable),
        'c2c': SimpleNamespace(get=lambda: {
            'outings': [{'id': 'c2c:456', 'date': '2026-12-10'}],
            'cache': {'fetched_at': 10, 'stale': True},
        }),
    })
    response = maps_app.app.test_client().get('/api/ski-outings')
    assert response.status_code == 200
    assert response.json['sources']['skitour']['unavailable']
    assert response.json['sources']['c2c']['stale']
    assert response.json['outings'][0]['id'] == 'c2c:456'


def test_topo_waypoints_do_not_become_a_track(monkeypatch):
    import ski_outings

    monkeypatch.setattr(ski_outings, 'read_url', lambda *args: b'''
        <gpx xmlns="http://www.topografix.com/GPX/1/1">
            <wpt lat="45" lon="6"/><wpt lat="45.1" lon="6.1"/>
        </gpx>
    ''')
    assert ski_outings.topo_gpx('386') is None


def test_partner_catalogue_keeps_all_sources_across_pages(monkeypatch):
    import ski_outings

    source_names = ['skitour', 'gulliver', 'gipfelbuch', 'bivouak', 'skitourenportal', 'onice']
    rows = [{
        'id': f'{source}:1-26086' if source == 'onice' else f'{source}:123',
        'source': source, 'date': '2026-12-10', 'title': source,
        'url': 'https://www.gulliver.it/itinerari/example/' if source == 'gulliver' else None,
        'rating': {'raw': 'BS', 'system': 'blachere', 'ski_rating_min': '2.1', 'ski_rating_max': '3.3'}
        if source == 'gulliver' else None,
        'has_track': source == 'gulliver',
    } for source in source_names]
    health = [{'source': source, 'status': 'failing' if source == 'onice' else 'ok'}
              for source in source_names]
    offsets = []

    def read(path, params):
        assert path == '/partner-outings'
        assert set(params['sources'].split(',')) == set(source_names)
        offsets.append(params['offset'])
        return {'total': len(rows), 'items': rows[params['offset']:params['offset'] + 3], 'sources': health}

    monkeypatch.setattr(ski_outings, 'PARTNER_PAGE_LIMIT', 3)
    monkeypatch.setattr(ski_outings, 'get_json', read)
    result = ski_outings.fetch_catalogue('partners')
    assert offsets == [0, 3]
    assert set(result['source_states']) == set(source_names)
    assert result['source_states']['onice'] == 'failing'
    outings = {item['source']: item for item in result['outings']}
    assert set(outings) == set(source_names)
    assert outings['gulliver']['ski_rating'] == 'BS'
    assert outings['gulliver']['rating_system'] == 'blachere'
    assert outings['gulliver']['ski_rating_min'] == '2.1'
    assert outings['gulliver']['ski_rating_max'] == '3.3'
    assert outings['gulliver']['has_track']
    assert outings['onice']['id'] == 'onice:1-26086'


def test_gulliver_track_uses_attribution_and_original_links(maps_app, monkeypatch):
    import ski_outings

    def read(path):
        assert path == '/partner-outings/gulliver:351196/track'
        return {'geometry': {'type': 'LineString', 'coordinates': [[7.2, 45.1], [7.3, 45.2]]},
                'properties': {'author': 'Paul', 'licence': 'CC BY-NC-ND',
                               'url': 'https://www.gulliver.it/itinerari/example/',
                               'gpx_url': 'https://www.gulliver.it/wp-content/example.gpx'}}

    monkeypatch.setattr(ski_outings, 'get_json', read)
    client = maps_app.app.test_client()
    response = client.get('/api/ski-outings/gulliver:351196/track')
    assert response.status_code == 200
    assert response.json['attribution'] == 'Paul / Gulliver'
    assert response.json['url'] == 'https://www.gulliver.it/itinerari/example/'
    assert response.json['gpx_url'].endswith('/example.gpx')
    assert client.get('/api/ski-outings/onice:1-26086/track').status_code == 404


def test_relay_failure_preserves_retained_outings_and_source_status(maps_app, monkeypatch):
    from ski_outings import PARTNERS

    monkeypatch.setattr(maps_app, 'ski_caches', {
        'partners': SimpleNamespace(get=lambda: {
            'outings': [{'id': 'onice:1-26086', 'date': '2026-12-10'}],
            'source_states': {source: 'failing' if source == 'onice' else 'ok' for source in PARTNERS},
            'cache': {'fetched_at': 10, 'stale': False},
        }),
    })
    response = maps_app.app.test_client().get('/api/ski-outings')
    assert response.status_code == 200
    assert response.json['sources']['onice']['upstream_status'] == 'failing'
    assert response.json['outings'][0]['id'] == 'onice:1-26086'


def test_snow_badge_uses_source_fields_without_inventing_a_rating(maps_app, monkeypatch):
    import ski_outings

    monkeypatch.setattr(ski_outings, 'read_url', lambda *_: (
        '<p><strong>Skiabilité : </strong>🙂 Bonne</p>'.encode()))
    monkeypatch.setattr(ski_outings, 'get_json', lambda *_: {'condition_rating': 'good'})
    ski_outings.snow_report.cache_clear()
    client = maps_app.app.test_client()
    assert client.get('/api/ski-outings/skitour:189477/snow').json == {
        'snow': {'icon': '🙂', 'label': 'Skiabilité Skitour · 🙂 Bonne', 'level': 4}}
    assert client.get('/api/ski-outings/c2c:1973217/snow').json == {'snow': None}
    assert client.get('/api/ski-outings/gulliver:351196/snow').status_code == 404
    ski_outings.snow_report.cache_clear()
