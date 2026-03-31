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
from gm3.installation import InstallationConfig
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

# Params to read for installation auto-detection
# (param_id, type_id) — matches device_map.json
INSTALLATION_DETECT_PARAMS = {
    # Circuit active flags (BYTE: 0=inactive, 1=active)
    # Note: Circuit2 and Circuit7 have no "active" param in device map.
    # Circuit2 uses Circuit2State (282), Circuit7 uses thermostat check.
    "circuit1_active": (279, 4),
    "circuit2_state": (282, 4),     # Circuit2State — non-zero = exists
    "circuit3_active": (901, 4),
    "circuit4_active": (987, 4),
    "circuit5_active": (1038, 4),
    "circuit6_active": (781, 4),
    # Subsystem states
    "dhw_state": (102, 4),          # HDWSTATE
    "buffer_state": (182, 4),       # BuforSTATE
    "circulation_state": (432, 4),  # CirculationState
    "energy_settings": (914, 4),    # energySettings
    # HP module on/off
    "hp1_on_off": (1055, 5),        # MOD_ON_OFF
    "hp2_on_off": (1226, 5),        # MOD_ON_OFF2
    "hp3_on_off": (1227, 5),        # MOD_ON_OFF3
    "hp4_on_off": (1228, 5),        # MOD_ON_OFF4
}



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


async def detect_installation(
    transport: GM3SerialTransport,
    src_address: int,
) -> dict[str, Any]:
    """Auto-detect which subsystems are active on this controller.

    Reads key parameters to determine which circuits, DHW, buffer, etc.
    are configured. Returns a dict suitable for InstallationConfig.
    """
    raw: dict[str, Any] = {}
    for name, (param_id, type_id) in INSTALLATION_DETECT_PARAMS.items():
        if param_id is None:
            continue
        val = await read_param(transport, src_address, param_id, type_id)
        raw[name] = val
        if val is not None:
            logger.info("  %s (id=%d) = %s", name, param_id, val)

    # Determine active circuits
    circuits = []
    if raw.get("circuit1_active"):
        circuits.append(1)
    if raw.get("circuit2_state") is not None and raw.get("circuit2_state") != 0:
        circuits.append(2)
    for n in range(3, 7):
        if raw.get(f"circuit{n}_active"):
            circuits.append(n)
    # Circuit 7 has no active flag — omit unless user adds manually

    # Count HP modules
    hp_modules = 0
    if raw.get("hp1_on_off") is not None:
        hp_modules = 1
    if raw.get("hp2_on_off") is not None and raw.get("hp2_on_off") != 0:
        hp_modules = 2
    if raw.get("hp3_on_off") is not None and raw.get("hp3_on_off") != 0:
        hp_modules = 3
    if raw.get("hp4_on_off") is not None and raw.get("hp4_on_off") != 0:
        hp_modules = 4
    if hp_modules == 0:
        hp_modules = 1  # At least 1 HP module on a heat pump controller

    return {
        "circuits": circuits if circuits else [1, 2],  # Sensible default
        "dhw_enabled": raw.get("dhw_state") is not None and raw.get("dhw_state") != 0,
        "buffer_enabled": raw.get("buffer_state") is not None and raw.get("buffer_state") != 0,
        "hp_modules": hp_modules,
        "circulation_enabled": raw.get("circulation_state") is not None and raw.get("circulation_state") != 0,
        "energy_metering": raw.get("energy_settings") is not None and raw.get("energy_settings") != 0,
    }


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
        name for _, (name, _, cat) in BROADCAST_MAP.items() if cat in ("controller", "econet")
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
                    if category not in ("controller", "econet"):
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
            return [], {}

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

        # Note: panel thermostat temps (THERMOSTAT_100-131) are live data,
        # not static info — they belong in the broadcast reader, not here.

        # Phase 4: Auto-detect installation
        logger.info("Phase 4: Detecting installation config...")
        installation = await detect_installation(transport, src_address)
        logger.info("  Detected: %s", json.dumps(installation, indent=2))

    finally:
        await transport.close()

    # Build ecosystem list (exclude our own Pi address)
    ecosystem = [
        d for addr, d in sorted(bus_devices.items()) if addr != src_address
    ]

    return ecosystem, installation


def write_to_firestore(
    device_id: str,
    ecosystem: list[dict],
    installation: dict[str, Any],
    credentials_path: str,
) -> None:
    """Write device info to Firestore at devices/{device_id}."""
    from firebase_push import init_firebase
    from firebase_admin import firestore

    init_firebase(credentials_path)
    db = firestore.client()
    device_ref = db.collection("devices").document(device_id)

    doc = {
        "device_id": device_id,
        "registered_at": datetime.now(timezone.utc).isoformat(),
        "ecosystem": ecosystem,
        "installation": installation,
    }

    device_ref.set(doc)
    logger.info("Registered device %s in Firestore (with installation config)", device_id)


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

    result = asyncio.run(collect_all(serial_port, baudrate, src_address))
    if not result or not result[0]:
        sys.exit(1)

    ecosystem, installation = result

    print(f"\nEcosystem ({len(ecosystem)} device(s)):")
    print(json.dumps(ecosystem, indent=2))

    print(f"\nInstallation config:")
    print(json.dumps(installation, indent=2))

    # Save installation.json locally (used by main.py on next startup)
    install_config = InstallationConfig.from_detected(installation)
    install_path = os.path.join(os.path.dirname(__file__), "installation.json")
    install_config.save(install_path)
    print(f"\nSaved {install_path}")

    if args.dry_run:
        print("\n(dry run — not writing to Firestore)")
        return

    if not credentials_path:
        logger.error("FIREBASE_CREDENTIALS_PATH not set. Cannot write to Firestore.")
        sys.exit(1)

    write_to_firestore(device_id, ecosystem, installation, credentials_path)
    print(f"\nWritten to devices/{device_id} in Firestore.")


if __name__ == "__main__":
    main()
