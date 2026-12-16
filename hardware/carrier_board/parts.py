"""JLCPCB / LCSC part numbers for the carrier board BOM.

Each entry maps a (value, footprint) pair from netlist.py to the comment used in
the BOM and the LCSC part number. Numbers were checked against JLCPCB / LCSC
listings (value, rating and package); "Basic" parts are noted because they
avoid JLCPCB's per-part setup fee. Re-check stock on jlcpcb.com before ordering.
"""

# (value as written in netlist.py, KiCad footprint name) -> (BOM comment, LCSC)
BY_VALUE = {
    # ---------------- resistors 0603 (UNI-ROYAL 1%, Basic unless noted)
    ('0R', 'R_0603_1608Metric'): ('0R', 'C21189'),
    ('1k', 'R_0603_1608Metric'): ('1k 1%', 'C21190'),
    ('4.7k', 'R_0603_1608Metric'): ('4.7k 1%', 'C23162'),
    ('10k', 'R_0603_1608Metric'): ('10k 1%', 'C25804'),
    ('100R', 'R_0603_1608Metric'): ('100R 1%', 'C22775'),
    ('470R', 'R_0603_1608Metric'): ('470R 1%', 'C23179'),
    ('3.3R', 'R_0603_1608Metric'): ('3.3R 1%', 'C22979'),          # Extended
    ('49R9 1%', 'R_0603_1608Metric'): ('49.9R 1%', 'C23185'),
    ('10R 1%', 'R_0603_1608Metric'): ('10R 1%', 'C22859'),
    ('1M', 'R_0603_1608Metric'): ('1M 1%', 'C22935'),
    ('12.4k 1%', 'R_0603_1608Metric'): ('12.4k 1%', 'C22865'),     # Extended
    # ---------------- resistors 0805
    ('2.2k', 'R_0805_2012Metric'): ('2.2k 1%', 'C17520'),
    ('100R', 'R_0805_2012Metric'): ('100R 1%', 'C17408'),
    ('820R', 'R_0805_2012Metric'): ('820R 1%', 'C139840'),         # Extended
    # ---------------- capacitors
    ('100nF', 'C_0603_1608Metric'): ('100nF 50V X7R', 'C14663'),
    ('100nF 50V', 'C_0603_1608Metric'): ('100nF 50V X7R', 'C14663'),
    ('0.1uF', 'C_0603_1608Metric'): ('100nF 50V X7R', 'C14663'),
    ('0.22uF 50V', 'C_0603_1608Metric'): ('220nF 50V X7R', 'C64705'),  # Extended
    ('1nF', 'C_0603_1608Metric'): ('1nF 50V X7R', 'C1588'),
    ('18pF', 'C_0603_1608Metric'): ('18pF 50V C0G', 'C1647'),
    ('22nF', 'C_0603_1608Metric'): ('22nF 50V X7R', 'C21122'),
    ('6.8nF', 'C_0603_1608Metric'): ('6.8nF 50V X7R', 'C1631'),
    ('1uF', 'C_0603_1608Metric'): ('1uF 50V X5R', 'C15849'),
    ('4.7uF', 'C_0805_2012Metric'): ('4.7uF 25V X5R', 'C1779'),
    ('10uF', 'C_0805_2012Metric'): ('10uF 25V X5R', 'C15850'),
    ('1nF 2kV', 'C_1206_3216Metric'): ('1nF 2kV X7R', 'C9196'),
    ('22uF 10V tantalum', 'CP_EIA-3528-21_Kemet-B'): ('22uF 10V tantalum TAJB226K010RNJ', 'C7198'),
    ('1000uF/25V', 'CP_Elec_10x10.5'): ('1000uF 25V Nichicon UCV1E102MNL1GS', 'C3829825'),
    ('100uF/35V', 'CP_Elec_8x10.5'): ('100uF 35V 8x10.5', 'C3646856'),
    ('220uF/10V', 'CP_Elec_8x10.5'): ('220uF 25V Rubycon 25TGV220M8X10.5', 'C239321'),
    # ---------------- magnetics
    ('120R@100MHz', 'L_0603_1608Metric'): ('Ferrite 120R@100MHz 300mA GZ1608D121TF', 'C12391'),
    # ---------------- LEDs
    ('green', 'LED_0603_1608Metric'): ('LED green 0603 KT-0603G', 'C12624'),
    ('red', 'LED_0603_1608Metric'): ('LED red 0603 KT-0603R', 'C2286'),
    # ---------------- diodes / TVS
    ('1N4148W', 'D_SOD-123'): ('1N4148W', 'C81598'),
    ('M7', 'D_SMA'): ('M7 1A 1000V', 'C95872'),
    ('SS34', 'D_SMA'): ('SS34 3A 40V', 'C8678'),
    ('SMAJ15A', 'D_SMA'): ('SMAJ15A TVS', 'C353478'),
    ('SMBJ40CA', 'D_SMB'): ('SMBJ40CA TVS bidirectional', 'C3012527'),
    ('SMBJ18CA', 'D_SMB'): ('SMBJ18CA TVS bidirectional', 'C284007'),
    # ---------------- transistors (JSCJ, SOT-23 pin 1 B / 2 E / 3 C)
    ('S8050', 'SOT-23'): ('S8050 NPN J3Y', 'C2146'),
    ('S8550', 'SOT-23'): ('S8550 PNP 2TY', 'C2147'),
    # ---------------- PTC fuses (all rated >= 24 V)
    ('PTC 3A 30V', 'Fuse_2920_7451Metric'): ('PTC 3A 30V 2920L300/30GR', 'C22446884'),
    ('PTC 1.5A', 'Fuse_1812_4532Metric'): ('PTC 1.5A 24V 1812L150/24GR', 'C22392774'),
    ('PTC 0.5A', 'Fuse_1812_4532Metric'): ('PTC 0.5A 30V BSMD1812-050-30V', 'C883141'),
}

# Filled in from the connector / IC research (see parts notes in git history).
BY_FOOTPRINT = {}

# Parts that are not placed by JLCPCB.
NOT_ASSEMBLED_PREFIXES = ('H',)   # mounting holes


def _normalise(value, fpname):
    v = value.strip()
    if fpname.startswith('LED_'):
        if v.startswith('grn'):
            return 'green'
        if v.startswith('red'):
            return 'red'
    return v


def part_for(ref, value, fpname):
    """(comment, lcsc) for a placed part, or None if JLCPCB does not assemble it."""
    if ref.startswith(NOT_ASSEMBLED_PREFIXES) and ref[1:].isdigit():
        return None
    if fpname in BY_FOOTPRINT:
        return BY_FOOTPRINT[fpname]
    key = (_normalise(value, fpname), fpname)
    if key in BY_VALUE:
        return BY_VALUE[key]
    return (value, '')
