"""Netlist + component placement for the Access Control Carrier Board rev C.

This file IS the schematic: every component, its footprint, its position on
the board, and the net attached to every pin. generate_board.py turns it into
a KiCad .kicad_pcb.

Board: 172 x 132 mm, 2 layer. Origin = top-left corner, X right, Y down (KiCad).

Layout ("universal" - each side of the board is one complete door):
  - LEFT edge   = Door 1: reader, lock, REX, door contact terminals, with all
                  of that door's circuits directly behind them
  - RIGHT edge  = Door 2: identical, terminals in the SAME top-to-bottom order
  - TOP edge    = 12V in, fire loop in, fire relay dry-contact out, 5V supply
  - CENTER      = ESP32-S3-DevKitC-1 in two 1x22 female header sockets
                  (plug-in, removable - the DevKit is never soldered)
  - BOTTOM edge = DevKit USB ports face here (laptop access when mounted)

Screw terminal orientation (bornier footprint, verified with pcbnew):
  rot 0 opens +y, rot 90 opens +x, rot 180 opens -y, rot 270 opens -x.
  Pads: rot 270 run +y from pad1, rot 90 run -y, rot 180 run -x.

Firmware pin map (AccessControleESP32N16R8.ino v3.3.4, verified):
  GPIO4/5=D1 D0/D1, GPIO6/7=D2 D0/D1, GPIO15/16=relays, GPIO17/18=REX,
  GPIO8=beeper, GPIO9/10=rdr1 LED/beep, GPIO11/12=rdr2 LED/beep,
  GPIO13/14=door contacts (new), GPIO21=fire sense (new), 1/2/47/48 spare.

DevKitC-1 pad numbering (Espressif official footprint, verified):
  pads 1-22 = J1: 3V3,3V3,RST,4,5,6,7,15,16,17,18,8,3,46,9,10,11,12,13,14,5V,G
  pads 23-44 = J3 bottom-up: G,G,19,20,21,47,48,45,0,35,36,37,38,39,40,41,42,2,1,RX,TX,G
  At rot 0: pad 1 (3V3, antenna end) top-left, pad 22 (GND, USB end) bottom.

Relay SRD/T73 pads (KiCad official footprint, verified from symbol drawing):
  pad1=COM, pad2/pad5=coil, pad3=NO, pad4=NC
H11L1 (DIP-6): 1=anode, 2=cathode, 3=NC, 4=out(OC), 5=GND, 6=Vcc
PC817/LTV-817 (DIP-4): 1=anode, 2=cathode, 3=emitter, 4=collector
LM2596 (TO-263-5): 1=VIN, 2=OUT, 3=GND(tab), 4=FB, 5=ON/OFF
KiCad D_SMA / D_SOD-123: pad1 = cathode, pad2 = anode
SOT-23 (S8050): pad1 = base, pad2 = emitter, pad3 = collector

Fire logic: loop closed (normal) -> FIREB = 12 V -> K4 energized, PNP Q_F off.
  Loop open / alarm / cut wire -> FIREB drops -> Q_F on -> FIRE_DRV = 12 V,
  which drives BOTH door relays ON through diodes (independent of the ESP32):
  NC-wired fail-safe locks lose power, NO-wired fail-secure strikes get power,
  so every lock type releases. K4 dry contact changes over (COM-NC closes on
  alarm), GPIO21 sees the loop open and the firmware logs the event.

Lock outputs (per door): 4 screws COM | NO | NC | GND, max 30 V DC / 24 V AC.
  WET jumpers ON  (J_WD 1-2 and 3-4): COM = board 12 V, flyback diodes to GND.
  DRY jumpers OFF: COM isolated, flyback diodes disconnected; bidirectional
  TVS across COM-NO / COM-NC protects the contacts for AC or DC.
"""

STD = '/usr/share/kicad/footprints'
ESP = '/home/user/espressif/kicad-libraries/footprints'

BOARD_W = 172.0
BOARD_H = 132.0

