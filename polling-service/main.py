"""
CM-Dash Polling Service
=======================
Reads sensor data from Centrometal ecoMAX 360i controller via RS-485
using the GM3 protocol, and pushes it to Firestore for the web dashboard.

Architecture:
- GM3 protocol over RS-485 (USB adapter) to ecoMAX controller
- Reads all parameters from device_map.json every N seconds
- Only pushes to Firestore when values have actually changed
- Each instance identified by DEVICE_ID (multi-device support)

Each instance runs on a dedicated Raspberry Pi with a USB-to-RS485 adapter.

Usage:
    python main.py                       # Run (default: read every 10s)
    python main.py --flush-interval 30   # Read every 30s
    python main.py --no-firebase         # Print to stdout (for testing)
    python main.py --device-id pump-cabin
"""

import argparse
import asyncio
import json
import logging
import os
import sys

from dotenv import load_dotenv

from ecomax_reader import run_polling
from firebase_push import init_firebase, make_push_callback

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("cm-dash")


def get_config() -> dict:
    """Load configuration from environment variables."""
    return {
        "device_id": os.getenv("DEVICE_ID", ""),
        "serial_port": os.getenv("SERIAL_PORT", "/dev/ttyUSB0"),
        "baudrate": int(os.getenv("SERIAL_BAUDRATE", "115200")),
        "flush_interval": int(os.getenv("FLUSH_INTERVAL", "10")),
        "firebase_credentials": os.getenv("FIREBASE_CREDENTIALS_PATH", ""),
        "device_map": os.getenv("DEVICE_MAP_PATH", "device_map.json"),
        "src_address": int(os.getenv("SRC_ADDRESS", "200")),
    }


async def run(config: dict, use_firebase: bool = True) -> None:
    """Start the reader with Firebase or stdout output."""
    if use_firebase and config["firebase_credentials"]:
        init_firebase(config["firebase_credentials"])
        flush_callback = make_push_callback(config["device_id"])
        logger.info("[%s] Firestore enabled", config["device_id"])
    else:
        async def flush_callback(readings):
            print(json.dumps(readings, indent=2, default=str))
        logger.info("[%s] Firestore disabled — printing to stdout", config["device_id"])

    await run_polling(
        serial_port=config["serial_port"],
        baudrate=config["baudrate"],
        flush_callback=flush_callback,
        flush_interval=config["flush_interval"],
        device_map_path=config["device_map"],
        src_address=config["src_address"],
    )


def main():
    parser = argparse.ArgumentParser(description="CM-Dash ecoMAX Polling Service")
    parser.add_argument("--flush-interval", type=int, help="Seconds between read cycles")
    parser.add_argument("--no-firebase", action="store_true", help="Skip Firestore, print to stdout")
    parser.add_argument("--port", type=str, help="Override serial port path")
    parser.add_argument("--baudrate", type=int, help="Override serial baudrate")
    parser.add_argument("--device-id", type=str, help="Override device ID")
    parser.add_argument("--device-map", type=str, help="Path to device_map.json")
    args = parser.parse_args()

    config = get_config()

    if args.flush_interval:
        config["flush_interval"] = args.flush_interval
    if args.port:
        config["serial_port"] = args.port
    if args.baudrate:
        config["baudrate"] = args.baudrate
    if args.device_id:
        config["device_id"] = args.device_id
    if args.device_map:
        config["device_map"] = args.device_map

    if not config["device_id"]:
        logger.error("DEVICE_ID is required. Set it in .env or pass --device-id")
        sys.exit(1)

    use_firebase = not args.no_firebase

    logger.info("CM-Dash Polling Service starting (GM3 protocol)")
    logger.info("  Device ID:       %s", config["device_id"])
    logger.info("  Serial port:     %s @ %d baud", config["serial_port"], config["baudrate"])
    logger.info("  Flush interval:  %ds", config["flush_interval"])
    logger.info("  Device map:      %s", config["device_map"])
    logger.info("  Firestore:       %s", "enabled" if use_firebase and config["firebase_credentials"] else "disabled")

    try:
        asyncio.run(run(config, use_firebase))
    except KeyboardInterrupt:
        logger.info("[%s] Stopped by user", config["device_id"])
        sys.exit(0)


if __name__ == "__main__":
    main()
