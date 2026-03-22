"""
ecoMAX Reader — reads all sensor data from ecoMAX controller via PyPlumIO.

Connects over RS-485 (USB adapter) and returns a flat dict of all readings
suitable for pushing to Firebase.
"""

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any

import pyplumio

logger = logging.getLogger(__name__)

# All sensors we want to read from the ecoMAX controller.
# These map to PyPlumIO's internal parameter names.
TEMPERATURE_SENSORS = [
    "heating_temp",
    "return_temp",
    "outside_temp",
    "exhaust_temp",
    "feeder_temp",
    "water_heater_temp",
    "lower_buffer_temp",
    "upper_buffer_temp",
    "solar_temp",
    "fireplace_temp",
]

PERFORMANCE_SENSORS = [
    "heating_power",
    "heating_load",
    "fan_power",
    "flame_intensity",
    "oxygen_level",
    "fuel_level",
    "fuel_consumption",
    "total_fuel_burned",
]

STATUS_SENSORS = [
    "heating_pump",
    "water_heater_pump",
    "circulation_pump",
    "fan",
    "lighter",
    "exhaust_fan",
    "solar_pump",
    "fireplace_pump",
]

TARGET_SENSORS = [
    "heating_target_temp",
    "water_heater_target_temp",
]

ALL_SENSORS = TEMPERATURE_SENSORS + PERFORMANCE_SENSORS + STATUS_SENSORS + TARGET_SENSORS


async def read_ecomax(serial_port: str, baudrate: int = 115200) -> dict[str, Any]:
    """Connect to ecoMAX via RS-485 and read all available sensor data.

    Returns a dict with sensor readings and metadata, e.g.:
    {
        "timestamp": "2026-03-21T14:30:00Z",
        "heating_temp": 45.2,
        "outside_temp": 5.1,
        "heating_pump": True,
        ...
    }

    Sensors that aren't available on the connected device are silently skipped.
    """
    readings: dict[str, Any] = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

    async with pyplumio.open_serial_connection(serial_port, baudrate=baudrate) as conn:
        async with conn.device("ecomax", timeout=10) as ecomax:
            logger.info("Connected to ecoMAX device")

            for sensor in ALL_SENSORS:
                try:
                    value = await ecomax.get(sensor)
                    readings[sensor] = value
                    logger.debug("  %s = %s", sensor, value)
                except (KeyError, asyncio.TimeoutError):
                    logger.debug("  %s — not available, skipping", sensor)

            # Try to read mixer data (up to 5 mixers)
            try:
                mixers = await ecomax.get("mixers")
                for i, mixer in enumerate(mixers):
                    prefix = f"mixer_{i + 1}"
                    for key in ["current_temp", "target_temp", "pump"]:
                        try:
                            value = await mixer.get(key)
                            readings[f"{prefix}_{key}"] = value
                        except (KeyError, asyncio.TimeoutError):
                            pass
            except (KeyError, asyncio.TimeoutError):
                logger.debug("No mixer data available")

    logger.info("Read %d data points from ecoMAX", len(readings) - 1)
    return readings


async def read_ecomax_continuous(
    serial_port: str,
    baudrate: int = 115200,
    interval: int = 30,
    callback=None,
):
    """Keep the connection open and read sensors at a regular interval.

    This is more efficient than connect/disconnect each cycle. The connection
    stays open and we just re-read the values.

    Args:
        serial_port: Path to USB-RS485 adapter, e.g. "/dev/ttyUSB0"
        baudrate: Serial baudrate (default 115200)
        interval: Seconds between reads
        callback: async callable that receives the readings dict each cycle
    """
    async with pyplumio.open_serial_connection(serial_port, baudrate=baudrate) as conn:
        async with conn.device("ecomax", timeout=10) as ecomax:
            logger.info("Connected to ecoMAX — starting continuous read (every %ds)", interval)

            while True:
                readings: dict[str, Any] = {
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }

                for sensor in ALL_SENSORS:
                    try:
                        value = await ecomax.get(sensor)
                        readings[sensor] = value
                    except (KeyError, asyncio.TimeoutError):
                        pass

                # Mixers
                try:
                    mixers = await ecomax.get("mixers")
                    for i, mixer in enumerate(mixers):
                        prefix = f"mixer_{i + 1}"
                        for key in ["current_temp", "target_temp", "pump"]:
                            try:
                                value = await mixer.get(key)
                                readings[f"{prefix}_{key}"] = value
                            except (KeyError, asyncio.TimeoutError):
                                pass
                except (KeyError, asyncio.TimeoutError):
                    pass

                logger.info("Read %d data points", len(readings) - 1)

                if callback:
                    await callback(readings)

                await asyncio.sleep(interval)
