"""
CMIO Bus Scanner — discovers all devices on the RS-485 bus.

Passively listens for PING frames (cmd=0x09) from panels and other devices,
and also captures PING responses (cmd=0x89) from the controller to identify
registered clients.

Usage:
    python scan_bus.py                  # Listen for 30 seconds
    python scan_bus.py --duration 60    # Listen for 60 seconds
    python scan_bus.py --active         # Also send PINGs to common addresses
"""

import argparse
import asyncio
import logging
import os
import struct
import sys
from datetime import datetime, timezone

from dotenv import load_dotenv

from gm3.const import (
    CMD_PING,
    RESP_PING,
    CMD_BROADCAST_HEADER,
    CMD_BROADCAST_DATA,
    ADDR_PI,
)
from gm3.protocol import GM3Frame
from gm3.transport import GM3SerialTransport

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("cmio.scan_bus")


def parse_ping_response(data: bytes) -> dict:
    """Parse the 0x89 PING response payload into device info fields."""
    info = {}
    # Payload is a series of null-terminated strings
    strings = []
    pos = 0
    while pos < len(data):
        end = data.find(b"\x00", pos)
        if end == -1:
            break
        s = data[pos:end].decode("latin-1", errors="replace")
        if s:
            strings.append(s)
        pos = end + 1

    if len(strings) >= 1:
        info["manufacturer"] = strings[0]
    if len(strings) >= 2:
        info["model"] = strings[1]
    if len(strings) >= 3:
        info["serial_number"] = strings[2]
    if len(strings) >= 4:
        info["protocol_version"] = strings[3]
    if len(strings) >= 5:
        info["firmware"] = strings[4]

    return info


async def scan_passive(transport: GM3SerialTransport, duration: int) -> dict:
    """Passively listen for devices on the bus.

    Returns dict of {address: device_info}.
    """
    devices: dict[int, dict] = {}
    end_time = asyncio.get_event_loop().time() + duration

    logger.info("Passive scan: listening for %ds...", duration)

    while asyncio.get_event_loop().time() < end_time:
        frame = await transport.read_frame(timeout=2.0)
        if not frame:
            continue

        # Skip broadcast data frames
        if frame.cmd in (CMD_BROADCAST_HEADER, CMD_BROADCAST_DATA):
            continue

        # Panel sending PING (they ping periodically)
        if frame.cmd == CMD_PING and frame.src not in devices:
            devices[frame.src] = {
                "address": frame.src,
                "type": "panel",
                "seen_at": datetime.now(timezone.utc).isoformat(),
            }
            logger.info("  Found device: src=%d (panel PING)", frame.src)

        # Controller PING response — contains device identity
        if frame.cmd == RESP_PING:
            info = parse_ping_response(frame.data)
            if frame.src not in devices:
                devices[frame.src] = {
                    "address": frame.src,
                    "type": "controller",
                    "seen_at": datetime.now(timezone.utc).isoformat(),
                }
            devices[frame.src].update(info)
            logger.info("  Found controller: src=%d %s", frame.src, info.get("model", ""))

    return devices


async def scan_active(transport: GM3SerialTransport) -> dict:
    """Actively probe common addresses with PING.

    Returns dict of {address: device_info} for addresses that respond.
    """
    devices: dict[int, dict] = {}

    # Common address ranges for GM3 devices
    addresses = list(range(1, 10)) + list(range(32, 40)) + list(range(100, 110))

    logger.info("Active scan: probing %d addresses...", len(addresses))

    for addr in addresses:
        # Drain any pending frames
        while await transport.read_frame(timeout=0.1):
            pass

        frame = GM3Frame(dest=addr, src=ADDR_PI, cmd=CMD_PING)
        await transport.send_frame(frame)

        # Wait for response (skip broadcasts)
        for _ in range(10):
            resp = await transport.read_frame(timeout=1.0)
            if not resp:
                break
            if resp.cmd == RESP_PING and resp.src == addr:
                info = parse_ping_response(resp.data)
                devices[addr] = {
                    "address": addr,
                    "type": "controller" if addr < 10 else "panel",
                    "seen_at": datetime.now(timezone.utc).isoformat(),
                    **info,
                }
                logger.info("  [%d] responds: %s", addr, info.get("model", "unknown"))
                break
            if resp.cmd in (CMD_BROADCAST_HEADER, CMD_BROADCAST_DATA, CMD_PING):
                continue  # skip, keep waiting

        await asyncio.sleep(0.05)

    return devices


async def run(serial_port: str, baudrate: int, duration: int, active: bool):
    transport = GM3SerialTransport(serial_port, baudrate)
    await transport.connect()

    try:
        # Always do passive scan first
        devices = await scan_passive(transport, duration)

        # Optionally do active scan
        if active:
            active_devices = await scan_active(transport)
            for addr, info in active_devices.items():
                if addr not in devices:
                    devices[addr] = info
                else:
                    devices[addr].update(info)

        # Print results
        print(f"\n{'=' * 60}")
        print(f"RS-485 Bus Scan Results — {len(devices)} device(s) found")
        print(f"{'=' * 60}")

        if not devices:
            print("  No devices detected.")
        else:
            for addr in sorted(devices.keys()):
                d = devices[addr]
                print(f"\n  Address {addr}:")
                for k, v in d.items():
                    if k != "address":
                        print(f"    {k}: {v}")

    finally:
        await transport.close()


def main():
    parser = argparse.ArgumentParser(description="CMIO — RS-485 Bus Scanner")
    parser.add_argument("--duration", type=int, default=30, help="Passive listen duration in seconds (default 30)")
    parser.add_argument("--active", action="store_true", help="Also send PINGs to common addresses")
    parser.add_argument("--port", type=str, help="Override serial port path")
    parser.add_argument("--baudrate", type=int, help="Override serial baudrate")
    args = parser.parse_args()

    serial_port = args.port or os.getenv("SERIAL_PORT", "/dev/ttyUSB0")
    baudrate = args.baudrate or int(os.getenv("SERIAL_BAUDRATE", "115200"))

    asyncio.run(run(serial_port, baudrate, args.duration, args.active))


if __name__ == "__main__":
    main()
