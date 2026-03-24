"""
Capture and decode ecoMAX 360i broadcast frames.

The controller continuously broadcasts all parameter values without
being asked. This script captures those frames and attempts to decode them.

Usage:
    python capture_broadcast.py
    python capture_broadcast.py --port /dev/ttyUSB0 --cycles 3
"""

import argparse
import asyncio
import logging
import struct
import sys

from gm3.transport import GM3SerialTransport

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("capture")

# Known value type markers from the broadcast data
# 0xC1 = 4-byte value (LONG_INT or DWORD)
# 0xC2 = 2-byte value (INT or WORD)
# 0xC0 = special/string


def decode_broadcast_payload(data: bytes, base_offset: int) -> dict:
    """Attempt to decode a 0xC0 broadcast payload.

    The payload starts with 3 bytes: [0x64, offset_lo, offset_hi]
    followed by a sequence of typed values.
    """
    if len(data) < 3:
        return {}

    readings = {}
    marker = data[0]  # usually 0x64 (100 decimal)
    offset = struct.unpack("<H", data[1:3])[0]

    pos = 3
    param_idx = base_offset
    values = []

    while pos < len(data):
        type_byte = data[pos]
        pos += 1

        if type_byte == 0xC2:
            # 2-byte value (WORD / INT)
            if pos + 2 > len(data):
                break
            val = struct.unpack("<H", data[pos : pos + 2])[0]
            values.append(("WORD", param_idx, val))
            pos += 2
            param_idx += 1

        elif type_byte == 0xC1:
            # 4-byte value (DWORD / LONG_INT)
            if pos + 4 > len(data):
                break
            # Try both int and float interpretations
            val_int = struct.unpack("<I", data[pos : pos + 4])[0]
            val_float = struct.unpack("<f", data[pos : pos + 4])[0]
            values.append(("DWORD", param_idx, val_int, val_float))
            pos += 4
            param_idx += 1

        elif type_byte == 0xC0:
            # String (null-terminated) or special
            end = data.find(b"\x00", pos)
            if end == -1:
                # Take remaining as raw
                raw = data[pos:]
                values.append(("RAW", param_idx, raw.hex()))
                break
            else:
                s = data[pos:end].decode("latin-1", errors="replace")
                values.append(("STR", param_idx, s))
                pos = end + 1
                param_idx += 1

        elif type_byte in (0x00, 0x01):
            # Possible boolean or inline byte
            values.append(("BOOL", param_idx, type_byte))
            param_idx += 1

        else:
            # Unknown — try to continue, treat as single byte value
            values.append(("BYTE?", param_idx, type_byte))
            param_idx += 1

    return values


async def capture(port: str, baudrate: int, cycles: int):
    transport = GM3SerialTransport(port, baudrate)
    await transport.connect()

    try:
        print(f"Listening on {port} @ {baudrate} baud...")
        print(f"Capturing {cycles} full broadcast cycle(s).\n")

        cycle_count = 0
        last_offset = -1

        while cycle_count < cycles:
            frame = await transport.read_frame(timeout=5.0)
            if not frame:
                print("  (timeout)")
                continue

            if frame.cmd == 0x40:
                # Header/announcement frame
                if len(frame.data) >= 3:
                    offset = struct.unpack("<H", frame.data[1:3])[0]
                    if offset == 0 and last_offset > 0:
                        cycle_count += 1
                        if cycle_count >= cycles:
                            break
                        print(f"\n{'='*60}")
                        print(f"NEW CYCLE #{cycle_count + 1}")
                        print(f"{'='*60}")
                    last_offset = offset
                    print(f"\n--- Block offset={offset} ---")

            elif frame.cmd == 0xC0:
                # Data payload
                if len(frame.data) >= 3:
                    base_offset = struct.unpack("<H", frame.data[1:3])[0]
                    values = decode_broadcast_payload(frame.data, base_offset)
                    for v in values:
                        if v[0] == "STR":
                            print(f"  [{v[1]:4d}] {v[0]:6s} = \"{v[2]}\"")
                        elif v[0] == "DWORD":
                            # Show float if it looks like a reasonable temperature
                            f_val = v[3]
                            if -100 < f_val < 1000 and f_val != 0:
                                print(f"  [{v[1]:4d}] {v[0]:6s} = {v[2]:10d}  (float: {f_val:.2f})")
                            else:
                                print(f"  [{v[1]:4d}] {v[0]:6s} = {v[2]:10d}")
                        elif v[0] == "WORD":
                            print(f"  [{v[1]:4d}] {v[0]:6s} = {v[2]:5d}")
                        elif v[0] == "BOOL":
                            print(f"  [{v[1]:4d}] {v[0]:6s} = {v[2]}")
                        else:
                            print(f"  [{v[1]:4d}] {v[0]:6s} = {v[2]}")

    finally:
        await transport.close()


def main():
    parser = argparse.ArgumentParser(description="Capture ecoMAX 360i broadcasts")
    parser.add_argument("--port", default="/dev/ttyUSB0")
    parser.add_argument("--baudrate", type=int, default=115200)
    parser.add_argument("--cycles", type=int, default=1, help="Number of full cycles to capture")
    args = parser.parse_args()

    try:
        asyncio.run(capture(args.port, args.baudrate, args.cycles))
    except KeyboardInterrupt:
        print("\nStopped.")
        sys.exit(0)


if __name__ == "__main__":
    main()
