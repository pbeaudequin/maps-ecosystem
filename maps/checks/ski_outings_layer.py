"""Browser check for the catalogue, popups and track provenance."""
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, unquote, urlparse
from pathlib import Path
import unittest

from playwright.sync_api import expect

from radar_layers import RadarAndLayerSharing


class SkiOutings(RadarAndLayerSharing):
    def test_ski_layer_filters_and_labels_traces(self):
        requests = []
        profile_paths = []
        now = datetime.now(timezone.utc)
        self.page.add_init_script("Object.defineProperty(navigator, 'clipboard', {value:{writeText: async url => { window.copiedUrl=url; }}})")
        examples = [
            ('c2c', 123, 5.97, '3.3', True, 1),
            ('skitour', 456, 6, '5.2', True, 2),
            ('skitour', 789, 6.03, '2.1', False, 6),
            ('c2c', 111, 6.01, '3.2', False, 10),
            ('gulliver', 222, 6.04, 'BS', True, 2),
        ]
        rows = [{
            'id': f'{source}:{identifier}', 'source': source, 'title': f'Sortie {identifier}',
            'point': [lon, 45], 'ski_rating': rating, 'has_track': has_track,
            'rating_system': 'blachere' if source == 'gulliver' else 'c2c_ski',
            'ski_rating_min': '2.1' if source == 'gulliver' else None,
            'ski_rating_max': '3.3' if source == 'gulliver' else None,
            'topo_id': '100' if identifier == 789 else None,
            'date': (now - timedelta(days=age)).date().isoformat(),
            'url': f'https://example.test/outing/{identifier}',
        } for source, identifier, lon, rating, has_track, age in examples]

        def api(route):
            url = urlparse(route.request.url)
            requests.append(url.path)
            if url.path == '/api/ski-outings':
                return route.fulfill(json={'outings': rows, 'sources': {
                    'c2c': {'fetched_at': now.timestamp()}, 'skitour': {'fetched_at': now.timestamp()}}})
            outing_id = unquote(url.path.split('/')[-2])
            if url.path.endswith('/snow'):
                snow = {
                    'skitour:456': {'icon':'🙂', 'label':'Skiabilité Skitour · 🙂 Bonne', 'level':4},
                    'skitour:789': {'icon':'😟', 'label':'Skiabilité Skitour · 😟 Médiocre', 'level':2},
                    'c2c:123': {'icon':'😐', 'label':'Qualité de neige Camptocamp · Moyenne', 'level':3},
                }.get(outing_id)
                return route.fulfill(json={'snow': snow})
            row = next(item for item in rows if item['id'] == outing_id)
            topo = parse_qs(url.query).get('topo') == ['1']
            assert topo or row['has_track']
            lon = row['point'][0]
            lines = [[[lon, 45], [lon + .01, 45.01]]]
            if outing_id == 'skitour:456':
                lines = [[[6.022, 45], [6.032, 45.005]], [[6.055, 45.01], [6.067, 45.015]]]
            return route.fulfill(json={'geometry': {
                'type': 'MultiLineString', 'coordinates': lines},
                'attribution': 'Contributeur / ' + row['source'], 'url': row['url'],
                'license': 'CC BY-SA 3.0', 'license_url': 'https://creativecommons.org/licenses/by-sa/3.0/'})

        common = Path(__file__).resolve().parents[2] / 'common' / 'solar-timeline'
        for name in ('solar-timeline.css', 'solar-timeline.js'):
            self.page.route(f'**/assets/{name}*',
                            lambda route, _request, name=name: route.fulfill(path=common / name))
        self.page.route('**/api/ski-outings**', api)

        def elevation(route):
            path = route.request.post_data_json['points']
            profile_paths.append(path)
            return route.fulfill(json={'source': 'IGN', 'points': [
                {'lat': lat, 'lon': lon, 'elevation_m': 1400 + 300 * index}
                for index, (lat, lon) in enumerate(path)]})

        self.page.route('**/elevation-path-profile', elevation)
        static = Path(__file__).resolve().parents[1] / 'static'
        html = (static / 'index.html').read_text()
        for component in ('place-search', 'radar-period-slider'):
            html = html.replace(f'<!-- {component} -->', (static / f'{component}.html').read_text(), 1)
        self.page.route('https://maps.test/?*',
                        lambda route: route.fulfill(content_type='text/html', body=html))
        self.open()
        self.page.locator('#menu-toggle').click()
        self.page.locator('[data-tab="layers"]').click()
        self.assertEqual(requests, [])
        self.page.locator('#ski-outings-toggle').check()
        expect(self.page.locator('#ski-outings-source option')).to_have_count(8)
        expect(self.page.locator('#ski-outings-period option')).to_have_text(['24 h', '3 jours', '7 jours', '14 jours', '1 mois'])
        self.page.locator('#ski-outings-period').select_option('1')
        expect(self.page.locator('.ski-outing-marker')).to_have_count(0)
        self.page.locator('#ski-outings-period').select_option('7')
        expect(self.page.get_by_title('Sortie 456', exact=True).locator('span')).to_have_attribute('data-snow-icon', '🙂')
        self.assertIn('ski-outings', parse_qs(urlparse(self.page.url).query)['layers'][0])

        expect(self.page.locator('.ski-outing-marker')).to_have_count(4)
        expect(self.page.locator('.ski-outing-track')).to_have_count(3)

        def move_thumb(identifier, value):
            self.page.locator('#' + identifier).evaluate(
                "(input, value) => { input.value = value; input.dispatchEvent(new Event('input', {bubbles:true})); }",
                str(value))

        move_thumb('ski-grade-min', 3)
        move_thumb('ski-grade-max', 8)
        expect(self.page.locator('#ski-grade-range output')).to_have_text('2.1 à 3.3')
        expect(self.page.locator('.ski-outing-marker')).to_have_text(['3.3', '2.1', 'BS'])
        move_thumb('ski-snow-min', 2)
        move_thumb('ski-snow-max', 3)
        expect(self.page.locator('#ski-snow-range output')).to_have_text('Correcte à Bonne')
        expect(self.page.locator('.ski-outing-marker')).to_have_text(['3.3'])
        query = parse_qs(urlparse(self.page.url).query)
        self.assertEqual(query['ski_grade'], ['2.1,3.3'])
        self.assertEqual(query['ski_snow'], ['3,4'])
        self.page.reload(wait_until='domcontentloaded')
        expect(self.page.locator('.ski-outing-marker')).to_have_text(['3.3'])
        self.page.locator('#menu-toggle').click()
        self.page.locator('[data-tab="layers"]').click()
        move_thumb('ski-grade-min', 0)
        move_thumb('ski-grade-max', 17)
        expect(self.page.locator('.ski-outing-marker')).to_have_text(['3.3', '5.2'])
        self.page.locator('#ski-snow-max').focus()
        self.page.keyboard.press('ArrowLeft')
        expect(self.page.locator('#ski-snow-range output')).to_have_text('Correcte')
        expect(self.page.locator('.ski-outing-marker')).to_have_text(['3.3'])
        move_thumb('ski-snow-min', 0)
        move_thumb('ski-snow-max', 4)
        expect(self.page.locator('.ski-outing-marker')).to_have_count(4)

        expect(self.page.locator('#profile')).to_be_hidden()
        self.assertEqual(profile_paths, [])
        self.page.locator('#ski-outings-period').select_option('14')
        expect(self.page.locator('.ski-outing-marker')).to_have_count(5)
        self.page.locator('#ski-outings-source').select_option('gulliver')
        expect(self.page.locator('.ski-outing-marker')).to_have_text(['BS'])
        self.page.locator('#menu-toggle').click()
        self.page.locator('.ski-outing-gulliver').click()
        expect(self.page.locator('.ski-outing-popup')).to_contain_text('Blachère BS')
        expect(self.page.get_by_role('link', name='Voir la sortie sur Gulliver')).to_have_attribute(
            'href', 'https://example.test/outing/222')
        self.page.locator('#menu-toggle').click()
        self.page.locator('[data-tab="layers"]').click()
        self.page.locator('#ski-outings-source').select_option('skitour')
        expect(self.page.locator('.ski-outing-marker')).to_have_count(2)
        expect(self.page.locator('.ski-outing-track')).to_have_count(1)
        self.page.locator('#menu-toggle').click()
        self.page.locator('.ski-outing-marker').get_by_text('2.1', exact=True).click()
        topo_popup = self.page.locator('.ski-outing-popup').filter(has_text='Sortie 789')
        expect(topo_popup).to_contain_text('Ski 2.1')
        self.page.get_by_role('button', name='Afficher le tracé du topo').click()
        expect(self.page.locator('.ski-outing-track[stroke-dasharray]')).to_have_count(1)
        expect(topo_popup).to_contain_text('Tracé du topo affiché en pointillé')
        self.page.locator('#menu-toggle').click()
        self.page.locator('[data-tab="layers"]').click()
        rows[1]['ski_rating'] = '5.1'
        now += timedelta(hours=1)
        self.page.locator('#ski-outings-reload').click()
        expect(self.page.locator('.ski-outing-marker')).to_have_text(['5.1', '2.1'])
        self.page.locator('#menu-toggle').click()
        self.page.evaluate('map.setView([45.009, 6], 15, {animate: false})')
        self.assertFalse(self.page.evaluate('map.getBounds().contains([45.015, 6.067])'))
        self.page.get_by_title('Sortie 456', exact=True).click()
        self.page.get_by_role('button', name='Afficher la trace', exact=True).click()
        self.page.wait_for_function('map.getBounds().contains([45.015, 6.067])', timeout=4000)
        expect(self.page.locator('.ski-outing-selected')).to_be_visible()
        expect(self.page.locator('.ski-outing-popup')).to_have_count(0)
        expect(self.page.locator('#profile')).to_be_visible(timeout=4000)
        expect(self.page.locator('#profile-legend .profile-select[aria-pressed="true"]')).to_contain_text('Sortie 456')
        curves = self.page.locator('#profile-graph path')
        expect(curves).to_have_count(2)
        self.assertCountEqual(profile_paths, [
            [[45, 6.022], [45.005, 6.032]], [[45.01, 6.055], [45.015, 6.067]],
        ])
        self.page.get_by_role('button', name='Copier le lien de Sortie 456 · segment 1').click()
        shared_url = self.page.evaluate('window.copiedUrl')
        shared_params = parse_qs(urlparse(shared_url).query)
        self.assertEqual(shared_params['ski_outing'], ['skitour:456'])
        self.assertEqual(shared_params['ski_source'], ['skitour'])
        self.assertEqual(shared_params['ski_days'], ['14'])
        self.page.goto(shared_url, wait_until='domcontentloaded')
        expect(self.page.locator('#profile-legend .profile-select[aria-pressed="true"]')).to_contain_text('Sortie 456')
        expect(self.page.locator('.ski-outing-selected')).to_be_visible()
        expect(self.page.locator('#ski-outings-source')).to_have_value('skitour')

        self.page.locator('#menu-toggle').click()
        self.page.locator('[data-tab="layers"]').click()
        self.page.locator('#ski-outings-toggle').uncheck()
        expect(self.page.locator('.ski-outing-marker, .ski-outing-track')).to_have_count(0)
        expect(self.page.locator('#profile')).to_be_hidden()


if __name__ == '__main__':
    unittest.main(defaultTest='SkiOutings.test_ski_layer_filters_and_labels_traces')
