"""Cross-border selection and validity of the Italian avalanche bulletin."""
from datetime import datetime, timezone
from pathlib import Path
import importlib.util
import pytest


@pytest.fixture
def maps(tmp_path, monkeypatch):
    token = tmp_path / 'token'
    token.write_text('fixture')
    monkeypatch.setenv('TILES_TOKEN_FILE', str(token))
    monkeypatch.setenv('BRA_CACHE_DIR', str(tmp_path))
    spec = importlib.util.spec_from_file_location('maps_bra_italy', Path(__file__).parents[1] / 'app.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_piemonte_and_outside_coverage(maps, monkeypatch):
    monkeypatch.setattr(maps.bra, 'massifs', lambda _: [])
    feature = {'id': 'IT-21-CN-02', 'agency': 'IT-21', 'title': 'Alpi Marittime Occidentali'}
    monkeypatch.setattr(maps, 'italian_bulletin_for_point', lambda lat, lon: (
        feature, {'risk_max': 1, 'massif': feature['title']}) if lon > 7 else (None, None), raising=False)
    client = maps.app.test_client()
    assert client.get('/bra/latest?lat=44.21&lon=7.15').json == {
        'massif': 'Alpi Marittime Occidentali', 'provider': 'AINEVA · ARPA Piemonte',
        'bulletin': {'risk_max': 1, 'massif': 'Alpi Marittime Occidentali'},
    }
    assert client.get('/bra/latest?lat=48&lon=2').json == {'massif': None, 'bulletin': None}


def test_real_zone_boundaries():
    import aineva
    assert aineva.locate(44.190, 7.158) is None  # Isola 2000, France
    assert aineva.locate(44.213, 7.159)['agency'] == 'IT-21'
    assert aineva.locate(46.538, 10.135)['agency'] == 'IT-25'
    assert aineva.locate(46.56, 11.87)['agency'] == 'IT-32-BZ'
    assert aineva.locate(42.85, 13.25)['agency'] == 'IT-57'


def test_validity_uses_italian_midnight():
    import aineva
    day = {'bulletins': [{
        'regions': [{'regionID': 'IT-21-CN-02', 'name': 'Alpi Marittime Occidentali'}],
        'publicationTime': '2026-12-10T16:00:00Z',
        'validTime': {'startTime': '2026-12-10T23:00:00Z', 'endTime': '2026-12-11T23:00:00Z'},
        'dangerRatings': [
            {'mainValue': 'low', 'elevation': {'upperBound': '2200'}},
            {'mainValue': 'moderate', 'elevation': {'lowerBound': '2200'}},
        ],
        'snowpackStructure': {'comment': 'Neige dure<br/>Croûte de regel.'},
    }]}
    feature = {'id': 'IT-21-CN-02', 'agency': 'IT-21'}
    current = datetime(2026, 12, 11, 22, 59, tzinfo=timezone.utc)
    result = aineva.select(day, feature, current)
    assert result['risk_max'] == 2
    assert [row['level'] for row in result['ratings']] == [1, 2]
    assert result['snow_quality'] == 'Neige dure\nCroûte de regel.'
    assert result['pdf_url'].endswith('/2026-12-11/2026-12-11_IT-21_fr.pdf')
    assert aineva.select(day, feature, current.replace(hour=23, minute=0)) is None
    assert aineva.select(day, {'id': 'IT-21-CN-03'}, current) is None
