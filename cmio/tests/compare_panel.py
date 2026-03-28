"""Compare panel CSV values with broadcast data in real-time.

Run this on the Pi while the panel is connected. It captures one broadcast
cycle and compares each value against the panel's known readings.

Usage (from cmio/):
    python tests/compare_panel.py
    python tests/compare_panel.py > tests/results/compare_panel/output.txt

Output: stdout (redirect to tests/results/compare_panel/)
"""

import asyncio
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from gm3.transport import GM3SerialTransport
from gm3.broadcast import parse_broadcast_payload

# Panel CSV values at 2026-03-26 17:33:22 (row 0)
# Format: panel_number → (name, value, type)
# type: "float", "int", "str", "bool"
PANEL = {
    1:  ("Weather temp", 3.24, "float"),
    2:  ("Work state", "Winter", "str"),
    3:  ("Flap valve module state", "Buffer", "str"),
    4:  ("CWU calculated setpoint", 0, "int"),
    5:  ("CWU current temp", 10.65, "float"),
    6:  ("DHW heater module state", "YES-operating", "str"),
    7:  ("DHW circulation pump", "No", "str"),
    8:  ("HP operation mode", "Heating", "str"),
    9:  ("Max outdoor temp (heating)", 25, "int"),
    10: ("Max outdoor temp (cooling)", 52, "int"),
    11: ("HP main flow temp", 12, "int"),
    12: ("HP preset temp", 29, "int"),
    13: ("HP compressor freq", 0, "int"),
    14: ("HP compressor current", 0, "int"),
    15: ("Flap valve step", 480, "int"),
    16: ("Fan speed", 0, "int"),
    17: ("Valve 1 pressure", 540, "int"),
    18: ("Valve 2 pressure", 530, "int"),
    19: ("Load output", "No", "str"),
    20: ("HP main flow (T1)", 12, "int"),
    21: ("Refrig liquid (T2)", 7, "int"),
    22: ("Refrig gas (T2B)", 7, "int"),
    23: ("Water inlet temp", 10, "int"),
    24: ("Water outlet temp", 12, "int"),
    25: ("Air heat exchanger (T3)", 4, "int"),
    26: ("Outdoor temp (T4)", 3, "int"),
    27: ("Discharge temp", 11, "int"),
    28: ("Suction temp", 12, "int"),
    29: ("Buffer setpoint (heating)", 27.0, "float"),
    30: ("Buffer hysteresis (heating)", 4, "int"),
    31: ("Hydraulic start temp (heating)", 21, "int"),
    32: ("Buffer setpoint (cooling)", 10, "int"),
    33: ("Buffer hysteresis (cooling)", 2, "int"),
    34: ("Hydraulic start temp (cooling)", 15, "int"),
    35: ("Buffer upper temp", 999.0, "float"),
    36: ("Buffer lower temp", 999.0, "float"),
    37: ("Crossover temp (heating)", 12.61, "float"),
    38: ("Crossover hysteresis (heating)", 20, "int"),
    39: ("Crossover temp (cooling)", 4, "int"),
    40: ("Crossover hysteresis (cooling)", 10, "int"),
    41: ("Buffer lower temp (2)", 2, "int"),
    42: ("Circuit 1 calc setpoint", 12.61, "float"),
    43: ("Circuit 1 current temp", 0.0, "float"),
    44: ("Circuit 1 demand", 999.0, "float"),
    45: ("Circuit 2 calc setpoint", 25.74, "float"),
    46: ("Circuit 2 current temp", 15.43, "float"),
    47: ("Circuit 2 demand", "Yes-term", "str"),
    48: ("Circuit 3 calc setpoint", 0.0, "float"),
    49: ("Circuit 3 current temp", 999.0, "float"),
    50: ("Circuit 3 demand", 999.0, "float"),
    51: ("Circuit 4 calc setpoint", 0.0, "float"),
    52: ("Circuit 4 current temp", 999.0, "float"),
    53: ("Circuit 4 demand", 999.0, "float"),
    54: ("Circuit 5 calc setpoint", 0.0, "float"),
    55: ("Circuit 5 current temp", 999.0, "float"),
    56: ("Circuit 5 demand", 999.0, "float"),
    57: ("IBH enabled", "No", "str"),
    58: ("IBH on (T4)", -5, "int"),
    59: ("AHS enabled", "No", "str"),
    60: ("AHS on (T4)", 10, "int"),
    63: ("EcoMax version", "S004.43", "str"),
}


