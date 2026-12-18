"""Check the local stack through the same HTTP entry points as a browser."""
from http.client import RemoteDisconnected
import json
import subprocess
import time
from urllib.error import HTTPError, URLError
from urllib.request import urlopen


def get(path, port):
    with urlopen(f'http://127.0.0.1:{port}{path}', timeout=5) as response:
        return response.read()


for port in (18080, 18081, 18082):
    deadline = time.monotonic() + 120
    while True:
        try:
            assert json.loads(get('/healthz', port))['status'] == 'ok'
            break
        except (URLError, TimeoutError, RemoteDisconnected):
            if time.monotonic() >= deadline:
                raise
            time.sleep(2)
    print(f'{port}: healthy')
subprocess.run(['docker', 'compose', 'exec', '-T', 'solar', '/usr/local/bin/b8n-solar', 'healthcheck'], check=True)
assert b'window.tileEdition' in get('/', 18080)
assert json.loads(get('/strava-ski', 18080)) == []
path = '/topo/14/8528/5938.png'
try:
    get(path, 18082)
except HTTPError as error:
    assert error.code == 401
else:
    raise AssertionError('Tiles must reject unauthenticated direct access')
assert get('/tiles' + path, 18080).startswith(b'\x89PNG\r\n\x1a\n')
print('Solar health, Maps HTML, empty Strava archive, Tiles authorization and PNG proxy: OK')
