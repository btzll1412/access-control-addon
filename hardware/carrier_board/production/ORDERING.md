# Ordering the carrier board from JLCPCB

Files in this folder:

| File | What it is | Where it goes on jlcpcb.com |
|---|---|---|
| `carrier_board_gerbers.zip` | Board copper, solder mask, silkscreen, outline and drill files | "Add gerber file" |
| `bom_jlcpcb.csv` | Parts list with LCSC part numbers (63 lines, 222 parts) | Assembly step: "Add BOM File" |
| `cpl_jlcpcb.csv` | Where each part sits and which way it faces | Assembly step: "Add CPL File" |
| `not_assembled.txt` | Parts intentionally left out (the 4 mounting holes) | not uploaded |

Board: 172 x 157 mm, 2 layers, all parts on the top side.

## 1. Board settings

Upload `carrier_board_gerbers.zip`. JLCPCB reads the size and layer count from it. Set:

- **Base material:** FR-4. **Layers:** 2.
- **PCB qty:** 5 (the minimum).
- **PCB thickness:** 1.6 mm. **Copper weight:** 1 oz.
- **Surface finish:** LeadFree HASL (or ENIG, which costs more and isn't needed).
- **Colour:** any. Green is fastest and cheapest.
- **Mark on PCB / order number:** "Remove Mark" if offered for a small fee, otherwise leave the default.
- Leave everything else at its default. The design uses 0.15 mm track spacing and 0.3 mm vias, both within JLCPCB's standard capabilities.

## 2. Assembly settings

Switch **PCB Assembly** on, then:

- **PCBA type:** Standard. The board has through-hole parts and the Ethernet chip, which Economic may not take.
- **Assembly side:** Top side.
- **PCBA qty:** 2. Assembly is done on 2 of the 5 boards; the other 3 arrive bare.
- **Tooling holes:** Added by JLCPCB.
- **Confirm parts placement:** Yes. A JLCPCB engineer checks part orientation before assembly.

Click Next, upload `bom_jlcpcb.csv` and `cpl_jlcpcb.csv`, then Next again.

## 3. Check the parts list page

JLCPCB matches every line to its stock. Look for any line marked "shortfall" or "out of stock". The lines most likely to need a substitute, and good replacements:

| Line | First choice | Substitute (search this on the page) |
|---|---|---|
| Screw terminal 4P | C42377749 (WJ500V-5.08-04P) | any 5.08 mm, 4-position, straight, through-hole screw terminal |
| Screw terminal 6P | C6354266 (Molex 0395945006) | any 5.08 mm, 6-position, straight, through-hole screw terminal |
| DC jack | C381116 (5 A) | C16214 works but is rated only 1 A. Prefer another 5 A DC-005 jack with a 2.0/2.1 mm pin. |
| Female header 1x22 | C7016042 (Sullins) | C7499337 (1x22, 8.5 mm) |
| 1000 uF 25 V | C3829825 | C22383521 (same size, 10 x 10.5 mm) |
| 100 uF 35 V | C3646856 | C454282 (same size, 8 x 10.5 mm) |
| N-MOSFET | C216775 (NCE4012S) | any 40 V single N-channel MOSFET in SOIC-8, 10 A or more, +/-20 V gate |

Any substitute must match the **package / pitch** shown in the BOM's Footprint column.

## 4. Check the placement preview

JLCPCB shows a picture with every part drawn on the board. Check:

- **Diodes and TVS parts:** the stripe on the part matches the stripe or line on the board outline.
- **LEDs:** cathode mark matches.
- **Electrolytic and tantalum capacitors:** the "+" on the board matches the part's positive side.
- **Chips (W5500, LM74700, LM2596, AMS1117) and DIP optocouplers:** the pin-1 dot matches the pin-1 mark on the board.
- **Transistors (SOT-23):** the single pin points the same way as on the board outline.

If something is rotated wrong, JLCPCB's engineer usually fixes it during "Confirm parts placement". You can also rotate it on that page.

## 5. Things to order separately

- **4 jumper shunts, 2.54 mm** (LCSC C100114). JLCPCB can't fit these. They set each door's lock output:
  - **WET** (board powers the lock with 12 V): caps on **both** 2-pin jumpers next to that door's relay.
  - **DRY** (lock has its own supply, max 24 V AC / 30 V DC): **both** caps off.
- **The ESP32-S3-DevKitC-1 N16R8** plugs into the sockets and is not part of this order.

## 6. When the boards arrive

1. Look the board over: no solder bridges on the Ethernet chip, every part present.
2. Without the DevKit inserted, connect 12 V to **IN A**. The green 12 V and 5 V LEDs should light. Measure:
   - about 5 V between the DevKit socket's "5V" and "GND" pins
   - about 3.3 V on the Ethernet regulator (U_LDO)
3. Disconnect power and plug in the DevKit, antenna end toward the "ANTENNA THIS END" label.
4. Power up and flash the firmware from the web flasher (USB cable into the DevKit).
5. Test one item at a time: a card on reader 1, the lock relay click, REX, the door contact, then the fire loop. Fire test: with no fire panel the loop needs a wire link; removing the link should release both doors and log a fire alarm.
6. Plug in an Ethernet cable: the jack's link LED should light. The Ethernet firmware is still to be written.
