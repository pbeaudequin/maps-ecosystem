from datetime import datetime, timedelta, timezone
import unittest
from zoneinfo import ZoneInfo

from radar_ranges import add_uniform_interval, build_cumulative_window, histogram_bounds, histogram_layout, resolve_point_source


class RadarRangesTest(unittest.TestCase):
    def test_national_window_keeps_a_parallel_paca_window(self):
        # Given hourly France and PACA prefixes.
        france = self.prefixes(5)
        paca = self.prefixes(30)

        # When building the one-day windows.
        national = build_cumulative_window(france, paca, 86400)

        # Then both sources can cover the selected period, with the original period start.
        self.assertEqual(national['source'], 'france')
        self.assertEqual(national['paca']['source'], 'paca')
        self.assertEqual(national['paca']['period_start'], '2026-11-03T20:00:00Z')

        # National partial history remains available even for long windows.
        self.assertEqual(build_cumulative_window(france, paca, 604800)['source'], 'france')
        self.assertEqual(build_cumulative_window(france, paca, 1209600)['source'], 'france')
        self.assertEqual(build_cumulative_window(france, paca, 1209600)['paca']['source'], 'paca')
        self.assertIsNone(build_cumulative_window(france[:1], [], 86400))
        self.assertEqual(build_cumulative_window([],paca,1209600)['source'],'paca')

    def test_auto_point_source_uses_paca_only_inside_its_region(self):
        # Given an available PACA window beside the national source.
        # When resolving points on either side of the regional boundary.
        # Then PACA history is used locally and France remains the nationwide fallback.
        self.assertEqual(resolve_point_source('auto', True, True), 'paca')
        self.assertEqual(resolve_point_source('auto', False, True), 'france')
        self.assertEqual(resolve_point_source('auto', True, False), 'france')

    def test_histograms_use_whole_hour_buckets_and_preserve_accumulated_totals(self):
        # Given a three-hour accumulation and an hourly source resolution.
        period_start = datetime(2026, 11, 4, 18, tzinfo=timezone.utc)
        count, seconds = histogram_layout(3 * 3600)
        totals, observations = [0.0] * count, [0] * count

        # When the hourly total is spread evenly across its covered interval.
        add_uniform_interval(totals, observations, period_start, period_start + timedelta(hours=1),
                             period_start, seconds, 6.0)

        # Then the chart is readable and its bins still sum to the measured amount.
        self.assertEqual((count, seconds), (3, 3600))
        self.assertAlmostEqual(sum(totals), 6.0)
        self.assertEqual(sum(observations), 1)

    def test_every_supported_period_uses_integer_hour_buckets(self):
        expected = {
            3600: (1, 3600), 10800: (3, 3600), 21600: (6, 3600),
            43200: (12, 3600), 86400: (24, 3600), 259200: (24, 10800),
            604800: (21, 28800), 1209600: (14, 86400),
            2592000: (30, 86400), 7776000: (90, 86400),
            15552000: (180, 86400), 23328000: (270, 86400),
            31536000: (365, 86400),
        }
        for period_seconds, layout in expected.items():
            with self.subTest(period_seconds=period_seconds):
                self.assertEqual(histogram_layout(period_seconds), layout)
                self.assertGreaterEqual(layout[1], 3600)
                self.assertEqual(layout[1] % 3600, 0)

    def test_long_histograms_follow_paris_midnight_across_clock_changes(self):
        paris = ZoneInfo('Europe/Paris')
        for month, day, expected_hours in [(3, 30, 23), (10, 26, 25)]:
            end = datetime(2026, month, day, 20, 40, tzinfo=timezone.utc)
            bounds = histogram_bounds(end, 14 * 86400)
            self.assertEqual(len(bounds), 16)
            self.assertTrue(all(bound.astimezone(paris).hour == 0 for bound in bounds[:-1]))
            self.assertTrue(all(bound.astimezone(paris).minute == 0 for bound in bounds[:-1]))
            self.assertIn(timedelta(hours=expected_hours),
                          [right - left for left, right in zip(bounds, bounds[1:])])
            self.assertEqual(bounds[-1], end)
            self.assertEqual(bounds[-2].astimezone(paris).date(), end.astimezone(paris).date())
            self.assertEqual(histogram_bounds(bounds[-2], 14 * 86400), bounds[:-1])

    @staticmethod
    def prefixes(hours):
        end = datetime(2026, 11, 4, 20, tzinfo=timezone.utc)
        return [
            {'filename': f'prefix_{(end - timedelta(hours=hours-index)).strftime("%Y%m%dT%H%M%SZ")}.tif',
             'validity_time': (end - timedelta(hours=hours-index)).strftime('%Y-%m-%dT%H:%M:%SZ')}
            for index in range(hours + 1)
        ]


if __name__ == '__main__':
    unittest.main()
