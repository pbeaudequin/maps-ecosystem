"""Official BRA archive lookup at the HTTP boundary."""
from datetime import date
from pathlib import Path
import sys
import importlib.util

sys.path.insert(0, str(Path(__file__).parents[1]))
import bra


def test_point_in_official_multipolygon_and_outside():
    feature = {'properties': {'code': 8, 'title': 'Belledonne'}, 'geometry': {
        'type': 'MultiPolygon', 'coordinates': [[[[6, 45], [7, 45], [7, 46], [6, 46], [6, 45]]]]}}
    assert bra.locate([[45.2, 6.2], [45.3, 6.3]], [feature]) == [feature]
    assert bra.locate([[44, 6]], [feature]) == []


def test_validity_date_must_match_requested_trip_day(tmp_path, monkeypatch):
    xml = b'<BULLETINS_NEIGE_AVALANCHE ID="8" MASSIF="Belledonne" DATEBULLETIN="2026-03-14T16:00:00" DATEVALIDITE="2026-03-15T18:00:00"><CARTOUCHERISQUE><RISQUE RISQUE1="2" RISQUE2="3" ALTITUDE="2100" RISQUEMAXI="3" COMMENTAIRE="Risque marque"/><PENTE N="true" NE="false" E="false" SE="false" S="false" SW="false" W="false" NW="false"/><NATUREL>Departs spontanes.</NATUREL><ACCIDENTEL>Declenchements skieurs.</ACCIDENTEL><RESUME>Plaques a vent.</RESUME></CARTOUCHERISQUE></BULLETINS_NEIGE_AVALANCHE>'
    parsed = bra.parse_bulletin(xml, 8, date(2026, 3, 15))
    assert parsed['risk_max'] == 3
    assert parsed['natural'] == 'Departs spontanes.'
    assert parsed['triggered'] == 'Declenchements skieurs.'
    assert bra.parse_bulletin(xml, 8, date(2026, 3, 14)) is None


def test_legacy_wrapped_bulletin_resolves_for_mercantour_trip_date():
    xml = b'''<?xml version="1.0"?><Bulletins nombre="1"><BULLETINS_NEIGE_AVALANCHE ID="23" MASSIF="MERCANTOUR" DATEBULLETIN="2022-12-21T16:00:00" DATEVALIDITE="2022-12-22T18:00:00"><CARTOUCHERISQUE><RISQUE RISQUE1="1" RISQUE2="2" ALTITUDE="2400" RISQUEMAXI="2" COMMENTAIRE="Risque limite"/><PENTE N="true" NE="false" E="false" SE="false" S="false" SW="false" W="false" NW="false"/></CARTOUCHERISQUE></BULLETINS_NEIGE_AVALANCHE></Bulletins>'''
    parsed = bra.parse_bulletin(xml, 23, date(2022, 12, 22))
    assert parsed['massif'] == 'MERCANTOUR'
    assert parsed['risk_max'] == 2
    assert bra.parse_bulletin(xml, 23, date(2022, 12, 21)) is None


def test_archive_source_is_cached_on_disk(tmp_path, monkeypatch):
    calls = []
    def download(url, limit):
        calls.append(url)
        return b'%PDF-1.4\ntest' if url.endswith('.pdf') else b'<html><a href="/meteofrance/data/BULLETIN/BRA/2026/03/14/xml/Belledonne_20260314155700.xml">xml</a></html>'
    monkeypatch.setattr(bra, 'download', download)
    url = 'https://files.data.gouv.fr/meteofrance/data/BULLETIN/BRA/2026/03/14/pdf/BELLEDONNE_20260314151035.pdf'
    first = bra.cached_file(tmp_path, url, b'%PDF-', 5_000_000)
    second = bra.cached_file(tmp_path, url, b'%PDF-', 5_000_000)
    assert first == second == b'%PDF-1.4\ntest'
    assert len(calls) == 1
    assert (tmp_path / '2026/03/14/pdf/BELLEDONNE_20260314151035.pdf').read_bytes() == first


