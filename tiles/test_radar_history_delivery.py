"""Cumulative map and chart must agree and never call missing history dry."""
from datetime import datetime, timedelta, timezone
import io
import json
import math

import numpy as np
from PIL import Image
import pytest
import rasterio
from rasterio.transform import array_bounds
from rasterio.warp import transform_bounds
from shapely.geometry import box

import test_elevation_profiles as fixtures


@pytest.fixture
def history(tmp_path,monkeypatch):
    fixture=fixtures.ElevationProfilesTest()
    fixture.setUp()
    fixture.addCleanup(fixture.service.render_pool.shutdown)
    fixture.addCleanup(fixture.service.radar_range_pool.shutdown)
    app=fixture.service
    root=tmp_path/'radar'
    france=root/'prefix-france';paca=root/'prefix-paca'
    france.mkdir(parents=True);paca.mkdir()
    monkeypatch.setattr(app,'RADAR_ROOT',root)
    monkeypatch.setattr(app,'RADAR_FRANCE_PREFIX_ROOT',france)
    monkeypatch.setattr(app,'RADAR_PREFIX_ROOT',paca)
    z=10;lat=43.621;lon=6.78
    x=int((lon+180)/360*2**z)
    y=int((1-math.asinh(math.tan(math.radians(lat)))/math.pi)/2*2**z)
    transform=app.tile_transform(z,x,y)
    west,south,east,north=transform_bounds('EPSG:3857','EPSG:4326',*array_bounds(256,256,transform))
    monkeypatch.setattr(app,'FRANCE',box(west,south,east,north))
    monkeypatch.setattr(app,'PACA',box(west,south,(west+east)/2,north))
    monkeypatch.setattr(app,'PACA_GEOMETRY_JSON',json.dumps(app.PACA.__geo_interface__))
    end=datetime(2026,11,12,tzinfo=timezone.utc)
    stamps=[]
    for index,value in enumerate([100,400,900]):
        stamp=end-timedelta(days=2-index)
        name=f'prefix_{stamp.strftime("%Y%m%dT%H%M%SZ")}.tif'
        stamps.append(stamp.strftime('%Y-%m-%dT%H:%M:%SZ'))
        for directory in [france,paca]:
            with rasterio.open(directory/name,'w',driver='GTiff',width=256,height=256,count=1,dtype='uint32',crs='EPSG:3857',transform=transform) as ds:
                ds.write(np.full((256,256),value,dtype=np.uint32),1)
    fixture.query=f'from={stamps[0]}&to={stamps[-1]}&period_seconds=1209600'
    fixture.tile=f'/radar-range/{z}/{x}/{y}.png?{fixture.query}'
    fixture.left=((south+north)/2,west+(east-west)/4)
    fixture.right=((south+north)/2,west+3*(east-west)/4)
    yield fixture
    fixture.doCleanups()


def test_missing_history_is_unavailable(history):
    lat,lon=history.left
    chart=history.client.get(f'/radar/point-history?lat={lat}&lon={lon}&source=france&{history.query}',headers=history.headers).json
    assert chart['history_hours_available']==48
    assert chart['period_hours']==336
    # Long windows are grouped by Paris civil day, including the final partial day.
    assert len(chart['frames'])==15
    assert sum(frame['available'] is False for frame in chart['frames'])==12
    # Each available daily bin is rounded to hundredths of a millimeter.
    assert sum(frame['mm'] for frame in chart['frames'])==pytest.approx(8, abs=0.015)
    assert chart['frames'][12]['coverage_start']=='2026-11-10T00:00:00Z'


def test_cumulative_map_subtracts_the_selected_baseline(history):
    response = history.client.get(history.tile + '&source=france', headers=history.headers)
    assert response.status_code == 200
    rgba = np.asarray(Image.open(io.BytesIO(response.data)))
    # An 8 mm difference on the 14-day palette.
    assert np.all(rgba == (76, 167, 250, 205))


