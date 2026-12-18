"""Real editor/Flask regression: annotations follow displayed traces and PDF widths.
python stacks/maps/checks/annotation_binding.py http://127.0.0.1:8793 /tmp/binding
"""
import base64
import io
import json
from pathlib import Path
import sys
from PIL import Image
from playwright.sync_api import sync_playwright, expect
base=sys.argv[1];out=Path(sys.argv[2]);out.mkdir(parents=True,exist_ok=True)
errors=[]
with sync_playwright() as p:
 b=p.chromium.launch();page=b.new_page(viewport={'width':1280,'height':900})
 page.on('pageerror',lambda e:errors.append(str(e)))
 page.route('**/tiles/**',lambda r:r.fulfill(status=204))
 page.route('**/elevation*',lambda r:r.fulfill(json={'elevation_m':1500}))
 page.add_init_script('if(!localStorage.getItem("b8n-trace"))localStorage.setItem("b8n-trace",JSON.stringify({name:"Annotations liées",points:[[45,6],[45.003,6.004]]}));')
 page.goto(base+'/?lat=45&lon=6&z=15')
 with page.expect_response(lambda r:r.url.endswith('/api/traces') and r.request.method=='POST') as created:
  page.get_by_role('button',name='Annoter Annotations liées',exact=True).click()
 trace_id=created.value.json()['id']
 expect(page.locator('#annotations-status')).to_have_text('Enregistré',timeout=15000)
 page.locator('#annotations-canvas label[title^="Rectangle"]').click()
 page.locator('#annotations-canvas label[title="Architecte"]').click()
 for i,width in enumerate((2,4,8)):
  page.keyboard.press('v');page.mouse.click(850,500)
  page.locator('#annotations-canvas label[title^="Rectangle"]').click()
  page.locator(f'[data-annotation-width="{width}"]').click()
  page.mouse.move(440+i*90,320);page.mouse.down();page.mouse.move(500+i*90,400,steps=8);page.mouse.up()
 page.locator('#annotations-save').click();expect(page.locator('#annotations-status')).to_have_text('Enregistré')
 doc=page.request.get(base+f'/api/traces/{trace_id}/annotations').json()['document']
 page.locator('#annotations-close').click()
 layer=page.locator(f'.trace-annotation-image[data-trace-id="{trace_id}"]')
 expect(layer).to_be_visible(timeout=15000)
 page.screenshot(path=str(out/'navigation.png'))
 # Reopening the normal page must load the scene automatically, without Annoter.
 page.reload();expect(layer).to_be_visible(timeout=15000)
 assert page.locator('#annotations-panel').is_hidden()
 # The readonly image follows the geographic camera and lets pointer gestures through.
 assert layer.evaluate('n=>getComputedStyle(n).pointerEvents')=='none'
 before=layer.bounding_box();page.evaluate('map.setZoom(14,{animate:false})');after=layer.bounding_box()
 assert abs(after['width']/before['width']-.5)<.03,(before,after)
 page.get_by_role('button',name='Annoter Annotations liées',exact=True).click()
 expect(page.locator('#annotations-canvas')).to_be_visible()
 page.locator('#annotations-mode').click();expect(layer).to_be_visible(timeout=15000)
 page.locator('#annotations-close').click();expect(layer).to_be_visible()
 # PDF widths must remain 2/4/8 CSS pixels, independent of the fitted map zoom.
 measurements={}
 for zoom in (12,14,15):
  raw=page.evaluate('''async ({doc,zoom})=>{
   const {drawAnnotationsForPrint}=await import('/assets/annotations/editor.js');
   map.setView(doc.origin,zoom,{animate:false});
   const canvas=document.createElement('canvas');canvas.width=1280;canvas.height=900;
   await drawAnnotationsForPrint(canvas.getContext('2d'),map,doc);
   return canvas.toDataURL().split(',')[1];
  }''',{'doc':doc,'zoom':zoom})
  image=Image.open(io.BytesIO(base64.b64decode(raw))).convert('RGBA');image.save(out/f'widths-z{zoom}.png')
  positions=page.evaluate('''doc=>{const o=map.project(doc.origin,15);return doc.elements.map(e=>{const p=map.latLngToContainerPoint(map.unproject([o.x+e.x+e.width/2,o.y+e.y],15));return [p.x,p.y,e.height*2**(map.getZoom()-15)];});}''',doc)
  values=[]
  for x,y,height in positions:
   xx=round(x);limit=max(1,min(12,int(height*.4)))
   count=sum(1 for yy in range(round(y)-12,round(y)+limit) if 0<=yy<900 and image.getpixel((xx,yy))[0]>130 and image.getpixel((xx,yy))[1]<100 and image.getpixel((xx,yy))[3]>120)
   values.append(count)
  measurements[str(zoom)]=values
 assert all(all(abs(a-b)<=1 for a,b in zip(values,(2,4,8))) for values in measurements.values()),measurements
 # Starting another trace keeps the old scene bound to its retained trace.
 page.keyboard.press('w');page.locator('#trace-mode-direct').click()
 page.mouse.click(350,500);page.mouse.click(500,550);page.keyboard.press('Escape')
 expect(layer).to_be_visible()
 with page.expect_response(lambda r:r.url.endswith('/api/traces') and r.request.method=='POST') as second:
  page.get_by_role('button',name='Annoter Trace 1',exact=True).click()
 second_id=second.value.json()['id']
 expect(page.locator('#annotations-status')).to_have_text('Enregistré',timeout=15000)
 page.locator('#annotations-canvas label[title^="Rectangle"]').click()
 page.mouse.move(350,280);page.mouse.down();page.mouse.move(420,350,steps=8);page.mouse.up()
 page.locator('#annotations-save').click();expect(page.locator('#annotations-status')).to_have_text('Enregistré')
 page.locator('#annotations-close').click()
 expect(page.locator('.trace-annotation-image')).to_have_count(2,timeout=15000)
 page.reload();expect(page.locator('.trace-annotation-image')).to_have_count(2,timeout=15000)
 # Editing the retained trace keeps the other trace's annotations visible.
 page.get_by_role('button',name='Annoter Annotations liées',exact=True).click()
 expect(page.locator('#annotations-canvas')).to_be_visible()
 expect(page.locator(f'.trace-annotation-image[data-trace-id="{second_id}"]')).to_be_visible()
 page.locator('#annotations-close').click();expect(layer).to_be_visible(timeout=15000)
 page.screenshot(path=str(out/'two-traces.png'))
 # Removing the trace removes its annotation layer too.
 page.get_by_role('button',name='Annoter Annotations liées',exact=True).click()
 page.evaluate("window.getSavedMapTraces().find(trace=>trace.title==='Annotations liées').remove()")
 expect(page.locator('#annotations-canvas')).to_be_hidden()
 expect(page.locator(f'.trace-annotation-image[data-trace-id="{second_id}"]')).to_be_visible()
 expect(layer).to_have_count(0)
 assert not errors,errors
 page.request.delete(base+f'/api/traces/{trace_id}');page.request.delete(base+f'/api/traces/{second_id}')
 result={'autoReload':True,'readonlyNavigation':True,'zoomScale':after['width']/before['width'],'pdfWidths':measurements,'removedWithTrace':True,'multipleScenesAfterReload':2,'retainedTraceEditable':True,'pageErrors':errors}
 (out/'results.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2));b.close()
