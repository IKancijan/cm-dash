"""
CMCU Reader — hybrid approach for Centrometal control units.

READS:  Passive broadcast parsing — fast, all temps as proper IEEE 754 floats.
WRITES: Active GM3 commands via PING registration + CMD_WRITE_FORCE.

The broadcast stream continuously provides all sensor values without
any commands needed. For writes (changing setpoints, modes, schedules),
we register on the bus and send commands directly.
"""

import asyncio
import logging
from typing import Any, Callable, Awaitable

from gm3.broadcast import BroadcastReader
from gm3.const import ADDR_BOILER, ADDR_PI
from gm3.device import GM3Device
from gm3.transport import GM3SerialTransport

logger = logging.getLogger(__name__)


async def run_reader(
    serial_port: str,
    baudrate: int,
    flush_callback: Callable[[dict[str, Any]], Awaitable[None]],
    flush_interval: int = 10,
    src_address: int = ADDR_PI,
) -> None:
    """Start the hybrid reader: broadcast for reads, active for writes.

    Args:
        serial_port: Path to USB-RS485 adapter
        baudrate: Serial baudrate
        flush_callback: Receives a snapshot dict each flush cycle
        flush_interval: Seconds between Firestore pushes
        src_address: Our RS-485 bus address for write commands
    """
    transport = GM3SerialTransport(serial_port, baudrate)
    await transport.connect()

    try:
        # Broadcast reader for passive data collection
        reader = BroadcastReader(
            transport=transport,
            flush_callback=flush_callback,
            flush_interval=flush_interval,
        )

        logger.info("Starting broadcast reader on %s @ %d baud", serial_port, baudrate)
        await reader.run()

    finally:
        await transport.close()


async def get_write_device(
    transport: GM3SerialTransport,
    device_map_path: str = "device_map.json",
    src_address: int = ADDR_PI,
) -> GM3Device:
    """Get a registered GM3Device for writing parameters.

    Call this when you need to write a value. The device will auto-register
    via PING if needed.
    """
    device = GM3Device(transport, dest=ADDR_BOILER, src=src_address)
    device.load_device_map(device_map_path)
    await device.register()
    return device
