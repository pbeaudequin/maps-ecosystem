"""Real editor + real Flask store: draw, geographic alignment, reload, public share.

Start Maps locally with an isolated TRACE_STORE_DIR, build annotations, then:
    python stacks/maps/checks/annotations.py http://127.0.0.1:8793 /tmp/maps-annotations-evidence
"""
import io
import base64
import json
import sys
import os
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright, expect

base = sys.argv[1] if len(sys.argv) > 1 else 'http://127.0.0.1:8793'
out = Path(sys.argv[2] if len(sys.argv) > 2 else '/tmp/maps-annotations-evidence')
out.mkdir(parents=True, exist_ok=True)
errors, alignments = [], []


def fixtures(page):
    if not os.environ.get('MAPS_REAL_TILES'):
        page.route('**/tiles/**', lambda r: r.fulfill(status=204))
    page.route('**/elevation*', lambda r: r.fulfill(json={'elevation_m': 1500}))
    if not os.environ.get('MAPS_REAL_TILES'):
        page.route('https://tile.openstreetmap.org/**', lambda r: r.fulfill(status=204))
    page.on('pageerror', lambda error: errors.append(str(error)))


def red_center(page):
    readonly = page.locator('.trace-annotation-image').first
    if page.locator('#annotations-canvas').is_hidden():
        expect(readonly).to_be_visible(timeout=15000)
        expect(readonly).to_have_js_property('complete', True)
        page.wait_for_function("document.querySelector('.trace-annotation-image')?.naturalWidth > 0")
        raw = readonly.evaluate("img => {const c=document.createElement('canvas');c.width=img.naturalWidth;c.height=img.naturalHeight;c.getContext('2d').drawImage(img,0,0);return c.toDataURL().split(',')[1];}")
        box = readonly.bounding_box()
    else:
        raw = page.locator('#annotations-canvas canvas.excalidraw__canvas.static').evaluate("canvas => canvas.toDataURL().split(',')[1]")
        box = None
    image = Image.open(io.BytesIO(base64.b64decode(raw))).convert('RGBA')
    points = [(x, y) for y in range(image.height) for x in range(image.width)
              if (lambda c: c[0] > 130 and c[1] < 90 and c[2] < 100 and c[3] > 10)(image.getpixel((x, y)))]
    assert points, 'No red annotation rendered'
    xs, ys = zip(*points)
    center = [(min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2]
    return [box['x'] + (center[0] + .5) * box['width'] / image.width,
            box['y'] + (center[1] + .5) * box['height'] / image.height] if box else center


with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(viewport={'width': 1280, 'height': 900})
    fixtures(page)
    page.goto(base + '/?lat=45&lon=6&z=15')
    page.locator('#gpx').set_input_files({'name': 'Annotations verification.gpx', 'mimeType': 'application/gpx+xml', 'buffer': b'<gpx><trk><trkseg><trkpt lat="45" lon="6"/><trkpt lat="45.001" lon="6.001"/></trkseg></trk></gpx>'})
    with page.expect_response(lambda r: '/api/imports' in r.url and r.request.method == 'POST') as saved_response:
        page.get_by_role('button', name='Annoter Annotations verification.gpx', exact=False).click()
    trace_id = saved_response.value.json()['id']
    expect(page.locator('#annotations-status')).to_have_text('Enregistré', timeout=15000)
    anchor = page.evaluate('() => {const p=map.containerPointToLatLng([500,350]);return [p.lat,p.lng];}')
    page.locator('#annotations-canvas label[title^="Ellipse"]').click()
    page.locator('#annotations-canvas label[title="Architecte"]').click()
    page.mouse.move(450, 320)
    page.mouse.down()
    page.mouse.move(550, 380, steps=15)
    page.mouse.up()
    page.locator('#annotations-save').click()
    expect(page.locator('#annotations-status')).to_have_text('Enregistré')
    page.locator('#annotations-mode').click()
    for zoom in (15, 12, 18, 14):
        page.evaluate('([anchor,z]) => {map.setView(anchor,z,{animate:false});map.panBy([70,-40],{animate:false});}', [anchor, zoom])
        page.wait_for_timeout(250)
        actual = red_center(page)
        expected = page.evaluate('anchor => {const p=map.latLngToContainerPoint(anchor);return [p.x,p.y];}', anchor)
        error = max(abs(a-b) for a,b in zip(actual,expected))
        alignments.append({'zoom': zoom, 'expected': expected, 'actual': actual, 'maxErrorPx': error})
        assert error <= 3, alignments[-1]
    # Exercise text editing/keyboard handling and arrows through the real UI.
    page.locator('#annotations-mode').click()
    page.locator('#annotations-canvas label[title^="Texte"]').click()
    page.mouse.click(400, 250)
    page.keyboard.type('Passage delicat')
    page.keyboard.press('Escape')
    page.locator('#annotations-mode').click()
    page.locator('#annotations-canvas label[title^="Flèche"]').click()
    page.mouse.move(400, 300); page.mouse.down(); page.mouse.move(450, 350, steps=8); page.mouse.up()
    page.locator('#annotations-save').click()
    expect(page.locator('#annotations-status')).to_have_text('Enregistré')
    page.locator('#annotations-mode').click()
    page.screenshot(path=str(out/'desktop.png'))
    page.locator('#annotations-share').click()
    expect(page.locator('#annotations-link')).to_be_visible()
    url = page.locator('#annotations-link input').input_value()
    original = page.request.get(base+f'/api/traces/{trace_id}/annotations').json()['document']
    page.reload()
    # Open the saved import through its real library action.
    page.evaluate("document.querySelector('[data-section=tracks]').hidden=false;document.querySelector('#panel').hidden=false")
    page.locator('.server-trace-entry').filter(has_text='Annotations verification').first.get_by_role('button',name='Annoter',exact=True).click(force=True)
    expect(page.locator('#annotations-status')).to_have_text('Prêt', timeout=15000)
    page.locator('#annotations-mode').click()
    assert len(page.request.get(base+f'/api/traces/{trace_id}/annotations').json()['document']['elements']) == 3
    assert red_center(page)
    # Separate context proves no owner browser storage or login is needed.
    context = browser.new_context(viewport={'width':390,'height':844}, is_mobile=True, has_touch=True)
    recipient = context.new_page(); fixtures(recipient)
    recipient.goto(url)
    expect(recipient.locator('#share-name')).to_have_text('Annotations verification')
    expect(recipient.locator('#annotations-canvas canvas.excalidraw__canvas.static')).to_be_visible(timeout=15000)
    recipient.wait_for_timeout(400)
    assert red_center(recipient)
    assert recipient.locator('#annotations-canvas .App-toolbar').count() == 0 or not recipient.locator('#annotations-canvas .App-toolbar').is_visible()
    assert recipient.request.get(url+'/gpx').body().startswith(b'<gpx>')
    recipient.screenshot(path=str(out/'shared-mobile.png'))
    page.locator('#annotations-revoke').click()
    expect(page.locator('#annotations-status')).to_have_text('Lien révoqué')
    assert recipient.request.get(url+'/data').status == 404
    # Another editor wins: a stale autosave must preserve a downloadable local draft.
    latest = page.request.get(base+f'/api/traces/{trace_id}/annotations').json()
    remote = page.request.put(base+f'/api/traces/{trace_id}/annotations', data={'revision': latest['revision'], 'document': latest['document']})
    assert remote.status == 200
    page.locator('#annotations-mode').click()
    page.locator('#annotations-canvas label[title^="Rectangle"]').click()
    page.mouse.move(450, 250); page.mouse.down(); page.mouse.move(530, 290, steps=8); page.mouse.up()
    expect(page.locator('#annotations-status')).to_contain_text('Conflit', timeout=5000)
    with page.expect_download() as download:
        page.locator('#annotations-export').click()
    local = json.loads(Path(download.value.path()).read_text())
    assert len(local['elements']) == 4
    assert len(page.request.get(base+f'/api/traces/{trace_id}/annotations').json()['document']['elements']) == 3
    page.on('dialog', lambda dialog: dialog.accept())
    page.locator('#annotations-reload').click()
    expect(page.locator('#annotations-status')).to_have_text('Prêt')
    assert page.request.delete(base+f'/api/traces/{trace_id}').status == 204
    assert not errors, errors
    report={'alignments':alignments,'reloadElements':len(original['elements']),'conflictDraftElements':len(local['elements']),'publicReadOnly':True,'revocation':404,'pageErrors':errors}
    (out/'results.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report,indent=2))
    browser.close()