def test_http_returns_only_bulletins_valid_for_trip_date(tmp_path, monkeypatch):
    token = tmp_path / 'token'
    token.write_text('test-token')
    monkeypatch.setenv('TILES_TOKEN_FILE', str(token))
    monkeypatch.setenv('BRA_CACHE_DIR', str(tmp_path))
    spec = importlib.util.spec_from_file_location('maps_app_bra', Path(__file__).parents[1] / 'app.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    feature = {'properties': {'code': 8, 'title': 'Belledonne'}, 'geometry': {
        'type': 'MultiPolygon', 'coordinates': [[[[6, 45], [7, 45], [7, 46], [6, 46], [6, 45]]]]}}
    monkeypatch.setattr(module.bra, 'massifs', lambda _root: [feature])
    monkeypatch.setattr(module.bra, 'bulletin', lambda _root, _feature, day: {
        'massif': 'Belledonne', 'risk_max': 3, 'pdf_path': '2026/03/14/pdf/BELLEDONNE.pdf'
    } if day == date(2026, 3, 15) else None)
    client = module.app.test_client()
    response = client.post('/bra', json={'date': '2026-03-15', 'points': [[45.2, 6.2]]})
    assert response.status_code == 200
    assert response.json['massifs'] == ['Belledonne']
    assert response.json['bulletins'][0]['pdf_url'] == '/bra/source/2026/03/14/pdf/BELLEDONNE.pdf'
    assert client.post('/bra', json={'date': '2026-03-14', 'points': [[45.2, 6.2]]}).json['bulletins'] == []
    assert client.post('/bra', json={'date': '2026-03-15', 'points': [[95, 6]]}).status_code == 400
    assert client.get('/bra/source/2026/03/14/pdf/../../token').status_code == 404


def test_encoded_massif_name_resolves_the_bulletin_and_caches_its_pdf(tmp_path, monkeypatch):
    xml = b'<?xml version="1.0"?><BULLETINS_NEIGE_AVALANCHE ID="22" MASSIF="Haut-Var Haut-Verdon" DATEBULLETIN="2026-01-16T16:00:00" DATEVALIDITE="2026-01-17T18:00:00"><CARTOUCHERISQUE><RISQUE RISQUE1="2" RISQUE2="4" ALTITUDE="2200" RISQUEMAXI="4"/><RESUME>Plaques.</RESUME></CARTOUCHERISQUE></BULLETINS_NEIGE_AVALANCHE>'
    def download(url, _limit):
        if url.endswith('/xml/'):
            return b'<!DOCTYPE html><a href="Haut-Var%20Haut-Verdon_20260116153900.xml">XML</a>'
        if url.endswith('/pdf/'):
            return b'<!DOCTYPE html><a href="HAUT-VAR-HAUT-VERDON_20260116143939.pdf">PDF</a>'
        if url.endswith('.xml'):
            return xml
        if url.endswith('.pdf'):
            return b'%PDF-1.4\nsource'
        raise AssertionError(url)
    monkeypatch.setattr(bra, 'download', download)
    feature = {'properties': {'code': 22, 'title': 'Haut-Var Haut-Verdon'}}
    result = bra.bulletin(tmp_path, feature, date(2026, 1, 17))
    assert result['risk_max'] == 4
    assert result['valid_until'] == '2026-01-17T18:00:00'
    assert result['pdf_path'].endswith('HAUT-VAR-HAUT-VERDON_20260116143939.pdf')
    assert (tmp_path / result['pdf_path']).read_bytes().startswith(b'%PDF-')


