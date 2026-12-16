"""Hand-placed tracks for connections the autorouter could not complete.

Applied by finish_board.py after the autorouted session is imported and before
the ground pours are filled. Each entry: net name, then a list of
(layer, [(x, y), ...]) polylines in board mm; consecutive polylines on
different layers are joined by a via at their shared point.
"""

MANUAL = [
    # Door 1 reader BEEP: terminal pad -> along the bottom layer -> via -> series resistor
    # (bottom layer clears relay K1 pins by ~1.5 mm; via sits left of the 1.5 mm
    #  LK1_NC lock trace; top layer threads between GND and R1LED_G with 0.66 mm)
    ('R1BEEP_C', [
        ('B.Cu', [(4.6, 90.4), (8.4, 94.16), (28.6, 94.16)]),
        ('F.Cu', [(28.6, 94.16), (36.5, 94.16), (37.74, 95.4), (40.33, 95.4), (40.33, 94.1)]),
    ]),
]