FP = {
    'T2':  (STD, 'TerminalBlock', 'TerminalBlock_bornier-2_P5.08mm'),
    'T3':  (STD, 'TerminalBlock', 'TerminalBlock_bornier-3_P5.08mm'),
    'T4':  (STD, 'TerminalBlock', 'TerminalBlock_bornier-4_P5.08mm'),
    'T6':  (STD, 'TerminalBlock', 'TerminalBlock_bornier-6_P5.08mm'),
    'HDR2x2': (STD, 'Connector_PinHeader_2.54mm', 'PinHeader_2x02_P2.54mm_Vertical'),
    'SOT23P': (STD, 'Package_TO_SOT_SMD', 'SOT-23'),
    'RLY': (STD, 'Relay_THT', 'Relay_SPDT_SANYOU_SRD_Series_Form_C'),
    'DIP6': (STD, 'Package_DIP', 'DIP-6_W7.62mm'),
    'DIP4': (STD, 'Package_DIP', 'DIP-4_W7.62mm'),
    'SOT23': (STD, 'Package_TO_SOT_SMD', 'SOT-23'),
    'TO263': (STD, 'Package_TO_SOT_SMD', 'TO-263-5_TabPin3'),
    'SOD123': (STD, 'Diode_SMD', 'D_SOD-123'),
    'SMA': (STD, 'Diode_SMD', 'D_SMA'),
    'SMB': (STD, 'Diode_SMD', 'D_SMB'),
    'R603': (STD, 'Resistor_SMD', 'R_0603_1608Metric'),
    'R805': (STD, 'Resistor_SMD', 'R_0805_2012Metric'),
    'C603': (STD, 'Capacitor_SMD', 'C_0603_1608Metric'),
    'LED603': (STD, 'LED_SMD', 'LED_0603_1608Metric'),
    'CP10': (STD, 'Capacitor_SMD', 'CP_Elec_10x10.5'),
    'CP8':  (STD, 'Capacitor_SMD', 'CP_Elec_8x10.5'),
    'L12':  (STD, 'Inductor_SMD', 'L_12x12mm_H8mm'),
    'F1812': (STD, 'Fuse', 'Fuse_1812_4532Metric'),
    'HDR3': (STD, 'Connector_PinHeader_2.54mm', 'PinHeader_1x03_P2.54mm_Vertical'),
    'HDR6': (STD, 'Connector_PinHeader_2.54mm', 'PinHeader_1x06_P2.54mm_Vertical'),
    'BUZZ': (STD, 'Buzzer_Beeper', 'Buzzer_12x9.5RM7.6'),
    'HOLE': (STD, 'MountingHole', 'MountingHole_3.2mm_M3_Pad_Via'),
    'DEVKIT': (ESP, 'Espressif', 'ESP32-S3-DevKitC'),
}

COMPONENTS = []  # (ref, fp_key, value, x, y, rot, {pad: net})
SILK = []        # (text, x, y, size_mm, justify)


def add(ref, fp, value, x, y, rot, pads):
    for c in COMPONENTS:
        if c[0] == ref:
            raise ValueError(f'duplicate ref {ref}')
    COMPONENTS.append((ref, fp, value, float(x), float(y), rot % 360, pads))


LABEL = 1.1   # terminal label text height (mm) - readable after fabrication


def silk(text, x, y, size=LABEL, justify='center'):
    SILK.append((text, float(x), float(y), size, justify))


PITCH = 5.08
TERM_FP = {2: 'T2', 3: 'T3', 4: 'T4', 6: 'T6'}


def edge_terminal(ref, value, side, first, nets):
    """Screw terminal on a board edge, opening facing out.

    side  'L' / 'R': 'first' = y of the TOP pad; nets listed top-to-bottom.
    side  'T':       'first' = x of the LEFT pad; nets listed left-to-right.
    The same nets list always reads the same way for the installer.
    """
    n = len(nets)
    fp = TERM_FP[n]
    if side == 'L':        # rot 270: opens -x, pads run +y from pad1
        pads = {str(k + 1): nets[k] for k in range(n)}
        add(ref, fp, value, 4.6, first, 270, pads)
    elif side == 'R':      # rot 90: opens +x, pads run -y from pad1
        pads = {str(k + 1): nets[n - 1 - k] for k in range(n)}
        add(ref, fp, value, BOARD_W - 4.6, first + (n - 1) * PITCH, 90, pads)
    elif side == 'T':      # rot 180: opens -y, pads run -x from pad1
        pads = {str(k + 1): nets[n - 1 - k] for k in range(n)}
        add(ref, fp, value, first + (n - 1) * PITCH, 4.6, 180, pads)
    else:
        raise ValueError(side)


