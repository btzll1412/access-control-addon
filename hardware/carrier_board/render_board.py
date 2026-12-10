#!/usr/bin/env python3
"""Render top/bottom SVG previews of the routed board via kicad-cli."""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BUILD = os.path.join(HERE, 'build')
PCB = os.path.join(BUILD, 'carrier_board_routed.kicad_pcb')


def run(layers, out, mirror=False):
    cmd = ['kicad-cli', 'pcb', 'export', 'svg', PCB,
           '--layers', layers, '--page-size-mode', '2',
           '--exclude-drawing-sheet', '-o', out]
    if mirror:
        cmd.insert(5, '--mirror')
    subprocess.run(cmd, check=True)
    print('rendered', out)


if __name__ == '__main__':
    run('F.Cu,F.SilkS,F.Mask,Edge.Cuts', os.path.join(BUILD, 'board_top.svg'))
    run('B.Cu,B.SilkS,Edge.Cuts', os.path.join(BUILD, 'board_bottom.svg'),
        mirror=True)
