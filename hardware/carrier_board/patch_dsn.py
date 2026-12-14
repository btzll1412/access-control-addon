#!/usr/bin/env python3
"""Patch exported DSN: net classes with proper widths for power/lock nets."""
import re, sys

DSN = 'build/carrier_board.dsn'
PWR = ['+12VF', '+5V', 'SW', 'VIN_A', 'VIN_B', 'VINF_A', 'VINF_B', 'RDR1_12V', 'RDR2_12V', 'FOUT_COM', 'FOUT_NO', 'FOUT_NC']
LOCK = ['LKPWR1', 'LKPWR2', 'K1_COM', 'K2_COM', 'LK1_NO', 'LK1_NC', 'LK2_NO', 'LK2_NC', 'LK1_DRET', 'LK2_DRET']

txt = open(DSN).read()

# raise default routing width/clearance a bit (300um trace, 200um clearance)
txt = txt.replace("""    (rule
      (width 200)
      (clearance 200.1)
      (clearance 200.1 (type default_smd))
      (clearance 50 (type smd_smd))
    )""", """    (rule
      (width 250)
      (clearance 150)
      (clearance 150 (type default_smd))
      (clearance 100 (type smd_smd))
    )""")

m = re.search(r'\(class kicad_default "" ([\s\S]*?)\n      \(circuit', txt)
assert m, 'class block not found'
nets = m.group(1).split()
keep = [n for n in nets if n not in PWR + LOCK]
newlist = ''
line = ''
for n in keep:
    if len(line) + len(n) > 70:
        newlist += line + '\n      '
        line = ''
    line += n + ' '
newlist += line
block_default = f'(class kicad_default "" {newlist.strip()}\n      (circuit'
txt = txt[:m.start()] + block_default + txt[m.end():]
# the default class carries its own rule; match the structure rule (fine-pitch safe)
j0 = txt.index('(class kicad_default')
r0 = txt.index('(rule', j0)
r1 = txt.index(')\n      )', r0)
txt = txt[:r0] + '(rule\n        (width 250)\n        (clearance 150' + txt[r1:]

extra = f'''    (class pwr {' '.join(PWR)}
      (circuit
        (use_via Via[0-1]_900:450_um)
      )
      (rule
        (width 1000)
        (clearance 250)
      )
    )
    (class lock {' '.join(LOCK)}
      (circuit
        (use_via Via[0-1]_900:450_um)
      )
      (rule
        (width 2000)
        (clearance 300)
      )
    )
'''
# register the bigger via padstack in structure + library
txt = txt.replace('(via "Via[0-1]_600:300_um")',
                  '(via "Via[0-1]_600:300_um" "Via[0-1]_900:450_um")')
viadef = '''    (padstack "Via[0-1]_900:450_um"
      (shape (circle F.Cu 900))
      (shape (circle B.Cu 900))
      (attach off)
    )
'''
i = txt.index('(padstack "Via[0-1]_600:300_um"')
txt = txt[:i] + viadef + '    ' + txt[i:].lstrip()

# insert the two classes right after the kicad_default class closes
j = txt.index('(class kicad_default')
depth = 0; k = j
while True:
    if txt[k] == '(': depth += 1
    elif txt[k] == ')':
        depth -= 1
        if depth == 0: break
    k += 1
txt = txt[:k+1] + '\n' + extra.rstrip('\n') + txt[k+1:]

open(DSN, 'w').write(txt)
print('DSN patched: default 250um/150um, pwr 1000um, lock 2000um')
