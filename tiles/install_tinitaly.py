"""Install the official TINITALY/1.1 terrain catalog without replacing existing tiles."""
from concurrent.futures import ThreadPoolExecutor, as_completed
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile
import time
import urllib.request
import zipfile

BASE = 'https://tinitaly.pi.ingv.it/'
CATALOG = BASE + 'Download_Area1_1.html'
RESERVE = 5 * 1024**3


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def catalog():
    with urllib.request.urlopen(CATALOG, timeout=30) as response:
        html = response.read().decode()
    return sorted(set(re.findall(r'data_1\.1/([ew]\d+_s10)/\1\.zip', html)))


def install(name, destination):
    target = destination / f'{name}.tif'
    if target.is_file():
        return name, {'status': 'existing', 'bytes': target.stat().st_size}
    url = BASE + f'data_1.1/{name}/{name}.zip'
    for attempt in range(3):
        try:
            with tempfile.TemporaryDirectory(prefix='.tinitaly-', dir=destination) as staging:
                archive = Path(staging) / 'source.zip'
                req = urllib.request.Request(url, headers={'User-Agent': 'b8n-maps TINITALY installer'})
                with urllib.request.urlopen(req, timeout=90) as response, archive.open('wb') as output:
                    while block := response.read(1024 * 1024):
                        if shutil.disk_usage(destination).free < RESERVE + len(block):
                            raise RuntimeError('Storage reserve reached')
                        output.write(block)
                with zipfile.ZipFile(archive) as zipped:
                    members = [item for item in zipped.infolist()
                               if Path(item.filename).name.lower() == target.name.lower()]
                    if len(members) != 1:
                        raise ValueError(f'Expected one terrain raster for {name}')
                    member = members[0]
                    if shutil.disk_usage(destination).free < RESERVE + member.file_size:
                        raise RuntimeError('Not enough space for terrain raster')
                    raster = Path(staging) / target.name
                    # Reading the complete ZIP member also verifies its CRC.
                    with zipped.open(member) as source, raster.open('wb') as output:
                        shutil.copyfileobj(source, output)
                    with raster.open('rb') as stream:
                        if stream.read(4) not in (b'II*\x00', b'MM\x00*', b'II+\x00', b'MM\x00+'):
                            raise ValueError('Not a TIFF raster')
                    result = {'status': 'installed', 'url': url, 'bytes': raster.stat().st_size,
                              'sha256': digest(raster), 'archive_sha256': digest(archive)}
                    raster.replace(target)
                return name, result
        except (OSError, ValueError, zipfile.BadZipFile):
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--destination', type=Path, required=True)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    names = catalog()
    if not names:
        raise RuntimeError('Empty terrain catalog')
    args.destination.mkdir(parents=True, exist_ok=True)
    missing = [name for name in names if not (args.destination / f'{name}.tif').is_file()]
    print(json.dumps({'catalog': len(names), 'missing': len(missing),
                      'free_GiB': round(shutil.disk_usage(args.destination).free / 1024**3, 2)}), flush=True)
    if not args.apply:
        return
    manifest_path = args.destination / 'national-install-manifest.json'
    manifest = json.loads(manifest_path.read_text()) if manifest_path.is_file() else {
        'source': CATALOG, 'version': '1.1', 'license': 'CC BY 4.0', 'tiles': {}}
    with ThreadPoolExecutor(max_workers=2) as pool:
        tasks = [pool.submit(install, name, args.destination) for name in names]
        for completed, task in enumerate(as_completed(tasks), 1):
            name, record = task.result()
            if record['status'] != 'existing' or name not in manifest['tiles']:
                manifest['tiles'][name] = record
            temporary = manifest_path.with_suffix('.json.part')
            temporary.write_text(json.dumps(manifest, indent=2) + '\n')
            temporary.replace(manifest_path)
            print(f'{completed}/{len(names)} {name} {record["status"]}', flush=True)
    print('COMPLETE: all official terrain tiles installed', flush=True)


if __name__ == '__main__':
    main()
