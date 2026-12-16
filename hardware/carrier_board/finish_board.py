#!/usr/bin/env python3
"""Import autorouted SES (own parser - KiCad 7 python lacks standalone import),
pour GND planes, fill, run DRC, save final board."""
import os
import re
import sys

import pcbnew

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netlist import BOARD_W, BOARD_H

HERE = os.path.dirname(os.path.abspath(__file__))
BUILD = os.path.join(HERE, 'build')
PCB = os.path.join(BUILD, 'carrier_board.kicad_pcb')
SES = os.path.join(BUILD, 'carrier_board.ses')
OUT = os.path.join(BUILD, 'carrier_board_routed.kicad_pcb')
DRC = os.path.join(BUILD, 'drc_report.txt')


def mm(v):
    return pcbnew.FromMM(v)


def tokenize(text):
    return re.findall(r'\(|\)|"[^"]*"|[^\s()]+', text)


def parse(tokens, i=0):
    """Parse s-expression tokens into nested lists."""
    assert tokens[i] == '('
    out = []
    i += 1
    while tokens[i] != ')':
        if tokens[i] == '(':
            node, i = parse(tokens, i)
            out.append(node)
        else:
            out.append(tokens[i].strip('"'))
            i += 1
    return out, i + 1


def import_ses(board):
    text = open(SES).read()
    tokens = tokenize(text)
    tree, _ = parse(tokens)

    # find routes section resolution
    def find_all(node, name):
        res = []
        if isinstance(node, list) and node and node[0] == name:
            res.append(node)
        if isinstance(node, list):
            for ch in node:
                res.extend(find_all(ch, name))
        return res

    res_nodes = find_all(tree, 'resolution')
    unit_per_um = float(res_nodes[-1][2]) if res_nodes else 10.0
    scale = 1000.0 * unit_per_um      # units per mm

    def to_iu(v):
        return int(round(mm(float(v) / scale)))

    layer_map = {'F.Cu': pcbnew.F_Cu, 'B.Cu': pcbnew.B_Cu}
    nets = {}
    ntracks = nvias = 0
    for netnode in find_all(find_all(tree, 'routes')[0], 'net'):
        netname = netnode[1]
        ni = board.FindNet(netname)
        if ni is None:
            print('  !! unknown net in SES:', netname)
            continue
        for item in netnode[2:]:
            if not isinstance(item, list):
                continue
            if item[0] == 'wire':
                path = next(ch for ch in item[1:] if isinstance(ch, list)
                            and ch[0] == 'path')
                layer = layer_map[path[1]]
                width = int(round(mm(float(path[2]) / scale)))
                coords = [float(c) for c in path[3:]]
                pts = [(to_iu(coords[k]), -to_iu(coords[k + 1]) * 1)
                       for k in range(0, len(coords), 2)]
                # note: SES y is negated kicad y
                pts = [(x, -y) for (x, y) in
                       [(to_iu(coords[k]), to_iu(coords[k + 1]))
                        for k in range(0, len(coords), 2)]]
                for a, b in zip(pts, pts[1:]):
                    t = pcbnew.PCB_TRACK(board)
                    t.SetStart(pcbnew.VECTOR2I(a[0], a[1]))
                    t.SetEnd(pcbnew.VECTOR2I(b[0], b[1]))
                    t.SetLayer(layer)
                    t.SetWidth(width)
                    t.SetNet(ni)
                    board.Add(t)
                    ntracks += 1
            elif item[0] == 'via':
                name = item[1]
                m = re.search(r'_(\d+):(\d+)_um', name)
                size, drill = (int(m.group(1)), int(m.group(2))) if m \
                    else (600, 300)
                v = pcbnew.PCB_VIA(board)
                v.SetPosition(pcbnew.VECTOR2I(to_iu(item[2]),
                                              -to_iu(item[3])))
                v.SetWidth(int(mm(size / 1000.0)))
                v.SetDrill(int(mm(drill / 1000.0)))
                v.SetLayerPair(pcbnew.F_Cu, pcbnew.B_Cu)
                v.SetNet(ni)
                board.Add(v)
                nvias += 1
    print(f'imported {ntracks} track segments, {nvias} vias')



def add_manual_routes(board):
    """Tracks from manual_routes.py for links the autorouter left open."""
    from manual_routes import MANUAL
    layers = {'F.Cu': pcbnew.F_Cu, 'B.Cu': pcbnew.B_Cu}
    for netname, polylines in MANUAL:
        net = board.FindNet(netname)
        assert net, f'manual route: unknown net {netname}'
        prev_layer = None
        for layer, pts in polylines:
            if prev_layer is not None and prev_layer != layer:
                v = pcbnew.PCB_VIA(board)
                v.SetPosition(pcbnew.VECTOR2I(int(mm(pts[0][0])), int(mm(pts[0][1]))))
                v.SetWidth(int(mm(0.6)))
                v.SetDrill(int(mm(0.3)))
                v.SetLayerPair(pcbnew.F_Cu, pcbnew.B_Cu)
                v.SetNet(net)
                board.Add(v)
            for a, b in zip(pts, pts[1:]):
                t = pcbnew.PCB_TRACK(board)
                t.SetStart(pcbnew.VECTOR2I(int(mm(a[0])), int(mm(a[1]))))
                t.SetEnd(pcbnew.VECTOR2I(int(mm(b[0])), int(mm(b[1]))))
                t.SetLayer(layers[layer])
                t.SetWidth(int(mm(0.25)))
                t.SetNet(net)
                board.Add(t)
            prev_layer = layer
    print(f'manual routes: {len(MANUAL)} net(s)')


def main():
    board = pcbnew.LoadBoard(PCB)
    # match the routing rules (patch_dsn.py): 0.25 mm tracks, 0.15 mm clearance
    nc = board.GetDesignSettings().m_NetSettings.m_DefaultNetClass
    nc.SetClearance(int(mm(0.15)))
    nc.SetTrackWidth(int(mm(0.25)))
    import_ses(board)
    add_manual_routes(board)

    gnd = board.FindNet('GND')
    assert gnd, 'GND net missing'
    for layer in (pcbnew.F_Cu, pcbnew.B_Cu):
        z = pcbnew.ZONE(board)
        z.SetLayer(layer)
        z.SetNetCode(gnd.GetNetCode())
        z.SetLocalClearance(mm(0.3))
        z.SetMinThickness(mm(0.25))
        z.SetThermalReliefGap(mm(0.4))
        z.SetThermalReliefSpokeWidth(mm(0.5))
        z.SetPadConnection(pcbnew.ZONE_CONNECTION_THERMAL)
        ol = z.Outline()
        ol.NewOutline()
        for px, py in [(0.5, 0.5), (BOARD_W - 0.5, 0.5), (BOARD_W - 0.5, BOARD_H - 0.5), (0.5, BOARD_H - 0.5)]:
            ol.Append(int(mm(px)), int(mm(py)))
        board.Add(z)

    filler = pcbnew.ZONE_FILLER(board)
    filler.Fill(board.Zones())

    pcbnew.SaveBoard(OUT, board)
    print('saved', OUT)

    pcbnew.WriteDRCReport(board, DRC, pcbnew.EDA_UNITS_MILLIMETRES, True)
    txt = open(DRC).read()
    for m in re.finditer(r'\*\* (Found \d+[^*]*?) \*\*', txt):
        print(m.group(1).strip())


if __name__ == '__main__':
    main()
