"""
Diagnostic: capture one full broadcast cycle and highlight values that
likely correspond to missing dashboard fields.

Searches for:
- Compressor frequency (~22Hz range)
- Power (~456W range)
- Fan RPM (~470 range)
- Pressures (~600-920 kPa range)
- Pump/relay booleans
- State values (0-3 range for off/heating/pause/dhw)

Usage (from cmio/):
    python tests/diagnose_broadcast.py
    python tests/diagnose_broadcast.py > tests/results/diagnose_broadcast/output.txt

Output: stdout (redirect to tests/results/diagnose_broadcast/)
"""

import asyncio
import logging
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from gm3.transport import GM3SerialTransport
from gm3.broadcast import parse_broadcast_payload, BROADCAST_MAP

logging.basicConfig(level=logging.INFO, format="%(message)s")


def analyze_value(raw: bytes) -> dict:
    """Return all plausible interpretations of a raw value."""
    n = len(raw)
    result = {"len": n, "hex": raw.hex()}

    if n == 1:
        result["byte"] = raw[0]
    elif n == 2:
        result["word"] = struct.unpack("<H", raw)[0]
        result["int16"] = struct.unpack("<h", raw)[0]
    elif n == 4:
        result["float"] = round(struct.unpack("<f", raw)[0], 2)
        result["dword"] = struct.unpack("<I", raw)[0]

    return result


async def capture(port: str, baudrate: int):
    transport = GM3SerialTransport(port, baudrate)
    await transport.connect()

    try:
        print("Capturing one full broadcast cycle...\n")

        all_values: dict[int, dict] = {}
        last_offset = -1
        cycle_done = False

        while not cycle_done:
            frame = await transport.read_frame(timeout=5.0)
            if not frame:
                continue

            if frame.cmd == 0x40 and len(frame.data) >= 3:
                offset = struct.unpack("<H", frame.data[1:3])[0]
                if offset == 0 and last_offset > 0:
                    cycle_done = True
                last_offset = offset

            elif frame.cmd == 0xC0:
                raw_values = parse_broadcast_payload(frame.data)
                for idx, raw in raw_values:
                    all_values[idx] = analyze_value(raw)

        # Now analyze and display
        print(f"Total values captured: {len(all_values)}\n")

        # 1. Find potential compressor frequency (float near 0-120)
        print("=" * 70)
        print("POTENTIAL COMPRESSOR FREQUENCY (float 0-120 Hz)")
        print("=" * 70)
        for idx in sorted(all_values):
            v = all_values[idx]
            if "float" in v and 0 < v["float"] < 120 and v["float"] != round(v["float"]):
                mapped = "  ← MAPPED" if idx in BROADCAST_MAP else ""
                print(f"  [{idx:4d}] float={v['float']:8.2f}{mapped}")

        # 2. Find potential power values (word/float near 100-2000)
        print(f"\n{'=' * 70}")
        print("POTENTIAL POWER / RPM / PRESSURE (word 100-2000)")
        print("=" * 70)
        for idx in sorted(all_values):
            v = all_values[idx]
            if "word" in v and 100 < v["word"] < 2000 and idx not in BROADCAST_MAP:
                print(f"  [{idx:4d}] word={v['word']:6d}")

        # 3. Find booleans that are ON (byte=1)
        print(f"\n{'=' * 70}")
        print("BOOLEAN ON VALUES (byte=1)")
        print("=" * 70)
        on_indices = []
        for idx in sorted(all_values):
            v = all_values[idx]
            if v.get("byte") == 1 and idx not in BROADCAST_MAP:
                on_indices.append(idx)
        print(f"  Indices with value=1: {on_indices}")

        # 4. Small integers (0-10) that could be state/mode
        print(f"\n{'=' * 70}")
        print("SMALL INTEGERS 1-10 (potential states/modes)")
        print("=" * 70)
        for idx in sorted(all_values):
            v = all_values[idx]
            if v.get("byte") is not None and 1 < v["byte"] <= 10 and idx not in BROADCAST_MAP:
                print(f"  [{idx:4d}] byte={v['byte']}")
            if v.get("word") is not None and 1 < v["word"] <= 10 and idx not in BROADCAST_MAP:
                print(f"  [{idx:4d}] word={v['word']}")

        # 5. All floats in range 5-100 (temps, percentages, etc)
        print(f"\n{'=' * 70}")
        print("ALL FLOATS 5-100 (unmapped temps, percentages)")
        print("=" * 70)
        for idx in sorted(all_values):
            v = all_values[idx]
            if "float" in v and 5 < v["float"] < 100 and idx not in BROADCAST_MAP:
                print(f"  [{idx:4d}] float={v['float']:8.2f}")

        # 6. Words near display values: 22(Hz), 456(W), 470(RPM), 610(kPa), 920(kPa)
        print(f"\n{'=' * 70}")
        print("WORDS NEAR DISPLAY VALUES (22, 456, 470, 610, 920)")
        print("=" * 70)
        targets = [22, 456, 470, 610, 920]
        for idx in sorted(all_values):
            v = all_values[idx]
            if "word" in v:
                for t in targets:
                    if abs(v["word"] - t) < 50:
                        print(f"  [{idx:4d}] word={v['word']:6d}  (near {t})")

        # 7. Dump everything in block 0 index 40-90 (the gap between temps and block 100)
        print(f"\n{'=' * 70}")
        print("BLOCK 0, INDICES 40-90 (unexplored region)")
        print("=" * 70)
        for idx in range(40, 91):
            if idx in all_values:
                v = all_values[idx]
                mapped = " ← MAPPED" if idx in BROADCAST_MAP else ""
                if "float" in v and v["float"] != 0:
                    print(f"  [{idx:4d}] float={v['float']:10.2f}  hex={v['hex']}{mapped}")
                elif "word" in v and v["word"] != 0:
                    print(f"  [{idx:4d}] word={v['word']:6d}        hex={v['hex']}{mapped}")
                elif "byte" in v and v["byte"] != 0:
                    print(f"  [{idx:4d}] byte={v['byte']:3d}          hex={v['hex']}{mapped}")

    finally:
        await transport.close()


def main():
    try:
        asyncio.run(capture("/dev/ttyUSB0", 115200))
    except KeyboardInterrupt:
        print("\nStopped.")
        sys.exit(0)


if __name__ == "__main__":
    main()
