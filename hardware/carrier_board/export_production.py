#!/usr/bin/env python3
"""Export JLCPCB production files from the routed board:
  - gerbers/  (copper, mask, silk, paste, edge) + drill files -> zip
  - bom.csv   (JLCPCB assembly format: Comment, Designator, Footprint, LCSC)
  - cpl.csv   (pick-and-place: Designator, Mid X, Mid Y, Layer, Rotation)
Run only after the layout has been approved.
"""
import csv
import os
import subprocess
import zipfile

import pcbnew

HERE = os.path.dirname(os.path.abspath(__file__))
BUILD = os.path.join(HERE, 'build')
PCB = os.path.join(BUILD, 'carrier_board_routed.kicad_pcb')
GERBER_DIR = os.path.join(BUILD, 'gerbers')

LAYERS = 'F.Cu,B.Cu,F.Mask,B.Mask,F.SilkS,B.SilkS,F.Paste,B.Paste,Edge.Cuts'

# LCSC part numbers per (footprint-key reference prefix, value)
LCSC = {}


def gerbers():
    os.makedirs(GERBER_DIR, exist_ok=True)
    subprocess.run(['kicad-cli', 'pcb', 'export', 'gerbers', PCB,
                    '--layers', LAYERS, '--subtract-soldermask',
                    '-o', GERBER_DIR + '/'], check=True)
    subprocess.run(['kicad-cli', 'pcb', 'export', 'drill', PCB,
                    '--format', 'excellon', '--drill-origin', 'absolute',
                    '--excellon-separate-th', '--generate-map',
                    '--map-format', 'gerberx2',
                    '-o', GERBER_DIR + '/'], check=True)
    zpath = os.path.join(BUILD, 'carrier_board_gerbers.zip')
    with zipfile.ZipFile(zpath, 'w', zipfile.ZIP_DEFLATED) as z:
        for f in sorted(os.listdir(GERBER_DIR)):
            z.write(os.path.join(GERBER_DIR, f), f)
    print('wrote', zpath)


def bom_cpl():
    board = pcbnew.LoadBoard(PCB)
    groups = {}
    rows = []
    for fp in board.GetFootprints():
        ref = fp.GetReference()
        if ref.startswith('H') and ref[1:].isdigit():
            continue  # mounting holes
        val = fp.GetValue()
        fpid = fp.GetFPID().GetLibItemName().wx_str()
        pos = fp.GetPosition()
        rows.append((ref, val, fpid,
                     round(pcbnew.ToMM(pos.x), 3),
                     -round(pcbnew.ToMM(pos.y), 3),  # KiCad y-down -> JLC y-up
                     'Top',
                     round(fp.GetOrientationDegrees(), 1)))
        groups.setdefault((val, fpid), []).append(ref)

    with open(os.path.join(BUILD, 'bom.csv'), 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['Comment', 'Designator', 'Footprint', 'LCSC Part #'])
        for (val, fpid), refs in sorted(groups.items()):
            w.writerow([val, ','.join(sorted(refs)), fpid,
                        LCSC.get((refs[0][:1], val), '')])
    with open(os.path.join(BUILD, 'cpl.csv'), 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['Designator', 'Mid X', 'Mid Y', 'Layer', 'Rotation'])
        for r in sorted(rows):
            w.writerow([r[0], f'{r[3]}mm', f'{r[4]}mm', r[5], r[6]])
    print('wrote bom.csv / cpl.csv')


if __name__ == '__main__':
    gerbers()
    bom_cpl()
