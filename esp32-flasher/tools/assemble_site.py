#!/usr/bin/env python3
"""Assemble the web-flasher site from a fresh arduino-cli build.

usage: assemble_site.py <arduino-cli output dir> <site dir>

Copies the flasher page, manifests and bundled firmware, replaces the N16R8
firmware with the freshly compiled files, and stamps the manifest with the
FIRMWARE_VERSION from the sketch.
"""
import json
import pathlib
import re
import shutil
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent      # esp32-flasher/
SKETCH = ROOT / 'SOURCE_CODE' / 'AccessControleESP32N16R8.ino'
PROJECT = 'AccessControleESP32N16R8.ino'


def main(out_dir, site_dir):
    out = pathlib.Path(out_dir)
    site = pathlib.Path(site_dir)
    if site.exists():
        shutil.rmtree(site)
    site.mkdir(parents=True)
    shutil.copy2(ROOT / 'index.html', site / 'index.html')
    shutil.copytree(ROOT / 'manifests', site / 'manifests')
    shutil.copytree(ROOT / 'firmware', site / 'firmware',
                    ignore=shutil.ignore_patterns('README.md'))
    (site / '.nojekyll').write_text('')

    dest = site / 'firmware' / 'esp32-n16r8'
    for src, name in ((f'{PROJECT}.bootloader.bin', 'bootloader.bin'),
                      (f'{PROJECT}.partitions.bin', 'partitions.bin'),
                      (f'{PROJECT}.bin', 'firmware.bin')):
        path = out / src
        if not path.is_file():
            sys.exit(f'missing build output: {path}')
        shutil.copy2(path, dest / name)

    m = re.search(r'#define\s+FIRMWARE_VERSION\s+"([^"]+)"', SKETCH.read_text(encoding='utf-8'))
    if not m:
        sys.exit('FIRMWARE_VERSION not found in sketch')
    version = m.group(1)
    manifest_path = site / 'manifests' / 'esp32-n16r8.json'
    manifest = json.loads(manifest_path.read_text())
    manifest['version'] = version
    manifest_path.write_text(json.dumps(manifest, indent=2) + '\n')
    (dest / 'version.txt').write_text(version + '\n')

    # The flasher used to be served from /esp32-flasher/ (branch-based Pages);
    # keep that address working for links already shared.
    legacy = site / 'esp32-flasher'
    legacy.mkdir()
    for item in ('index.html', 'manifests', 'firmware'):
        src = site / item
        if src.is_dir():
            shutil.copytree(src, legacy / item)
        else:
            shutil.copy2(src, legacy / item)
    print(f'site assembled in {site} with firmware v{version}')


if __name__ == '__main__':
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