# ===================================================== TOP: power entrance
edge_terminal('J1', '12V DC IN', 'T', 15.0, ['VIN', 'GND'])
silk('+12V', 15.0, 10.6)
silk('GND', 20.08, 10.6)
silk('12V DC IN', 17.5, 12.4, 0.9)
add('F1', 'F1812', 'PTC 3A', 28.0, 4.0, 0, {'1': 'VIN', '2': '+12VF'})
add('D5', 'SMA', 'SS34', 37.0, 4.0, 0, {'2': '+12VF', '1': '+12VP'})
add('TVS0', 'SMB', 'SMBJ18A', 28.0, 10.5, 0, {'1': '+12VF', '2': 'GND'})
add('LED1', 'LED603', 'grn 12V', 37.0, 9.5, 0, {'2': '+12VP', '1': 'LED1K'})
add('R1', 'R603', '4.7k', 41.0, 9.5, 0, {'1': 'LED1K', '2': 'GND'})
add('C1', 'CP10', '1000uF/25V', 20.0, 19.5, 0, {'1': '+12VP', '2': 'GND'})

# ================================================================ TOP: 5 V buck
add('U1', 'TO263', 'LM2596S-5.0', 56.0, 8.0, 0,
    {'1': '+12VP', '2': 'SW', '3': 'GND', '4': '+5V', '5': 'GND'})
add('C2', 'CP8', '100uF/25V', 34.0, 20.0, 0, {'1': '+12VP', '2': 'GND'})
add('C4', 'C603', '100nF', 46.0, 17.0, 0, {'1': '+12VP', '2': 'GND'})
add('D2', 'SMA', 'SS34', 55.0, 19.0, 0, {'1': 'SW', '2': 'GND'})
add('L1', 'L12', '33uH 3A', 71.0, 9.0, 0, {'1': 'SW', '2': '+5V'})
add('C3', 'CP8', '220uF/10V', 86.0, 8.0, 0, {'1': '+5V', '2': 'GND'})
add('C5', 'C603', '100nF', 82.0, 17.5, 0, {'1': '+5V', '2': 'GND'})
add('LED2', 'LED603', 'grn 5V', 87.0, 17.5, 0, {'2': '+5V', '1': 'LED2K'})
add('R2', 'R603', '1k', 91.5, 17.5, 0, {'1': 'LED2K', '2': 'GND'})

# ================================================================ TOP: buzzer
add('BZ1', 'BUZZ', 'Active 5V', 98.0, 8.0, 0, {'1': '+5V', '2': 'BZ_C'})
add('D4', 'SOD123', '1N4148W', 99.0, 20.0, 90, {'1': '+5V', '2': 'BZ_C'})
add('R_Q7B', 'R603', '1k', 102.5, 20.0, 90, {'1': 'BZ_G', '2': 'Q7_B'})
add('R_Q7P', 'R603', '10k', 105.5, 20.0, 90, {'1': 'Q7_B', '2': 'GND'})
add('Q7', 'SOT23', 'S8050', 103.0, 25.5, 0, {'1': 'Q7_B', '2': 'GND', '3': 'BZ_C'})

# ======================================================== TOP: fire in / out
edge_terminal('J2', 'FIRE LOOP', 'T', 112.92, ['FIRE_12V', 'FIREB'])
add('F_FL', 'F1812', 'PTC 0.2A', 114.0, 21.0, 90, {'1': '+12VP', '2': 'FIRE_12V'})
silk('LOOP', 112.92, 10.6)
silk('LOOP', 118.0, 10.6)
silk('FIRE IN (N.C.)', 115.5, 12.4, 0.9)
silk('NO PANEL: FIT LINK', 115.5, 14.0, 0.9)
edge_terminal('J5', 'FIRE OUT', 'T', 129.84, ['FOUT_COM', 'FOUT_NO', 'FOUT_NC'])
silk('COM', 129.84, 10.6)
silk('NO', 134.92, 10.6)
silk('NC', 140.0, 10.6)
silk('FIRE OUT (dry)', 134.92, 12.4, 0.9)
add('K4', 'RLY', 'SRD-12VDC-SL-C', 131.0, 23.5, 0,
    {'1': 'FOUT_COM', '2': 'FIREB', '5': 'GND', '3': 'FOUT_NO', '4': 'FOUT_NC'})
