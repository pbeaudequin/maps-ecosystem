"""Browser checks for the locally cached ski trace-density layer."""
from pathlib import Path
from urllib.parse import parse_qs, urlparse
import unittest

from playwright.sync_api import expect

from radar_layers import RadarAndLayerSharing


class SkiArchiveLayer(RadarAndLayerSharing):
    def test_all_tracks_are_visible_clickable_and_shareable(self):
        requests = []
        routes = [
            {'id': '1', 'title': 'Trace 3.2', 'date': '2026-01-01', 'grade': '3.2',
             'lines': [[[6.45, 45.85], [6.46, 45.86]]]},
            {'id': '2', 'title': 'Trace 4.3', 'date': '2025-01-01', 'grade': '4.3',
             'lines': [[[6.45, 45.85], [6.46, 45.86]]]},
        ]

        def archive(route):
            months = parse_qs(urlparse(route.request.url).query)['months'][0]
            requests.append(months)
            return route.fulfill(json={'outings': routes, 'truncated': False,
                                       'from': '2024-12-11' if months == '24' else '2025-12-11',
                                       'to': '2026-12-11',
                                       'cache': {'fetched_at': 1797000000, 'stale': False}})

        common = Path(__file__).resolve().parents[2] / 'common' / 'solar-timeline'
        for name in ('solar-timeline.css', 'solar-timeline.js'):
            self.page.route(f'**/assets/{name}*',
                            lambda route, _request, name=name: route.fulfill(path=common / name))
        html = (Path(__file__).resolve().parents[1] / 'static' / 'index.html').read_text()
        for component in ('place-search', 'radar-period-slider'):
            html = html.replace(f'<!-- {component} -->',
                                (Path(__file__).resolve().parents[1] / 'static' / f'{component}.html').read_text(), 1)
        self.page.route('https://maps.test/?*',
                        lambda route: route.fulfill(content_type='text/html', body=html))
        self.page.route('**/api/ski-track-archive**', archive)
        self.open()
        self.page.locator('#menu-toggle').click()
        self.page.locator('[data-tab="layers"]').click()
        self.page.locator('#ski-archive-toggle').check()
        expect(self.page.locator('#ski-archive-status')).to_contain_text('2 traces GPX affichées')
        expect(self.page.locator('.ski-archive-track')).to_have_count(2)
        expect(self.page.locator('#ski-archive-explore')).to_have_count(0)
        expect(self.page.locator('#ski-archive-list')).to_have_count(0)
        self.page.locator('#ski-archive-period').select_option('12')
        expect(self.page.locator('#ski-archive-status')).to_contain_text('2 traces GPX affichées')
        self.assertEqual(requests, ['24', '12'])
        self.page.locator('#ski-archive-grade-min').evaluate(
            "input => { input.value = '7'; input.dispatchEvent(new Event('input', {bubbles:true})); }")
        self.page.locator('#ski-archive-grade-max').evaluate(
            "input => { input.value = '10'; input.dispatchEvent(new Event('input', {bubbles:true})); }")
        expect(self.page.locator('#ski-archive-grade-range output')).to_have_text('3.2 à 4.2')
        expect(self.page.locator('#ski-archive-status')).to_contain_text('1 trace GPX affichée')
        expect(self.page.locator('.ski-archive-track')).to_have_count(1)
        self.page.locator('.ski-archive-track').evaluate("el => el.dispatchEvent(new MouseEvent('click', {bubbles:true, view:window}))")
        expect(self.page.locator('.ski-archive-popup strong')).to_have_text('Trace 3.2')
        self.assertEqual(parse_qs(urlparse(self.page.url).query)['ski_archive_trace'], ['1'])
        self.page.evaluate('map.panBy([100, 0])')
        self.page.wait_for_timeout(100)
        self.assertEqual(requests, ['24', '12'])
        query = parse_qs(urlparse(self.page.url).query)
        self.assertIn('ski-archive', query['layers'][0])
        self.assertEqual(query['ski_archive_months'], ['12'])
        self.assertEqual(query['ski_archive_grade_min'], ['3.2'])
        self.assertEqual(query['ski_archive_grade_max'], ['4.2'])


if __name__ == '__main__':
    unittest.main()