def test_regional_layers_never_stack_or_report_dry_outside_coverage(history):
    national=history.client.get(history.tile+'&source=france&exclude_paca=1',headers=history.headers)
    regional=history.client.get(history.tile+'&source=paca',headers=history.headers)
    a=np.asarray(Image.open(io.BytesIO(national.data)))
    b=np.asarray(Image.open(io.BytesIO(regional.data)))
    assert not np.any((a[:,:,3]>0)&(b[:,:,3]>0))
    assert np.all((a[:,:,3]>0)|(b[:,:,3]>0))
    assert not a[:,:120,3].any() and a[:,140:,3].all()
    assert b[:,:120,3].all() and not b[:,140:,3].any()
    lat,lon=history.right
    outside=history.client.get(f'/radar/point-history?lat={lat}&lon={lon}&source=paca&{history.query}',headers=history.headers).json
    assert outside['history_hours_available']==0
    assert all(frame['available'] is False for frame in outside['frames'])


def test_requested_scale_and_parameters_are_validated(history):
    assert history.client.get(history.tile+'&source=france&period_seconds=86400',headers=history.headers).status_code==400
    assert history.client.get(history.tile+'&source=paca&exclude_paca=1',headers=history.headers).status_code==400
    assert history.client.get(history.tile+'&source=france&exclude_paca=banana',headers=history.headers).status_code==400


def test_partial_source_hour_uses_the_same_interpolated_boundary_on_map_and_chart(history):
    lat,lon=history.left
    query='source=france&from=2026-11-11T00:00:00Z&to=2026-11-12T00:00:00Z&period_seconds=3600'
    chart=history.client.get(f'/radar/point-history?lat={lat}&lon={lon}&{query}',headers=history.headers).json
    assert sum(frame['mm'] for frame in chart['frames'])==pytest.approx(.21)
    assert chart['frames'][0]['interpolated'] is True
    response=history.client.get(history.tile.split('?')[0]+'?'+query,headers=history.headers)
    assert response.status_code==200
    rgba=np.asarray(Image.open(io.BytesIO(response.data)))
    # One hour of the 5 mm increase over the source's final 24-hour interval.
    assert np.all(rgba == (67, 160, 249, 205))


def test_regional_cumulative_prefixes_are_not_mistaken_for_uint16_raw_radar(history):
    app=history.service
    for path in app.RADAR_PREFIX_ROOT.glob('prefix_*.tif'):
        with rasterio.open(path,'r+') as ds:
            ds.write(ds.read(1)+100000,1)
    lat,lon=history.left
    response=history.client.get(f'/radar/point-history?lat={lat}&lon={lon}&source=paca&{history.query}',headers=history.headers)
    assert response.status_code==200
    assert sum(frame['mm'] for frame in response.json['frames'])==pytest.approx(8, abs=0.015)


def test_range_reopens_a_replaced_file(history):
    app = history.service

    def render(period):
        url = (history.tile + '&source=france').replace('1209600', str(period))
        response = history.client.get(url, headers=history.headers)
        assert response.status_code == 200 and response.headers['X-Tile-Cache'] == 'MISS'
        return response.data

    original = render(1209600)
    render(31536000)

    final_prefix = sorted(app.RADAR_FRANCE_PREFIX_ROOT.glob('prefix_*.tif'))[-1]
    replacement = final_prefix.with_suffix('.tmp')
    with rasterio.open(final_prefix) as source:
        profile = source.profile
    with rasterio.open(replacement, 'w', **profile) as output:
        output.write(np.full((256, 256), 100, dtype=np.uint32), 1)
    replacement.replace(final_prefix)

    updated = render(15552000)
    assert np.asarray(Image.open(io.BytesIO(original)))[:, :, 3].all()
    assert not np.asarray(Image.open(io.BytesIO(updated)))[:, :, 3].any()


def test_range_refreshes_index_on_publication_and_pruning(history):
    app = history.service
    original = '2026-11-12T00:00:00Z'
    new = '2026-11-13T00:00:00Z'
    original_url = history.tile + '&source=france'
    new_url = original_url.replace(original, new)
    def get(url):
        return history.client.get(url, headers=history.headers)

    assert get(original_url).status_code == 200
    assert get(new_url).status_code == 404

    root = app.RADAR_FRANCE_PREFIX_ROOT
    final_prefix = root / 'prefix_20261112T000000Z.tif'
    temporary = root / '.new-prefix'
    temporary.write_bytes(final_prefix.read_bytes())
    temporary.replace(root / 'prefix_20261113T000000Z.tif')
    assert get(new_url).status_code == 200
    final_prefix.unlink()
    assert get(original_url).status_code == 404
