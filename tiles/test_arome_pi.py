"""Contract checks for AROME-PI sampling, without live credentials."""
import importlib.util
from io import BytesIO
from pathlib import Path
from urllib.error import HTTPError
from datetime import datetime, timezone, timedelta
import unittest
from unittest.mock import Mock, patch

spec = importlib.util.spec_from_file_location('arome_pi', Path(__file__).with_name('arome_pi.py'))
assert spec is not None
arome = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(arome)


class AromeClientChecks(unittest.TestCase):
    def test_catalogue_uses_api_key_and_parses_identifiers(self):
        def respond(request, timeout):
            self.assertEqual(request.get_header('Apikey'), 'fixture-token')
            self.assertNotIn('fixture-token', request.full_url)
            return BytesIO(b'<w:Capabilities xmlns:w="urn:wcs"><w:CoverageId>RAIN</w:CoverageId></w:Capabilities>')
        with patch.object(Path, 'read_text', return_value='fixture-token'):
            self.assertEqual(arome.AromePI(opener=respond).catalogue(), ['RAIN'])

    @patch.object(Path, 'read_text', return_value='fixture-token')
    @patch.object(arome, 'sleep')
    def test_retry_wrapped_timeout_once(self, pause, token):
        opener = Mock(side_effect=[arome.URLError(TimeoutError('secret-value')),
                                   BytesIO(b'<root><CoverageId>RAIN</CoverageId></root>')])
        with self.assertLogs('arome_pi', level='WARNING') as logs:
            self.assertEqual(arome.AromePI(opener=opener).catalogue(), ['RAIN'])
        self.assertEqual(opener.call_count, 2)
        pause.assert_called_once_with(.65)
        self.assertIn('GetCapabilities failed (TimeoutError)', logs.output[0])
        self.assertNotIn('secret-value', str(logs.output))

    @patch.object(Path, 'read_text', return_value='fixture-token')
    @patch.object(arome, 'sleep')
    def test_retry_limit_and_permanent_failure(self, pause, token):
        for error, calls in [(ConnectionResetError('secret-value'), 2), (PermissionError(), 1),
                             (HTTPError('url', 403, 'secret-value', {}, None), 1)]:
            opener = Mock(side_effect=error)
            with self.assertRaises(arome.AromeError) as caught:
                arome.AromePI(opener=opener).catalogue()
            self.assertEqual(opener.call_count, calls)
            self.assertNotIn('secret-value', str(caught.exception))
            if calls == 2:
                self.assertIn('ConnectionResetError', str(caught.exception))
        pause.assert_called_once_with(.65)

    def test_auth_error_never_exposes_upstream_body_or_secret(self):
        def forbidden(request, timeout):
            raise HTTPError(request.full_url, 403, 'secret-value', {}, BytesIO(b'secret-value'))
        with patch.object(Path, 'read_text', return_value='secret-value'):
            with self.assertRaisesRegex(arome.AromeError, '^AROME-PI HTTP 403$'):
                arome.AromePI(opener=forbidden).catalogue()

    def test_fixed_snow_density_and_invalid_inputs(self):
        self.assertEqual(arome.snow_cm_to_water_mm(12.5), 12.5)
        for value in [-1, float('nan'), float('inf')]:
            with self.assertRaises(ValueError):
                arome.snow_cm_to_water_mm(value)

    def test_hourly_products_are_not_differenced_as_run_cumulative(self):
        now = datetime.now(timezone.utc)
        run = now.replace(minute=0, second=0, microsecond=0)-timedelta(hours=1)
        suffix = run.strftime('%Y-%m-%dT%H.%M.%SZ')+'_PT1H'
        rain = 'TOTAL_WATER_PRECIPITATION__GROUND_OR_WATER_SURFACE___'+suffix
        snow = 'TOTAL_SNOW_PRECIPITATION__GROUND_OR_WATER_SURFACE___'+suffix
        xml = b'<root xmlns:r="http://www.opengis.net/gml/3.3/rgrid"><r:GeneralGridAxis><r:gridAxesSpanned>time</r:gridAxesSpanned><r:coefficients>3600 7200 10800</r:coefficients></r:GeneralGridAxis></root>'
        stamp = (run+timedelta(hours=1)).isoformat().replace('+00:00','Z')
        with patch.object(arome, '_catalogue', return_value=[rain, snow]), \
             patch.object(arome._client, 'describe', return_value=xml), \
             patch.object(arome, '_limited', side_effect=lambda call,*args:call(*args)), \
             patch.object(arome, '_point', side_effect=lambda field,*args: 2 if field==rain else 3):
            result = arome.point_precipitation(43.62,4,[stamp])
        self.assertEqual(result['phases'][stamp], .6)
        self.assertEqual(len(result['frames']),2)
        self.assertEqual(result['frames'][-1]['mm'],5)
        self.assertAlmostEqual(result['frames'][0]['snow_mm']/result['frames'][0]['rain_mm'],1.5)
        self.assertLess(result['frames'][0]['period_minutes'],60)

    def test_one_unavailable_hour_does_not_discard_other_forecasts(self):
        now = datetime.now(timezone.utc)
        run = now.replace(minute=0, second=0, microsecond=0)-timedelta(hours=1)
        suffix = run.strftime('%Y-%m-%dT%H.%M.%SZ')+'_PT1H'
        rain = 'TOTAL_WATER_PRECIPITATION__GROUND_OR_WATER_SURFACE___'+suffix
        snow = 'TOTAL_SNOW_PRECIPITATION__GROUND_OR_WATER_SURFACE___'+suffix
        xml = b'<root xmlns:r="http://www.opengis.net/gml/3.3/rgrid"><r:GeneralGridAxis><r:gridAxesSpanned>time</r:gridAxesSpanned><r:coefficients>3600 7200 10800</r:coefficients></r:GeneralGridAxis></root>'
        failed = False
        def sample(field, *args):
            nonlocal failed
            if not failed:
                failed = True
                raise arome.AromeError('AROME-PI HTTP 503')
            return 2 if field == rain else 3
        with patch.object(arome, '_catalogue', return_value=[rain, snow]), \
             patch.object(arome._client, 'describe', return_value=xml), \
             patch.object(arome, '_limited', side_effect=lambda call,*args:call(*args)), \
             patch.object(arome, '_point', side_effect=sample):
            result = arome.point_precipitation(43.62,4)
        self.assertEqual(result['status'], 'available')
        self.assertGreaterEqual(len(result['frames']), 1)

    def test_all_unavailable_forecast_hours_return_data_status(self):
        now = datetime.now(timezone.utc)
        run = now.replace(minute=0, second=0, microsecond=0)-timedelta(hours=1)
        suffix = run.strftime('%Y-%m-%dT%H.%M.%SZ')+'_PT1H'
        rain = 'TOTAL_WATER_PRECIPITATION__GROUND_OR_WATER_SURFACE___'+suffix
        snow = 'TOTAL_SNOW_PRECIPITATION__GROUND_OR_WATER_SURFACE___'+suffix
        xml = b'<root xmlns:r="http://www.opengis.net/gml/3.3/rgrid"><r:GeneralGridAxis><r:gridAxesSpanned>time</r:gridAxesSpanned><r:coefficients>3600 7200 10800</r:coefficients></r:GeneralGridAxis></root>'
        with patch.object(arome, '_catalogue', return_value=[rain, snow]), \
             patch.object(arome._client, 'describe', return_value=xml), \
             patch.object(arome, '_limited', side_effect=lambda call,*args:call(*args)), \
             patch.object(arome, '_point', side_effect=arome.AromeError('AROME-PI HTTP 429')):
            result = arome.point_precipitation(43.62,4)
        self.assertEqual(result['status'], 'unavailable')
        self.assertEqual(result['frames'], [])


if __name__ == '__main__':
    unittest.main()