add('TVS_FA', 'SMB', 'SMBJ40CA', 116.0, 27.0, 0, {'1': 'FOUT_COM', '2': 'FOUT_NO'})
add('TVS_FB', 'SMB', 'SMBJ40CA', 116.0, 32.0, 0, {'1': 'FOUT_COM', '2': 'FOUT_NC'})
add('TVS9', 'SMA', 'SMAJ15A', 122.0, 18.5, 90, {'1': 'FIREB', '2': 'GND'})
add('D3', 'SOD123', '1N4148W', 126.0, 18.5, 90, {'1': 'FIREB', '2': 'GND'})
add('LED3', 'LED603', 'grn FIRE OK', 124.0, 26.5, 0, {'2': 'FIREB', '1': 'LED3K'})
add('R4', 'R603', '4.7k', 124.0, 29.0, 0, {'1': 'LED3K', '2': 'GND'})
# fire sense for the ESP32 (GPIO21 HIGH = alarm)
add('R3', 'R805', '2.2k', 64.0, 30.0, 0, {'1': 'FIREB', '2': 'FIRE_A'})
add('U11', 'DIP4', 'LTV-817', 68.0, 29.0, 0,
    {'1': 'FIRE_A', '2': 'GND', '3': 'GND', '4': 'FIRE_O'})
add('R5', 'R603', '10k', 64.0, 33.5, 0, {'1': '+3V3', '2': 'FIRE_O'})
# hardware fire release: PNP turns on when FIREB drops, drives both door relays
add('Q_F', 'SOT23P', 'S8550', 80.0, 31.0, 0,
    {'1': 'QF_B', '2': '+12VP', '3': 'FIRE_DRV'})
add('R_FB', 'R603', '10k', 80.0, 35.5, 0, {'1': 'FIREB', '2': 'QF_B'})
add('R_FE', 'R603', '47k', 80.0, 27.0, 0, {'1': 'QF_B', '2': '+12VP'})
add('LED_F', 'LED603', 'red FIRE ALARM', 86.0, 29.0, 0, {'2': 'FIRE_DRV', '1': 'LED_FK'})
add('R_FL', 'R603', '4.7k', 86.0, 32.0, 0, {'1': 'LED_FK', '2': 'GND'})
silk('FIRE ALARM', 86.0, 26.6, 0.8)

# ============================================================= spare header
add('J_SP', 'HDR6', 'SPARE', 62.0, 49.0, 90,
    {'1': '+3V3', '2': 'GND', '3': 'SP1', '4': 'SP2', '5': 'SP47', '6': 'SP48'})
silk('3V3 GND IO1 IO2 IO47 IO48', 68.5, 52.8, 0.8)

# ============================================================== DevKit socket
DEVKIT_PINS = {
    '1': '+3V3', '2': '+3V3', '3': '',
    '4': 'W_D1D0', '5': 'W_D1D1', '6': 'W_D2D0', '7': 'W_D2D1',
    '8': 'RLY1_G', '9': 'RLY2_G', '10': 'REX1_O', '11': 'REX2_O',
    '12': 'BZ_G', '13': '', '14': '',
    '15': 'R1LED_G', '16': 'R1BEEP_G', '17': 'R2LED_G', '18': 'R2BEEP_G',
    '19': 'DR1_O', '20': 'DR2_O', '21': '+5V', '22': 'GND',
    '23': 'GND', '24': 'GND', '25': '', '26': '', '27': 'FIRE_O',
    '28': 'SP47', '29': 'SP48', '30': '', '31': '',
    '32': '', '33': '', '34': '', '35': '', '36': '', '37': '',
    '38': '', '39': '', '40': 'SP2', '41': 'SP1', '42': '', '43': '',
    '44': 'GND',
}
DEVKIT_X = BOARD_W / 2 - 22.86 / 2           # pad 1 column
DEVKIT_Y = BOARD_H - 0.5 - 62.86              # so the USB end meets the bottom edge
add('U2', 'DEVKIT', 'ESP32-S3-DevKitC-1 N16R8 (2x 1x22 sockets)',
    DEVKIT_X, DEVKIT_Y, 0, DEVKIT_PINS)
