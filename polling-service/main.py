"""
CM-Dash Polling Service
=======================
Reads sensor data from Centrometal ecoMAX controller via RS-485 (PyPlumIO)
and pushes it to Firebase for the web dashboard.

Event-driven architecture:
- PyPlumIO fires callbacks when sensor values change on the RS-485 bus
- on_change filter: only process when value actually differs
- throttle filter: limit per-sensor callback rate
- Flush loop: push latest snapshot to Firebase at a fixed interval,
  but ONLY if something changed since last push

Each instance runs on a dedicated Raspberry Pi with a USB-to-RS485 adapter.
Multiple instances can run in parallel — each identified by DEVICE_ID.

Usage:
    python main.py                       # Run event-driven (default: flush every 10s)
    python main.py --flush-interval 30   # Flush to Firebase every 30s
    python main.py --no-firebase         # Print snapshots to stdout (for testing)
    python main.py --device-id pump-cabin
"""

import argparse
import asyncio
import json
import logging
import os
import sys

from dotenv import load_dotenv

from ecomax_reader import run_event_driven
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
        "throttle_seconds": int(os.getenv("THROTTLE_SECONDS", "5")),
        "firebase_credentials": os.getenv("FIREBASE_CREDENTIALS_PATH", ""),
    }


async def run(config: dict, use_firebase: bool = True) -> None:
    """Start the event-driven reader with Firebase or stdout output."""
    if use_firebase and config["firebase_credentials"]:
        init_firebase(config["firebase_credentials"])
        flush_callback = make_push_callback(config["device_id"])
        logger.info("[%s] Firebase enabled", config["device_id"])
    else:
        async def flush_callback(readings):
            print(json.dumps(readings, indent=2, default=str))
        logger.info("[%s] Firebase disabled — printing to stdout", config["device_id"])

    await run_event_driven(
        serial_port=config["serial_port"],
        baudrate=config["baudrate"],
        flush_callback=flush_callback,
        flush_interval=config["flush_interval"],
        throttle_seconds=config["throttle_seconds"],
    )


def main():
    parser = argparse.ArgumentParser(description="CM-Dash ecoMAX Polling Service")
    parser.add_argument("--flush-interval", type=int, help="Seconds between Firebase pushes")
    parser.add_argument("--throttle", type=int, help="Min seconds between same-sensor updates")
    parser.add_argument("--no-firebase", action="store_true", help="Skip Firebase, print to stdout")
    parser.add_argument("--port", type=str, help="Override serial port path")
    parser.add_argument("--device-id", type=str, help="Override device ID")
    args = parser.parse_args()

    config = get_config()

    if args.flush_interval:
        config["flush_interval"] = args.flush_interval
    if args.throttle:
        config["throttle_seconds"] = args.throttle
    if args.port:
        config["serial_port"] = args.port
    if args.device_id:
        config["device_id"] = args.device_id

    if not config["device_id"]:
        logger.error("DEVICE_ID is required. Set it in .env or pass --device-id")
        sys.exit(1)

    use_firebase = not args.no_firebase

    logger.info("CM-Dash Polling Service starting (event-driven)")
    logger.info("  Device ID:       %s", config["device_id"])
    logger.info("  Serial port:     %s @ %d baud", config["serial_port"], config["baudrate"])
    logger.info("  Flush interval:  %ds", config["flush_interval"])
    logger.info("  Sensor throttle: %ds", config["throttle_seconds"])
    logger.info("  Firebase:        %s", "enabled" if use_firebase and config["firebase_credentials"] else "disabled")

    try:
        asyncio.run(run(config, use_firebase))
    except KeyboardInterrupt:
        logger.info("[%s] Stopped by user", config["device_id"])
        sys.exit(0)


if __name__ == "__main__":
    main()
