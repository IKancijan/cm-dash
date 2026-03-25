"""
CMIO Register — registers a device in Firestore with its hardware/software info
and discovers all other devices on the RS-485 bus.

Run this ONCE when setting up a new device (or again after firmware updates).

1. Listens to broadcast to collect controller info (firmware, serial, etc.)
2. Scans the RS-485 bus for panels, thermostats, and other devices
3. Writes everything to Firestore at devices/{device_id}.info

The "info" field structure:
    {
        "firmware_version": "S004.43",
        "hardware_version": "H2.3.0",
        ...
        "registered_at": "...",
        "device_id": "...",
        "ecosystem": [
            {"address": 100, "type": "panel", ...},
        ]
    }

Usage:
    python register.py                          # Use DEVICE_ID from .env
    python register.py --device-id pump-cabin   # Override device ID
    python register.py --dry-run                # Print info without writing
"""

import argparse
import asyncio
import json
import logging
import os
import struct
import sys
from datetime import datetime, timezone

from dotenv import load_dotenv

from gm3.broadcast import (
    BROADCAST_MAP,
    decode_value,
    parse_broadcast_payload,
)
from gm3.const import (
    ADDR_PI,
    CMD_BROADCAST_DATA,
    CMD_BROADCAST_HEADER,
    CMD_PING,
    RESP_PING,
)
from gm3.protocol import GM3Frame
from gm3.transport import GM3SerialTransport
from scan_bus import parse_ping_response

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("cmio.register")


async def collect_all(
    serial_port: str,
    baudrate: int,
    src_address: int = ADDR_PI,
) -> tuple[dict, list[dict]]:
    """Collect device info from broadcast AND scan the bus for other devices.

    Returns (device_info, ecosystem) where:
    - device_info: controller's firmware/hardware/serial info
    - ecosystem: list of other devices found on the bus
    """
    transport = GM3SerialTransport(serial_port, baudrate)
    await transport.connect()

    info: dict[str, str] = {}
    info_keys = {
        name for _, (name, _, cat) in BROADCAST_MAP.items() if cat == "info"
    }
    bus_devices: dict[int, dict] = {}

    try:
        # Phase 1: Listen to broadcast for controller info + detect panels
        logger.info("Phase 1: Collecting controller info from broadcast...")

        cycles = 0
        last_offset = -1

        while cycles < 5:
            frame = await transport.read_frame(timeout=5.0)
            if not frame:
                continue

            if frame.cmd == CMD_BROADCAST_HEADER and len(frame.data) >= 3:
                offset = struct.unpack("<H", frame.data[1:3])[0]
                if offset == 0 and last_offset > 0:
                    cycles += 1
                    if info_keys.issubset(info.keys()):
                        break
                last_offset = offset

            elif frame.cmd == CMD_BROADCAST_DATA:
                raw_values = parse_broadcast_payload(frame.data)
                for idx, raw in raw_values:
                    mapping = BROADCAST_MAP.get(idx)
                    if not mapping:
                        continue
                    name, vtype, category = mapping
                    if category != "info":
                        continue
                    value = decode_value(raw, vtype)
                    if value is not None:
                        info[name] = value

            # Also catch panel PINGs while we're listening
            elif frame.cmd == CMD_PING and frame.src not in bus_devices:
                bus_devices[frame.src] = {
                    "address": frame.src,
                    "type": "panel",
                }
                logger.info("  Found panel at address %d", frame.src)

        if not info:
            logger.error("No device info received. Check RS-485 connection.")
            return {}, []

        missing = info_keys - info.keys()
        if missing:
            logger.warning("Missing info fields: %s", missing)

        # Phase 2: Active probe for the controller identity
        logger.info("Phase 2: Probing controller for identity...")

        # Drain pending frames
        while await transport.read_frame(timeout=0.1):
            pass

        frame = GM3Frame(dest=1, src=src_address, cmd=CMD_PING)
        await transport.send_frame(frame)

        for _ in range(10):
            resp = await transport.read_frame(timeout=2.0)
            if not resp:
                break
            if resp.cmd == RESP_PING and resp.src == 1:
                controller_ping = parse_ping_response(resp.data)
                # Merge broadcast info into the controller's ecosystem entry
                bus_devices[1] = {
                    "address": 1,
                    "type": "controller",
                    **info,  # firmware_version, hardware_version, serial_number, etc.
                    **controller_ping,  # manufacturer, model, protocol_version
                }
                logger.info("  Controller: %s", controller_ping.get("model", "unknown"))
                break

    finally:
        await transport.close()

    # Build ecosystem list (exclude our own Pi address)
    ecosystem = [
        d for addr, d in sorted(bus_devices.items()) if addr != src_address
    ]

    return info, ecosystem


def write_to_firestore(
    device_id: str,
    ecosystem: list[dict],
    credentials_path: str,
) -> None:
    """Write device info to Firestore at devices/{device_id}.info.

    Controller info (firmware, hardware, serial) lives inside the
    controller's ecosystem entry — not duplicated at the top level.
    """
    from firebase_push import init_firebase
    from firebase_admin import firestore

    init_firebase(credentials_path)
    db = firestore.client()
    device_ref = db.collection("devices").document(device_id)

    doc = {
        "info": {
            "device_id": device_id,
            "registered_at": datetime.now(timezone.utc).isoformat(),
            "ecosystem": ecosystem,
        },
    }

    # Merge so we don't overwrite live sensor data
    device_ref.set(doc, merge=True)
    logger.info("Registered device %s in Firestore", device_id)


def main():
    parser = argparse.ArgumentParser(description="CMIO — Register device in Firestore")
    parser.add_argument("--device-id", type=str, help="Override device ID")
    parser.add_argument("--port", type=str, help="Override serial port path")
    parser.add_argument("--baudrate", type=int, help="Override serial baudrate")
    parser.add_argument("--dry-run", action="store_true", help="Print info without writing to Firestore")
    args = parser.parse_args()

    device_id = args.device_id or os.getenv("DEVICE_ID", "")
    serial_port = args.port or os.getenv("SERIAL_PORT", "/dev/ttyUSB0")
    baudrate = args.baudrate or int(os.getenv("SERIAL_BAUDRATE", "115200"))
    credentials_path = os.getenv("FIREBASE_CREDENTIALS_PATH", "")
    src_address = int(os.getenv("SRC_ADDRESS", str(ADDR_PI)))

    if not device_id:
        logger.error("DEVICE_ID is required. Set it in .env or pass --device-id")
        sys.exit(1)

    # Collect everything
    info, ecosystem = asyncio.run(collect_all(serial_port, baudrate, src_address))
    if not info:
        sys.exit(1)

    print(f"\nEcosystem ({len(ecosystem)} device(s)):")
    print(json.dumps(ecosystem, indent=2))

    if args.dry_run:
        print("\n(dry run — not writing to Firestore)")
        return

    if not credentials_path:
        logger.error("FIREBASE_CREDENTIALS_PATH not set. Cannot write to Firestore.")
        sys.exit(1)

    write_to_firestore(device_id, ecosystem, credentials_path)
    print(f"\nWritten to devices/{device_id}.info in Firestore.")


if __name__ == "__main__":
    main()
