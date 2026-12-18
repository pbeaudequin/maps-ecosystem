"""Real UI -> saved scene -> print-map raster -> downloaded PDF regression.

Run with the Maps development venv, an isolated local Flask store, and built editor:
  python stacks/maps/checks/annotation_print.py http://127.0.0.1:8793 /tmp/annotation-print
Set BASELINE=1 to serve the pre-change profile/print scripts for a negative control.
"""
import base64
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from PIL import Image
from playwright.sync_api import sync_playwright, expect

base = sys.argv[1]
out = Path(sys.argv[2]); out.mkdir(parents=True, exist_ok=True)
root = Path(__file__).resolve().parents[3]
errors = []

def red_pixels(image):
    return [(x, y) for y in range(image.height) for x in range(image.width)
            if (lambda c: c[0] > 130 and c[1] < 100 and c[2] < 110)(image.getpixel((x, y))) ]

with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(viewport={'width':1280, 'height':900})
    def fixtures(page):
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.context.route('**/tiles/**', lambda route: route.fulfill(status=204))
        page.context.route('**/elevation*', lambda route: route.fulfill(json={'elevation_m':1500}))
        page.context.route('**/api/athm*', lambda route: route.fulfill(status=204))
        if os.environ.get('BASELINE'):
            for asset in ('profile.js', 'course-print.js', 'course-print-view.js'):
                original = subprocess.check_output(['git','show',f'{os.environ.get("BASELINE_REF", "3b059b4")}:stacks/maps/static/{asset}'], cwd=root).decode()
                if asset == 'course-print.js':
                    original = original.replace('printWindow.document.open();printWindow.document.write(documentHtml);printWindow.document.close();', "printWindow.location.replace(URL.createObjectURL(new Blob([documentHtml],{type:'text/html'})));")
                page.context.route(f'**/assets/{asset}*', lambda route, request, body=original: route.fulfill(body=body, content_type='application/javascript'))
    fixtures(page)
    page.context.on('page', lambda new_page: new_page.on('pageerror', lambda error: errors.append(str(error))))
    page.goto(base+'/?lat=45&lon=6&z=15')
    page.locator('#gpx').set_input_files({'name':'Annotation PDF.gpx','mimeType':'application/gpx+xml','buffer':b'<gpx><trk><trkseg><trkpt lat="45" lon="6"><ele>1500</ele></trkpt><trkpt lat="45.003" lon="6.004"><ele>1600</ele></trkpt></trkseg></trk></gpx>'})
    annotate = page.get_by_role('button',name='Annoter Annotation PDF.gpx',exact=False)
    rename = page.get_by_role('button',name='Renommer Annotation PDF.gpx',exact=False)
    icons_distinct = annotate.locator('path').get_attribute('d') != rename.locator('path').get_attribute('d')
    with page.expect_response(lambda r: '/api/imports' in r.url and r.request.method == 'POST') as saved:
        annotate.click()
    trace_id = saved.value.json()['id']
    expect(page.locator('#annotations-status')).to_have_text('Enregistré',timeout=15000)
    page.locator('#annotations-canvas label[title^="Rectangle"]').click()
    page.locator('#annotations-canvas label[title="Architecte"]').click()
    for i,width in enumerate((2,4,8)):
        page.keyboard.press('v');page.mouse.click(850,500)
        page.locator('#annotations-canvas label[title^="Rectangle"]').click()
        page.locator(f'[data-annotation-width="{width}"]').click()
        page.mouse.move(470+i*80,350);page.mouse.down();page.mouse.move(510+i*80,390,steps=8);page.mouse.up()
    page.locator('#annotations-save').click()
    expect(page.locator('#annotations-status')).to_have_text('Enregistré')
    doc = page.request.get(base+f'/api/traces/{trace_id}/annotations').json()['document']
    widths = [e['strokeWidth'] for e in doc['elements']]
    # Selection changes and undo must still use Excalidraw history.
    page.mouse.click(640,350)
    page.locator('[data-annotation-width="4"]').click()
    page.locator('#annotations-save').click()
    expect(page.locator('#annotations-status')).to_have_text('Enregistré')
    selected_widths = page.request.get(base+f'/api/traces/{trace_id}/annotations').json()['document']['elements']
    assert selected_widths[-1]['strokeWidth'] == 4
    page.locator('#annotations-canvas .excalidraw').focus()
    page.keyboard.press('ControlOrMeta+z')
    page.locator('#annotations-save').click()
    expect(page.locator('#annotations-status')).to_have_text('Enregistré')
    assert page.request.get(base+f'/api/traces/{trace_id}/annotations').json()['document']['elements'][-1]['strokeWidth'] == 8
    page.screenshot(path=str(out/'editor.png'))
    page.locator('#annotations-mode').click()
    # Avoid waiting for unrelated network BRA/ATHM calls; keep real profile construction.
    page.evaluate("window.getPrintableBra=async()=>({massifs:[],bulletins:[]})")
    profile_id = page.evaluate('window.getImportedProfiles()[0].id')
    with page.expect_popup() as popup:
        page.evaluate('id=>window.printCourse(id)',profile_id)
    print_page = popup.value
    try:
        expect(print_page.locator('#download-pdf')).to_be_visible(timeout=20000)
    except Exception:
        print('PDF debug', print_page.locator('#loading').text_content(), errors, print_page.evaluate('({base:document.baseURI,html:document.documentElement.outerHTML.slice(-900),resources:performance.getEntriesByType("resource").map(r=>r.name)})'), flush=True)
        print_page.screenshot(path=str(out/'print-failure.png'))
        raise
    raw = print_page.locator('.print-map-image').evaluate("img=>img.src.split(',')[1]")
    image = Image.open(io.BytesIO(base64.b64decode(raw))).convert('RGB')
    image.save(out/'print-map.png')
    pixels = red_pixels(image)
    positions = print_page.evaluate('''doc => {
      const target=document.querySelector('#print-map'), node=document.createElement('div');
      node.style.cssText=`width:${target.clientWidth}px;height:${target.clientHeight}px;position:absolute;left:-10000px`;
      document.body.append(node);
      const m=L.map(node);m.fitBounds(L.latLngBounds(profile.points),{padding:[42,42],maxZoom:14});
      const o=m.project(doc.origin,15), scale=2**(m.getZoom()-15);
      const result=doc.elements.map(e=>{const p=m.latLngToContainerPoint(m.unproject([o.x+e.x+e.width/2,o.y+e.y],15));return [p.x*2,p.y*2];});
      m.remove();node.remove();return result;
    }''',doc)
    alignment = [round(min((abs(x-a)+abs(y-b) for x,y in pixels),default=9999),2) for a,b in positions]

    with print_page.expect_download(timeout=30000) as download:
        print_page.locator('#download-pdf').click()
    download.value.save_as(out/'annotations.pdf')
    subprocess.run(['pdftoppm','-f','1','-singlefile','-scale-to','1600','-png',str(out/'annotations.pdf'),str(out/'pdf-page-1')],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    pdf_image = Image.open(out/'pdf-page-1.png').convert('RGB')
    pdf_red = red_pixels(pdf_image)
    # Measure the three rectangle top edges in the actual downloaded/rasterized PDF.
    remaining = set(pdf_red); components = []
    while remaining:
        stack = [remaining.pop()]; component = []
        while stack:
            x,y = stack.pop(); component.append((x,y))
            for neighbor in ((x-1,y),(x+1,y),(x,y-1),(x,y+1)):
                if neighbor in remaining: remaining.remove(neighbor); stack.append(neighbor)
        xs,ys = zip(*component)
        if max(xs)-min(xs)>15 and max(ys)-min(ys)>15:
            components.append((min(xs),max(xs),min(ys),max(ys),set(component)))
    components = sorted(components,key=lambda c:(c[1]-c[0])*(c[3]-c[2]),reverse=True)[:3]
    components.sort(key=lambda c:c[0])
    pdf_scale = pdf_image.width / (210 * 96 / 25.4)
    pdf_widths = [round(sum((round((left+right)/2),y) in points for y in range(top,round((top+bottom)/2))) / pdf_scale,2)
                  for left,right,top,bottom,points in components]

    result = {'iconsDistinct':icons_distinct,'savedWidths':widths,'printRedPixels':len(pixels),'pdfRedPixels':len(pdf_red),'pdfStrokeWidthsCssPx':pdf_widths,'alignmentErrorPx':alignment,'pageErrors':errors}
    (out/'results.json').write_text(json.dumps(result,indent=2))
    assert icons_distinct and widths==[2,4,8] and len(pixels)>20 and len(pdf_red)>20 and max(alignment)<=4 and len(pdf_widths)==3 and all(abs(a-b)<=1 for a,b in zip(pdf_widths,(2,4,8))) and not errors, result
    # Closing the overlay must still load annotations from the trace store.
    page.locator('#annotations-close').click()
    with page.expect_popup() as saved_popup:
        page.evaluate('id=>window.printCourse(id)',profile_id)
    saved_print = saved_popup.value
    expect(saved_print.locator('#download-pdf')).to_be_visible(timeout=20000)
    assert saved_print.locator('.print-map-image').evaluate('img=>img.src') == print_page.locator('.print-map-image').evaluate('img=>img.src')
    # Mobile controls remain reachable without overlapping the annotations panel.
    page.set_viewport_size({'width':390,'height':844})
    page.evaluate('id=>window.openTraceAnnotations({id,name:"Mobile annotations"})',trace_id)
    expect(page.locator('[data-annotation-width="8"]')).to_be_visible(timeout=15000)
    page.locator('[data-annotation-width="8"]').click()
    page.screenshot(path=str(out/'mobile-editor.png'))
    assert not errors, errors
    result.update({'savedScenePrintMatches':True,'mobileWidthClickable':True})
    (out/'results.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))
    page.request.delete(base+f'/api/traces/{trace_id}')
    browser.close()
