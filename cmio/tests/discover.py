"""
Auto-discovery — scan the CMCU for all available parameters.

Run this ONCE when setting up a new device to generate device_map.json.
That file is then used by CMIO to know which parameters to read.

Requires PING registration with a unique src address (default: 200).

Usage (from cmio/):
    python tests/discover.py                          # Save to tests/results/discover/device_map.json
    python tests/discover.py --port /dev/ttyUSB0      # Specify serial port
    python tests/discover.py --output my_pump.json    # Custom output filename
    python tests/discover.py --max-index 2000         # Scan more indices

Output: tests/results/discover/
"""

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from gm3.const import ADDR_BOILER, ADDR_PI
from gm3.transport import GM3SerialTransport
from gm3.device import GM3Device

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("discover")


async def run_discovery(port: str, baudrate: int, output: str, max_index: int, src: int):
    transport = GM3SerialTransport(port, baudrate)
    await transport.connect()

    try:
        device = GM3Device(transport, dest=ADDR_BOILER, src=src)

        logger.info("Registering with controller (src=%d)...", src)
        if not await device.register(timeout=10.0):
            logger.error("Failed to register. Check wiring and baudrate.")
            return

        logger.info("Starting parameter scan...")
        params = await device.discover(max_index=max_index)

        if not params:
            logger.error("No parameters discovered.")
            return

        # Build device map
        device_map = {}
        for p in params:
            # Handle duplicate slugs by appending param ID
            slug = p.slug if p.slug else f"param_{p.id}"
            if slug in device_map:
                slug = f"{slug}_{p.id}"

            device_map[slug] = {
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

        readable = sum(1 for p in params if p.readable)
        writable = sum(1 for p in params if p.writable)
        logger.info("Saved %d parameters to %s", len(device_map), output)
        print(f"\nDiscovery complete: {len(params)} parameters")
        print(f"  Readable: {readable}")
        print(f"  Writable: {writable}")
        print(f"  Saved to: {output}")

    finally:
        await transport.close()


def main():
    parser = argparse.ArgumentParser(description="CMCU Parameter Discovery")
    parser.add_argument("--port", default="/dev/ttyUSB0", help="Serial port")
    parser.add_argument("--baudrate", type=int, default=115200, help="Baudrate")
    default_output = str(Path(__file__).parent / "results" / "discover" / "device_map.json")
    parser.add_argument("--output", default=default_output,
                        help="Output file (default: tests/results/discover/device_map.json)")
    parser.add_argument("--max-index", type=int, default=1500, help="Max param index")
    parser.add_argument("--src", type=int, default=ADDR_PI, help="Our address on the bus")
    args = parser.parse_args()

    try:
        asyncio.run(run_discovery(args.port, args.baudrate, args.output, args.max_index, args.src))
    except KeyboardInterrupt:
        print("\nStopped.")
        sys.exit(0)


if __name__ == "__main__":
    main()
