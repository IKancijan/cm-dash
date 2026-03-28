"""
Capture and decode CMCU broadcast frames.

The controller continuously broadcasts all parameter values in a cycle of
0x40 (header) + 0xC0 (data) frame pairs, with parameter offsets 0, 100, 200, etc.

Encoding rules (reverse-engineered):
- Bytes 0xC1 and 0xC2 are VALUE SEPARATORS (not type markers)
- After a separator, all bytes until the next separator = one value (variable length)
- Bytes that are NOT 0xC1/0xC2 and appear between separated values = individual
  1-byte parameters (BOOL/BYTE), one per byte
- 0xC0 is NOT a separator — it's a regular data byte (appears in IEEE 754 floats)

Value interpretation by length:
- 1 byte:  BYTE/BOOL (0-255)
- 2 bytes: WORD (unsigned 16-bit LE)
- 4 bytes: FLOAT (IEEE 754 LE) or DWORD — show both
- N bytes with null: null-terminated STRING
- Other:   RAW hex

Usage (from cmio/):
    python tests/capture_broadcast.py
    python tests/capture_broadcast.py --port /dev/ttyUSB0 --cycles 2
    python tests/capture_broadcast.py > tests/results/capture_broadcast/output.txt

Output: stdout (redirect to tests/results/capture_broadcast/)
"""

import argparse
import asyncio
import logging
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from gm3.transport import GM3SerialTransport

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("capture")


def parse_broadcast_values(data: bytes) -> list[tuple[str, int, str]]:
    """Parse a 0xC0 broadcast payload into (separator, param_index, display_string) tuples.

    Returns a list of (marker, index, formatted_value) for each parameter found.
    """
    if len(data) < 3:
        return []

    results = []
    # Header: marker_byte(1) + offset(2 LE)
    base_offset = struct.unpack("<H", data[1:3])[0]
    pos = 3
    param_idx = base_offset

    while pos < len(data):
        byte = data[pos]

        if byte in (0xC1, 0xC2):
            # Separator: collect all bytes until next separator
            marker = "c1" if byte == 0xC1 else "c2"
            pos += 1
            value_start = pos

            # Read until next c1/c2 or end of data
            while pos < len(data) and data[pos] not in (0xC1, 0xC2):
                pos += 1

            value_bytes = data[value_start:pos]
            display = format_value(value_bytes)
            results.append((marker, param_idx, display))
            param_idx += 1

        else:
            # Bare byte: individual BYTE/BOOL parameter
            results.append(("  ", param_idx, f"BYTE  {byte:3d}  (0x{byte:02X})"))
            param_idx += 1
            pos += 1

    return results


def format_value(raw: bytes) -> str:
    """Format a raw value with all plausible interpretations."""
    n = len(raw)

    if n == 0:
        return "EMPTY"

    if n == 1:
        v = raw[0]
        return f"BYTE  {v:3d}  (0x{v:02X})"

    # Check for null-terminated string (has null byte, and bytes before it are printable)
    null_pos = raw.find(b"\x00")
    if null_pos > 0:
        before_null = raw[:null_pos]
        if all(0x20 <= b < 0x7F for b in before_null):
            s = before_null.decode("ascii")
            return f'STR   "{s}"'

    if n == 2:
        word = struct.unpack("<H", raw)[0]
        sword = struct.unpack("<h", raw)[0]
        return f"WORD  {word:5d}  (signed: {sword})"

    if n == 4:
        dword = struct.unpack("<I", raw)[0]
        fval = struct.unpack("<f", raw)[0]
        # Show float if it looks reasonable (not NaN, not huge)
        if -1000 < fval < 10000 and fval == fval:  # fval == fval filters NaN
            return f"FLOAT {fval:10.2f}  (raw: 0x{dword:08X})"
        else:
            return f"DWORD {dword:10d}  (0x{dword:08X})"

    # Longer values: show hex
    return f"RAW   [{n}B] {raw.hex()}"


async def capture(port: str, baudrate: int, cycles: int):
    transport = GM3SerialTransport(port, baudrate)
    await transport.connect()

    try:
        print(f"Listening on {port} @ {baudrate} baud...")
        print(f"Capturing {cycles} full broadcast cycle(s).\n")

        cycle_count = 0
        last_offset = -1
        current_offset = 0

        while cycle_count < cycles:
            frame = await transport.read_frame(timeout=5.0)
            if not frame:
                print("  (timeout — no data)")
                continue

            if frame.cmd == 0x40:
                # Header frame — extract offset for next data frame
                if len(frame.data) >= 3:
                    current_offset = struct.unpack("<H", frame.data[1:3])[0]

                    if current_offset == 0 and last_offset > 0:
                        cycle_count += 1
                        if cycle_count >= cycles:
                            break
                        print(f"\n{'=' * 70}")
                        print(f" NEW CYCLE #{cycle_count + 1}")
                        print(f"{'=' * 70}")

                    last_offset = current_offset
                    print(f"\n--- Block offset={current_offset} ---")

            elif frame.cmd == 0xC0:
                # Data frame — parse values
                values = parse_broadcast_values(frame.data)
                for marker, idx, display in values:
                    print(f"  [{idx:4d}] ({marker}) {display}")

    finally:
        await transport.close()


def main():
    parser = argparse.ArgumentParser(description="Capture CMCU broadcasts")
    parser.add_argument("--port", default="/dev/ttyUSB0")
    parser.add_argument("--baudrate", type=int, default=115200)
    parser.add_argument("--cycles", type=int, default=1, help="Full cycles to capture")
    args = parser.parse_args()

    try:
        asyncio.run(capture(args.port, args.baudrate, args.cycles))
    except KeyboardInterrupt:
        print("\nStopped.")
        sys.exit(0)


if __name__ == "__main__":
    main()
