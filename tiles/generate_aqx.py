"""Generate a private AlpineQuest map and overlay configuration."""
import argparse
import os
from pathlib import Path
from xml.etree import ElementTree as ET

TILES_ORIGIN = os.getenv('TILES_PUBLIC_ORIGIN', 'http://localhost:18082').rstrip('/')


def add_source(root, *, source_id, name, server, zooms, header, overlay=None, attribution=None):
    attributes = {'id': source_id}
    if overlay:
        attributes.update(overlay, layer='true')
    else:
        attributes['type'] = 'topo'
    source = ET.SubElement(root, 'source', attributes)
    ET.SubElement(source, 'name').text = name
    ET.SubElement(source, 'data-source').text = TILES_ORIGIN + '/'
    ET.SubElement(source, 'copyright').text = (
        attribution or
        'France: © IGN. Italie: Sorbetto / tartamillo, CC BY-NC-SA 4.0 IT. © OpenStreetMap contributors.'
    )
    ET.SubElement(source, 'preview-location').text = '7.1500625,44.2025625,15'
    levels = ET.SubElement(source, 'zoom-levels', {'z': zooms})
    ET.SubElement(levels, 'server').text = server
    ET.SubElement(levels, 'header').text = header


def render_aqx(token):
    header = f'Authorization: Bearer {token}'

    root = ET.Element('aqx', {'version': '11'})
    ET.SubElement(root, 'name').text = 'b8n - Alpes franco-italiennes'
    ET.SubElement(root, 'description').text = (
        'Fond IGN/Sorbetto, terrain avalancheux ATHM et pistes de ski. Usage privé. '
        'ATHM décrit le terrain, pas les conditions avalanche du jour.'
    )
    # Keep the original source ID so AlpineQuest can update the installed map.
    add_source(root, source_id='B8NAlpsSlopes34V1', name='b8n - IGN + Sorbetto + pentes',
               server=TILES_ORIGIN + '/topo-slopes/{$z}/{$x}/{$y}.png',
               zooms='3,5,7,8,9,10,11,12,13,14,15,16', header=header)
    add_source(root, source_id='B8NAlpsATHMV1', name='b8n - Terrain avalancheux ATHM',
               server=TILES_ORIGIN + '/athm/{$z}/{$x}/{$y}.png',
               zooms='4-15', header=header, overlay={'opacity': '70', 'overscales': '4'},
               attribution='© Skitourenguru — ATHM, terrain statique ; pas le bulletin avalanche du jour')
    add_source(root, source_id='B8NSkiRunsV1', name='b8n - Pistes de ski',
               server=TILES_ORIGIN + '/ski-runs/{$z}/{$x}/{$y}.png',
               zooms='12-16', header=header, overlay={'opacity': '100'},
               attribution='OpenSkiData / OpenSkiMap.org, © OpenStreetMap contributors (ODbL), '
                           'Skimap.org, Who’s On First, © Mapterhorn — https://openskidata.org/')
    ET.indent(root)
    return ET.tostring(root, encoding='utf-8', xml_declaration=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--token-file', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    token = args.token_file.read_text().strip()
    if len(token) < 32 or any(character.isspace() for character in token):
        parser.error('invalid bearer token')
    content = render_aqx(token)
    descriptor = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, 'wb') as output:
        output.write(content)


if __name__ == '__main__':
    main()