async def main():
    t = GM3SerialTransport('/dev/ttyUSB0', 115200)
    await t.connect()

    print("Capturing broadcast cycle...")

    # Collect all values from one full cycle
    all_vals: dict[int, bytes] = {}
    last_offset = -1
    cycles = 0
    while cycles < 2:
        f = await t.read_frame(timeout=5)
        if not f:
            continue
        if f.cmd == 0x40 and len(f.data) >= 3:
            off = struct.unpack("<H", f.data[1:3])[0]
            if off == 0 and last_offset > 0:
                cycles += 1
            last_offset = off
        elif f.cmd == 0xC0:
            for idx, raw in parse_broadcast_payload(f.data):
                all_vals[idx] = raw

    await t.close()

    print(f"Captured {len(all_vals)} broadcast values\n")

    # For each panel value, search for matches in the broadcast
    for pnum in sorted(PANEL.keys()):
        pname, pval, ptype = PANEL[pnum]

        if ptype == "str":
            # Search for string matches
            matches = []
            for idx, raw in sorted(all_vals.items()):
                if len(raw) > 2 and b'\x00' in raw:
                    try:
                        s = raw[:raw.index(b'\x00')].decode('latin-1')
                        if s and str(pval).lower() in s.lower():
                            matches.append((idx, f'"{s}"'))
                    except:
                        pass
            if matches:
                print(f"  P#{pnum:2d} {pname:40s} = {pval:>12s}  →  {matches}")
            else:
                print(f"  P#{pnum:2d} {pname:40s} = {pval:>12s}  →  (no match)")

        elif ptype == "float":
            # Search for float matches (within 0.5°C)
            matches = []
            for idx, raw in sorted(all_vals.items()):
                if len(raw) == 4:
                    try:
                        fv = struct.unpack("<f", raw)[0]
                        if abs(fv - pval) < 0.5 and fv != 0.0:
                            matches.append((idx, round(fv, 2)))
                    except:
                        pass
            if matches:
                print(f"  P#{pnum:2d} {pname:40s} = {pval:>12.2f}  →  {matches}")
            elif pval == 999.0:
                print(f"  P#{pnum:2d} {pname:40s} = {'999 (N/C)':>12s}  →  (not connected)")
            elif pval == 0.0:
                print(f"  P#{pnum:2d} {pname:40s} = {pval:>12.2f}  →  (zero, many matches)")
            else:
                print(f"  P#{pnum:2d} {pname:40s} = {pval:>12.2f}  →  NO FLOAT MATCH")

        elif ptype == "int":
            # Search for exact int matches in word and byte values
            matches = []
            for idx, raw in sorted(all_vals.items()):
                if len(raw) == 1 and raw[0] == pval:
                    matches.append((idx, f"byte={raw[0]}"))
                elif len(raw) == 2:
                    wv = struct.unpack("<H", raw)[0]
                    if wv == pval:
                        matches.append((idx, f"word={wv}"))
            # Also check as signed for negative values
            if pval < 0:
                target = pval & 0xFF  # signed byte
                for idx, raw in sorted(all_vals.items()):
                    if len(raw) == 1 and raw[0] == target:
                        matches.append((idx, f"sbyte={pval}"))

            if len(matches) <= 10:
                print(f"  P#{pnum:2d} {pname:40s} = {pval:>12d}  →  {matches}")
            else:
                print(f"  P#{pnum:2d} {pname:40s} = {pval:>12d}  →  {len(matches)} matches (common value)")


if __name__ == "__main__":
    asyncio.run(main())
