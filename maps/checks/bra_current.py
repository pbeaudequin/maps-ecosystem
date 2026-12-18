"""UI contract: the current published BRA is shared by map/trace, with compact teaser.
Run with the Maps venv: python stacks/maps/checks/bra_current.py
MAPS_EVIDENCE=/tmp/maps-bra-evidence saves browser captures.
"""
import os
from pathlib import Path
import sys
import unittest
from urllib.parse import parse_qs, urlparse
from playwright.sync_api import expect
from multiple_traces import MultipleTraces, STATIC


class CurrentBra(MultipleTraces):
    def setUp(self):
        self.issued='2026-11-15T16:00:00'
        self.requests=[]
        super().setUp()

    def item(self):
        return {'massif':'Mercantour','code':23,'issued_at':self.issued,
                'valid_until':'2026-11-17T18:00:00' if self.issued.startswith('2026-11-16') else '2026-11-16T18:00:00','published_at':self.issued,
                'risk_max':2,'risk_low':'1','risk_high':'2','altitude_m':'2600',
                'risk_comment':'Au-dessus de 2600m indice de risque limité, plus bas indice faible.',
                'cache':{'stale':False},'pdf_url':'/bra/source/live/23/20261115161200.pdf'}

    def respond(self, route):
        path=urlparse(route.request.url).path
        if path=='/':
            html=(STATIC/'index.html').read_text()
            for component in ('place-search','radar-period-slider'):
                html=html.replace(f'<!-- {component} -->',(STATIC/f'{component}.html').read_text(),1)
            return route.fulfill(content_type='text/html',body=html)
        if path in ('/assets/solar-timeline.js','/assets/solar-timeline.css'):
            return route.fulfill(path=Path(__file__).resolve().parents[2]/'common'/'solar-timeline'/Path(path).name)
        if path=='/bra/latest':
            coords=parse_qs(urlparse(route.request.url).query)
            if float(coords['lat'][0])>44.2:
                return route.fulfill(json={'massif':'Alpi Cozie Sud','provider':'AINEVA · ARPA Piemonte','bulletin':{
                    'risk_max':2,'issued_at':'2026-12-10T17:03:00+01:00',
                    'valid_from':'2026-12-11T00:00:00+01:00','valid_until':'2026-12-12T00:00:00+01:00',
                    'ratings':[{'level':1,'elevation':{'upperBound':'2200'}},
                               {'level':2,'elevation':{'lowerBound':'2200'}}],
                    'problems':[{'problemType':'wind_slab','aspects':['NW','W']}],
                    'snow_quality':'Une croûte de surface s’est formée.',
                    'pdf_url':'https://bollettini.aineva.it/albina_files/2026-12-11/2026-12-11_IT-21_fr.pdf',
                }})
            return route.fulfill(json={'massif':'Mercantour','bulletin':self.item()})
        if path=='/bra':
            data=route.request.post_data_json;self.requests.append(data)
            return route.fulfill(json={'date':data['date'],'mode':data.get('mode','dated'),
                                       'massifs':['Mercantour'],'bulletins':[self.item()],'omitted_massifs':[]})
        return super().respond(route)

    def test_current_teaser_and_trace_and_explicit_historical_date(self):
        self.page.clock.install()
        self.open({'b8n-trace':{'name':'Ma trace','points':[[44.09588,7.39071],[44.10,7.40]]}},url='https://maps.test/?lat=44.09588&lon=7.39071&z=14')
        teaser=self.page.locator('#map-bra-teaser')
        expect(teaser).to_be_visible()
        expect(teaser).to_contain_text('Mercantour')
        expect(teaser).to_contain_text('Dernier bulletin avalanche')
        expect(teaser).to_contain_text('Valable jusqu’au 16 novembre 2026')
        expect(teaser).not_to_contain_text('Émis le')
        expect(teaser).not_to_contain_text('Ancien bulletin conservé')
        expect(teaser).not_to_contain_text('Au-dessus de 2600m')
        expect(self.page.locator('#bra-card')).to_contain_text('Dernier bulletin')
        expect(self.page.locator('#bra-card')).to_contain_text('15 novembre 2026')
        assert self.requests[-1]['mode']=='latest',self.requests
        if os.environ.get('MAPS_EVIDENCE'):
            target=Path(os.environ['MAPS_EVIDENCE']);target.mkdir(parents=True,exist_ok=True)
            self.page.screenshot(path=str(target/'current-compact.png'))
        self.page.get_by_role('button',name='Plus de détails').click()
        expect(self.page.locator('#bra-content')).to_contain_text('Au-dessus de 2600m')
        expect(self.page.locator('#bra-content')).to_contain_text('16 novembre 2026')
        self.page.locator('#bra-close').click()
        self.issued='2026-11-16T16:00:00'
        self.page.clock.fast_forward(301000)
        self.page.clock.fast_forward(500)
        expect(self.page.locator('#bra-card')).to_contain_text('16 novembre 2026')
        assert len(self.requests)>=2 and self.requests[-1]['mode']=='latest',self.requests
        self.page.locator('#bra-card').click()
        self.page.locator('#bra-date').fill('2026-11-14')
        with self.page.expect_response(lambda response: response.url.endswith('/bra') and response.request.post_data_json.get('date')=='2026-11-14'):
            self.page.locator('#bra-date').dispatch_event('change')
        self.page.wait_for_function("document.querySelector('#bra-card').textContent.includes('14 novembre 2026')")
        expect(self.page.locator('#bra-card')).to_contain_text('Bulletin à la date sélectionnée')
        assert self.requests[-1]['mode']=='dated',self.requests


    def test_hover_crosses_border_and_opens_italian_report(self):
        self.open(url='https://maps.test/?lat=44.19&lon=7.158&z=14')
        teaser=self.page.locator('#map-bra-teaser')
        expect(teaser).to_contain_text('Mercantour')
        self.page.evaluate("map.fire('mousemove', {latlng: L.latLng(44.213, 7.159)})")
        expect(teaser).to_contain_text('AINEVA · ARPA Piemonte')
        expect(teaser).to_contain_text('Alpi Cozie Sud')
        expect(teaser.locator('.bra-teaser-fun')).to_have_count(0)
        self.page.get_by_role('button',name='Plus de détails').click()
        dialog=self.page.locator('#bra-dialog')
        expect(dialog).to_contain_text('Sous 2')
        expect(dialog).to_contain_text('Neige ventée')
        expect(dialog).to_contain_text('Une croûte de surface')
        expect(dialog.get_by_role('link',name='Ouvrir le bulletin AINEVA (PDF)')).to_have_attribute(
            'href','https://bollettini.aineva.it/albina_files/2026-12-11/2026-12-11_IT-21_fr.pdf')
        expect(self.page.locator('#bra-date')).to_be_hidden()
        if os.environ.get('MAPS_EVIDENCE'):
            target=Path(os.environ['MAPS_EVIDENCE']);target.mkdir(parents=True,exist_ok=True)
            self.page.screenshot(path=str(target/'aineva-piemonte.png'))
        self.page.locator('#bra-close').click()
        self.page.evaluate("map.fire('mousemove', {latlng: L.latLng(44.19, 7.158)})")
        expect(teaser).to_contain_text('Mercantour')


if __name__=='__main__':
    result=unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite(CurrentBra(name) for name in (
        'test_current_teaser_and_trace_and_explicit_historical_date',
        'test_hover_crosses_border_and_opens_italian_report',
    )))
    sys.exit(not result.wasSuccessful())
