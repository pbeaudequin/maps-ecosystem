"""Pure helpers for national/regional radar range selection and chart bins."""
from bisect import bisect_right
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import math


def build_range_window(prefixes, source, period_seconds):
    if len(prefixes) < 2:
        return None
    times = [datetime.fromisoformat(frame['validity_time'].replace('Z', '+00:00'))
             for frame in prefixes]
    latest = times[-1]
    period_start = latest - timedelta(seconds=period_seconds)
    start_index = max(0, bisect_right(times, period_start) - 1)
    if start_index >= len(prefixes) - 1:
        return None
    return {
        'source': source,
        'from': prefixes[start_index]['validity_time'],
        'to': prefixes[-1]['validity_time'],
        'period_start': period_start.strftime('%Y-%m-%dT%H:%M:%SZ'),
    }


def build_cumulative_window(france_prefixes, paca_prefixes, period_seconds):
    # Keep the available national history outside PACA even for long requests.
    # The regional archive can cover a longer portion of that same requested period.
    window = build_range_window(france_prefixes, 'france', period_seconds)
    regional = build_range_window(paca_prefixes, 'paca', period_seconds)
    if window:
        if regional:
            window['paca'] = regional
        return window
    return regional



def resolve_point_source(requested, inside_paca, has_paca_window):
    if requested != 'auto':
        return requested
    return 'paca' if inside_paca and has_paca_window else 'france'


def histogram_bounds(period_end, period_seconds):
    if period_seconds > 7 * 86400:
        midnight = period_end.astimezone(ZoneInfo('Europe/Paris')).replace(
            hour=0, minute=0, second=0, microsecond=0)
        days = period_seconds // 86400
        bounds = [(midnight - timedelta(days=offset)).astimezone(timezone.utc)
                  for offset in range(days, -1, -1)]
        if period_end > bounds[-1]:
            bounds.append(period_end)
        return bounds
    count, seconds = histogram_layout(period_seconds)
    start = period_end - timedelta(seconds=period_seconds)
    return [min(period_end, start + timedelta(seconds=index * seconds))
            for index in range(count + 1)]


def histogram_layout(period_seconds):
    # Accumulation prefixes are hourly. Keep each chart bucket at least one
    # hour, then choose a whole-hour width close to twenty buckets.
    period_hours = period_seconds // 3600
    bin_hours = 24 if period_seconds > 7 * 86400 else max(1, period_hours // 20)
    bin_seconds = bin_hours * 3600
    return math.ceil(period_seconds / bin_seconds), bin_seconds


def add_uniform_interval(totals, observations, interval_start, interval_end,
                         period_start, bin_seconds, amount):
    duration = (interval_end - interval_start).total_seconds()
    if duration <= 0:
        return
    for index in range(len(totals)):
        bin_start = period_start + timedelta(seconds=index * bin_seconds)
        bin_end = bin_start + timedelta(seconds=bin_seconds)
        overlap = max(0.0, (min(interval_end, bin_end) - max(interval_start, bin_start)).total_seconds())
        if overlap:
            totals[index] += amount * overlap / duration
            observations[index] += 1
