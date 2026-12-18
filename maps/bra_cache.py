"""Cache the latest BRA per massif against the bulletin's own publication dates."""
from datetime import datetime
from zoneinfo import ZoneInfo

from snapshot_cache import SnapshotCache


class LatestBraCache(SnapshotCache):
    ttl = 86400
    refresh_ahead = 600
    retry_delay = 300

    def _valid_data(self, data):
        return isinstance(data, dict) and 'bulletin' in data and (
            data['bulletin'] is None or isinstance(data['bulletin'], dict))

    def _load(self):
        data = self.loader()
        previous = self._snapshot()
        if data.get('bulletin') is None and previous and previous['data']['bulletin']:
            raise OSError('No replacement bulletin; keeping last successful bulletin')
        if previous and previous['data']['bulletin'] and data.get('bulletin'):
            old = previous['data']['bulletin']
            new = data['bulletin']
            if (new.get('published_at') or new.get('issued_at') or '') < (old.get('published_at') or old.get('issued_at') or ''):
                raise OSError('Older replacement bulletin; keeping last successful bulletin')
        return data

    def _expires_at(self, snapshot):
        item = snapshot['data']['bulletin']
        if not item:
            return snapshot['fetched_at'] + 300
        limits = [snapshot['fetched_at'] + self.ttl]
        for field, extra in [('valid_until', 0)]:
            if not item.get(field):
                continue
            try:
                stamp = datetime.fromisoformat(item[field].replace('Z', '+00:00'))
                if stamp.tzinfo is None:
                    stamp = stamp.replace(tzinfo=ZoneInfo('Europe/Paris'))
                limits.append(stamp.timestamp() + extra)
            except (ValueError, TypeError):
                continue
        return min(limits)

    def _needs_refresh(self, snapshot):
        if snapshot:
            # Re-downloading the same old bulletin must not cause a fetch per visit.
            minimum = self.retry_delay if snapshot['data']['bulletin'] else 300
            if self.clock() - snapshot['fetched_at'] < minimum:
                return False
        if snapshot and snapshot['data']['bulletin']:
            item = snapshot['data']['bulletin']
            if item.get('source_kind') == 'live':
                return True
            publication = item.get('issued_at') or item.get('published_at')
            try:
                stamp = datetime.fromisoformat(publication.replace('Z', '+00:00'))
                if stamp.tzinfo is None:
                    stamp = stamp.replace(tzinfo=ZoneInfo('Europe/Paris'))
                if self.clock() >= stamp.timestamp() + self.ttl - self.refresh_ahead:
                    return True
            except (ValueError, TypeError, AttributeError):
                pass
        return super()._needs_refresh(snapshot)
