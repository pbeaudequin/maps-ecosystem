"""Browser regression checks for radar point history and shareable map layers.

Run from ``stacks/maps`` with the project venv and Chromium installed:
    uv run python checks/radar_layers.py
"""
import json
from datetime import datetime, timedelta, timezone
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import sync_playwright, expect

STATIC = Path(__file__).resolve().parents[1] / 'static'
WINDOW = {
    'source': 'france',
    'from': '2026-11-04T18:55:00Z',
    'to': '2026-11-04T19:55:00Z',
    'period_start': '2026-11-04T18:55:00Z',
    'paca': {
        'source': 'paca', 'from': '2026-11-04T18:00:00Z',
        'to': '2026-11-04T19:55:00Z', 'period_start': '2026-10-28T19:55:00Z',
    },
}


class RadarAndLayerSharing(unittest.TestCase):
    def setUp(self):
        self.playwright = sync_playwright().start()
        self.browser = self.playwright.chromium.launch()
        self.page = self.browser.new_page(viewport={'width': 1280, 'height': 900})
        self.errors = []
        self.model_requests = 0
        self.model_failures = 0
        self.rain_requests = []
        self.histogram_bin_counts = []
        self.range_requests = []
        self.page.on('pageerror', lambda error: self.errors.append(str(error)))
        self.page.route('**/*', self.respond)

    def tearDown(self):
        self.browser.close()
        self.playwright.stop()
        self.assertEqual(self.errors, [])

    def respond(self, route):
        path = urlparse(route.request.url).path
        if path == '/' or path.startswith('/assets/'):
            file = STATIC / ('index.html' if path == '/' else path.removeprefix('/assets/'))
            return route.fulfill(path=str(file))
        if path.startswith('/api/imports/') and path.endswith('/gpx'):
            return route.fulfill(content_type='application/gpx+xml', body='<gpx><trk><name>Traversée</name><trkseg><trkpt lat="45.9" lon="6.8"><ele>1500</ele></trkpt><trkpt lat="46" lon="7"><ele>2000</ele></trkpt><trkpt lat="46.1" lon="7.2"><ele>1700</ele></trkpt></trkseg></trk></gpx>')
        if path.endswith('/model'):
            return route.fulfill(json={'id':'abcdefghijklmnopqrstuv','revision':1,
                'trace':{'name':'Trace dessinée','points':[[45.9,6.8],[46,7]]}})
        if path == '/elevation-path-profile':
            return route.fulfill(json={'source':'IGN','points':[{'lat':45.9,'lon':6.8,'elevation_m':1500},{'lat':46,'lon':7,'elevation_m':2000}]})
        if path.endswith('/preview'):


            return route.fulfill(json={'name':'Chamonix-Zermatt à ski sur 6 jours',
                'kind':'imported_gpx', 'distance_m':111000,
                'segments':[[[45.9,6.8],[46.0,7.0],[46.1,7.2]]]})
        if path == '/precipitation/point':
            self.model_requests += 1
            if self.model_failures:
                self.model_failures -= 1
                return route.fulfill(status=429, json={'status':'busy'})
            now = datetime.now(timezone.utc)
            return route.fulfill(json={
                'status': 'available', 'run': now.isoformat(), 'phases': {},
                'frames': [{'time': (now+timedelta(hours=i)).isoformat(),
                            'period_minutes': 60, 'mm': 12, 'rain_mm': 4,
                            'snow_mm': 8, 'kind': 'forecast'} for i in range(1, 7)]})
        if path == '/radar/status':
            return route.fulfill(json={
                'available': True,
                'validity_time': WINDOW['to'],
                'frames': ['2026-11-04T19:50:00Z', WINDOW['to']],
                'point_history_ready': True,
                'france_range_history_seconds': 14100,
                'range_periods': {
                    '3600': WINDOW,
                    '86400': {**WINDOW, 'period_start': '2026-11-03T19:55:00Z'},
                    '10800': {**WINDOW, 'from': '2026-11-04T16:55:00Z'},
                    '604800': {**WINDOW, 'period_start': '2026-10-28T19:55:00Z'},
                    '1209600': {'source':'france','from':'2026-11-05T10:55:00Z','to':'2026-11-12T10:55:00Z',
                                'period_start':'2026-10-29T10:55:00Z',
                                'paca':{'source':'paca','from':'2026-11-03T20:00:00Z','to':'2026-11-12T11:20:00Z'}},
                },
            })
        if path == '/radar/point-history':
            query = parse_qs(urlparse(route.request.url).query)
            self.rain_requests.append(query)
            period_seconds = int(query.get('period_seconds', ['86400'])[0])
            period_hours = period_seconds / 3600
            bin_hours = max(1, int(period_hours // 20))
            bin_count = int((period_hours + bin_hours - 1) // bin_hours)
            self.histogram_bin_counts.append(bin_count)
            if period_seconds==1209600:
                regional=float(query['lat'][0])<44
                source='paca' if regional else 'france'
                end=datetime.fromisoformat('2026-11-12T11:20:00+00:00' if regional else '2026-11-12T10:55:00+00:00')
                covered=datetime.fromisoformat('2026-11-03T20:00:00+00:00' if regional else '2026-11-05T10:55:00+00:00')
                start=end-timedelta(seconds=period_seconds)
                frames=[]
                for i in range(bin_count):
                    bucket_start=start+timedelta(hours=i*bin_hours)
                    bucket_end=min(end,bucket_start+timedelta(hours=bin_hours))
                    available_start=max(covered,bucket_start)
                    available=max(0,(bucket_end-available_start).total_seconds()/60)
                    frames.append({'time':bucket_end.isoformat(),'period_minutes':bin_hours*60,
                                   'mm':2 if available else 0,'available':available>0,
                                   'coverage_start':available_start.isoformat() if available else None,
                                   'coverage_end':bucket_end.isoformat() if available else None,
                                   'available_minutes':available,'partial_history':0<available<bin_hours*60})
                return route.fulfill(json={'source':source,'period_hours':336,
                    'period_start':start.isoformat(),'period_end':end.isoformat(),
                    'history_hours_available':(end-covered).total_seconds()/3600,'frames':frames})
            return route.fulfill(json={
                'source': 'france', 'period_hours': period_seconds / 3600,
                'history_hours_available': period_seconds / 3600,
                'period_start': WINDOW['period_start'], 'period_end': WINDOW['to'],
                'frames': [{'time': WINDOW['to'], 'period_minutes': bin_hours * 60,
                            'mm': 0.2, 'snow_mm': 0.3, 'snow_available': True,
                            'snow_period_minutes': 60, 'interpolated': False}
                           for _ in range(bin_count)],
            })
        if path.startswith('/tiles/radar-range/'):
            self.range_requests.append(parse_qs(urlparse(route.request.url).query))
            return route.fulfill(status=204, body='')
        if path.startswith('/tiles/'):
            return route.fulfill(status=204, body='')
        return route.fulfill(status=200, json={})

    def open(self, query='lat=45&lon=6&z=13'):
        self.page.goto(f'https://maps.test/?{query}', wait_until='domcontentloaded')
        expect(self.page.locator('#radar-toggle')).to_be_attached()

    def enable_radar(self):
        self.page.locator('#radar-toggle').evaluate(
            "element => { element.checked = true; element.dispatchEvent(new Event('change', {bubbles:true})); }"
        )

    def select_radar_period(self, seconds):
        self.page.locator('#radar-period-slider').evaluate(
            """(slider, seconds) => {
                slider.value = [...slider.list.options].find(option => Number(option.dataset.seconds) === seconds).value;
                slider.dispatchEvent(new Event('change', {bubbles:true}));
            }""", seconds)

    def test_radar_defaults_to_one_day_without_animation_or_verbose_legend(self):
        self.open()
        self.enable_radar()
        slider = self.page.locator('#radar-period-slider')
        expect(slider).to_have_attribute('aria-valuetext', '1j')
        self.page.wait_for_timeout(1200)
        self.assertTrue(self.range_requests, 'enabling radar must request cumulative tiles')
        expect(self.page.locator('#radar-play, #radar-timeline, #radar-period-back')).to_have_count(0)
        expect(self.page.locator('#radar-status')).to_be_hidden()
        self.assertNotIn('Estimations radar', self.page.locator('#radar-legend').inner_text())
        self.assertNotIn('Source :', self.page.locator('#radar-legend').inner_text())
        self.select_radar_period(604800)
        expect(slider).to_have_attribute('aria-valuetext', '7j')
        self.page.locator('#radar-toggle').evaluate("element => { element.checked = false; element.dispatchEvent(new Event('change')); }")
        self.enable_radar()
        expect(slider).to_have_attribute('aria-valuetext', '1j')
        self.page.wait_for_timeout(800)
        self.assertEqual(self.rain_requests[-1]['period_seconds'], ['86400'])

    def test_saved_trace_has_one_open_action_and_reuses_the_profile(self):
        self.open()
        self.page.locator('#menu-toggle').click()
        self.page.evaluate("renderServerTraces([{id:'abcdefghijklmnopqrstuv',name:'Traversée',distance_m:111000,revision:1,kind:'imported_gpx'}])")
        row = self.page.locator('.server-trace-entry')
        expect(row.get_by_role('button',name='Voir',exact=True)).to_have_count(0)
        row.get_by_role('button',name='Ouvrir',exact=True).dblclick()
        expect(self.page.locator('#profile')).to_be_visible()
        expect(self.page.locator('#panel')).to_be_hidden()
        expect(self.page.locator('.server-trace-preview')).to_have_count(0)
        expect(self.page.locator('#profile-legend .profile-entry')).to_have_count(1)
        self.page.locator('#profile-close').click()
        self.page.locator('#menu-toggle').click()
        row.get_by_role('button',name='Ouvrir',exact=True).click()
        expect(self.page.locator('#profile')).to_be_visible()
        expect(self.page.locator('#profile-legend .profile-entry')).to_have_count(1)
        self.assertEqual(self.page.evaluate('importedLayers.size'), 1)
        self.assertTrue(self.page.evaluate('map.getBounds().contains([46,7])'))
        self.page.locator('.profile-actions button[aria-label^="Supprimer "]').click()
        self.assertEqual(self.page.evaluate('importedLayers.size'), 0)
        self.page.locator('#menu-toggle').click()
        row.get_by_role('button',name='Ouvrir',exact=True).click()
        expect(self.page.locator('#profile')).to_be_visible()
        expect(self.page.locator('#profile-legend .profile-entry')).to_have_count(1)
        self.assertEqual(self.page.evaluate('importedLayers.size'), 1)

    def test_open_saved_drawn_trace_and_shared_gpx(self):
        self.open()
        self.page.evaluate("openServerTrace({id:'abcdefghijklmnopqrstuv',name:'Trace dessinée',kind:'drawn'})")
        expect(self.page.locator('#profile')).to_be_visible()
        self.assertTrue(self.page.evaluate('traceLine.getBounds().contains([46,7])'))
        self.assertEqual(self.page.evaluate('trace.name'), 'Trace dessinée')
        self.open('lat=45&lon=6&z=13&trace=abcdefghijklmnopqrstuv')
        expect(self.page.locator('#profile')).to_be_visible()
        self.assertEqual(self.page.evaluate('importedLayers.size'), 1)

    def test_map_panels_never_overlap_with_rain_profile_and_bulletins(self):
        self.open()
        self.page.evaluate("openServerTrace({id:'abcdefghijklmnopqrstuv',name:'Traversée',kind:'imported_gpx'})")
        self.enable_radar()
        self.page.wait_for_timeout(1200)
        # Exercise dynamic bulletin heights together with the real rain/profile panels.
        self.page.evaluate("""() => {
          for(const id of ['map-vigilance','map-bra-teaser']){
            const panel=document.getElementById(id);
            panel.hidden=false; panel.textContent='Bulletin météo '.repeat(40);
          }
        }""")
        for width,height in [(1280,900),(660,566),(390,844),(390,500)]:
            with self.subTest(width=width,height=height):
                self.page.set_viewport_size({'width':width,'height':height})
                self.page.evaluate('positionProfile(0,0)')
                panels=self.page.locator('#map-panels > :not([hidden])')
                self.assertEqual(panels.count(),4)
                boxes=[panels.nth(i).bounding_box() for i in range(panels.count())]
                for first,second in zip(boxes,boxes[1:]):
                    self.assertLessEqual(first['y']+first['height'],second['y'])
                dock=self.page.locator('#map-panels').bounding_box()
                self.assertGreaterEqual(dock['x'],0)
                self.assertGreaterEqual(dock['y'],0)
                self.assertLessEqual(dock['y']+dock['height'],height)
                self.page.locator('#profile').scroll_into_view_if_needed()
                self.page.screenshot(path=f'/tmp/maps-panels-{width}-{height}.png')
        # Opening the menu on a narrow screen reserves that space for the tools.
        self.page.locator('#menu-toggle').click()
        expect(self.page.locator('#map-panels')).to_be_hidden()
        self.page.locator('#close').click()
        expect(self.page.locator('#map-panels')).to_be_visible()
        self.page.evaluate('positionProfile(10000,-10000)')
        dock=self.page.locator('#map-panels').bounding_box()
        self.assertGreaterEqual(dock['x'],0)
        self.assertGreaterEqual(dock['y'],0)

    def test_track_import_is_compact_on_mobile(self):
        self.page.set_viewport_size({'width': 390, 'height': 844})
        self.open()
        self.page.locator('#menu-toggle').click()
        upload = self.page.locator('label.upload')
        expect(upload).to_be_visible()
        self.assertLess(upload.bounding_box()['height'], 60)
        self.assertNotIn('Les GPX importés', self.page.locator('[data-section="tracks"]').inner_text())
        self.page.screenshot(path='/tmp/maps-compact-tracks.png')

    def test_enabling_radar_requests_the_point_histogram(self):
        self.open()
        self.enable_radar()
        self.page.wait_for_timeout(1200)

        self.assertTrue(self.rain_requests, 'radar must fetch the rainfall histogram')
        self.assertAlmostEqual(float(self.rain_requests[0]['lat'][0]), 45, places=2)
        self.assertAlmostEqual(float(self.rain_requests[0]['lon'][0]), 6, places=2)
        self.page.evaluate('updateRadarPoint(map.getCenter())')
        self.page.wait_for_timeout(500)

        self.select_radar_period(604800)
        self.page.wait_for_timeout(1000)
        self.assertGreaterEqual(len(self.rain_requests), 2, 'changing the selected period must refresh the histogram')
        self.assertEqual(self.rain_requests[-1]['source'], ['auto'])
        self.assertEqual(self.rain_requests[-1]['period_seconds'], ['604800'])
        self.assertEqual(self.rain_requests[-1]['paca_from'], [WINDOW['paca']['from']])
        self.assertTrue(any(query.get('source') == ['france'] for query in self.range_requests))
        self.assertTrue(any(query.get('source') == ['paca'] for query in self.range_requests))

        self.select_radar_period(10800)
        self.page.wait_for_timeout(1000)
        self.assertEqual(self.histogram_bin_counts[-1], 3)
        self.assertIn('3 barres', self.page.locator('#radar-cursor-histogram').get_attribute('aria-label'))
        self.assertEqual(self.page.locator('option[data-seconds="72000"]').count(), 0)

    def test_precipitation_appends_stacked_snow_forecast_and_explains_units(self):
        self.open()
        self.enable_radar()
        expect(self.page.locator('#radar-chart-total')).to_contain_text('Prévu 72 mm')
        self.assertEqual(self.page.locator('.radar-precipitation-legend').count(),0)
        expect(self.page.locator('#radar-model-note')).to_be_hidden()
        values = self.page.locator('#radar-cursor-histogram').evaluate('canvas => canvas.precipitationValues')
        self.assertEqual(len([item for item in values if item['kind']=='forecast']), 6)
        self.assertTrue(all(item['snow_mm']==8 for item in values if item['kind']=='forecast'))
        archived = [item for item in values if item['kind']=='observed']
        self.assertTrue(archived)
        self.assertTrue(all(item['snow_available'] and item['snow_mm']==0.3 and item['mm']==0.3
                            for item in archived))
        self.page.locator('#radar-cursor-overlay').screenshot(path='/tmp/maps-precipitation-desktop.png')
        self.page.set_viewport_size({'width':390, 'height':844})
        self.page.wait_for_timeout(100)
        self.page.locator('#radar-cursor-overlay').screenshot(path='/tmp/maps-precipitation-mobile.png')

    def test_snow_overlay_follows_period_zoom_opacity_and_visibility(self):
        from io import BytesIO
        from PIL import Image, ImageDraw
        image=Image.new('RGBA',(256,256))
        draw=ImageDraw.Draw(image)
        for x in range(16,256,32):
            for y in range(16,256,32):
                draw.line((x-5,y,x+5,y),fill='white',width=2)
                draw.line((x,y-5,x,y+5),fill='white',width=2)
        output=BytesIO()
        image.save(output,format='PNG')
        requests=[]
        def snow_tile(route):
            requests.append(urlparse(route.request.url))
            route.fulfill(content_type='image/png',body=output.getvalue())
        self.page.route('**/tiles/snow-range/**',snow_tile)
        self.open('lat=45.85084&lon=6.88470&z=14&layers=radar&radar_period=86400')
        expect(self.page.locator('.leaflet-snow-pane img').first).to_be_visible()
        self.assertTrue(requests)
        self.assertTrue(all('/snow-range/14/' in request.path for request in requests))
        self.assertTrue(self.page.evaluate('map.hasLayer(radarSnow)'))
        snow_window=parse_qs(requests[-1].query)
        self.assertEqual(snow_window['paca_from'],[WINDOW['paca']['from']])
        self.assertEqual(snow_window['paca_to'],[WINDOW['paca']['to']])
        self.assertEqual(self.page.evaluate('radarSnow.options.maxNativeZoom'),None)
        self.assertTrue(self.page.evaluate("[...document.querySelectorAll('.leaflet-snow-pane img')].every(image=>image.width===256 && image.height===256)"))
        self.page.locator('#radar-opacity').evaluate("e=>{e.value=35;e.dispatchEvent(new Event('input'));}")
        self.assertEqual(self.page.evaluate('radarSnow.options.opacity'),.35)
        self.select_radar_period(10800)
        self.page.wait_for_timeout(250)
        self.assertEqual(parse_qs(requests[-1].query)['from'],['2026-11-04T16:55:00Z'])
        self.page.evaluate('map.setZoom(16)')
        self.page.wait_for_timeout(400)
        self.assertIn('/snow-range/16/',requests[-1].path)
        self.page.locator('#radar-toggle').evaluate("e=>{e.checked=false;e.dispatchEvent(new Event('change'));}")
        self.assertFalse(self.page.evaluate('map.hasLayer(radarSnow)'))
        expect(self.page.locator('.leaflet-snow-pane img')).to_have_count(0)

    def test_snow_requests_are_bounded_and_retired_when_hidden(self):
        held=[]
        self.page.route('**/tiles/snow-range/**',lambda route:held.append(route))
        self.open('lat=45.85084&lon=6.88470&z=14&layers=radar&radar_period=86400')
        self.page.wait_for_timeout(1000)
        self.assertEqual(len(held),2)
        self.page.locator('#radar-toggle').evaluate("e=>{e.checked=false;e.dispatchEvent(new Event('change'));}")
        self.page.wait_for_timeout(200)
        self.assertFalse(self.page.evaluate('map.hasLayer(radarSnow)'))
        self.assertEqual(len(held),2,'hidden/obsolete tiles must not keep downloading')
        for route in held:
            try:
                route.abort()
            except Exception:
                pass  # The browser may already have canceled its retired fetch.

    def test_fourteen_days_preserve_missing_history_and_both_regions(self):
        self.open('lat=43.621&lon=6.780&z=8&layers=radar&radar_period=1209600')
        expect(self.page.locator('#radar-chart-period')).to_have_text('14 j')
        expect(self.page.locator('#radar-chart-total')).to_contain_text('(partiel)')
        expect(self.page.locator('#radar-cursor-location')).to_contain_text('8,6 j / 14 j')
        expect(self.page.locator('#radar-chart-coverage')).to_contain_text('29 oct.')
        expect(self.page.locator('#radar-chart-coverage')).to_contain_text('3 nov.')
        self.assertTrue(self.page.evaluate('radarPointData.some(item=>item.available===false)'))
        bounds=self.page.locator('#radar-cursor-histogram').evaluate('canvas=>canvas.precipitationBounds')
        self.assertEqual(bounds['end']-bounds['start'],336*3600000)
        self.assertEqual(self.rain_requests[-1]['source'],['auto'])
        self.assertTrue(any(q.get('source')==['france'] and q.get('exclude_paca')==['1'] and q.get('period_seconds')==['1209600'] for q in self.range_requests))
        self.assertTrue(any(q.get('source')==['paca'] and q.get('period_seconds')==['1209600'] for q in self.range_requests))
        self.page.locator('#radar-cursor-overlay').screenshot(path='/tmp/maps-history-paca-14d.png')
        self.page.evaluate("map.fire('mousemove',{latlng:L.latLng(44.932,4.891)})")
        expect(self.page.locator('#radar-cursor-location')).to_contain_text('7 j / 14 j')
        expect(self.page.locator('#radar-chart-coverage')).to_contain_text('5 nov.')
        self.page.set_viewport_size({'width':390,'height':844})
        self.page.wait_for_timeout(100)
        self.page.locator('#radar-cursor-overlay').screenshot(path='/tmp/maps-history-france-14d-mobile.png')

    def test_tiny_snow_is_visible_in_the_histogram(self):
        self.open()
        self.enable_radar()
        expect(self.page.locator('#radar-chart-total')).to_contain_text('Prévu 72 mm')
        self.page.evaluate("""() => {
            radarChartNow=Date.parse('2026-11-12T10:30:00Z');
            radarPointPeriodHours=6;
            radarPointPeriodStart='2026-11-12T04:30:00Z';
            radarPointPeriodEnd='2026-11-12T10:30:00Z';
            radarPointData=[.97,1.09,1.17,1.16,1.25,1.36].map((mm,i)=>({
                time:new Date(Date.parse(radarPointPeriodStart)+(i+1)*3600000).toISOString(),
                mm,period_minutes:60,snow_mm:[.15,.04,0,0,0,0][i],snow_available:true}));
            radarModelData={status:'available',frames:[2.2,3.5,8.2,6.6,4,1.7].map((mm,i)=>({
                time:new Date(radarChartNow+(i+1)*3600000).toISOString(),
                mm,period_minutes:60,snow_mm:0,kind:'forecast'}))};
            radarPointerIsCenter=false;
            radarPointerLocation=null;
            clearInterval(radarStatusTimer);
            window.snowIcons=[];
            const clearRect=radarCursorHistogramContext.clearRect.bind(radarCursorHistogramContext);
            radarCursorHistogramContext.clearRect=(...args)=>{window.snowIcons=[];clearRect(...args);};
            const fillText=radarCursorHistogramContext.fillText.bind(radarCursorHistogramContext);
            radarCursorHistogramContext.fillText=(text,x,y)=>{
                if(text==='❄')window.snowIcons.push({x,y});
                fillText(text,x,y);
            };
        }""")
        for width in [1280,390]:
            self.page.set_viewport_size({'width':width,'height':844})
            self.page.evaluate('window.snowIcons=[];drawRadarHistogram()')
            self.assertEqual(self.page.evaluate('window.snowIcons.length'),2)
            self.assertTrue(self.page.evaluate('window.snowIcons.every(icon=>icon.y>=7&&icon.y<radarCursorHistogram.clientHeight)'))
            self.page.locator('#radar-cursor-overlay').screenshot(path=f'/tmp/maps-tiny-snow-{width}.png')

    def test_rain_axis_uses_civil_hours_and_separate_dates_without_collisions(self):
        self.open()
        self.enable_radar()
        expect(self.page.locator('#radar-chart-total')).to_contain_text('Prévu 72 mm')
        # Reproduce the supplied 10:50 -> 16:50 window with deterministic data.
        self.page.evaluate("""() => {
            radarChartNow = Date.parse('2026-11-12T09:50:00Z');
            radarPointPeriodStart = '2026-11-11T09:50:00Z';
            radarPointPeriodEnd = '2026-11-12T09:50:00Z';
            radarPointPeriodHours = 24;
            radarPointData = Array.from({length:24},(_,i)=>({
                time:new Date(Date.parse(radarPointPeriodStart)+(i+1)*3600000).toISOString(),
                period_minutes:60,mm:i>16 ? i-15 : 0.2}));
            radarModelData = {status:'available',frames:Array.from({length:6},(_,i)=>({
                time:new Date(radarChartNow+(i+1)*3600000).toISOString(),
                period_minutes:60,mm:6-i,snow_mm:0,kind:'forecast'}))};
            drawRadarHistogram();
        }""")
        for width in [1280,390]:
            self.page.set_viewport_size({'width':width,'height':844})
            self.page.evaluate('drawRadarHistogram()')
            labels = self.page.locator('.radar-chart-hours span:not(.radar-chart-tick)').all_text_contents()
            self.assertEqual(labels,['12h','18h','00h','06h','12h'])
            self.assertEqual(self.page.locator('.radar-chart-dates').inner_text(), 'MER. 11 NOV.\nJEU. 12 NOV.')
            self.assertEqual(self.page.locator('.radar-chart-midnight').count(),1)
            self.assertTrue(self.page.evaluate("""() => {
                const plot = radarCursorHistogram.getBoundingClientRect();
                return ['.radar-chart-hours span:not(.radar-chart-tick)', '.radar-chart-dates>span'].every(selector => {
                    const boxes = [...document.querySelectorAll(selector)].map(e=>e.getBoundingClientRect());
                    return boxes.every((box,i)=>box.left>=plot.left-1 && box.right<=plot.right+1 && (!i || box.left>=boxes[i-1].right-0.5));
                });
            }"""))
            self.page.locator('#radar-cursor-overlay').screenshot(path=f'/tmp/maps-rain-time-axis-{width}.png')
        for days in [7,30,365]:
            self.page.evaluate("""days => {
                radarPointPeriodHours = days*24;
                radarPointPeriodEnd = '2026-11-12T09:50:00Z';
                radarPointPeriodStart = new Date(Date.parse(radarPointPeriodEnd)-days*86400000).toISOString();
                radarPointData = [{time:radarPointPeriodEnd,period_minutes:days*24*60,mm:38.4}];
                drawRadarHistogram();
            }""",days)
            self.assertLessEqual(self.page.locator('.radar-chart-midnight').count(),5)
            self.assertTrue(self.page.evaluate("""() => {
                const boxes = [...document.querySelectorAll('.radar-chart-dates>span')].map(e=>e.getBoundingClientRect());
                return boxes.length>0 && boxes.every((box,i)=>!i || box.left>=boxes[i-1].right+2);
            }"""))
        self.page.locator('#radar-cursor-overlay').screenshot(path='/tmp/maps-rain-time-axis-long.png')

    def test_busy_model_is_retried_and_never_displayed_as_zero_forecast(self):
        self.model_failures = 1
        self.open()
        self.enable_radar()
        expect(self.page.locator('#radar-model-note')).to_contain_text('Nouvel essai')
        expect(self.page.locator('#radar-chart-total')).to_contain_text('Prévu —')
        self.assertEqual(self.page.locator('.radar-precipitation-legend').count(),0)
        expect(self.page.locator('#radar-chart-total')).to_contain_text('Prévu 72 mm', timeout=10000)
        self.assertGreaterEqual(self.model_requests, 2)

    def test_same_point_does_not_start_overlapping_model_requests(self):
        held = []
        self.page.route('**/precipitation/point?*', lambda route: held.append(route))
        self.open()
        self.enable_radar()
        self.page.wait_for_timeout(1000)
        self.assertEqual(len(held), 1)
        self.page.evaluate('updateRadarPoint(map.getCenter())')
        self.page.wait_for_timeout(1000)
        self.assertEqual(len(held), 1)
        self.respond(held[0])
        expect(self.page.locator('#radar-chart-total')).to_contain_text('Prévu 72 mm')
        # Historical phase may still be waiting; the forecast must stay visible.
        self.page.evaluate('updateRadarPoint(map.getCenter())')
        self.page.wait_for_timeout(700)
        expect(self.page.locator('#radar-chart-total')).to_contain_text('Prévu 72 mm')
        for route in held[1:]:
            self.respond(route)

    def test_model_waits_for_600ms_cursor_idle(self):
        self.open()
        self.enable_radar()
        # Continuous movement, including movement within one rounded cache cell.
        self.page.evaluate("""async () => {
          for(let i=0;i<8;i++) {
            map.fire('mousemove',{latlng:L.latLng(45+i*.00001,6)});
            await new Promise(resolve=>setTimeout(resolve,100));
          }
        }""")
        self.assertEqual(self.model_requests, 0)
        self.page.wait_for_timeout(400)
        self.assertEqual(self.model_requests, 0)
        expect(self.page.locator('#radar-chart-total')).to_contain_text('Prévu 72 mm')
        self.assertGreater(self.model_requests, 0)

    def test_disabling_layer_cancels_pending_idle_model_request(self):
        self.open()
        self.enable_radar()
        self.page.wait_for_timeout(500)
        self.page.locator('#radar-toggle').evaluate(
            "element => {element.checked=false; element.dispatchEvent(new Event('change',{bubbles:true}));}")
        self.page.wait_for_timeout(800)
        self.assertEqual(self.model_requests, 0)

    def test_forecast_loading_reserves_the_time_axis(self):
        held=[]
        self.page.route('**/precipitation/point?*',lambda route:held.append(route))
        self.open()
        self.enable_radar()
        self.page.wait_for_timeout(1000)
        expect(self.page.locator('#radar-model-note')).to_be_visible()
        expect(self.page.locator('#radar-model-note .radar-model-spinner')).to_be_visible()
        bounds=self.page.locator('#radar-cursor-histogram').evaluate('canvas=>canvas.precipitationBounds')
        labels=self.page.locator('#radar-chart-x-axis').inner_text()
        self.assertNotIn(':',labels)
        self.respond(held[0])
        expect(self.page.locator('#radar-chart-total')).to_contain_text('Prévu 72 mm')
        expect(self.page.locator('#radar-model-note')).to_be_hidden()
        after=self.page.locator('#radar-cursor-histogram').evaluate('canvas=>canvas.precipitationBounds')
        self.assertEqual(bounds,after)
        self.assertEqual(labels,self.page.locator('#radar-chart-x-axis').inner_text())
        self.assertNotIn('Neige prévue',self.page.locator('#radar-cursor-overlay').inner_text())
        for route in held[1:]:self.respond(route)

    def test_shared_layer_options_restore_and_update_the_url(self):
        self.open('lat=45&lon=6&z=13&layers=radar,athm,bra-massifs&radar_period=3600')
        expect(self.page.locator('#radar-toggle')).to_be_checked()
        expect(self.page.locator('#athm-toggle')).to_be_checked()
        expect(self.page.locator('#biodiv-toggle')).to_have_count(0)
        expect(self.page.locator('#bra-massifs-toggle')).to_be_checked()
        self.page.wait_for_timeout(900)

        self.page.locator('#athm-toggle').evaluate(
            "element => { element.checked = false; element.dispatchEvent(new Event('change', {bubbles:true})); }"
        )
        query = parse_qs(urlparse(self.page.url).query)
        self.assertEqual(query.get('layers'), ['radar,bra-massifs'])
        self.assertEqual(query.get('radar_period'), ['3600'])

        self.page.reload(wait_until='domcontentloaded')
        expect(self.page.locator('#radar-toggle')).to_be_checked()
        expect(self.page.locator('#athm-toggle')).not_to_be_checked()
        expect(self.page.locator('#biodiv-toggle')).to_have_count(0)
        expect(self.page.locator('#bra-massifs-toggle')).to_be_checked()
        expect(self.page.locator('#radar-period-slider')).to_have_attribute('aria-valuetext', '1h')


if __name__ == '__main__':
    unittest.main(verbosity=2)
