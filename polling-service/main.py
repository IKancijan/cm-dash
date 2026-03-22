"""
CM-Dash Polling Service
=======================
Reads sensor data from Centrometal ecoMAX controller via RS-485 (PyPlumIO)
and pushes it to Firebase for the web dashboard.

Runs on Orange Pi 3 with a USB-to-RS485 adapter.

Usage:
    python main.py                  # Run polling loop (default: every 30s)
    python main.py --once           # Single read, print to stdout
    python main.py --interval 60    # Poll every 60 seconds
    python main.py --no-firebase    # Read only, skip Firebase push (for testing)
"""

import argparse
import asyncio
import json
import logging
import os
import sys

from dotenv import load_dotenv

from ecomax_reader import read_ecomax, read_ecomax_continuous
from firebase_push import init_firebase, push_readings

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
        "serial_port": os.getenv("SERIAL_PORT", "/dev/ttyUSB0"),
        "baudrate": int(os.getenv("SERIAL_BAUDRATE", "115200")),
        "poll_interval": int(os.getenv("POLL_INTERVAL", "30")),
        "firebase_credentials": os.getenv("FIREBASE_CREDENTIALS_PATH", ""),
        "firebase_database_url": os.getenv("FIREBASE_DATABASE_URL", ""),
    }


async def run_once(config: dict, use_firebase: bool = True) -> None:
    """Single read from ecoMAX, optionally push to Firebase."""
    readings = await read_ecomax(config["serial_port"], config["baudrate"])
    print(json.dumps(readings, indent=2, default=str))

    if use_firebase and config["firebase_credentials"]:
        init_firebase(config["firebase_credentials"], config["firebase_database_url"])
        await push_readings(readings)
        logger.info("Pushed to Firebase")


async def run_loop(config: dict, use_firebase: bool = True) -> None:
    """Continuous polling loop — keeps RS-485 connection open."""
    if use_firebase and config["firebase_credentials"]:
        init_firebase(config["firebase_credentials"], config["firebase_database_url"])
        callback = push_readings
        logger.info("Firebase enabled — pushing readings each cycle")
    else:
        async def callback(readings):
            print(json.dumps(readings, indent=2, default=str))
        logger.info("Firebase disabled — printing to stdout")

    await read_ecomax_continuous(
        serial_port=config["serial_port"],
        baudrate=config["baudrate"],
        interval=config["poll_interval"],
        callback=callback,
    )


def main():
    parser = argparse.ArgumentParser(description="CM-Dash ecoMAX Polling Service")
    parser.add_argument("--once", action="store_true", help="Single read then exit")
    parser.add_argument("--interval", type=int, help="Override poll interval (seconds)")
    parser.add_argument("--no-firebase", action="store_true", help="Skip Firebase push")
    parser.add_argument("--port", type=str, help="Override serial port path")
    args = parser.parse_args()

    config = get_config()

    if args.interval:
        config["poll_interval"] = args.interval
    if args.port:
        config["serial_port"] = args.port

    use_firebase = not args.no_firebase

    logger.info("CM-Dash Polling Service starting")
    logger.info("  Serial port: %s @ %d baud", config["serial_port"], config["baudrate"])
    logger.info("  Poll interval: %ds", config["poll_interval"])
    logger.info("  Firebase: %s", "enabled" if use_firebase and config["firebase_credentials"] else "disabled")

    try:
        if args.once:
            asyncio.run(run_once(config, use_firebase))
        else:
            asyncio.run(run_loop(config, use_firebase))
    except KeyboardInterrupt:
        logger.info("Stopped by user")
        sys.exit(0)


if __name__ == "__main__":
    main()