silk('USB PORTS THIS END', BOARD_W / 2, BOARD_H - 3.0, 1.0)
silk('ESP32-S3 DevKitC-1 N16R8 - ANTENNA THIS END', BOARD_W / 2, DEVKIT_Y - 9.2, 0.9)

# Antenna keep-out between the header rows at the antenna end.
ANTENNA_KEEPOUT = (DEVKIT_X + 2.0, DEVKIT_Y - 8.0,
                   DEVKIT_X + 22.86 - 2.0, DEVKIT_Y + 6.5)

# ======================================================= DOOR (one per side)
# Terminal pad rows (y of top pad), same on both sides.
Y_READER, Y_LOCK, Y_REX, Y_DOOR = 40.0, 73.5, 96.74, 109.82
# Circuit rows
ROW_W = (41.0, 52.0)       # Wiegand D0, D1
ROW_DRV = 64.5             # reader LED / BEEP drivers
ROW_RLY = 78.0             # lock relay centre
ROW_FLY = 89.5             # lock flyback diodes
ROW_REX, ROW_DOOR = 97.5, 110.0


def door(d):
    """Build one complete door on the left (d=1) or right (d=2) edge."""
    left = (d == 1)
    side = 'L' if left else 'R'
    sx = 1.0 if left else -1.0
    xe = 17.0 if left else BOARD_W - 17.0   # first part column (leaves a label column)

    def X(off):
        return xe + sx * off

    r0 = 0 if left else 180   # 2-pin parts: true mirror on the right side

    # DIP parts: left uses rot 270 (body spans down, toward -x of ref);
    # right uses rot 90 shifted down one row-spacing so the body occupies the
    # same y range, mirrored in x.
    def dip(ref, fp, value, off, row, pads):
        if left:
            add(ref, fp, value, X(off), row + 1.2, 270, pads)
        else:
            add(ref, fp, value, X(off), row + 1.2 + 7.62, 90, pads)

    D = f'D{d}'
    # ---------------- terminals
    edge_terminal(f'J_RDR{d}', f'READER {d}', side, Y_READER,
                  [f'RDR{d}_12V', 'GND', f'{D}D0_T', f'{D}D1_T', f'R{d}LED_C', f'R{d}BEEP_C'])
    add(f'F_RD{d}', 'F1812', 'PTC 0.5A', X(4), 36.5, r0, {'1': '+12VP', '2': f'RDR{d}_12V'})
    add(f'TVS_RD{d}', 'SMA', 'SMAJ15A', X(11.5), 36.5, r0, {'1': f'RDR{d}_12V', '2': 'GND'})
    edge_terminal(f'J_LK{d}', f'LOCK {d}', side, Y_LOCK,
                  [f'K{d}_COM', f'LK{d}_NO', f'LK{d}_NC', 'GND'])
    edge_terminal(f'J_REX{d}', f'REX {d}', side, Y_REX, [f'REX{d}_T', 'GND'])
    edge_terminal(f'J_DOOR{d}', f'DOOR {d}', side, Y_DOOR, [f'DOOR{d}_T', 'GND'])

    lx = 9.2 if left else BOARD_W - 9.2
    j = 'left' if left else 'right'
    silk(f'DOOR {d}', X(12), 32.4, 2.0)
    silk(f'READER {d}', lx, Y_READER - 4.2, 0.9, j)
    for i, name in enumerate(['12V', 'GND', 'D0', 'D1', 'LED', 'BEEP']):
        silk(name, lx, Y_READER + i * PITCH, LABEL, j)
    silk(f'LOCK {d}', lx, Y_LOCK - 4.2, 0.9, j)
    for i, name in enumerate(['COM', 'NO', 'NC', 'GND']):
        silk(name, lx, Y_LOCK + i * PITCH, LABEL, j)
    silk('MAX 30V', lx, Y_LOCK + 3 * PITCH + 2.6, 0.8, j)
    silk(f'REX {d}', lx, Y_REX - 3.4, 0.9, j)
    silk('REX', lx, Y_REX, LABEL, j)
    silk('GND', lx, Y_REX + PITCH, LABEL, j)
    silk(f'DOOR SENSOR {d}', lx, Y_DOOR - 3.4, 0.9, j)
    silk('DOOR', lx, Y_DOOR, LABEL, j)
    silk('GND', lx, Y_DOOR + PITCH, LABEL, j)

    # ---------------- Wiegand inputs (H11L1 Schmitt opto, x2)
    for j, ch in enumerate(('D0', 'D1')):
        net = f'{D}{ch}'
        row = ROW_W[j]
        idx = f'{d}{j}'
        add(f'TVS_W{idx}', 'SMA', 'SMAJ15A', X(0), row, r0, {'1': f'{net}_T', '2': 'GND'})
        add(f'C_W{idx}', 'C603', '1nF', X(6), row, r0, {'1': f'{net}_T', '2': 'GND'})
        add(f'R_WS{idx}', 'R805', '100R', X(11), row, r0, {'1': f'{net}_T', '2': f'{net}_K'})
        add(f'D_W{idx}', 'SOD123', '1N4148W', X(17), row, r0,
            {'1': f'{net}_A', '2': f'{net}_K'})
        dip(f'U_W{idx}', 'DIP6', 'H11L1', 26.5, row,
            {'1': f'{net}_A', '2': f'{net}_K', '4': f'{net}_O', '5': 'GND', '6': '+3V3'})
        add(f'R_WA{idx}', 'R805', '2k', X(31.5), row, r0, {'1': '+12VP', '2': f'{net}_A'})
        add(f'R_WP{idx}', 'R603', '4.7k', X(37), row, r0, {'1': '+3V3', '2': f'{net}_O'})
        add(f'C_WB{idx}', 'C603', '100nF', X(42), row, r0, {'1': '+3V3', '2': 'GND'})
    # firmware GPIO nets come straight off the opto output nets
    # (W_DxDy is what the DevKit pin is called; join it to the opto output)

    # ---------------- reader LED / BEEP drivers (active-HIGH NPN, open collector)
    for j, (gnet, onet) in enumerate(((f'R{d}LED_G', f'R{d}LED_C'),
                                      (f'R{d}BEEP_G', f'R{d}BEEP_C'))):
        q = f'Q_R{d}{j}'
        base = 0.0 if j == 0 else 18.0
        add(f'R_{q}B', 'R603', '1k', X(base), ROW_DRV, r0, {'1': gnet, '2': f'{q}_B'})
        add(f'R_{q}P', 'R603', '10k', X(base), ROW_DRV + 3.0, r0, {'1': f'{q}_B', '2': 'GND'})
        add(q, 'SOT23', 'S8050', X(base + 4.5), ROW_DRV + 1.5, 0,
            {'1': f'{q}_B', '2': 'GND', '3': f'{q}_C'})
        add(f'R_{q}S', 'R603', '100R', X(base + 4.5), ROW_DRV + 4.6, r0,
            {'1': f'{q}_C', '2': onet})
        add(f'TVS_{q}', 'SMA', 'SMAJ15A', X(base + 10.5), ROW_DRV + 1.5, r0,
            {'1': onet, '2': 'GND'})

    # ---------------- lock relay + driver + on-board lock flyback diodes
    k = f'K{d}'
    add(k, 'RLY', 'SRD-12VDC-SL-C', X(0), ROW_RLY, 0 if left else 180,
        {'1': f'{k}_COM', '2': '+12VP', '5': f'{k}_C', '3': f'LK{d}_NO', '4': f'LK{d}_NC'})
    add(f'R_{k}B', 'R603', '1k', X(24), ROW_RLY - 4.0, r0, {'1': f'RLY{d}_G', '2': f'{k}_B'})
    add(f'R_{k}P', 'R603', '10k', X(24), ROW_RLY - 1.0, r0, {'1': f'{k}_B', '2': 'GND'})
    add(f'Q_{k}', 'SOT23', 'S8050', X(29), ROW_RLY - 2.5, 0,
        {'1': f'{k}_B', '2': 'GND', '3': f'{k}_C'})
    add(f'D_{k}', 'SOD123', '1N4148W', X(29), ROW_RLY + 1.5, r0,
        {'1': '+12VP', '2': f'{k}_C'})
    add(f'LED_{k}', 'LED603', f'red LOCK{d}', X(35), ROW_RLY - 4.0, r0,
        {'2': '+12VP', '1': f'LED_{k}K'})
    add(f'R_{k}L', 'R603', '4.7k', X(35), ROW_RLY - 1.0, r0,
        {'1': f'LED_{k}K', '2': f'{k}_C'})
    add(f'D_LK{d}A', 'SMA', 'M7', X(22), ROW_FLY, r0, {'1': f'LK{d}_NO', '2': f'LK{d}_DRET'})
    add(f'D_LK{d}B', 'SMA', 'M7', X(30), ROW_FLY, r0, {'1': f'LK{d}_NC', '2': f'LK{d}_DRET'})
    # WET/DRY selector: caps on 1-2 + 3-4 = WET (board 12 V on COM, diodes to GND)
    add(f'J_WD{d}', 'HDR2x2', f'WET/DRY {d}', X(43) - (0 if left else 2.54), ROW_RLY - 8.5, 0,
        {'1': f'LKPWR{d}', '2': f'{k}_COM', '3': f'LK{d}_DRET', '4': 'GND'})
    add(f'F_LK{d}', 'F1812', 'PTC 1.5A', X(38), ROW_FLY - 2.5, r0,
        {'1': '+12VF', '2': f'LKPWR{d}'})
    silk('WET=CAPS ON', X(44.3), ROW_RLY - 12.6, 0.7)
    silk('DRY=CAPS OFF', X(44.3), ROW_RLY - 11.3, 0.7)
    # bidirectional contact protection, works in WET and DRY, AC or DC
    add(f'TVS_C{d}A', 'SMB', 'SMBJ40CA', X(42), ROW_RLY - 1.0, r0,
        {'1': f'{k}_COM', '2': f'LK{d}_NO'})
    add(f'TVS_C{d}B', 'SMB', 'SMBJ40CA', X(42), ROW_RLY + 4.5, r0,
        {'1': f'{k}_COM', '2': f'LK{d}_NC'})
    # hardware fire release: FIRE_DRV turns this door's relay ON
    add(f'D_F{d}', 'SOD123', '1N4148W', X(35), ROW_RLY + 3.0, r0,
        {'1': f'FD{d}', '2': 'FIRE_DRV'})
    add(f'R_F{d}', 'R603', '4.7k', X(24), ROW_RLY + 3.0, r0,
        {'1': f'FD{d}', '2': f'{k}_B'})

    # ---------------- REX + door contact (LTV-817 isolated 12 V loops)
    for name, row, onet in ((f'REX{d}', ROW_REX, f'REX{d}_O'),
                            (f'DOOR{d}', ROW_DOOR, f'DR{d}_O')):
        add(f'TVS_{name}', 'SMA', 'SMAJ15A', X(0), row, r0, {'1': f'{name}_T', '2': 'GND'})
        add(f'C_{name}', 'C603', '100nF', X(5.5), row, r0,
            {'1': f'{name}_A', '2': f'{name}_T'})
        add(f'D_{name}', 'SOD123', '1N4148W', X(10.5), row, r0,
            {'1': f'{name}_A', '2': f'{name}_T'})
        add(f'R_{name}', 'R805', '2.2k', X(16), row, r0, {'1': '+12VP', '2': f'{name}_A'})
        dip(f'U_{name}', 'DIP4', 'LTV-817', 26.5, row,
            {'1': f'{name}_A', '2': f'{name}_T', '3': 'GND', '4': onet})
        add(f'RP_{name}', 'R603', '10k', X(31), row, r0, {'1': '+3V3', '2': onet})


door(1)
door(2)

# Join the Wiegand opto outputs to the DevKit pin nets: rename on the DevKit
# side so both use the opto output net names.
_ren = {'W_D1D0': 'D1D0_O', 'W_D1D1': 'D1D1_O', 'W_D2D0': 'D2D0_O', 'W_D2D1': 'D2D1_O'}
for _c in COMPONENTS:
    if _c[0] == 'U2':
        for _p, _n in list(_c[6].items()):
            if _n in _ren:
                _c[6][_p] = _ren[_n]

# =========================================================== mounting holes
for i, (hx, hy) in enumerate([(5, 5), (BOARD_W - 5, 5),
                              (5, BOARD_H - 5), (BOARD_W - 5, BOARD_H - 5)], 1):
    add(f'H{i}', 'HOLE', 'M3', hx, hy, 0, {'1': 'GND'})

silk('ACCESS CONTROL CARRIER rev C', 40.0, 29.5, 1.2)
