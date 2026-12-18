"""Download a new, inactive routing-data edition. Never changes the running service."""
import hashlib
import json
from pathlib import Path
import sys
from urllib.request import urlopen

# Metropolitan France, Corsica and the Western Alps, including the western islands.
SEGMENTS = ['W10_N45', 'W5_N40', 'W5_N45', 'W5_N50', 'E0_N40', 'E0_N45', 'E0_N50', 'E5_N40', 'E5_N45', 'E5_N50']
LOOKUP_COMMIT = '29898106b555e342ff3ade7ae3e9c1ae6644a43b'


def download(url, target):
    digest = hashlib.sha256()
    with urlopen(url, timeout=120) as response, target.open('xb') as output:
        while chunk := response.read(1024 * 1024):
            output.write(chunk)
            digest.update(chunk)
    print(f'{target.name}: {target.stat().st_size // 1024 // 1024} MiB', flush=True)
    return digest.hexdigest()


def main():
    destination = Path(sys.argv[1]).resolve()
    destination.mkdir(parents=True, exist_ok=False)
    (destination / 'INCOMPLETE').touch()
    (destination / 'segments4').mkdir()
    checksums = {}
    checksums['lookups.dat'] = download(
        f'https://raw.githubusercontent.com/abrensch/brouter/{LOOKUP_COMMIT}/misc/profiles2/lookups.dat',
        destination / 'lookups.dat',
    )
    for segment in SEGMENTS:
        filename = f'{segment}.rd5'
        checksums[filename] = download(f'https://brouter.de/brouter/segments4/{filename}', destination / 'segments4' / filename)
    (destination / 'manifest.json').write_text(json.dumps({'lookup_commit': LOOKUP_COMMIT, 'sha256': checksums}, indent=2)+'\n')
    (destination / 'INCOMPLETE').unlink()
    print(f'Ready for validation: {destination}', flush=True)


if __name__ == '__main__':
    main()
