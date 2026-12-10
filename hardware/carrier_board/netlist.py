"""Netlist + component placement for the Access Control Carrier Board rev A.

This file IS the schematic: every component, its footprint, its position on
the board, and the net attached to every pin. generate_board.py turns it into
a KiCad .kicad_pcb.

Board: 160 x 100 mm, 2 layer. Origin = top-left corner, X right, Y down (KiCad).

Zones (per user requirement - each door's parts grouped together):
  - Top edge    = Door 1: reader terminal, Wiegand front-end, lock relay, lock
                  terminal, REX + door-contact terminals
  - Bottom edge = Door 2 (mirror)
  - Left edge   = power in, fire loop, fire relay, 5 V buck
  - Center      = ESP32-S3-DevKitC-1 socket (USB end facing right)

Height rule: everything under the socketed DevKit (x 57..127, y 36..65) must
be low-profile SMD; relays, buzzer, terminals, electrolytics stay outside.

Firmware pin map (AccessControleESP32N16R8.ino v3.3.4, verified):
  GPIO4/5=D1 D0/D1, GPIO6/7=D2 D0/D1, GPIO15/16=relays, GPIO17/18=REX,
  GPIO8=beeper, GPIO9/10=rdr1 LED/beep, GPIO11/12=rdr2 LED/beep,
  GPIO13/14=door contacts (new), GPIO21=fire sense (new), 1/2/47/48 spare.

DevKitC-1 pad numbering (Espressif official footprint, verified):
  pads 1-22 = J1: 3V3,3V3,RST,4,5,6,7,15,16,17,18,8,3,46,9,10,11,12,13,14,5V,G
  pads 23-44 = J3 bottom-up: G,G,19,20,21,47,48,45,0,35,36,37,38,39,40,41,42,2,1,RX,TX,G

Relay SRD/T73 pads (KiCad official footprint, verified from symbol drawing):
  pad1=COM, pad2/pad5=coil, pad3=NO, pad4=NC
H11L1 (DIP-6): 1=anode, 2=cathode, 3=NC, 4=out(OC), 5=GND, 6=Vcc
PC817/LTV-817 (DIP-4): 1=anode, 2=cathode, 3=emitter, 4=collector
LM2596 (TO-263-5): 1=VIN, 2=OUT, 3=GND(tab), 4=FB, 5=ON/OFF
KiCad D_SMA / D_SOD-123: pad1 = cathode, pad2 = anode
SOT-23 (S8050): pad1 = base, pad2 = emitter, pad3 = collector
"""

STD = '/usr/share/kicad/footprints'
ESP = '/home/user/espressif/kicad-libraries/footprints'

BOARD_W = 160.0
BOARD_H = 100.0

