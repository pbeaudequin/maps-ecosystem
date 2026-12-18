"""Browser checks with deterministic elevation fixtures; no live services required.

Run with a Python environment containing playwright, Pillow and its Chromium browser:
    python stacks/maps/checks/multiple_traces.py
"""
import json
import io
import os
import re
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlparse

from PIL import Image
from playwright.sync_api import sync_playwright, expect

STATIC = Path(os.environ.get("MAPS_STATIC", Path(__file__).resolve().parents[1] / "static"))


class MultipleTraces(unittest.TestCase):
    def setUp(self):
        self.playwright = sync_playwright().start()
        self.browser = self.playwright.chromium.launch()
        self.page = self.browser.new_page(viewport={"width": 1280, "height": 900})
        self.errors = []
        self.fail_lat = None
        self.altitudes = [100, 130, 110, 150]
        self.profile_source = 'IGN RGE ALTI'
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        self.page.route("**/*", self.respond)
        self.page.context.route("**/healthz", self.respond)

    def tearDown(self):
        self.browser.close()
        self.playwright.stop()
        self.assertEqual(self.errors, [])

    def respond(self, route):
        path = urlparse(route.request.url).path
        if path == "/healthz":
            return route.fulfill(json={"status": "ok"})
        if path == "/qr.svg":
            return route.fulfill(status=200, content_type="image/svg+xml", body='<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"/>')
        if path in ("/assets/solar-timeline.js", "/assets/solar-timeline.css"):
            common = Path(__file__).resolve().parents[2] / "common" / "solar-timeline"
            return route.fulfill(path=common / Path(path).name)
        if path == "/solar/route-exposure":
            return route.fulfill(json={"exposure": ["night"] * len(route.request.post_data_json)})
        if path.startswith("/solar/"):
            tile = io.BytesIO()
            Image.new("RGBA", (256, 256)).save(tile, format="PNG")
            return route.fulfill(content_type="image/png", body=tile.getvalue())
        if path == "/":
            html = (STATIC / "index.html").read_text()
            for component in ("place-search", "radar-period-slider"):
                html = html.replace(f"<!-- {component} -->", (STATIC / f"{component}.html").read_text(), 1)
            return route.fulfill(content_type="text/html", body=html)
        if path.startswith("/assets/"):
            return route.fulfill(path=STATIC / path.removeprefix("/assets/"))
        if path == "/elevation-path-profile":
            vertices = route.request.post_data_json["points"]
            if self.fail_lat is not None and vertices[0][0] == self.fail_lat:
                return route.fulfill(status=502, body="unavailable")
            a, b = vertices[0], vertices[-1]
            points = [{"lat": a[0]+(b[0]-a[0])*i/3, "lon": a[1]+(b[1]-a[1])*i/3,
                       "elevation_m": altitude} for i, altitude in enumerate(self.altitudes)]
            return route.fulfill(json={"points": points, "source": self.profile_source})
        if path == "/elevation":
            return route.fulfill(json={"elevation_m": 100})
        if path == "/route":
            a, b = route.request.post_data_json['points']
            return route.fulfill(json={"points": [a, [(a[0]+b[0])/2+0.0001, (a[1]+b[1])/2], b]})
        if path == '/search':
            return route.fulfill(json={'results': [
                {'name': 'Chamonix-Mont-Blanc', 'detail': 'Haute-Savoie, France', 'lat': 45.9237, 'lon': 6.8694},
                {'name': 'Chamonix Sud', 'detail': 'Chamonix-Mont-Blanc, France', 'lat': 45.917, 'lon': 6.865},
            ]})
        return route.fulfill(status=204)

    def open(self, storage=None, url="https://maps.test/?lat=45&lon=6&z=15"):
        if storage:
            self.page.add_init_script("if (!sessionStorage.seeded) { for (const [k,v] of Object.entries(" + json.dumps(storage) + ")) localStorage.setItem(k, JSON.stringify(v)); sessionStorage.seeded='1'; }")
        self.page.goto(url)

    def draw_trace(self, positions):
        for index, (x, y) in enumerate(positions):
            self.page.mouse.move(x, y)
            self.page.keyboard.press("w")
            expect(self.page.locator(".trace-vertex")).to_have_count(index+1)
        self.page.keyboard.press("Escape")

    def test_solar_profile_moves_shadow_tiles_across_midnight(self):
        self.open(
            {"b8n-trace": {"name": "Traversée", "points": [[45, 6], [45.005, 6]]}},
            url="https://maps.test/?lat=45&lon=6&z=15&solar=1",
        )
        self.page.locator("#profile-solar").check()
        self.page.locator("#profile-solar-date").fill("2026-12-15")
        self.page.locator("#profile-solar-time").fill("23:59")
        self.page.locator("#profile-solar-form button[type=submit]").click()
        graph = self.page.locator("#profile-graph")
        expect(graph).to_have_accessible_name("Profil d’altitude selon l’heure de passage")

        def move_cursor(fraction):
            point = graph.evaluate("""(svg, fraction) => {
                const {left, right, top, bottom} = profilePlot;
                const point = new DOMPoint(left + (right-left)*fraction, (top+bottom)/2);
                return point.matrixTransform(svg.getScreenCTM()).toJSON();
            }""", fraction)
            self.page.mouse.move(point["x"], point["y"])

        for fraction, day in [(0.01, "2026-12-15"), (0.95, "2026-12-16"), (0.01, "2026-12-15")]:
            move_cursor(fraction)
            expect(self.page.locator("#solar-day")).to_have_value(day)
            hour = re.findall(r"(\d{2}):(\d{2})", self.page.locator("#profile-hover").inner_text())[-1]
            minute = (int(hour[0])*60 + int(hour[1])) // 5 * 5
            expect(self.page.locator("#solar-time")).to_have_value(str(minute))
            visible_frame = self.page.locator(".leaflet-solar-pane .leaflet-layer").filter(
                has=self.page.locator(f'img[src*="/{day}/{minute}.png"]')
            )
            expect(visible_frame).to_have_css("opacity", "0.58")

        self.page.mouse.down()
        move_cursor(0.65)
        expect(self.page.locator("#solar-day")).to_have_value("2026-12-15")
        self.page.mouse.up()
        self.page.locator("#profile-reset-zoom").click()

        self.page.mouse.move(5, 5)
        expect(self.page.locator("#solar-day")).to_have_value("2026-12-15")
        self.page.locator("#profile-solar").uncheck()
        move_cursor(0.95)
        expect(self.page.locator("#solar-day")).to_have_value("2026-12-15")

        self.page.locator("#profile-solar").check()
        self.page.locator("#solar-toggle").evaluate("toggle => toggle.click()")
        move_cursor(0.01)
        move_cursor(0.95)
        expect(self.page.locator("#profile-hover")).to_contain_text("16/12")
        expect(self.page.locator("#solar-day")).to_have_value("2026-12-15")
        expect(self.page.locator(".leaflet-solar-pane .leaflet-layer")).to_have_count(0)

    def test_w_sessions_keep_separate_curves_after_reload_and_share(self):
        self.open()
        self.draw_trace([(400, 300), (550, 300)])
        self.draw_trace([(420, 420), (700, 420)])
        expect(self.page.locator("#profile-graph path")).to_have_count(2)
        expect(self.page.locator("#profile-legend .profile-select")).to_have_count(2)
        self.assertEqual(self.page.locator("#profile-legend .profile-ascent").all_text_contents(), ["+70", "+70"])
        self.assertEqual(self.page.locator("#profile-legend .profile-descent").all_text_contents(), ["−20 m", "−20 m"])
        self.page.reload()
        expect(self.page.locator("#profile-graph path")).to_have_count(2)
        shared_url = self.page.url
        self.page.evaluate("localStorage.clear()")
        self.page.goto(shared_url)
        expect(self.page.locator("#profile-graph path")).to_have_count(2)
        self.assertIsNone(self.page.evaluate("localStorage.getItem('b8n-waypoints')"))

    def test_double_clicking_a_trace_fits_its_full_extent(self):
        # Given a long trace crossing the current map view.
        trace = {"name": "Longue", "points": [[44.95, 6.003], [45.05, 6.003]]}
        self.open({"b8n-trace": trace})
        # When double-clicking the visible trace.
        click = self.page.locator('.map-trace-line').first.evaluate("""path => {
          const point=path.getPointAtLength(path.getTotalLength()/2),matrix=path.getScreenCTM();
          return {x:matrix.a*point.x+matrix.c*point.y+matrix.e,y:matrix.b*point.x+matrix.d*point.y+matrix.f};
        }""")
        self.page.mouse.dblclick(click['x'], click['y'])
        # Then both ends fit inside the map viewport and no path menu opens.
        self.page.wait_for_function("[[44.95,6.003],[45.05,6.003]].every(point => map.getBounds().contains(point))", timeout=2000)
        self.assertTrue(self.page.evaluate("[[44.95,6.003],[45.05,6.003]].every(point => map.getBounds().contains(point))"))
        expect(self.page.locator(".leaflet-popup")).to_have_count(0)

    def test_double_clicking_trace_name_in_profile_overlay_fits_its_full_extent(self):
        # Given a trace whose full extent is much larger than the current map view.
        trace = {"name": "Longue", "points": [[44.5, 5.5], [45.5, 6.5]]}
        self.open({"b8n-trace": trace})
        name = self.page.locator("#profile-legend .profile-select")
        expect(name).to_be_visible()
        # When double-clicking its name in the graph overlay.
        name.dblclick()
        # Then the entire trace fits in the map.
        self.page.wait_for_function("[[44.5,5.5],[45.5,6.5]].every(point => map.getBounds().contains(point))", timeout=2000)
        self.assertTrue(self.page.evaluate("[[44.5,5.5],[45.5,6.5]].every(point => map.getBounds().contains(point))"))

    def test_italian_profile_draws_without_header_credit_or_about_link(self):
        self.profile_source = 'TINITALY 1.1'
        self.open({'b8n-trace': {'name': 'Susa', 'points': [[45.137, 7.047], [45.14, 7.055]]}})
        expect(self.page.locator('#profile-graph path')).to_have_count(1)
        expect(self.page.locator('#profile-legend .profile-ascent')).to_have_text('+70')
        expect(self.page.locator('#profile-detail')).to_have_count(0)
        expect(self.page.locator('.leaflet-control-attribution')).to_contain_text('TINITALY/1.1 · INGV')
        expect(self.page.get_by_text('Licence et crédits complets', exact=False)).to_have_count(0)

    def test_print_action_builds_a_course_sheet_from_the_edited_trace(self):
        trace = {'name': 'Arête nord', 'points': [[45.9237, 6.8694], [45.925, 6.872]]}
        self.page.context.add_init_script('window.print=()=>{}')
        self.open({'b8n-trace': trace})
        action = self.page.get_by_role('button', name='Préparer un PDF pour Arête nord', exact=True)
        expect(action).to_be_visible()
        with self.page.context.expect_page() as popup_info:
            action.click()
        sheet = popup_info.value
        sheet.route('**/*', self.respond)
        sheet.on('pageerror', lambda error: self.errors.append(str(error)))
        sheet.wait_for_timeout(500)
        if not sheet.locator('#course-title').inner_text():
            self.fail(f'PDF page did not render; url={sheet.url} html={sheet.locator("html").inner_html()} resources={sheet.evaluate("performance.getEntriesByType(\'resource\').map(entry=>entry.name)")} errors={self.errors}')
        expect(sheet.locator('#course-title')).to_have_text('Arête nord')
        expect(sheet.locator('#print-map')).to_be_visible()
        expect(sheet.locator('#profile-chart')).to_be_visible()
        expect(sheet.locator('#share-link')).to_have_attribute('href', re.compile(r'^https://maps\.test/\?'))
        expect(sheet.locator('#share-qr')).to_be_visible()
        expect(sheet.locator('#share-qr')).to_have_attribute('src', re.compile(r'^blob:https://maps\.test/'))
        self.assertIn('trk=', sheet.locator('#share-link').get_attribute('href'))
        self.assertEqual(sheet.locator('#share-link').get_attribute('href').split('://', 1)[0], 'https')
        self.assertEqual(sheet.locator('#course-title').inner_text(), 'Arête nord')
        expect(sheet.locator('#bra-copy')).to_contain_text('indisponible')
        expect(sheet.locator('body')).not_to_contain_text('Strava')

    def test_place_search_suggests_and_centres_without_changing_the_trace(self):
        # Given an existing trace and a search available without opening the menu.
        trace = {'name': 'À conserver', 'points': [[45, 6], [45.001, 6.001]]}
        self.open({'b8n-trace': trace})
        self.page.get_by_role('button', name='Rechercher un lieu', exact=True).click(timeout=1000)
        search = self.page.get_by_role('combobox', name='Rechercher un lieu')
        search.fill('ch')
        expect(self.page.locator('#search-status')).to_contain_text('3 caractères')
        # When choosing an autocomplete suggestion with the keyboard.
        search.fill('cham')
        expect(self.page.get_by_role('option')).to_have_count(2)
        search.press('ArrowDown')
        search.press('Enter')
        # Then the map centres on the selected location; the existing draft is untouched.
        expect(self.page.locator('#place-search')).to_be_hidden()
        expect(self.page.locator('.search-place-label')).to_contain_text('Chamonix-Mont-Blanc')
        self.assertIn('lat=45.92370', self.page.url)
        self.assertIn('lon=6.86940', self.page.url)
        self.assertEqual(self.page.evaluate("JSON.parse(localStorage.getItem('b8n-trace'))"), trace)

    def test_slash_opens_search_without_interfering_with_text_entry(self):
        # Given the map with its search closed.
        self.open()
        # When pressing / outside a text field, search opens with the field focused.
        self.page.keyboard.press('/')
        search = self.page.get_by_role('combobox', name='Rechercher un lieu')
        expect(search).to_be_focused()
        expect(search).to_have_value('')
        # Then / remains ordinary text inside the search and the trace-name field.
        search.fill('Versailles')
        search.press('/')
        expect(search).to_have_value('Versailles/')
        search.press('Escape')
        self.page.get_by_role('button', name='Ouvrir les outils', exact=True).click()
        name = self.page.locator('#trace-name')
        name.fill('Étape')
        name.press('/')
        expect(name).to_have_value('Étape/')
        expect(self.page.locator('#place-search')).to_be_hidden()
        name.press('Tab')
        # Repeating/IME and modified shortcuts must not steal focus either.
        for flags in [{'repeat': True}, {'isComposing': True}, {'ctrlKey': True}, {'metaKey': True}, {'altKey': True}]:
            self.page.locator('body').dispatch_event('keydown', {'key': '/', 'bubbles': True, **flags})
            expect(self.page.locator('#place-search')).to_be_hidden()

    def test_place_search_handles_failure_retry_and_empty_results(self):
        self.open()
        self.page.route('**/search?*', lambda route: route.fulfill(status=503, json={'error': 'unavailable'}))
        self.page.get_by_role('button', name='Rechercher un lieu', exact=True).click()
        self.page.get_by_role('combobox').fill('Chamonix')
        expect(self.page.locator('#search-status')).to_contain_text('indisponible')
        self.page.route('**/search?*', lambda route: route.fulfill(json={'results': []}))
        self.page.locator('#search-retry').click()
        expect(self.page.locator('#search-status')).to_have_text('Aucun lieu trouvé.')
        expect(self.page.get_by_role('option')).to_have_count(0)
        expect(self.page.locator('#search-retry')).to_be_hidden()

    def test_place_search_discards_late_results_after_query_change_or_escape(self):
        self.open()
        # A provider that completes even after cancellation exposes stale-response bugs.
        self.page.evaluate('''() => {
          const original=window.fetch;window.pendingSearch=[];
          window.fetch=(url,options)=>String(url).startsWith('/search?')?
            new Promise(resolve=>window.pendingSearch.push(resolve)):original(url,options);
          window.finishSearch=index=>window.pendingSearch[index]({ok:true,json:async()=>({results:[
            {name:'Obsolète',detail:'France',lat:45,lon:6}]})});
        }''')
        self.page.get_by_role('button', name='Rechercher un lieu', exact=True).click()
        search = self.page.get_by_role('combobox')
        search.fill('Chamonix')
        self.page.wait_for_function('window.pendingSearch.length === 1')
        search.fill('pa')
        self.page.evaluate('window.finishSearch(0)')
        expect(self.page.get_by_role('option')).to_have_count(0)
        expect(self.page.locator('#search-status')).to_contain_text('3 caractères')
        search.fill('Paris')
        self.page.wait_for_function('window.pendingSearch.length === 2')
        search.press('Escape')
        self.page.evaluate('window.finishSearch(1)')
        expect(self.page.locator('#place-search')).to_be_hidden()
        expect(self.page.get_by_role('option')).to_have_count(0)

    def test_place_search_fits_mobile_and_selects_by_touch(self):
        self.page.close()
        context = self.browser.new_context(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
        self.page = context.new_page()
        self.page.on('pageerror', lambda error: self.errors.append(str(error)))
        self.page.route('**/*', self.respond)
        self.open()
        self.page.get_by_role('button', name='Rechercher un lieu', exact=True).click()
        self.page.get_by_role('combobox').fill('Chamonix')
        expect(self.page.get_by_role('option')).to_have_count(2)
        bounds = self.page.locator('#place-search').bounding_box()
        self.assertGreaterEqual(bounds['x'], 0)
        self.assertLessEqual(bounds['x'] + bounds['width'], 390)
        self.page.screenshot(path='/tmp/maps-search-mobile.png')
        self.page.get_by_role('option').first.tap()
        expect(self.page.locator('#place-search')).to_be_hidden()
        self.assertIn('lat=45.92370', self.page.url)

    def test_trace_colors_remain_opaque_above_slope_tiles(self):
        # Given opaque map tiles and all four sources of trace geometry.
        tile = io.BytesIO()
        Image.new('RGB', (256, 256), '#d8b58b').save(tile, format='PNG')
        self.page.route('**/tiles/**', lambda route: route.fulfill(body=tile.getvalue(), content_type='image/png'))
        places = [{'id': 'a', 'name': 'A', 'lat': 45.003, 'lng': 5.996},
                  {'id': 'b', 'name': 'B', 'lat': 45.003, 'lng': 6.004}]
        current = {'name': 'Active', 'points': [[45.002, 5.996], [45.002, 6.004]]}
        library = [{'id': 'saved-one', 'trace': {'name': 'Conservée', 'points': [[45.001, 5.996], [45.001, 6.004]]}}]
        self.open({'b8n-waypoints': places, 'b8n-trace': current, 'b8n-trace-library': library})
        gpx = '<gpx><trk><trkseg><trkpt lat="45" lon="5.996"/><trkpt lat="45" lon="6.004"/></trkseg></trk></gpx>'
        self.page.locator('#gpx').set_input_files({'name': 'Test.gpx', 'mimeType': 'application/gpx+xml', 'buffer': gpx.encode()})
        expect(self.page.locator('#profile-graph path')).to_have_count(4)
        # When the slopes are fully opaque, lines must still render in their exact color.
        for opacity in [0.4, 1]:
            self.page.evaluate('opacity=>product.setOpacity(opacity)', opacity)
            self.page.wait_for_function("""() => [...document.querySelectorAll('.leaflet-tile')].every(n=>n.classList.contains('leaflet-tile-loaded') && getComputedStyle(n).opacity==='1')""")
            samples = self.page.locator('.map-trace-line').evaluate_all("""nodes=>nodes.map(n=>{
                const p=n.getPointAtLength(n.getTotalLength()*.6).matrixTransform(n.getScreenCTM());
                return {x:Math.round(p.x),y:Math.round(p.y),color:getComputedStyle(n).stroke};
            })""")
            screenshot = Image.open(io.BytesIO(self.page.screenshot())).convert('RGB')
            self.assertEqual(len(samples), 4)
            for sample in samples:
                expected = tuple(int(c) for c in sample['color'].removeprefix('rgb(').removesuffix(')').split(','))
                self.assertEqual(screenshot.getpixel((sample['x'], sample['y'])), expected, f"Trace covered at opacity {opacity}")

    def test_w_uses_routed_editor_preview_and_preserves_previous_trace(self):
        # Given the keyboard entry point into the common trace editor.
        self.open()
        self.page.mouse.move(400, 300)
        self.page.keyboard.press('w')
        expect(self.page.locator('#trace-toolbar')).to_be_visible(timeout=1000)
        expect(self.page.locator('#trace-mode-routed')).to_have_attribute('aria-pressed', 'true')
        # When moving before confirming, the preview does not add an anchor.
        self.page.mouse.move(550, 300)
        expect(self.page.locator('#route-status')).to_contain_text('Cliquez')
        expect(self.page.locator('.trace-vertex')).to_have_count(1)
        self.page.mouse.click(550, 300)
        expect(self.page.locator('.trace-vertex')).to_have_count(2)
        with self.page.expect_download() as downloaded:
            self.page.get_by_role('button', name='Exporter Ma trace en GPX', exact=True).click()
        self.assertEqual(len(ET.parse(downloaded.value.path()).findall('.//{*}trkpt')), 3)
        self.page.keyboard.press('Escape')
        # Then W starts another path, while the previous routed geometry survives reload.
        self.page.mouse.move(420, 420)
        self.page.keyboard.press('w')
        self.page.locator('#trace-mode-direct').click()
        self.page.mouse.click(700, 420)
        expect(self.page.locator('#profile-graph path')).to_have_count(2)
        self.page.keyboard.press('Escape')
        self.page.reload()
        expect(self.page.locator('#profile-graph path')).to_have_count(2)
        with self.page.expect_download() as downloaded:
            self.page.get_by_role('button', name='Exporter Ma trace en GPX', exact=True).click()
        self.assertEqual(len(ET.parse(downloaded.value.path()).findall('.//{*}trkpt')), 3)

    def test_waypoint_menu_deletes_only_its_trace(self):
        places = [{"id": "a", "name": "A", "lat": 45, "lng": 6, "traceId": "one"},
                  {"id": "b", "name": "B", "lat": 45.001, "lng": 6, "traceId": "one"},
                  {"id": "c", "name": "C", "lat": 45.002, "lng": 6, "traceId": "two"},
                  {"id": "d", "name": "D", "lat": 45.012, "lng": 6, "traceId": "two"}]
        self.open({"b8n-waypoints": places})
        self.page.locator(".waypoint").first.dblclick()
        self.page.get_by_role("button", name="Supprimer la trace", exact=True).click()
        expect(self.page.locator(".waypoint")).to_have_count(2)
        expect(self.page.locator("#profile-graph path")).to_have_count(1)
        self.page.reload()
        expect(self.page.locator(".waypoint")).to_have_count(2)

    def test_overlay_deletes_each_source_independently_and_persists_deletions(self):
        # Given legacy waypoints, a current draft and a conserved draft.
        places = [{"id": "a", "name": "A", "lat": 45, "lng": 6}, {"id": "b", "name": "B", "lat": 45.001, "lng": 6}]
        current = {"name": "Active", "points": [[45.002, 6], [45.003, 6]]}
        library = [{"id": "saved-one", "trace": {"name": "Conservée", "points": [[45.004, 6], [45.005, 6]]}}]
        self.open({"b8n-waypoints": places, "b8n-trace": current, "b8n-trace-library": library})
        expect(self.page.locator('#profile-graph path')).to_have_count(3)
        # When exporting waypoints, only their coordinates are downloaded.
        with self.page.expect_download() as downloaded:
            self.page.get_by_role('button', name='Exporter Parcours 1 en GPX', exact=True).click()
        points = ET.parse(downloaded.value.path()).findall('.//{*}trkpt')
        self.assertEqual([float(p.get('lat')) for p in points], [45, 45.001])
        # Then every delete affects only its own source, including after reload.
        for title, remaining in [('Parcours 1', 2), ('Active', 1), ('Conservée', 0)]:
            self.page.get_by_role('button', name=f'Supprimer {title}', exact=True).click()
            self.page.reload()
            if remaining:
                expect(self.page.locator('#profile-graph path')).to_have_count(remaining)
            else:
                expect(self.page.locator('#profile')).to_be_hidden()

    def test_conserved_trace_can_resume_without_overwriting_the_current_draft(self):
        current = {"name": "Active", "points": [[45.002, 6], [45.003, 6]]}
        library = [{"id": "saved-one", "trace": {"name": "Conservée", "points": [[45, 6], [45.001, 6]]}}]
        self.open({"b8n-trace": current, "b8n-trace-library": library})
        expect(self.page.locator('#profile-graph path')).to_have_count(2)
        row = self.page.locator('.profile-entry').filter(has_text='Conservée')
        color = row.evaluate("n=>n.style.getPropertyValue('--trace-color')")
        self.page.locator(f'.map-trace-line[stroke="{color}"]').click(button='right', force=True)
        self.page.get_by_role('button', name='Continuer la trace', exact=True).click()
        expect(self.page.locator('#trace-toolbar')).to_be_visible()
        expect(self.page.locator('#trace-name')).to_have_value('Conservée')
        self.page.locator('#trace-mode-direct').click()
        self.page.mouse.click(350, 450)
        expect(self.page.locator('.trace-vertex')).to_have_count(3)
        self.page.keyboard.press('Escape')
        self.page.reload()
        expect(self.page.locator('#profile-graph path')).to_have_count(2)
        with self.page.expect_download() as downloaded:
            self.page.get_by_role('button', name='Exporter Active en GPX', exact=True).click()
        points = ET.parse(downloaded.value.path()).findall('.//{*}trkpt')
        self.assertEqual([float(p.get('lat')) for p in points], [45.002, 45.003])

    def test_legacy_waypoints_and_drawn_trace_remain_distinct(self):
        places = [{"id": "a", "name": "Avant", "lat": 45, "lng": 6},
                  {"id": "b", "name": "Après", "lat": 45.001, "lng": 6.001}]
        trace = {"name": "Ancienne trace", "points": [[45.002, 6], [45.003, 6.001]]}
        self.open({"b8n-waypoints": places, "b8n-trace": trace})
        expect(self.page.locator("#profile-graph path")).to_have_count(2)
        expect(self.page.locator("#profile-legend")).to_contain_text("Ancienne trace")
        self.assertEqual(self.page.evaluate("JSON.parse(localStorage.getItem('b8n-trace'))"), trace)
        # Continuing the old waypoint path must not create a third profile.
        self.page.locator(".waypoint").first.click(button="right")
        self.page.get_by_role("button", name="Continuer la trace", exact=True).click()
        expect(self.page.locator('.leaflet-popup')).to_have_count(0)
        self.page.mouse.click(350, 500)
        expect(self.page.locator(".waypoint")).to_have_count(3)
        self.page.keyboard.press("Escape")
        expect(self.page.locator("#profile-graph path")).to_have_count(2)

    def test_one_failed_profile_does_not_hide_the_other_and_can_retry(self):
        self.fail_lat = 45.002
        places = [{"id": "a", "name": "A", "lat": 45, "lng": 6, "traceId": "one"},
                  {"id": "b", "name": "B", "lat": 45.001, "lng": 6.001, "traceId": "one"},
                  {"id": "c", "name": "C", "lat": 45.002, "lng": 6, "traceId": "two"},
                  {"id": "d", "name": "D", "lat": 45.003, "lng": 6.002, "traceId": "two"}]
        self.open({"b8n-waypoints": places})
        expect(self.page.locator("#profile-retry")).to_be_visible()
        expect(self.page.locator("#profile-graph path")).to_have_count(1)
        self.fail_lat = None
        self.page.locator("#profile-retry").click()
        expect(self.page.locator("#profile-graph path")).to_have_count(2)
        expect(self.page.locator("#profile-retry")).to_be_hidden()
        # A shorter profile ends before the shared distance axis ends.
        paths = self.page.locator("#profile-graph path").evaluate_all("nodes=>nodes.map(n=>({color:n.getAttribute('stroke'),end:n.getPointAtLength(n.getTotalLength()).x}))")
        self.assertNotEqual(paths[0]["color"], paths[1]["color"])
        self.assertLess(min(p["end"] for p in paths), max(p["end"] for p in paths)-20)
        self.page.set_viewport_size({"width": 390, "height": 844})
        box = self.page.locator("#profile").bounding_box()
        self.assertGreaterEqual(box["x"], 0)
        self.assertLessEqual(box["x"]+box["width"], 390)
        self.page.screenshot(path="/tmp/maps-multiple-traces-mobile.png")

    def test_gpx_segments_stay_separate_and_delete_as_one_import(self):
        self.open()
        gpx = '<gpx><trk><trkseg><trkpt lat="45" lon="6"/><trkpt lat="45.001" lon="6.001"/></trkseg><trkseg><trkpt lat="45.005" lon="6.005"/><trkpt lat="45.006" lon="6.006"/></trkseg></trk></gpx>'
        self.page.locator("#gpx").set_input_files({"name": "Segments.gpx", "mimeType": "application/gpx+xml", "buffer": gpx.encode()})
        expect(self.page.locator("#profile-graph path")).to_have_count(2)
        expect(self.page.locator("#profile-legend")).to_contain_text("Segments.gpx · 2")
        # Use the actual Leaflet path's context menu, not the sidebar delete button.
        lines = self.page.locator(".leaflet-overlay-pane path.leaflet-interactive:not([d=\"M0 0\"])")
        lines.first.click(button="right", force=True)
        self.page.get_by_role("button", name="Supprimer la trace", exact=True).click()
        expect(self.page.locator("#profile")).to_be_hidden()
        expect(self.page.locator("#track-list .entry")).to_have_count(0)

    def test_dense_gpx_has_curves_without_invented_waypoint_guides(self):
        self.open()
        segments = []
        for length in [0.2025, 0.351, 0.3717]:
            points = ''.join(f'<trkpt lat="{45 + length*i/999}" lon="6"/>' for i in range(1000))
            segments.append(f'<trkseg>{points}</trkseg>')
        gpx = '<gpx><trk>' + ''.join(segments) + '</trk></gpx>'
        self.page.locator("#gpx").set_input_files({"name": "Randonnées.gpx", "mimeType": "application/gpx+xml", "buffer": gpx.encode()})
        expect(self.page.locator("#profile-graph path")).to_have_count(3)
        expect(self.page.locator('#profile-graph line[stroke-dasharray]')).to_have_count(0)
        self.assertFalse(any(text.startswith('P') for text in self.page.locator('#profile-graph text').all_text_contents()))
        self.assertEqual(self.page.evaluate('getImportedProfiles().map(p=>p.points.length)'), [1000]*3)
        ends = self.page.locator('#profile-graph path').evaluate_all('nodes=>nodes.map(n=>n.getPointAtLength(n.getTotalLength()).x).sort((a,b)=>a-b)')
        self.assertAlmostEqual((ends[0]-56)/(ends[-1]-56), 22.5/41.3, places=2)
        for index in range(3):
            self.page.locator('#profile-legend .profile-select').nth(index).click()
            expect(self.page.locator('#profile-graph line[stroke-dasharray]')).to_have_count(0)
        self.page.screenshot(path='/tmp/maps-gpx-profile-desktop.png')
        self.page.set_viewport_size({"width": 390, "height": 844})
        self.page.screenshot(path='/tmp/maps-gpx-profile-mobile.png')

    def test_dense_editable_waypoints_keep_readable_guides(self):
        places = [{"id": str(i), "name": f"Étape {i+1}", "lat": 45+i*0.001, "lng": 6} for i in range(50)]
        self.open({"b8n-waypoints": places})
        expect(self.page.locator('#profile-graph path')).to_have_count(1)
        guides = self.page.locator('#profile-graph line[stroke-dasharray]')
        self.assertGreater(guides.count(), 1)
        self.assertLess(guides.count(), 20)
        self.assertTrue(any('Étape 1' in text for text in self.page.locator('#profile-graph text').all_text_contents()))
        self.assertEqual(self.page.locator('.waypoint').count(), 50)

    def test_named_final_waypoint_is_readable_without_point_number(self):
        trace = {"name": "Essai", "points": [[45, 6], [45.001, 6.001]],
                 "pointNames": ["Départ du village", "Refuge du Goûter très long nom"]}
        self.open({"b8n-trace": trace})
        expect(self.page.locator('#profile-graph path')).to_have_count(1)
        labels = self.page.locator('#profile-graph text[text-anchor]')
        names = labels.evaluate_all('nodes => nodes.filter(node => node.querySelector("title")).map(node => node.firstChild.textContent)')
        self.assertEqual(names, trace['pointNames'])
        final = labels.last.evaluate('node => ({anchor: node.getAttribute("text-anchor"), x: node.getBBox().x, right: node.getBBox().x + node.getBBox().width})')
        self.assertEqual(final['anchor'], 'end')
        self.assertGreaterEqual(final['x'], 56)
        self.assertLessEqual(final['right'], 590)

    def test_overlay_visibility_keeps_map_and_can_restore_all_hidden_curves(self):
        # Given two editable paths of different lengths.
        places = [{"id": "a", "name": "A", "lat": 45, "lng": 6, "traceId": "one"},
                  {"id": "b", "name": "B", "lat": 45.001, "lng": 6, "traceId": "one"},
                  {"id": "c", "name": "C", "lat": 45.002, "lng": 6, "traceId": "two"},
                  {"id": "d", "name": "D", "lat": 45.012, "lng": 6, "traceId": "two"}]
        self.open({"b8n-waypoints": places})
        expect(self.page.locator('#profile-graph path')).to_have_count(2)

        map_paths = self.page.locator('.leaflet-overlay-pane path').count()
        # When hiding one curve, its map path remains and the visible curve fills the axis.
        self.page.get_by_role('button', name='Masquer Parcours 2', exact=True).click()
        expect(self.page.locator('#profile-graph path')).to_have_count(1)
        self.assertEqual(self.page.locator('.leaflet-overlay-pane path').count(), map_paths)
        end = self.page.locator('#profile-graph path').evaluate('n=>n.getPointAtLength(n.getTotalLength()).x')
        self.assertAlmostEqual(end, 590, places=1)
        # Then even with everything hidden, both rows remain available to restore.
        self.page.get_by_role('button', name='Masquer Parcours 1', exact=True).click()
        expect(self.page.locator('#profile-graph path')).to_have_count(0)
        expect(self.page.locator('#profile-hover')).to_have_text('Toutes les traces sont masquées.')
        self.page.get_by_role('button', name='Afficher Parcours 2', exact=True).click()
        expect(self.page.locator('#profile-graph path')).to_have_count(1)
        self.page.get_by_role('button', name='Afficher Parcours 1', exact=True).click()
        expect(self.page.locator('#profile-graph path')).to_have_count(2)

    def test_overlay_exports_full_imported_segment_and_deletes_only_that_segment(self):
        # Given a multi-segment GPX with more points than the elevation request uses.
        self.open()
        points = ''.join(f'<trkpt lat="{45+i*0.00001}" lon="6"><ele>{100+i}</ele></trkpt>' for i in range(300))
        gpx = f'<gpx><trk><trkseg>{points}</trkseg><trkseg><trkpt lat="46" lon="6"/><trkpt lat="46.01" lon="6"/></trkseg></trk></gpx>'
        self.page.locator('#gpx').set_input_files({"name": "Étapes.gpx", "mimeType": "application/gpx+xml", "buffer": gpx.encode()})
        expect(self.page.locator('#profile-graph path')).to_have_count(2)
        # When exporting from the overlay, all original coordinates and elevations survive.
        with self.page.expect_download() as downloaded:
            self.page.get_by_role('button', name='Exporter Étapes.gpx · 1 en GPX', exact=True).click(timeout=1000)
        root = ET.parse(downloaded.value.path()).getroot()
        exported = root.findall('.//{*}trkpt')
        self.assertEqual(len(exported), 300)
        self.assertAlmostEqual(float(exported[-1].get('lat')), 45.00299)
        self.assertEqual(exported[-1].find('{*}ele').text, '399')
        # Then deleting this segment preserves the other segment and its map path.
        self.page.get_by_role('button', name='Supprimer Étapes.gpx · 1', exact=True).click()
        expect(self.page.locator('#profile-graph path')).to_have_count(1)
        expect(self.page.locator('#profile-legend')).not_to_contain_text('Étapes.gpx · 1')
        expect(self.page.locator('#profile-legend')).to_contain_text('Étapes.gpx · 2')
        expect(self.page.locator('.leaflet-overlay-pane path.map-trace-line:not([d="M0 0"])')).to_have_count(1)
        self.page.get_by_role('button', name='Supprimer Étapes.gpx · 2', exact=True).click()
        expect(self.page.locator('#profile')).to_be_hidden()
        expect(self.page.locator('#track-list .entry')).to_have_count(0)

    def test_long_gpx_uses_embedded_altitude_without_elevation_service(self):
        self.open()
        self.fail_lat = 45.9474
        requests = []
        self.page.on('request', lambda request: requests.append(request.url) if '/elevation-path-profile' in request.url else None)
        points = ''.join(
            f'<trkpt lat="{45.9474+i*0.000006}" lon="{6.96069+i*0.00008}"><ele>{1500+i%800}</ele></trkpt>'
            for i in range(9938)
        )
        gpx = f'<gpx><trk><trkseg>{points}</trkseg></trk></gpx>'
        self.page.locator('#gpx').set_input_files({"name": "Chamonix-Zermatt.gpx", "mimeType": "application/gpx+xml", "buffer": gpx.encode()})
        expect(self.page.locator('#profile-graph path')).to_have_count(1)
        expect(self.page.locator('#profile-legend')).to_contain_text('Chamonix-Zermatt.gpx')
        self.assertEqual(requests, [])

    def test_pdf_preparation_keeps_title_and_notes_editable_until_download(self):
        self.open()
        profile = {"title": "Topo initial", "points": [[45.9237, 6.8694], [45.925, 6.872]],
                   "elevations": [{"lat": 45.9237, "lon": 6.8694, "elevation_m": 1500},
                                  {"lat": 45.925, "lon": 6.872, "elevation_m": 1700}],
                   "distance": 250, "color": "#a343ff", "gain": {"ascent": 200, "descent": 0},
                   "duration": "≈ 1 h", "slopes": [], "vertices": []}
        html = self.page.evaluate("profile => coursePrintDocument(profile, {bulletins: []}, 'https://maps.test/trace.gpx')", profile)
        sheet = self.browser.new_page(viewport={"width": 1280, "height": 900})
        downloads = []
        sheet.on('download', lambda download: downloads.append(download))
        sheet.on('pageerror', lambda error: self.errors.append(str(error)))
        sheet.route('**/*', lambda route: route.fulfill(body=html, content_type='text/html')
                    if urlparse(route.request.url).path == '/pdf-test' else self.respond(route))
        sheet.goto('https://maps.test/pdf-test')
        expect(sheet.locator('#pdf-editor')).to_be_visible(timeout=15000)
        self.assertEqual(downloads, [])
        sheet.locator('#edit-title').fill('Topo personnalisé')
        sheet.locator('#edit-notes').fill('Départ à 6 h.\nVérifier la météo.')
        expect(sheet.locator('#course-title')).to_have_text('Topo personnalisé')
        expect(sheet.locator('#course-notes')).to_be_visible()
        expect(sheet.locator('#course-notes-text')).to_have_text('Départ à 6 h.\nVérifier la météo.')
        with sheet.expect_download(timeout=20000) as downloaded:
            sheet.locator('#download-pdf').click()
        self.assertEqual(downloaded.value.suggested_filename, 'Topo personnalisé.pdf')

    def test_imported_gpx_can_prepare_pdf_without_publishing_a_share_link(self):
        self.open()
        gpx = '<gpx><trk><trkseg><trkpt lat="45.92" lon="6.86"><ele>1500</ele></trkpt><trkpt lat="45.93" lon="6.87"><ele>1700</ele></trkpt></trkseg></trk></gpx>'
        self.page.locator('#gpx').set_input_files({"name": "Traversée.gpx", "mimeType": "application/gpx+xml", "buffer": gpx.encode()})
        action = self.page.get_by_role('button', name='Préparer un PDF pour Traversée.gpx · 1', exact=True)
        expect(action).to_be_visible()
        self.page.evaluate("""() => {
          window.__pdfHtml = null;
          window.open = () => ({closed:false,document:{open(){},write(html){window.__pdfHtml=html},close(){}}});
          window.getPrintableBra = async () => ({bulletins:[]});
        }""")
        action.click()
        self.page.wait_for_function('window.__pdfHtml !== null')
        html = self.page.evaluate('window.__pdfHtml')
        self.assertIn('"shareUrl":null', html)
        sheet = self.browser.new_page(viewport={"width": 1280, "height": 900})
        sheet.on('pageerror', lambda error: self.errors.append(str(error)))
        sheet.route('**/*', lambda route: route.fulfill(body=html, content_type='text/html')
                    if urlparse(route.request.url).path == '/pdf-test' else self.respond(route))
        sheet.goto('https://maps.test/pdf-test')
        expect(sheet.locator('#pdf-editor')).to_be_visible(timeout=15000)
        expect(sheet.locator('#share-card')).to_be_hidden()
        with sheet.expect_download(timeout=20000) as downloaded:
            sheet.locator('#download-pdf').click()
        self.assertEqual(downloaded.value.suggested_filename, 'Traversée.gpx · 1.pdf')

    def test_imported_gpx_save_appears_in_server_library_after_reload(self):
        saved = []
        trace_id = 'AbcdefghijklmnopQRSTUV'
        def respond_import(route):
            assert b'<ele>1500</ele>' in route.request.post_data_buffer
            saved[:] = [{'id': trace_id, 'kind': 'imported_gpx', 'name': 'Traversée',
                         'distance_m': 1354, 'revision': 1}]
            route.fulfill(status=201, json=saved[0])
        self.page.route('**/api/imports', respond_import)
        self.page.route('**/api/traces', lambda route: route.fulfill(json={'traces': saved}))
        gpx = '<gpx><trk><trkseg><trkpt lat="45.92" lon="6.86"><ele>1500</ele></trkpt><trkpt lat="45.93" lon="6.87"><ele>1700</ele></trkpt></trkseg></trk></gpx>'
        self.page.route(f'**/api/imports/{trace_id}/gpx', lambda route: route.fulfill(body=gpx, content_type='application/gpx+xml'))
        self.open()
        self.page.locator('#gpx').set_input_files({"name": "Traversée.gpx", "mimeType": "application/gpx+xml", "buffer": gpx.encode()})
        self.page.get_by_role('button', name='Enregistrer Traversée.gpx · 1 sur le serveur').click()
        expect(self.page.locator('.server-trace-entry')).to_contain_text('Traversée')
        expect(self.page.locator('.server-trace-entry a')).to_have_attribute('href', f'/api/imports/{trace_id}/gpx')
        self.page.reload()
        expect(self.page.locator('.server-trace-entry')).to_contain_text('Traversée')
        self.page.locator('#menu-toggle').click()
        self.page.locator('.server-trace-entry').get_by_role('button', name='Ouvrir').click()
        expect(self.page.locator('#profile-graph path')).to_have_count(1)
        expect(self.page.get_by_role('button', name='Préparer un PDF pour Traversée.gpx · 1')).to_be_visible()

    def test_drawn_trace_menu_deletes_it_without_removing_waypoints(self):
        places = [{"id": "a", "name": "Avant", "lat": 45, "lng": 6},
                  {"id": "b", "name": "Après", "lat": 45.001, "lng": 6.001}]
        trace = {"name": "À supprimer", "points": [[45.002, 6], [45.003, 6.001]]}
        self.open({"b8n-waypoints": places, "b8n-trace": trace})
        expect(self.page.locator("#profile-graph path")).to_have_count(2)
        self.page.get_by_role("button", name="Supprimer À supprimer", exact=True).click()
        expect(self.page.locator("#profile-graph path")).to_have_count(1)
        expect(self.page.locator(".waypoint")).to_have_count(2)
        self.page.reload()
        expect(self.page.locator(".trace-vertex")).to_have_count(0)

    def test_missing_elevation_leaves_a_gap_and_partial_totals(self):
        self.altitudes = [100, None, 150, 140]
        self.open()
        self.draw_trace([(400, 300), (550, 300)])
        expect(self.page.locator("#profile-legend .profile-descent")).to_have_text("−10 m*")
        self.assertEqual(self.page.locator("#profile-graph path").get_attribute("d").count("M"), 2)

    def test_section_between_isolated_waypoints_can_still_display(self):
        places = [{"id": "a", "name": "Départ", "lat": 45, "lng": 6, "traceId": "one"},
                  {"id": "b", "name": "Arrivée", "lat": 45.001, "lng": 6.001, "traceId": "two"}]
        self.open({"b8n-waypoints": places}, url="https://maps.test/?lat=45&lon=6&z=15&a=a&b=b")
        expect(self.page.locator("#profile-graph path")).to_have_count(1)
        expect(self.page.locator("#profile-title")).to_have_text("Départ → Arrivée")
        expect(self.page.locator('#profile-graph line[stroke-dasharray]')).to_have_count(2)
        self.assertTrue(any(text.startswith('Départ') for text in self.page.locator('#profile-graph text').all_text_contents()))
        self.assertTrue(any(text.startswith('Arrivée') for text in self.page.locator('#profile-graph text').all_text_contents()))


if __name__ == "__main__":
    unittest.main()
