"""Observed avalanche browser scenarios, using the existing Maps fixture transport."""
import unittest
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse
from playwright.sync_api import expect
import radar_layers


def snapshot():
    now = datetime.now(timezone.utc)
    return {'type':'FeatureCollection', 'stale':False,
            'fetched_at':now.isoformat(), 'next_refresh_at':(now+timedelta(days=1)).isoformat(),
            'features':[{'type':'Feature', 'id':str(i),
                         'geometry':{'type':'Point','coordinates':[6+i*0.01,45]},
                         'properties':{'title':f'Avalanche {i} <img src=x onerror=alert(1)>',
                                       'description':'<script>alert(1)</script> Test.',
                                       'occurred_at':(now-timedelta(days=d)).isoformat(),
                                       'altitude_m':2500,'orientation':'N',
                                       'url':f'https://www.data-avalanche.org/avalanche/{i}'}}
                        for i,d in enumerate((1,15,730))]}


class AvalancheLayer(radar_layers.RadarAndLayerSharing):
    def setUp(self):
        super().setUp()
        self.requests = 0
        self.data = snapshot()
        self.failure = False
        self.delay = False

    def respond(self, route):
        if urlparse(route.request.url).path == '/api/avalanches':
            self.requests += 1
            if self.delay:
                self.held_route = route
                return
            return route.fulfill(status=503 if self.failure else 200,
                                 json={'error':'source_unavailable'} if self.failure else self.data)
        return super().respond(route)

    def layers(self):
        self.open()
        self.page.locator('#menu-toggle').click()
        self.page.locator('[data-tab="layers"]').click()

    def test_lazy_toggle_filter_popup_and_reload(self):
        self.layers()
        self.assertEqual(self.requests,0)
        self.page.locator('#avalanches-toggle').check()
        expect(self.page.locator('.avalanche-observation')).to_have_count(3)
        self.assertEqual(self.requests,1)
        self.page.locator('#avalanches-period').select_option('7')
        expect(self.page.locator('.avalanche-observation')).to_have_count(1)
        self.assertEqual(self.requests,1)
        self.page.locator('#avalanches-period').select_option('365')
        expect(self.page.locator('.avalanche-observation')).to_have_count(2)
        self.page.locator('#avalanches-period').select_option('7')
        self.page.locator('#menu-toggle').click()
        self.page.locator('.avalanche-observation').click()
        popup=self.page.locator('.avalanche-popup')
        expect(popup).to_be_visible()
        expect(popup.locator('p').first).to_have_css('color','rgb(65, 83, 72)')
        expect(popup).to_contain_text('<img src=x onerror=alert(1)>')
        expect(popup).to_contain_text('<script>alert(1)</script>')
        expect(popup.locator('img, script')).to_have_count(0)
        expect(popup.locator('a')).to_have_attribute('href','https://www.data-avalanche.org/avalanche/0')
        self.page.locator('#menu-toggle').click()
        self.page.locator('[data-tab="layers"]').click()
        self.page.locator('#avalanches-reload').click()
        expect(self.page.locator('#avalanches-reload')).to_be_enabled()
        self.assertEqual(self.requests,2)
        self.page.locator('#avalanches-toggle').uncheck()
        expect(self.page.locator('.avalanche-observation')).to_have_count(0)

    def test_empty_stale_and_failure(self):
        self.layers()
        self.data['features']=[]
        self.page.locator('#avalanches-toggle').check()
        expect(self.page.locator('#avalanches-status')).to_contain_text('0 signalements')
        self.data=snapshot()
        self.data['stale']=True
        self.page.locator('#avalanches-reload').click()
        expect(self.page.locator('#avalanches-status')).to_contain_text('ancien cache conservé')
        expect(self.page.locator('.avalanche-observation')).to_have_count(3)
        self.failure=True
        self.page.locator('#avalanches-reload').click()
        expect(self.page.locator('#avalanches-status')).to_contain_text('Affichage précédent conservé')
        expect(self.page.locator('.avalanche-observation')).to_have_count(3)

    def test_cold_error_and_toggle_off_during_load(self):
        self.layers()
        self.failure=True
        self.page.locator('#avalanches-toggle').check()
        expect(self.page.locator('#avalanches-status')).to_contain_text('Observations indisponibles')
        self.page.locator('#avalanches-toggle').uncheck()
        self.failure=False
        self.delay=True
        self.page.locator('#avalanches-toggle').check()
        self.page.locator('#avalanches-toggle').uncheck()
        self.held_route.fulfill(json=snapshot())
        expect(self.page.locator('#avalanches-reload')).to_be_enabled()
        expect(self.page.locator('.avalanche-observation')).to_have_count(0)
        expect(self.page.locator('#avalanches-legend')).to_be_hidden()

    def test_render_measure_includes_source_wait_and_is_not_reused_after_failure(self):
        self.layers()
        self.delay = True
        self.page.locator('#avalanches-toggle').check()
        self.page.wait_for_timeout(200)
        self.assertEqual(self.page.evaluate("performance.getEntriesByName('maps:avalanches:render').length"), 0)
        self.held_route.fulfill(json=snapshot())
        expect(self.page.locator('#avalanches-reload')).to_be_enabled()
        duration = self.page.evaluate("performance.getEntriesByName('maps:avalanches:render').at(-1).duration")
        self.assertGreaterEqual(duration, 200)
        self.delay = False
        self.failure = True
        self.page.locator('#avalanches-reload').click()
        expect(self.page.locator('#avalanches-status')).to_contain_text('Affichage précédent conservé')
        self.assertEqual(self.page.evaluate("performance.getEntriesByName('maps:avalanches:render').length"), 0)

    def test_mobile_layout(self):
        self.page.set_viewport_size({'width':390,'height':844})
        self.layers()
        self.page.locator('#avalanches-toggle').check()
        expect(self.page.locator('#avalanches-status')).to_contain_text('3 signalements')
        self.assertTrue(self.page.locator('#avalanches-legend').evaluate('el => el.scrollWidth <= el.clientWidth'))
        self.page.locator('#avalanches-legend').screenshot(path='/tmp/maps-avalanches-mobile.png')


if __name__=='__main__':
    suite=unittest.TestSuite(AvalancheLayer(name) for name in AvalancheLayer.__dict__ if name.startswith('test_'))
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(not result.wasSuccessful())