FP = {
    'T2':  (STD, 'TerminalBlock', 'TerminalBlock_bornier-2_P5.08mm'),
    'T3':  (STD, 'TerminalBlock', 'TerminalBlock_bornier-3_P5.08mm'),
    'T6':  (STD, 'TerminalBlock', 'TerminalBlock_bornier-6_P5.08mm'),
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


def add(ref, fp, value, x, y, rot, pads):
    for c in COMPONENTS:
        if c[0] == ref:
            raise ValueError(f'duplicate ref {ref}')
    COMPONENTS.append((ref, fp, value, float(x), float(y), rot, pads))


# ============================================================ power entrance
add('J1', 'T2', '12V DC IN', 7.0, 17.0, 270, {'1': 'VIN', '2': 'GND'})
add('F1', 'F1812', 'PTC 3A', 15.0, 12.5, 0, {'1': 'VIN', '2': '+12VF'})
add('D5', 'SMA', 'SS34', 22.5, 13.0, 0, {'2': '+12VF', '1': '+12VP'})
add('TVS0', 'SMB', 'SMBJ18A', 15.0, 17.0, 0, {'1': '+12VF', '2': 'GND'})
add('C1', 'CP10', '1000uF/25V', 19.5, 25.0, 0, {'1': '+12VP', '2': 'GND'})
add('LED1', 'LED603', 'grn 12V', 4.0, 27.0, 0, {'2': '+12VP', '1': 'LED1K'})
add('R1', 'R603', '4.7k', 4.0, 30.5, 0, {'1': 'LED1K', '2': 'GND'})

# ================================================================= 5 V buck
add('U1', 'TO263', 'LM2596S-5.0', 14.0, 63.0, 0,
    {'1': '+12VP', '2': 'SW', '3': 'GND', '4': '+5V', '5': 'GND'})
add('C2', 'CP8', '100uF/25V', 7.5, 52.5, 0, {'1': '+12VP', '2': 'GND'})
add('C4', 'C603', '100nF', 24.0, 60.0, 0, {'1': '+12VP', '2': 'GND'})
add('D2', 'SMA', 'SS34', 21.0, 89.0, 0, {'1': 'SW', '2': 'GND'})
add('L1', 'L12', '33uH 3A', 14.0, 76.0, 0, {'1': 'SW', '2': '+5V'})
add('C3', 'CP8', '220uF/10V', 28.0, 68.0, 0, {'1': '+5V', '2': 'GND'})
add('C5', 'C603', '100nF', 35.0, 60.0, 0, {'1': '+5V', '2': 'GND'})
add('LED2', 'LED603', 'grn 5V', 37.0, 68.5, 0, {'2': '+5V', '1': 'LED2K'})
add('R2', 'R603', '1k', 42.0, 68.5, 0, {'1': 'LED2K', '2': 'GND'})

# ============================================================== fire circuit
add('J2', 'T2', 'FIRE LOOP', 7.0, 40.0, 270, {'1': '+12VP', '2': 'FIREB'})
add('TVS9', 'SMA', 'SMAJ15A', 15.0, 33.5, 0, {'1': 'FIREB', '2': 'GND'})
add('D3', 'SOD123', '1N4148W', 22.0, 33.5, 0, {'1': 'FIREB', '2': 'GND'})
add('LED3', 'LED603', 'red FIREOK', 28.0, 33.5, 0, {'2': 'FIREB', '1': 'LED3K'})
add('R4', 'R603', '4.7k', 33.5, 33.5, 0, {'1': 'LED3K', '2': 'GND'})
add('K3', 'RLY', 'SRD-12VDC-SL-C', 16.0, 48.0, 0,
    {'1': '+12VF', '2': 'FIREB', '5': 'GND', '3': 'FIRENO', '4': 'NC_K3'})
add('R3', 'R805', '2.2k', 33.0, 38.5, 0, {'1': 'FIREB', '2': 'FIRE_A'})
add('U11', 'DIP4', 'LTV-817', 42.0, 49.0, 270,
    {'1': 'FIRE_A', '2': 'GND', '3': 'GND', '4': 'FIRE_O'})
add('R5', 'R603', '10k', 38.0, 62.0, 90, {'1': '+3V3', '2': 'FIRE_O'})
add('JP1', 'HDR3', 'LOCK PWR SRC', 42.0, 36.0, 0,
    {'1': '+12VF', '2': '+12VLK', '3': 'FIRENO'})
add('LED4', 'LED603', 'grn LOCKPWR', 46.5, 48.0, 0, {'2': '+12VLK', '1': 'LED4K'})
add('R6', 'R603', '4.7k', 46.5, 51.0, 0, {'1': 'LED4K', '2': 'GND'})

# ================================================================== devkit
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
# rot 90: J1 row at y=61.86 (x 60..113.3), J3 row at y=39. Antenna end left
# (x~58), USB end right (body reaches x~127).
add('U2', 'DEVKIT', 'ESP32-S3-DevKitC-1 N16R8 socket', 60.0, 61.86, 90, DEVKIT_PINS)

# ============================================== Wiegand channel macro (x4)


def wiegand(ch, idx, x, y, mirror):
    """Chain left->right: TVS, 1nF, 100R, 1N4148W, H11L1, 2k, 4.7k, 100nF."""
    if not mirror:                      # door 1: DIP spans downward (rot 270)
        rot, dy = 270, 1.2
        c2dx, c2dy = 31.0, 2.5
    else:                               # door 2: DIP spans upward (rot 90)
        rot, dy = 90, -1.2
        c2dx, c2dy = 35.0, -6.5
    add(f'TVS{idx}', 'SMA', 'SMAJ15A', x, y, 0, {'1': f'{ch}_T', '2': 'GND'})
    add(f'C1{idx}', 'C603', '1nF', x + 6.0, y, 0, {'1': f'{ch}_T', '2': 'GND'})
    add(f'R1{idx}', 'R805', '100R', x + 11.0, y, 0, {'1': f'{ch}_T', '2': f'{ch}_K'})
    add(f'D1{idx}', 'SOD123', '1N4148W', x + 17.0, y, 0, {'1': f'{ch}_A', '2': f'{ch}_K'})
    add(f'U{idx}', 'DIP6', 'H11L1', x + 26.0, y + dy, rot,
        {'1': f'{ch}_A', '2': f'{ch}_K', '4': f'{ch}_O', '5': 'GND', '6': '+3V3'})
    add(f'R2{idx}', 'R805', '2k', x + (31.5 if not mirror else 36.0), y, 0,
        {'1': '+12VP', '2': f'{ch}_A'})
    add(f'R3{idx}', 'R603', '4.7k', x + (37.0 if not mirror else 41.0), y, 0,
        {'1': '+3V3', '2': f'{ch}_O'})
    add(f'C2{idx}', 'C603', '100nF', x + c2dx, y + c2dy, 0, {'1': '+3V3', '2': 'GND'})


# Door 1 (top edge)
add('J3', 'T6', 'READER 1', 28.0, 7.0, 0,
    {'1': '+12VP', '2': 'GND', '3': 'D1D0_T', '4': 'D1D1_T',
     '5': 'R1LED_C', '6': 'R1BEEP_C'})
wiegand('D1D0', 3, 30.0, 14.5, False)
wiegand('D1D1', 4, 30.0, 25.5, False)

# Door 2 (bottom edge) - terminal rotated 180, pin 1 ends up at the right
add('J4', 'T6', 'READER 2', 53.4, 93.0, 180,
    {'1': '+12VP', '2': 'GND', '3': 'D2D0_T', '4': 'D2D1_T',
     '5': 'R2LED_C', '6': 'R2BEEP_C'})
wiegand('D2D0', 5, 30.0, 84.5, True)
wiegand('D2D1', 6, 30.0, 74.5, True)

# =================================== reader LED / BEEP drivers (active-HIGH)


def oc_driver(qref, x, y, gpio_net, out_net, flip=False):
    s = -1.0 if flip else 1.0
    add(f'R_{qref}B', 'R603', '1k', x, y, 0, {'1': gpio_net, '2': f'{qref}_B'})
    add(f'R_{qref}P', 'R603', '10k', x, y + s * 3.0, 0, {'1': f'{qref}_B', '2': 'GND'})
    add(qref, 'SOT23', 'S8050', x + 4.5, y + s * 1.5, 0,
        {'1': f'{qref}_B', '2': 'GND', '3': out_net})
    add(f'TVS_{qref}', 'SMA', 'SMAJ15A', x + 10.5, y + s * 1.5, 0,
        {'1': out_net, '2': 'GND'})


oc_driver('Q3', 71.0, 14.5, 'R1LED_G', 'R1LED_C')
oc_driver('Q4', 71.0, 24.0, 'R1BEEP_G', 'R1BEEP_C')
oc_driver('Q5', 75.0, 84.5, 'R2LED_G', 'R2LED_C', flip=True)
oc_driver('Q6', 75.0, 74.5, 'R2BEEP_G', 'R2BEEP_C', flip=True)

# ========================================================= lock relays x2
add('K1', 'RLY', 'SRD-12VDC-SL-C', 90.0, 18.0, 0,
    {'1': '+12VLK', '2': '+12VP', '5': 'K1_C', '3': 'LK1_NO', '4': 'LK1_NC'})
add('J_LK1', 'T3', 'LOCK 1', 113.0, 7.0, 0,
    {'1': 'LK1_NO', '2': 'LK1_NC', '3': 'GND'})
add('R_Q1B', 'R603', '1k', 91.0, 29.5, 0, {'1': 'RLY1_G', '2': 'Q1_B'})
add('R_Q1P', 'R603', '10k', 91.0, 32.5, 0, {'1': 'Q1_B', '2': 'GND'})
add('Q1', 'SOT23', 'S8050', 96.5, 31.0, 0, {'1': 'Q1_B', '2': 'GND', '3': 'K1_C'})
add('D_K1', 'SOD123', '1N4148W', 96.5, 34.5, 0, {'1': '+12VP', '2': 'K1_C'})
add('LED_K1', 'LED603', 'red LOCK1', 102.5, 29.5, 0, {'2': '+12VP', '1': 'LED_K1K'})
add('R_K1L', 'R603', '4.7k', 102.5, 32.5, 0, {'1': 'LED_K1K', '2': 'K1_C'})
add('D_LK1A', 'SMA', 'M7', 96.0, 3.5, 0, {'1': 'LK1_NO', '2': 'GND'})
add('D_LK1B', 'SMA', 'M7', 103.0, 3.5, 0, {'1': 'LK1_NC', '2': 'GND'})

# Door 2 (mirror)
add('K2', 'RLY', 'SRD-12VDC-SL-C', 91.0, 82.0, 0,
    {'1': '+12VLK', '2': '+12VP', '5': 'K2_C', '3': 'LK2_NO', '4': 'LK2_NC'})
add('J_LK2', 'T3', 'LOCK 2', 124.16, 93.0, 180,
    {'1': 'LK2_NO', '2': 'LK2_NC', '3': 'GND'})
add('R_Q2B', 'R603', '1k', 91.0, 70.5, 0, {'1': 'RLY2_G', '2': 'Q2_B'})
add('R_Q2P', 'R603', '10k', 91.0, 67.5, 0, {'1': 'Q2_B', '2': 'GND'})
add('Q2', 'SOT23', 'S8050', 96.5, 69.0, 0, {'1': 'Q2_B', '2': 'GND', '3': 'K2_C'})
add('D_K2', 'SOD123', '1N4148W', 96.5, 65.5, 0, {'1': '+12VP', '2': 'K2_C'})
add('LED_K2', 'LED603', 'red LOCK2', 102.5, 70.5, 0, {'2': '+12VP', '1': 'LED_K2K'})
add('R_K2L', 'R603', '4.7k', 102.5, 67.5, 0, {'1': 'LED_K2K', '2': 'K2_C'})
add('D_LK2A', 'SMA', 'M7', 98.5, 94.0, 0, {'1': 'LK2_NO', '2': 'GND'})
add('D_LK2B', 'SMA', 'M7', 106.0, 94.0, 0, {'1': 'LK2_NC', '2': 'GND'})

# ============================================= REX + door contact inputs x4


def contact_in(name, uref, x, y, term_x, term_y, term_rot, out_net, mirror):
    if not mirror:
        rot, dy, rpx = 270, 1.2, 30.0
    else:
        rot, dy, rpx = 90, -1.2, 35.0
    add(f'J_{name}', 'T2', name, term_x, term_y, term_rot,
        {'1': f'{name}_T', '2': 'GND'})
    add(f'TVS_{name}', 'SMA', 'SMAJ15A', x, y, 0, {'1': f'{name}_T', '2': 'GND'})
    add(f'C_{name}', 'C603', '100nF', x + 5.5, y, 0,
        {'1': f'{name}_A', '2': f'{name}_T'})
    add(f'D_{name}', 'SOD123', '1N4148W', x + 10.5, y, 0,
        {'1': f'{name}_A', '2': f'{name}_T'})
    add(f'R_{name}', 'R805', '2.2k', x + 16.0, y, 0,
        {'1': '+12VP', '2': f'{name}_A'})
    add(uref, 'DIP4', 'LTV-817', x + 26.0, y + dy, rot,
        {'1': f'{name}_A', '2': f'{name}_T', '3': 'GND', '4': out_net})
    add(f'RP_{name}', 'R603', '10k', x + rpx, y, 0,
        {'1': '+3V3', '2': out_net})


contact_in('REX1', 'U7', 118.0, 16.0, 129.0, 7.0, 0, 'REX1_O', False)
contact_in('DOOR1', 'U8', 118.0, 26.5, 143.0, 7.0, 0, 'DR1_O', False)
contact_in('REX2', 'U9', 118.0, 84.0, 137.0, 93.0, 180, 'REX2_O', True)
contact_in('DOOR2', 'U10', 118.0, 73.0, 149.5, 93.0, 180, 'DR2_O', True)

# ================================================================== buzzer
add('BZ1', 'BUZZ', 'Active 5V', 134.0, 50.0, 0, {'1': '+5V', '2': 'BZ_C'})
add('D4', 'SOD123', '1N4148W', 147.0, 45.0, 90, {'1': '+5V', '2': 'BZ_C'})
add('R_Q7B', 'R603', '1k', 150.5, 45.0, 90, {'1': 'BZ_G', '2': 'Q7_B'})
add('R_Q7P', 'R603', '10k', 150.5, 52.0, 90, {'1': 'Q7_B', '2': 'GND'})
add('Q7', 'SOT23', 'S8050', 147.0, 52.0, 0, {'1': 'Q7_B', '2': 'GND', '3': 'BZ_C'})

# ============================================================ spare header
add('J_SP', 'HDR6', 'SPARE', 154.0, 42.0, 0,
    {'1': '+3V3', '2': 'GND', '3': 'SP1', '4': 'SP2', '5': 'SP47', '6': 'SP48'})

# =========================================================== mounting holes
for i, (hx, hy) in enumerate([(5, 5), (156, 4), (5, 95), (156, 96)], 1):
    add(f'H{i}', 'HOLE', 'M3', float(hx), float(hy), 0, {'1': 'GND'})

# ------------------------------------------------------------- silk labels
SILK = [
    ('ACCESS CONTROL CARRIER rev A', 72.0, 34.0, 1.3),
    ('DOOR 1', 64.0, 11.0, 2.0),
    ('DOOR 2', 64.0, 89.0, 2.0),
    ('12V IN', 8.0, 26.0, 0.8),
    ('FIRE', 12.0, 44.5, 1.0),
    ('READER 1:  12V GND D0 D1 LED BZ', 40.5, 12.1, 0.7),
    ('READER 2:  BZ LED D1 D0 GND 12V', 40.5, 87.9, 0.7),
    ('LOCK1: NO NC GND', 118.5, 12.0, 0.8),
    ('LOCK2: GND NC NO', 117.5, 88.0, 0.8),
    ('REX1', 131.5, 12.0, 0.8),
    ('DOOR1', 145.5, 12.0, 0.8),
    ('REX2', 134.0, 88.0, 0.8),
    ('DOOR2', 146.5, 88.0, 0.8),
    ('LOCK PWR 1=BYP 3=FIRE', 45.0, 44.5, 0.7),
    ('USB >', 126.0, 58.0, 1.0),
]

# Antenna keep-out between the DevKit header rows (pads stay routable).
ANTENNA_KEEPOUT = (51.0, 40.5, 66.0, 60.5)  # x1, y1, x2, y2