def test_archive_spelling_difference_still_matches_verified_massif_id(tmp_path, monkeypatch):
    xml = b'<?xml version="1.0"?><BULLETINS_NEIGE_AVALANCHE ID="20" MASSIF="Embrunais Parpaillon" DATEBULLETIN="2026-01-16T16:00:00" DATEVALIDITE="2026-01-17T18:00:00"><CARTOUCHERISQUE><RISQUE RISQUE1="2" RISQUEMAXI="2"/></CARTOUCHERISQUE></BULLETINS_NEIGE_AVALANCHE>'
    def download(url, _limit):
        if url.endswith('/xml/'):
            return b'<!DOCTYPE html><a href="Embrunais%20Parpaillon_20260116161900.xml">XML</a>'
        if url.endswith('/pdf/'):
            return b'<!DOCTYPE html><a href="EMBRUNAIS-PARPAILLON_20260116150000.pdf">PDF</a>'
        return xml if url.endswith('.xml') else b'%PDF-1.4\nsource'
    monkeypatch.setattr(bra, 'download', download)
    feature = {'properties': {'code': 20, 'title': 'Embrunnais Parpaillon'}}
    result = bra.bulletin(tmp_path, feature, date(2026, 1, 17))
    assert result['code'] == 20
    assert result['pdf_path'].endswith('EMBRUNAIS-PARPAILLON_20260116150000.pdf')


def test_bsh_history_keeps_the_utc_midnight_wind_with_the_previous_day():
    xml = b'''<?xml version="1.0"?><BULLETINS_NEIGE_AVALANCHE ID="22" MASSIF="Haut-Var Haut-Verdon" DATEBULLETIN="2026-01-16T16:00:00" DATEVALIDITE="2026-01-17T18:00:00">
      <CARTOUCHERISQUE><RISQUE RISQUE1="2" RISQUE2="4" ALTITUDE="2200" RISQUEMAXI="4"/></CARTOUCHERISQUE>
      <METEO ALTITUDEVENT1="2000" ALTITUDEVENT2="3000"/>
      <BSH><RISQUES><RISQUE DATE="2026-01-10T00:00:00" RISQUEMAXI="4"/><RISQUE DATE="2026-01-16T00:00:00" RISQUEMAXI="3"/></RISQUES>
      <METEO><ECHEANCE DATE="2026-01-10T06:00:00" FF1="55" DD1="O" FF2="70" DD2="N"/><ECHEANCE DATE="2026-01-11T00:00:00" FF1="60" DD1="NO" FF2="75" DD2="NO"/><ECHEANCE DATE="2026-01-11T06:00:00" FF1="40" DD1="E" FF2="50" DD2="E"/></METEO>
      <NEIGEFRAICHE ALTITUDESS="1800"><NEIGE24H DATE="2026-01-11T00:00:00" SS24Min="0" SS24Max="5"/><NEIGE24H DATE="2026-01-16T00:00:00" SS24Min="3" SS24Max="8"/></NEIGEFRAICHE></BSH>
      </BULLETINS_NEIGE_AVALANCHE>'''
    result = bra.parse_bulletin(xml, 22, date(2026, 1, 17))
    history = result['history']
    assert history['wind_altitudes_m'] == [2000, 3000]
    assert history['snow_altitude_m'] == 1800
    assert len(history['days']) == 7
    assert history['days'][0] == {
        'date': '2026-01-10', 'risk_max': 4, 'wind_low_max_kmh': 60,
        'wind_high_max_kmh': 75, 'wind_high_direction': 'NO',
        'snow_min_cm': None, 'snow_max_cm': None,
        'rain_snow_min_m': None, 'rain_snow_max_m': None, 'period': 'history',
    }
    assert history['days'][1]['wind_high_max_kmh'] == 50
    assert history['days'][-1]['date'] == '2026-01-16'
    assert history['days'][-1]['risk_max'] == 3
    assert (history['days'][-1]['snow_min_cm'], history['days'][-1]['snow_max_cm']) == (3, 8)


def test_massif_contours_expire_after_one_year(tmp_path, monkeypatch):
    import json
    import os
    import time
    calls = []
    geometry = json.dumps({'features': [{}] * 36}).encode()
    monkeypatch.setattr(bra, 'download', lambda *_: calls.append(1) or geometry)
    bra.massifs(tmp_path)
    path = tmp_path / 'metadata_massifs.geojson'
    recent = time.time() - 364 * 86400
    os.utime(path, (recent, recent))
    assert len(bra.massifs(tmp_path)) == 36
    assert len(calls) == 1
    expired = time.time() - 366 * 86400
    os.utime(path, (expired, expired))
    assert len(bra.massifs(tmp_path)) == 36
    assert len(calls) == 2
