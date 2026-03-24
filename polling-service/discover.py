"""
Auto-discovery — scan the ecoMAX 360i for all available parameters.

Run this ONCE when setting up a new device to generate device_map.json.
That file is then used by the polling service to know which parameters to read.

Usage:
    python discover.py                          # Scan and save to device_map.json
    python discover.py --port /dev/ttyUSB0      # Specify serial port
    python discover.py --output my_pump.json    # Custom output filename
    python discover.py --max-index 2000         # Scan more indices
"""

import argparse
import asyncio
import json
import logging
import sys

from gm3.transport import GM3SerialTransport
from gm3.device import GM3Device

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("discover")


async def run_discovery(port: str, baudrate: int, output: str, max_index: int):
    transport = GM3SerialTransport(port, baudrate)
    await transport.connect()

    try:
        device = GM3Device(transport)

        # Ping first
        logger.info("Pinging controller...")
        if not await device.ping(timeout=5.0):
            logger.error("No response from controller. Check wiring and baudrate.")
            return

        logger.info("Controller responded. Starting parameter scan...")
        params = await device.discover(max_index=max_index)

        if not params:
            logger.error("No parameters discovered.")
            return

        # Build device map
        device_map = {}
        for p in params:
            device_map[p.slug] = {
                "id": p.id,
                "name_orig": p.name,
                "type": p.type_name,
                "type_id": p.type_id,
                "unit": p.unit,
                "exponent": p.exponent,
                "readable": p.readable,
                "writable": p.writable,
            }

        with open(output, "w") as f:
            json.dump(device_map, f, indent=2, ensure_ascii=False)

        logger.info("Saved %d parameters to %s", len(device_map), output)

        # Print summary
        readable = sum(1 for p in params if p.readable)
        writable = sum(1 for p in params if p.writable)
        print(f"\n{'=' * 60}")
        print(f"Discovery complete: {len(params)} parameters")
        print(f"  Readable: {readable}")
        print(f"  Writable: {writable}")
        print(f"  Saved to: {output}")
        print(f"{'=' * 60}\n")

        # Print first 20 as a preview
        print("First 20 parameters:")
        for p in params[:20]:
            rw = "RW" if p.writable else "R "
            print(f"  [{p.id:4d}] {rw} {p.name:<40s} {p.unit:<6s} ({p.type_name})")
        if len(params) > 20:
            print(f"  ... and {len(params) - 20} more (see {output})")

    finally:
        await transport.close()


def main():
    parser = argparse.ArgumentParser(description="ecoMAX 360i Parameter Discovery")
    parser.add_argument("--port", default="/dev/ttyUSB0", help="Serial port")
    parser.add_argument("--baudrate", type=int, default=115200, help="Baudrate")
    parser.add_argument("--output", default="device_map.json", help="Output file")
    parser.add_argument("--max-index", type=int, default=1500, help="Max param index to scan")
    args = parser.parse_args()

    try:
        asyncio.run(run_discovery(args.port, args.baudrate, args.output, args.max_index))
    except KeyboardInterrupt:
        print("\nStopped.")
        sys.exit(0)


if __name__ == "__main__":
    main()
