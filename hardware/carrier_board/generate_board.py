#!/usr/bin/env python3
"""Build the carrier board .kicad_pcb from netlist.py (KiCad 7 pcbnew API).

Steps: create board -> nets -> footprints+pads -> edge/holes/silk ->
courtyard-overlap report -> save -> export Specctra DSN for autorouting.
"""
import os
import sys

import pcbnew

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netlist import BOARD_H, BOARD_W, COMPONENTS, FP, SILK, ANTENNA_KEEPOUT

HERE = os.path.dirname(os.path.abspath(__file__))
BUILD = os.path.join(HERE, 'build')
PCB = os.path.join(BUILD, 'carrier_board.kicad_pcb')
DSN = os.path.join(BUILD, 'carrier_board.dsn')


def mm(v):
    return pcbnew.FromMM(v)


def V(x, y):
    return pcbnew.VECTOR2I(int(mm(x)), int(mm(y)))


def main():
    os.makedirs(BUILD, exist_ok=True)
    if os.path.exists(PCB):
        os.remove(PCB)
    board = pcbnew.NewBoard(PCB)

    # ---- design settings
    ds = board.GetDesignSettings()
    ds.m_TrackMinWidth = int(mm(0.2))
    ds.m_ViasMinSize = int(mm(0.5))
    ds.m_MinThroughDrill = int(mm(0.3))
    ds.m_HoleToHoleMin = int(mm(0.25))
    ds.m_CopperEdgeClearance = int(mm(0.4))

    # ---- nets (+ connectivity sanity: every net must join >= 2 pins)
    netnames = set()
    usage = {}
    for ref, _, _, _, _, _, pads in COMPONENTS:
        for p, n in pads.items():
            if n:
                netnames.add(n)
                usage.setdefault(n, []).append(f'{ref}.{p}')
    single = {n: u for n, u in usage.items() if len(u) < 2}
    if single:
        print('=== NETS WITH ONLY ONE PIN (unconnected signal!) ===')
        for n, u in sorted(single.items()):
            print(f'  {n}: {u}')
        sys.exit('aborting: dangling nets')
    print(f'netlist: {len(netnames)} nets, all connect 2+ pins')
    nets = {}
    for name in sorted(netnames):
        ni = pcbnew.NETINFO_ITEM(board, name)
        board.Add(ni)
        nets[name] = ni

    # ---- footprints
    fail = False
    for ref, key, value, x, y, rot, pads in COMPONENTS:
        base, lib, fpname = FP[key]
        fp = pcbnew.FootprintLoad(os.path.join(base, lib + '.pretty'), fpname)
        if fp is None:
            print(f'!! footprint missing for {ref}: {lib}:{fpname}')
            fail = True
            continue
        fp.SetReference(ref)
        fp.SetValue(value)
        fp.SetPosition(V(x, y))
        fp.SetOrientationDegrees(rot)
        board.Add(fp)
        padmap = {}
        for pad in fp.Pads():
            padmap.setdefault(pad.GetNumber(), []).append(pad)
        for num, netname in pads.items():
            if not netname:
                continue
            if num not in padmap:
                print(f'!! {ref}: no pad "{num}" on {fpname}')
                fail = True
                continue
            for pad in padmap[num]:
                pad.SetNet(nets[netname])
        # shrink ref text a bit
        fp.Reference().SetTextSize(pcbnew.VECTOR2I(int(mm(0.7)), int(mm(0.7))))
        fp.Reference().SetTextThickness(int(mm(0.11)))
        fp.Value().SetVisible(False)
        if ref.startswith('J') or (ref.startswith('H') and ref[1:].isdigit()):
            fp.Reference().SetVisible(False)   # terminal labels speak for themselves
    if fail:
        sys.exit('aborting: netlist/footprint errors')

    # ---- board outline
    pts = [(0, 0), (BOARD_W, 0), (BOARD_W, BOARD_H), (0, BOARD_H)]
    for i in range(4):
        seg = pcbnew.PCB_SHAPE(board)
        seg.SetShape(pcbnew.SHAPE_T_SEGMENT)
        seg.SetStart(V(*pts[i]))
        seg.SetEnd(V(*pts[(i + 1) % 4]))
        seg.SetLayer(pcbnew.Edge_Cuts)
        seg.SetWidth(int(mm(0.1)))
        board.Add(seg)

    # ---- silkscreen labels
    just = {'left': pcbnew.GR_TEXT_H_ALIGN_LEFT,
            'right': pcbnew.GR_TEXT_H_ALIGN_RIGHT,
            'center': pcbnew.GR_TEXT_H_ALIGN_CENTER}
    for text, x, y, size, justify in SILK:
        t = pcbnew.PCB_TEXT(board)
        t.SetText(text)
        t.SetPosition(V(x, y))
        t.SetLayer(pcbnew.F_SilkS)
        t.SetTextSize(pcbnew.VECTOR2I(int(mm(size)), int(mm(size))))
        t.SetTextThickness(int(mm(max(0.15, size * 0.16))))
        t.SetHorizJustify(just[justify])
        board.Add(t)

    # ---- antenna keep-out (no copper/tracks/vias under WROOM antenna)
    x1, y1, x2, y2 = ANTENNA_KEEPOUT
    ko = pcbnew.ZONE(board)
    ko.SetIsRuleArea(True)
    ko.SetDoNotAllowCopperPour(True)
    ko.SetDoNotAllowTracks(True)
    ko.SetDoNotAllowVias(True)
    ko.SetDoNotAllowPads(False)
    ko.SetDoNotAllowFootprints(False)
    ls = pcbnew.LSET()
    ls.AddLayer(pcbnew.F_Cu)
    ls.AddLayer(pcbnew.B_Cu)
    ko.SetLayerSet(ls)
    ol = ko.Outline()
    ol.NewOutline()
    for px, py in [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]:
        ol.Append(int(mm(px)), int(mm(py)))
    board.Add(ko)

    # ---- courtyard overlap report (bounding boxes, silk/text excluded)
    boxes = []
    for fp in board.GetFootprints():
        bb = fp.GetBoundingBox(False, False)  # no text, no invisible
        boxes.append((fp.GetReference(),
                      pcbnew.ToMM(bb.GetLeft()), pcbnew.ToMM(bb.GetTop()),
                      pcbnew.ToMM(bb.GetRight()), pcbnew.ToMM(bb.GetBottom())))
    overlaps = []
    for i in range(len(boxes)):
        r1, l1, t1, rt1, b1 = boxes[i]
        if l1 < 0 or t1 < 0 or rt1 > BOARD_W or b1 > BOARD_H:
            overlaps.append(f'{r1} off board: {l1:.1f},{t1:.1f}..{rt1:.1f},{b1:.1f}')
        for j in range(i + 1, len(boxes)):
            r2, l2, t2, rt2, b2 = boxes[j]
            ox = min(rt1, rt2) - max(l1, l2)
            oy = min(b1, b2) - max(t1, t2)
            if ox > 0.1 and oy > 0.1:
                overlaps.append(f'{r1} x {r2}: overlap {ox:.1f}x{oy:.1f}mm '
                                f'at ({max(l1,l2):.0f},{max(t1,t2):.0f})')
    if overlaps:
        print('=== PLACEMENT OVERLAPS ===')
        for o in overlaps:
            print(' ', o)
    else:
        print('placement: no bbox overlaps')

    pcbnew.SaveBoard(PCB, board)
    print('saved', PCB)

    ok = pcbnew.ExportSpecctraDSN(board, DSN)
    print('DSN export:', ok, DSN)


if __name__ == '__main__':
    main()
