"""
CMIO — Centrometal IO Service
==============================
Reads sensor data from Centrometal control units (CMCU) via RS-485
using the GM3 protocol, and pushes it to Firestore for the web dashboard.

Hybrid architecture:
- READS:  Passive broadcast parsing — controller streams all values as floats
- WRITES: Active GM3 commands via PING registration + CMD_WRITE_FORCE

Each instance runs on a dedicated Raspberry Pi with a USB-to-RS485 adapter.
Multiple instances can run in parallel — each identified by DEVICE_ID.

Setup:
    python register.py                   # Register device info in Firestore (run once)

Usage:
    python main.py                       # Run event-driven reader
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

from cmcu_reader import run_reader
from firebase_push import init_firebase, make_push_callback
from gm3.broadcast import BROADCAST_MAP, BroadcastReader
from gm3.installation import InstallationConfig
from gm3.transport import GM3SerialTransport

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("cmio")


def get_config() -> dict:
    """Load configuration from environment variables."""
    return {
        "device_id": os.getenv("DEVICE_ID", ""),
        "serial_port": os.getenv("SERIAL_PORT", "/dev/ttyUSB0"),
        "baudrate": int(os.getenv("SERIAL_BAUDRATE", "115200")),
        "history_interval": int(os.getenv("HISTORY_INTERVAL", "60")),
        "firebase_credentials": os.getenv("FIREBASE_CREDENTIALS_PATH", ""),
        "src_address": int(os.getenv("SRC_ADDRESS", "200")),
        "api_enabled": os.getenv("API_ENABLED", "false").lower() == "true",
        "api_port": int(os.getenv("API_PORT", "8080")),
        "api_writes_enabled": os.getenv("API_WRITES_ENABLED", "false").lower() == "true",
    }


async def run(config: dict, use_firebase: bool = True) -> None:
    """Start the broadcast reader with Firebase or stdout output."""
    if use_firebase and config["firebase_credentials"]:
        init_firebase(config["firebase_credentials"])
        flush_callback = make_push_callback(config["device_id"])
        logger.info("[%s] Firestore enabled", config["device_id"])
    else:
        async def flush_callback(readings, write_history=False):
            print(json.dumps(readings, indent=2, default=str))
        logger.info("[%s] Firestore disabled — printing to stdout", config["device_id"])

    transport = GM3SerialTransport(config["serial_port"], config["baudrate"])
    await transport.connect()

    try:
        # Load installation config to filter broadcast map
        install_path = os.path.join(os.path.dirname(__file__), "installation.json")
        install_config = InstallationConfig(install_path)
        active_map = install_config.filter_map(BROADCAST_MAP)
        logger.info(
            "Installation config: %d/%d broadcast entries active (circuits=%s)",
            len(active_map), len(BROADCAST_MAP), install_config.circuits,
        )

        reader = BroadcastReader(
            transport=transport,
            flush_callback=flush_callback,
            history_interval=config["history_interval"],
            active_map=active_map,
        )

        # Register write device before broadcast reader claims the transport
        write_device = None
        if config["api_writes_enabled"]:
            from cmcu_reader import get_write_device
            try:
                write_device = await get_write_device(transport)
                logger.info("Write device registered (src=%d)", config["src_address"])
            except Exception:
                logger.warning("Write device registration failed — writes will be unavailable")

        # Start debug API if enabled
        if config["api_enabled"]:
            from api import start_api
            asyncio.create_task(
                start_api(
                    reader,
                    transport,
                    port=config["api_port"],
                    writes_enabled=config["api_writes_enabled"],
                    write_device=write_device,
                )
            )

        logger.info(
            "Starting broadcast reader on %s @ %d baud",
            config["serial_port"],
            config["baudrate"],
        )
        await reader.run()

    finally:
        await transport.close()


def main():
    parser = argparse.ArgumentParser(description="CMIO — Centrometal IO Service")
    parser.add_argument("--history-interval", type=int, help="Seconds between history appends (default 60)")
    parser.add_argument("--no-firebase", action="store_true", help="Skip Firestore, print to stdout")
    parser.add_argument("--port", type=str, help="Override serial port path")
    parser.add_argument("--baudrate", type=int, help="Override serial baudrate")
    parser.add_argument("--device-id", type=str, help="Override device ID")
    args = parser.parse_args()

    config = get_config()

    if args.history_interval:
        config["history_interval"] = args.history_interval
    if args.port:
        config["serial_port"] = args.port
    if args.baudrate:
        config["baudrate"] = args.baudrate
    if args.device_id:
        config["device_id"] = args.device_id

    if not config["device_id"]:
        logger.error("DEVICE_ID is required. Set it in .env or pass --device-id")
        sys.exit(1)

    use_firebase = not args.no_firebase

    logger.info("CMIO starting (broadcast reader)")
    logger.info("  Device ID:       %s", config["device_id"])
    logger.info("  Serial port:     %s @ %d baud", config["serial_port"], config["baudrate"])
    logger.info("  History interval: %ds", config["history_interval"])
    logger.info("  Firestore:       %s", "enabled" if use_firebase and config["firebase_credentials"] else "disabled")
    logger.info("  Debug API:       %s", f"http://0.0.0.0:{config['api_port']}" if config["api_enabled"] else "disabled")

    try:
        asyncio.run(run(config, use_firebase))
    except KeyboardInterrupt:
        logger.info("[%s] Stopped by user", config["device_id"])
        sys.exit(0)


if __name__ == "__main__":
    main()
