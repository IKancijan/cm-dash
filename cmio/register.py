"""
CMIO Register — registers a device in Firestore with its hardware/software info.

Run this ONCE when setting up a new device (or again after firmware updates).
Listens to one broadcast cycle to collect device info, then writes it to
Firestore at devices/{device_id} as a top-level document field "info".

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
from gm3.const import CMD_BROADCAST_DATA, CMD_BROADCAST_HEADER
from gm3.transport import GM3SerialTransport

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("cmio.register")


async def collect_device_info(serial_port: str, baudrate: int) -> dict:
    """Listen to broadcast until we have all info fields, then return them."""
    transport = GM3SerialTransport(serial_port, baudrate)
    await transport.connect()

    info: dict[str, str] = {}
    info_keys = {
        name for _, (name, _, cat) in BROADCAST_MAP.items() if cat == "info"
    }

    logger.info("Listening for device info on %s @ %d baud...", serial_port, baudrate)

    cycles = 0
    last_offset = -1

    try:
        while cycles < 5:  # Give it up to 5 cycles to collect all info
            frame = await transport.read_frame(timeout=5.0)
            if not frame:
                continue

            if frame.cmd == CMD_BROADCAST_HEADER and len(frame.data) >= 3:
                offset = struct.unpack("<H", frame.data[1:3])[0]
                if offset == 0 and last_offset > 0:
                    cycles += 1
                    if info_keys.issubset(info.keys()):
                        break  # Got everything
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
    finally:
        await transport.close()

    if not info:
        logger.error("No device info received. Check RS-485 connection.")
        return {}

    missing = info_keys - info.keys()
    if missing:
        logger.warning("Missing info fields (not broadcast): %s", missing)

    return info


def write_to_firestore(device_id: str, info: dict, credentials_path: str) -> None:
    """Write device info to Firestore at devices/{device_id}."""
    from firebase_push import init_firebase
    from firebase_admin import firestore

    init_firebase(credentials_path)
    db = firestore.client()
    device_ref = db.collection("devices").document(device_id)

    doc = {
        "info": {
            **info,
            "registered_at": datetime.now(timezone.utc).isoformat(),
            "device_id": device_id,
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

    if not device_id:
        logger.error("DEVICE_ID is required. Set it in .env or pass --device-id")
        sys.exit(1)

    # Collect info from broadcast
    info = asyncio.run(collect_device_info(serial_port, baudrate))
    if not info:
        sys.exit(1)

    print("\nDevice info collected:")
    print(json.dumps(info, indent=2))

    if args.dry_run:
        print("\n(dry run — not writing to Firestore)")
        return

    if not credentials_path:
        logger.error("FIREBASE_CREDENTIALS_PATH not set. Cannot write to Firestore.")
        sys.exit(1)

    write_to_firestore(device_id, info, credentials_path)
    print(f"\nRegistered as devices/{device_id}/info in Firestore.")


if __name__ == "__main__":
    main()
