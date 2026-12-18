"""Refresh DB-IP City Lite monthly; atomic replacement, no user IP is sent."""
from datetime import datetime, timezone
import gzip
from pathlib import Path
import shutil
import tempfile
from urllib.request import Request, urlopen

import maxminddb


def update(root=Path('/geoip')):
    root.mkdir(parents=True, exist_ok=True)
    month = datetime.now(timezone.utc).strftime('%Y-%m')
    url = f'https://download.db-ip.com/free/dbip-city-lite-{month}.mmdb.gz'
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        path = Path(tmp) / 'city.mmdb'
        with urlopen(Request(url,headers={'User-Agent':'b8n-geoip-updater/1.0'}), timeout=120) as response, gzip.GzipFile(fileobj=response) as stream, path.open('wb') as target:
            shutil.copyfileobj(stream, target)
        with maxminddb.open_database(path) as reader:
            if reader.metadata().ip_version != 6:
                raise ValueError('Expected IPv4 and IPv6 city database')
            reader.get('1.1.1.1')
        path.chmod(0o644)
        path.replace(root / 'city.mmdb')
    print(f'DB-IP City Lite {month} refreshed (CC BY 4.0).')


if __name__ == '__main__':
    update()
