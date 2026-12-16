#!/usr/bin/env python3
"""Export the JLCPCB production package from the routed board.

Outputs in production/:
  carrier_board_gerbers.zip   Gerbers (copper, mask, silk, paste, outline) + drill
  bom_jlcpcb.csv              Comment, Designator, Footprint, LCSC Part #
  cpl_jlcpcb.csv              Designator, Mid X, Mid Y, Layer, Rotation
  not_assembled.txt           parts that are left out of JLCPCB assembly

Part numbers come from parts.py. Run only after the layout is approved.
"""
import csv
import os
import re
import shutil
import subprocess
import sys
import zipfile

import pcbnew

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from parts import part_for  # noqa: E402

BUILD = os.path.join(HERE, 'build')
PCB = os.path.join(BUILD, 'carrier_board_routed.kicad_pcb')
OUT = os.path.join(HERE, 'production')
GERBER_DIR = os.path.join(OUT, 'gerbers')

LAYERS = 'F.Cu,B.Cu,F.Mask,B.Mask,F.SilkS,B.SilkS,F.Paste,B.Paste,Edge.Cuts'

# JLCPCB's placement machines define 0 degrees differently from KiCad for some
# packages (first matching footprint-name pattern wins). Verify in JLCPCB's
# assembly preview before paying.
ROTATION_FIX = [
    (r'^SOT-223', 180),
    (r'^SOT-23', -90),          # SOT-23 and SOT-23-6
    (r'^LQFP-', 270),
    (r'^SOIC-', 270),
    (r'^CP_EIA-', 180),         # tantalum
    (r'^CP_Elec_', 180),        # aluminium electrolytics
]


def rotation_fix(fpname):
    for pattern, delta in ROTATION_FIX:
        if re.search(pattern, fpname):
            return delta
    return 0


def gerbers():
    if os.path.exists(GERBER_DIR):
        shutil.rmtree(GERBER_DIR)
    os.makedirs(GERBER_DIR)
    subprocess.run(['kicad-cli', 'pcb', 'export', 'gerbers', PCB,
                    '--layers', LAYERS, '--subtract-soldermask', '--no-x2',
                    '-o', GERBER_DIR + '/'], check=True)
    subprocess.run(['kicad-cli', 'pcb', 'export', 'drill', PCB,
                    '--format', 'excellon', '--drill-origin', 'absolute',
                    '--excellon-separate-th',
                    '-o', GERBER_DIR + '/'], check=True)
    zpath = os.path.join(OUT, 'carrier_board_gerbers.zip')
    with zipfile.ZipFile(zpath, 'w', zipfile.ZIP_DEFLATED) as z:
        for f in sorted(os.listdir(GERBER_DIR)):
            z.write(os.path.join(GERBER_DIR, f), f)
    print('wrote', zpath, f'({len(os.listdir(GERBER_DIR))} files)')


def pad_center(fp):
    xs, ys = [], []
    for p in fp.Pads():
        pos = p.GetPosition()
        xs.append(pcbnew.ToMM(pos.x))
        ys.append(pcbnew.ToMM(pos.y))
    return (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2


def bom_cpl():
    board = pcbnew.LoadBoard(PCB)
    groups = {}
    cpl = []
    skipped = []
    missing = []
    for fp in board.GetFootprints():
        ref = fp.GetReference()
        fpname = fp.GetFPID().GetLibItemName().wx_str()
        part = part_for(ref, fp.GetValue(), fpname)
        if part is None:
            skipped.append((ref, fp.GetValue(), fpname))
            continue
        comment, lcsc = part
        if not lcsc:
            missing.append((ref, comment))
        groups.setdefault((comment, fpname, lcsc), []).append(ref)
        x, y = pad_center(fp)
        rot = (fp.GetOrientationDegrees() + rotation_fix(fpname)) % 360
        cpl.append((ref, f'{x:.3f}mm', f'{-y:.3f}mm', 'Top', f'{rot:.0f}'))

    with open(os.path.join(OUT, 'bom_jlcpcb.csv'), 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['Comment', 'Designator', 'Footprint', 'LCSC Part #'])
        for (comment, fpname, lcsc), refs in sorted(groups.items()):
            w.writerow([comment, ','.join(sorted(refs)), fpname, lcsc])
    with open(os.path.join(OUT, 'cpl_jlcpcb.csv'), 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['Designator', 'Mid X', 'Mid Y', 'Layer', 'Rotation'])
        for row in sorted(cpl):
            w.writerow(row)
    with open(os.path.join(OUT, 'not_assembled.txt'), 'w') as f:
        for ref, value, fpname in sorted(skipped):
            f.write(f'{ref}\t{value}\t{fpname}\n')
    print(f'wrote bom_jlcpcb.csv ({len(groups)} lines, {len(cpl)} placements), '
          f'cpl_jlcpcb.csv; not assembled: {len(skipped)}')
    if missing:
        print('!! parts without an LCSC number:', missing)
        sys.exit(1)


if __name__ == '__main__':
    os.makedirs(OUT, exist_ok=True)
    gerbers()
    bom_cpl()
