"""Screen-sized snowfall symbols from the same archive used by point histories."""
from datetime import datetime, timedelta
import io
import json
from functools import lru_cache
import math
import threading

import numpy as np
from PIL import Image, ImageDraw
import rasterio
from rasterio.enums import Resampling
from rasterio.warp import transform_bounds, transform_geom, reproject
from rasterio.features import geometry_mask
from rasterio.transform import array_bounds

import snow_archive as archive


def snow_source(source, seconds):
    daily = source == 'paca' and seconds > 604800
    return (archive.PACA_ROOT if daily else archive.FRANCE_ROOT), (86400 if daily else 3600)


def snow_coverage(source, seconds):
    root, _ = snow_source(source, seconds)
    try:
        return json.loads((root / 'coverage.json').read_text())
    except (OSError, ValueError):
        return {}


_native_locks = [threading.Lock() for _ in range(32)]


@lru_cache(maxsize=24)
def _native_snow(directory, start, end, duration, missing_days, revision):
    total = profile = None
    for stamp,path in archive.events(directory):
        if (stamp-timedelta(seconds=duration)).date().isoformat() in missing_days:
            continue
        overlap = max(0,(min(end,stamp)-max(start,stamp-timedelta(seconds=duration))).total_seconds())
        if not overlap:
            continue
        with rasterio.open(path) as dataset:
            values = dataset.read(1).astype(np.float32)
            if total is None:
                total = np.zeros(values.shape,dtype=np.float32)
                profile = (dataset.transform,dataset.crs)
            elif values.shape != total.shape or (dataset.transform,dataset.crs) != profile:
                raise ValueError('Snow archive grid changed')
            total += values*(overlap/duration/100)
    if total is not None:total.flags.writeable=False
    return total,profile


def native_snow(directory, start, end, duration, missing_days, revision):
    key = (str(directory),start,end,duration,tuple(sorted(missing_days)),revision)
    with _native_locks[hash(key)%len(_native_locks)]:
        return _native_snow(*key)


def snow_grid(start, end, source, transform):
    """Water equivalent in mm; unknown/dry/outside archive areas stay transparent."""
    seconds = (end-start).total_seconds()
    root, duration = snow_source(source, seconds)
    coverage = snow_coverage(source, seconds)
    total = np.zeros((256, 256), dtype=np.float32)
    if not coverage:
        return total
    start = max(start, datetime.fromisoformat(coverage['start'].replace('Z', '+00:00')))
    end = min(end, datetime.fromisoformat(coverage['end'].replace('Z', '+00:00')))
    if start >= end:
        return total
    missing_days = set(coverage.get('missing_days', [])) if duration == 86400 else set()
    west, south, east, north = transform_bounds('EPSG:3857', 'EPSG:4326', *array_bounds(256, 256, transform))
    if east < -12 or west > 16 or north < archive.STRIPE_MIN_LAT or south > archive.STRIPE_MAX_LAT:
        return total
    if duration == 86400:
        roots = [root]
    else:
        first = max(0, int((south-archive.STRIPE_MIN_LAT)//1))
        last = min(17, int((north-archive.STRIPE_MIN_LAT)//1))
        roots = [root / f'stripe-{index:02d}' for index in range(first, last+1)]
    revision = json.dumps(coverage,sort_keys=True)
    for directory in roots:
        native,profile = native_snow(directory,start,end,duration,missing_days,revision)
        if native is None:
            continue
        warped = np.zeros((256,256),dtype=np.float32)
        reproject(native,warped,src_transform=profile[0],src_crs=profile[1],
                  dst_transform=transform,dst_crs='EPSG:3857',src_nodata=0,dst_nodata=0,
                  resampling=Resampling.nearest)
        total += warped
    return total


def snowflake_rgba(values):
    """White six-arm flakes with a dark halo; fixed 32 px spacing at every zoom."""
    scale = 3
    image = Image.new('RGBA', (256*scale, 256*scale))
    draw = ImageDraw.Draw(image)
    for y in range(16, 256, 32):
        for x in range(16, 256, 32):
            if values[y, x] < .1:
                continue
            lines = []
            for arm in range(6):
                angle = arm*math.pi/3
                tip = (x+5*math.cos(angle), y+5*math.sin(angle))
                lines.append(((x,y), tip))
                junction = (x+3*math.cos(angle), y+3*math.sin(angle))
                for side in [-1,1]:
                    branch = angle + side*math.pi/3
                    lines.append((junction, (junction[0]-2*math.cos(branch), junction[1]-2*math.sin(branch))))
            for color, width in [((24,40,55,220),3*scale), ((255,255,255,255),scale)]:
                for line in lines:
                    draw.line([(round(px*scale),round(py*scale)) for px,py in line], fill=color, width=width)
    return np.asarray(image.resize((256,256),Image.Resampling.LANCZOS))


# Adjacent high-zoom tiles reuse a single z12 model grid (already much finer
# than AROME). Only the symbols are drawn at the requested screen resolution.
_grid_locks = [threading.Lock() for _ in range(32)]
_grid_slots = threading.BoundedSemaphore(2)


@lru_cache(maxsize=64)
def _snow_grid(start, end, source, transform, revision):
    with _grid_slots:
        return snow_grid(start,end,source,transform)


def shared_snow_grid(start, end, source, transform, revision):
    key = (start,end,source,transform,revision)
    # functools caches results, but does not coalesce simultaneous misses.
    with _grid_locks[hash(key) % len(_grid_locks)]:
        return _snow_grid(*key)


@lru_cache(maxsize=64)
def regional_mask(transform, geometry):
    projected = transform_geom('EPSG:4326','EPSG:3857',json.loads(geometry))
    return geometry_mask([projected],out_shape=(256,256),transform=transform,invert=True)


@lru_cache(maxsize=256)
def snow_png(start, end, source, transform, revision, factor=1, column=0, row=0,
             regional_start=None, regional_end=None, regional_geometry=""):
    # The coverage revision invalidates empty tiles when the hourly archive advances.
    mask = regional_mask(transform,regional_geometry) if regional_start is not None else None
    regional_only = mask is not None and mask.all()
    selected_start,selected_end = (regional_start,regional_end) if regional_only else (start,end)
    selected_source = 'paca' if regional_only else source
    values = shared_snow_grid(selected_start,selected_end,selected_source,transform,revision)
    if mask is not None and mask.any() and not regional_only:
        regional = shared_snow_grid(regional_start,regional_end,'paca',transform,revision)
        values = np.where(mask,regional,values)
    if factor > 1:
        columns = (column*256+np.arange(256))//factor
        rows = (row*256+np.arange(256))//factor
        values = values[np.ix_(rows,columns)]
    rgba = snowflake_rgba(values)
    buffer = io.BytesIO()
    Image.fromarray(rgba).save(buffer,format='PNG')
    return buffer.getvalue()
