"""One-hour vigilance snapshots and persistent department geometry."""
from snapshot_cache import SnapshotCache, SourceUnavailable


class VigilanceCache(SnapshotCache):
    def _valid_data(self, data):
        return (isinstance(data, dict) and data.get('type') == 'FeatureCollection' and
                isinstance(data.get('features'), list) and bool(data['features']) and bool(data.get('updated_at')))

    def geometry(self, fetch):
        """Called only by the serialized snapshot loader; immutable source URL."""
        value = self._read('departements-2025-1000m.json')
        expired = value and self.clock() - (self.directory / 'departements-2025-1000m.json').stat().st_mtime >= 365 * 86400
        if (expired or not value or value.get('type') != 'FeatureCollection' or
                not isinstance(value.get('features'), list) or not value['features']):
            value = fetch()
            if not isinstance(value, dict) or value.get('type') != 'FeatureCollection' or not isinstance(value.get('features'), list) or not value['features']:
                raise ValueError('Invalid department geometry')
            self._write('departements-2025-1000m.json', value)
        return value
