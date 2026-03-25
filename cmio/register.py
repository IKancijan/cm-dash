"""
CMIO Register — registers a device in Firestore with its hardware/software info
and discovers all other devices on the RS-485 bus.

Run this ONCE when setting up a new device (or again after firmware updates).

1. Listens to broadcast to collect controller info (firmware, serial, etc.)
2. Scans the RS-485 bus for panels, thermostats, and other devices
3. Reads controller params to enrich panel/module data
4. Writes everything to Firestore at devices/{device_id}.info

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
from typing import Any, Optional

from dotenv import load_dotenv

from gm3.broadcast import (
    BROADCAST_MAP,
    decode_value,
    parse_broadcast_payload,
)
from gm3.const import (
    ADDR_BOILER,
    ADDR_PI,
    CMD_BROADCAST_DATA,
    CMD_BROADCAST_HEADER,
    CMD_PING,
    CMD_READ_VAL,
    RESP_PING,
    RESP_READ_VAL,
    TYPE_MAP,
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

# Controller params to read for ecosystem enrichment
# (param_id, name, type_id) — type_id from discovery output
ECOSYSTEM_PARAMS = {
    "panels_detected": (404, 6),     # DWORD — bitmask of detected panels
    "client_id": (375, 5),           # WORD — registered client ID
    "econet_ver": (350, 12),         # STRING — ecoNET firmware version
    "econet_module_state": (389, 4), # BYTE — module state
    "module_b_hw_version": (393, 7), # FLOAT
    "module_b_fw_version": (394, 7), # FLOAT
    "module_c_hw_version": (396, 7), # FLOAT
    "module_c_fw_version": (397, 7), # FLOAT
    "module_b_c_available": (392, 4),  # BYTE — available expansion devices
}

# Thermostat params: address 100-131 → param IDs 524-555
THERMOSTAT_BASE_ADDR = 100
THERMOSTAT_BASE_PARAM = 524


async def read_param(
    transport: GM3SerialTransport,
    src: int,
    param_id: int,
    type_id: int,
) -> Optional[Any]:
    """Read a single param using format 3 (session + param_id)."""
    payload = struct.pack("<HH", 1, param_id)
    frame = GM3Frame(dest=ADDR_BOILER, src=src, cmd=CMD_READ_VAL, data=payload)
    await transport.send_frame(frame)

    for _ in range(10):
        resp = await transport.read_frame(timeout=2.0)
        if not resp:
            return None
        if resp.cmd == RESP_READ_VAL and len(resp.data) >= 6:
            resp_id = struct.unpack("<H", resp.data[2:4])[0]
            if resp_id == param_id:
                raw = resp.data[4:]
                return decode_raw(raw, type_id)
        # Skip broadcasts
        if resp.cmd in (CMD_BROADCAST_HEADER, CMD_BROADCAST_DATA, CMD_PING):
            continue
    return None


def decode_raw(raw: bytes, type_id: int) -> Any:
    """Decode raw bytes based on GM3 type ID."""
    if type_id == 12:  # STRING
        null = raw.find(b"\x00")
        if null >= 0:
            return raw[:null].decode("latin-1", errors="replace")
        return raw.decode("latin-1", errors="replace")

    type_info = TYPE_MAP.get(type_id)
    if not type_info:
        return raw.hex()

    _, fmt, size = type_info
    if fmt and len(raw) >= size:
        val = struct.unpack(fmt, raw[:size])[0]
        if type_id == 7:  # FLOAT
            return round(val, 2)
        return val

    # Fallback: try as unsigned int
    if len(raw) == 2:
        return struct.unpack("<H", raw)[0]
    if len(raw) == 4:
        return struct.unpack("<I", raw)[0]
    return raw.hex()


async def collect_all(
    serial_port: str,
    baudrate: int,
    src_address: int = ADDR_PI,
) -> list[dict]:
    """Collect device info from broadcast, scan bus, read enrichment params.

    Returns ecosystem list with all devices and their details.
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

            # Catch panel PINGs while listening
            elif frame.cmd == CMD_PING and frame.src not in bus_devices:
                bus_devices[frame.src] = {
                    "address": frame.src,
                    "type": "panel",
                }
                logger.info("  Found panel at address %d", frame.src)

        if not info:
            logger.error("No device info received. Check RS-485 connection.")
            return []

        # Phase 2: Active probe for controller identity
        logger.info("Phase 2: Probing controller...")

        while await transport.read_frame(timeout=0.1):
            pass

        frame = GM3Frame(dest=ADDR_BOILER, src=src_address, cmd=CMD_PING)
        await transport.send_frame(frame)

        for _ in range(10):
            resp = await transport.read_frame(timeout=2.0)
            if not resp:
                break
            if resp.cmd == RESP_PING and resp.src == ADDR_BOILER:
                controller_ping = parse_ping_response(resp.data)
                bus_devices[ADDR_BOILER] = {
                    "address": ADDR_BOILER,
                    "type": "controller",
                    **info,
                    **controller_ping,
                }
                logger.info("  Controller: %s", controller_ping.get("model", "unknown"))
                break

        # Phase 3: Read enrichment params from controller
        logger.info("Phase 3: Reading ecosystem params from controller...")

        # Read general ecosystem params
        extra: dict[str, Any] = {}
        for name, (param_id, type_id) in ECOSYSTEM_PARAMS.items():
            val = await read_param(transport, src_address, param_id, type_id)
            if val is not None and val != 0:
                extra[name] = val
                logger.info("  %s = %s", name, val)

        # Add extra params to controller entry
        if ADDR_BOILER in bus_devices and extra:
            bus_devices[ADDR_BOILER].update(extra)

        # Read thermostat temps for detected panels
        logger.info("Phase 4: Reading thermostat data for panels...")
        for addr, device in list(bus_devices.items()):
            if device.get("type") != "panel":
                continue
            if THERMOSTAT_BASE_ADDR <= addr <= THERMOSTAT_BASE_ADDR + 31:
                param_id = THERMOSTAT_BASE_PARAM + (addr - THERMOSTAT_BASE_ADDR)
                temp = await read_param(transport, src_address, param_id, 7)  # FLOAT
                if temp is not None:
                    device["thermostat_temp"] = temp
                    device["thermostat_param_id"] = param_id
                    logger.info("  Panel %d thermostat temp: %s°C", addr, temp)

    finally:
        await transport.close()

    # Build ecosystem list (exclude our own Pi address)
    ecosystem = [
        d for addr, d in sorted(bus_devices.items()) if addr != src_address
    ]

    return ecosystem


def write_to_firestore(
    device_id: str,
    ecosystem: list[dict],
    credentials_path: str,
) -> None:
    """Write device info to Firestore at devices/{device_id}.info."""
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

    ecosystem = asyncio.run(collect_all(serial_port, baudrate, src_address))
    if not ecosystem:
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
