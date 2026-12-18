"""Current products come from the real-time API, not the delayed archive."""
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo
import importlib.util
import pytest
import bra
from bra_cache import LatestBraCache

XML = b'''<?xml version="1.0"?><BULLETINS_NEIGE_AVALANCHE ID="23" MASSIF="Mercantour" DATEBULLETIN="2026-11-15T16:00:00" DATEDIFFUSION="2026-11-15T16:12:00" DATEVALIDITE="2026-11-16T18:00:00"><CARTOUCHERISQUE><RISQUE RISQUE1="2" RISQUEMAXI="2"/></CARTOUCHERISQUE></BULLETINS_NEIGE_AVALANCHE>'''
FEATURE = {'properties': {'code':23, 'title':'Mercantour'}, 'geometry': {'type':'MultiPolygon','coordinates':[[[[7,44],[8,44],[8,45],[7,45],[7,44]]]]}}


def test_live_product_caches_dated_xml_and_pdf(tmp_path, monkeypatch):
    calls=[]
    monkeypatch.setattr(bra, 'download_live', lambda code, fmt, limit: calls.append((code,fmt)) or (XML if fmt=='xml' else b'%PDF-1.4\nfixture'))
    item=bra.live_bulletin(tmp_path,FEATURE)
    assert item['issued_at']=='2026-11-15T16:00:00'
    assert item['valid_until']=='2026-11-16T18:00:00'
    assert item['pdf_path']=='live/23/20261115161200.pdf'
    assert (tmp_path/item['pdf_path']).read_bytes().startswith(b'%PDF-')
    assert calls==[(23,'xml'),(23,'pdf')]
    monkeypatch.setattr(bra, 'archive_files', lambda *args: (_ for _ in ()).throw(AssertionError('archive not needed')))
    assert bra.bulletin(tmp_path,FEATURE,date(2026,11,16))['risk_max']==2


def test_wrong_live_massif_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(bra, 'download_live', lambda *args: XML.replace(b'ID="23"',b'ID="22"'))
    with pytest.raises(ValueError):
        bra.live_bulletin(tmp_path,FEATURE)
    assert not list(tmp_path.rglob('*.xml'))


def stamp(value):
    return datetime.fromisoformat(value).replace(tzinfo=ZoneInfo('Europe/Paris')).timestamp()


def test_yesterdays_bulletin_stays_current_until_new_publication(tmp_path):
    now=[stamp('2026-11-16T15:49:59')]
    old={'issued_at':'2026-11-15T16:00:00','published_at':'2026-11-15T16:12:00','valid_until':'2026-11-16T18:00:00','risk_max':2}
    source=[old]
    cache=LatestBraCache(tmp_path,lambda:{'bulletin':source[0]},lambda:now[0])
    assert cache.get()['bulletin']==old
    now[0]=stamp('2026-11-16T16:15:00')
    assert cache.get()['cache']['stale'] is False
    with cache.lock: pass
    assert cache.get()['bulletin']==old
    source[0]={**old,'issued_at':'2026-11-16T16:00:00','published_at':'2026-11-16T16:17:00','valid_until':'2026-11-17T18:00:00','risk_max':3}
    now[0]+=301
    cache.get()
    with cache.lock: pass
    assert cache.get()['bulletin']['risk_max']==3
    # A failed live source returning an older archive must not regress the scene.
    source[0]=old
    now[0]=stamp('2026-11-17T16:20:00')
    cache.get()
    with cache.lock: pass
    assert cache.get()['bulletin']['risk_max']==3


def test_http_current_trace_and_map_share_the_live_snapshot(tmp_path, monkeypatch):
    token=tmp_path/'token';token.write_text('fixture')
    monkeypatch.setenv('TILES_TOKEN_FILE',str(token))
    monkeypatch.setenv('BRA_CACHE_DIR',str(tmp_path))
    spec=importlib.util.spec_from_file_location('maps_bra_live',Path(__file__).parents[1]/'app.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    monkeypatch.setattr(module.bra,'massifs',lambda _: [FEATURE])
    calls=[]
    item={'massif':'Mercantour','issued_at':'2026-11-15T16:00:00','valid_until':'2026-11-16T18:00:00','risk_max':2,'pdf_path':'live/23/20261115161200.pdf'}
    monkeypatch.setattr(module.bra,'live_bulletin',lambda *_: calls.append(1) or dict(item))
    monkeypatch.setattr(module.bra,'bulletin',lambda *_: None)
    client=module.app.test_client()
    top=client.get('/bra/latest?lat=44.09588&lon=7.39071').json['bulletin']
    trace=client.post('/bra',json={'mode':'latest','date':'2026-11-16','points':[[44.09588,7.39071]]}).json
    assert trace['bulletins']==[top]
    assert trace['mode']=='latest'
    assert top['pdf_url']=='/bra/source/live/23/20261115161200.pdf'
    assert calls==[1]
    assert client.get('/bra/source/live/23/../../token.pdf').status_code==404
