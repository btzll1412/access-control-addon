#!/usr/bin/env python3
"""1:1 printable fit template for the DevKit socket.

Print at 100 % ("actual size", no fit-to-page), check the 50 mm ruler with a
real ruler, then lay the ESP32-S3 N16R8 board face-up on the drawing: every
pin must sit on its circle and the printed labels must match the board's own
pin labels. Geometry is read from the same Espressif footprint the PCB uses.
"""
import os

import pcbnew

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_SVG = os.path.join(HERE, 'build', 'devkit_fit_template.svg')

# Silk names printed on a genuine DevKitC-1 (Espressif user guide, v1.1)
J1 = ['3V3', '3V3', 'RST', '4', '5', '6', '7', '15', '16', '17', '18', '8',
      '3', '46', '9', '10', '11', '12', '13', '14', '5V', 'G']
J3 = ['G', 'TX', 'RX', '1', '2', '42', '41', '40', '39', '38', '37', '36',
      '35', '0', '45', '48', '47', '21', '20', '19', 'G', 'G']
USED = {'4', '5', '6', '7', '15', '16', '17', '18', '8', '9', '10', '11',
        '12', '13', '14', '21', '3V3', '5V', 'G', '1', '2', '47', '48'}


def main():
    fp = pcbnew.FootprintLoad(
        '/home/user/espressif/kicad-libraries/footprints/Espressif.pretty',
        'ESP32-S3-DevKitC')
    fp.SetPosition(pcbnew.VECTOR2I(0, 0))
    pads = {p.GetNumber(): (pcbnew.ToMM(p.GetPosition().x),
                            pcbnew.ToMM(p.GetPosition().y)) for p in fp.Pads()}
    # sanity: pad 1..22 left column top->bottom, 23..44 right column bottom->top
    assert abs(pads['1'][0]) < 0.01 and abs(pads['22'][1] - 53.34) < 0.01
    assert abs(pads['23'][0] - 22.86) < 0.01 and abs(pads['23'][1] - 53.34) < 0.01

    W, H = 120.0, 128.0
    ox, oy = 48.0, 35.0          # where pad 1 lands on the page
    s = []
    s.append(f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}mm" height="{H}mm" '
             f'viewBox="0 0 {W} {H}" font-family="Helvetica,Arial,sans-serif">')
    s.append(f'<rect x="0" y="0" width="{W}" height="{H}" fill="white"/>')
    s.append('<text x="6" y="7" font-size="4" font-weight="bold">'
             'DevKit socket fit template - print at 100% (actual size)</text>')
    s.append('<text x="6" y="13" font-size="2.6">1. Check the 50 mm ruler with a real ruler.</text>')
    s.append('<text x="6" y="17" font-size="2.6">2. Lay your ESP32-S3 N16R8 face-up: antenna at top, USB at bottom.</text>')
    s.append('<text x="6" y="21" font-size="2.6">3. Every pin must sit on a circle, and each label must match your board.</text>')
    # ruler
    rx, ry = 6.0, 120.0
    s.append(f'<line x1="{rx}" y1="{ry}" x2="{rx+50}" y2="{ry}" stroke="black" stroke-width="0.3"/>')
    for i in range(0, 51, 5):
        h = 3 if i % 10 == 0 else 1.6
        s.append(f'<line x1="{rx+i}" y1="{ry}" x2="{rx+i}" y2="{ry-h}" stroke="black" stroke-width="0.25"/>')
        if i % 10 == 0:
            s.append(f'<text x="{rx+i}" y="{ry-3.6}" font-size="2" text-anchor="middle">{i}</text>')
    s.append(f'<text x="{rx+53}" y="{ry}" font-size="2.4">50 mm - must measure exactly 50 mm</text>')
    # board outline hint (courtyard bounding box)
    bb = fp.GetBoundingBox(False, False)
    bl, bt = pcbnew.ToMM(bb.GetLeft()), pcbnew.ToMM(bb.GetTop())
    bw, bh = pcbnew.ToMM(bb.GetWidth()), pcbnew.ToMM(bb.GetHeight())
    s.append(f'<rect x="{ox+bl}" y="{oy+bt}" width="{bw}" height="{bh}" fill="none" '
             f'stroke="#999" stroke-width="0.25" stroke-dasharray="1.5,1"/>')
    s.append(f'<text x="{ox+11.43}" y="{oy+bt+4}" font-size="2.4" text-anchor="middle" fill="#666">'
             'ANTENNA END</text>')
    s.append(f'<text x="{ox+11.43}" y="{oy+bt+bh-1.5}" font-size="2.4" text-anchor="middle" fill="#666">'
             'USB END</text>')
    s.append(f'<text x="{ox+11.43}" y="{oy+27}" font-size="2.2" text-anchor="middle" fill="#666">'
             'row spacing</text>')
    s.append(f'<text x="{ox+11.43}" y="{oy+30}" font-size="2.2" text-anchor="middle" fill="#666">'
             '22.86 mm</text>')
    s.append(f'<line x1="{ox}" y1="{oy+32}" x2="{ox+22.86}" y2="{oy+32}" stroke="#666" stroke-width="0.2"/>')
    # pins
    for k in range(22):
        for col, (names, padnum) in enumerate(((J1, str(k + 1)), (J3, str(44 - k)))):
            px, py = pads[padnum]
            x, y = ox + px, oy + py
            name = names[k]
            used = name in USED
            s.append(f'<circle cx="{x}" cy="{y}" r="0.9" fill="none" stroke="black" stroke-width="0.25"/>')
            s.append(f'<circle cx="{x}" cy="{y}" r="0.15" fill="black"/>')
            anchor, tx = ('end', x - 2.2) if col == 0 else ('start', x + 2.2)
            weight = 'bold' if used else 'normal'
            s.append(f'<text x="{tx}" y="{y+0.8}" font-size="2.1" text-anchor="{anchor}" '
                     f'font-weight="{weight}">{name}</text>')
    s.append(f'<text x="{ox-14}" y="{oy+59}" font-size="2" text-anchor="middle">J1</text>')
    s.append(f'<text x="{ox+22.86+14}" y="{oy+59}" font-size="2" text-anchor="middle">J3</text>')
    s.append(f'<text x="6" y="{H-2}" font-size="2">Bold = pins this project uses. '
             'Geometry from Espressif official KiCad footprint ESP32-S3-DevKitC.</text>')
    s.append('</svg>')
    with open(OUT_SVG, 'w') as f:
        f.write('\n'.join(s))
    print('wrote', OUT_SVG)


if __name__ == '__main__':
    main()
