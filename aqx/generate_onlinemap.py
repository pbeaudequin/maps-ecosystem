"""Render Cartograph's documented v3 definition from the shared AQX sources.

Format: https://www.cartograph.eu/v3/add-ons/online-maps/
"""
import json
from xml.etree import ElementTree as ET

from generate_aqx import render_aqx


def render_onlinemap(token):
    root = ET.fromstring(render_aqx(token))
    maps = []
    for source in root.findall('source'):
        levels = source.find('zoom-levels')
        zooms = []
        for part in levels.get('z').split(','):
            bounds = part.split('-')
            zooms.extend(range(int(bounds[0]), int(bounds[-1]) + 1))
        # Cartograph accepts the same {$x}/{$y}/{$z} variables as AlpineQuest.
        headers = []
        for header in levels.findall('header'):
            key, value = header.text.split(':', 1)
            headers.append({'key': key.strip(), 'value': value.strip()})
        longitude, latitude, zoom = source.findtext('preview-location').split(',')
        maps.append({
            'name': {'default': source.findtext('name')},
            'description': {'default': root.findtext('description')},
            'type': 'onlinemap',
            'url': levels.findtext('server').replace('{$', '{'),
            'attribution': source.findtext('copyright'),
            'enable_tile_download': True,
            'defaultLatitude': float(latitude),
            'defaultLongitude': float(longitude),
            'defaultZoom': int(zoom),
            'minZoom': min(zooms), 'maxZoom': max(zooms),
            # This is the value required by Cartograph's definition format,
            # including its standard XYZ example; it is not a WMS request CRS.
            'projection': 'EPSG_4326',
            'headers': headers,
            'unique_id': 'fr.b8n.tiles.' + source.get('id'),
            'folder_key': 'fr.b8n.tiles',
        })
    definition = {
        'version': 3,
        'folders': [{'name': {'default': 'B8N'}, 'description': {'default': ''},
                     'folder_key': '', 'key': 'fr.b8n.tiles'}],
        'maps': maps,
    }
    return (json.dumps(definition, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
