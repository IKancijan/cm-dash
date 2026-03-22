"""
ecoMAX Reader — event-driven sensor data from ecoMAX controller via PyPlumIO.

Instead of polling on an interval, we subscribe to sensor changes.
PyPlumIO fires callbacks only when values actually change.

We use filters to control Firebase write frequency:
- on_change: only fire when value differs from previous
- throttle: limit callback frequency (avoid flooding Firebase)
"""

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any, Callable, Awaitable

import pyplumio
from pyplumio.filters import on_change, throttle

logger = logging.getLogger(__name__)

# Sensors to subscribe to, grouped by type.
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


class EcoMaxCollector:
    """Collects sensor values via event callbacks and provides snapshots.

    Subscribes to all available sensors on the ecoMAX device. Each value
    is updated in-place as changes arrive. The `snapshot()` method returns
    the current state of all collected values.

    A periodic flush callback pushes the latest snapshot to Firebase
    (or any other sink) at a configurable interval.
    """

    def __init__(
        self,
        flush_callback: Callable[[dict[str, Any]], Awaitable[None]],
        flush_interval: int = 10,
        throttle_seconds: int = 5,
    ):
        """
        Args:
            flush_callback: Async function called with a snapshot dict each flush cycle.
            flush_interval: Seconds between Firebase pushes.
            throttle_seconds: Minimum seconds between processing the same sensor's updates.
        """
        self.flush_callback = flush_callback
        self.flush_interval = flush_interval
        self.throttle_seconds = throttle_seconds
        self._values: dict[str, Any] = {}
        self._updated = False

    def snapshot(self) -> dict[str, Any]:
        """Return a copy of all current sensor values with a timestamp."""
        return {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            **self._values,
        }

    def _make_sensor_callback(self, sensor_name: str):
        """Create an async callback for a specific sensor."""

        async def _on_value(value) -> None:
            self._values[sensor_name] = value
            self._updated = True
            logger.debug("  %s = %s", sensor_name, value)

        return _on_value

    async def subscribe_all(self, ecomax) -> int:
        """Subscribe to all available sensors on the device.

        Returns the number of sensors successfully subscribed.
        """
        subscribed = 0

        for sensor in ALL_SENSORS:
            try:
                callback = self._make_sensor_callback(sensor)
                filtered = throttle(on_change(callback), seconds=self.throttle_seconds)
                ecomax.subscribe(sensor, filtered)
                subscribed += 1
            except (KeyError, ValueError) as e:
                logger.debug("  %s — not available: %s", sensor, e)

        # Try mixer subscriptions
        try:
            mixers = await ecomax.get("mixers")
            for i, mixer in enumerate(mixers):
                prefix = f"mixer_{i + 1}"
                for key in ["current_temp", "target_temp", "pump"]:
                    try:
                        callback = self._make_sensor_callback(f"{prefix}_{key}")
                        filtered = throttle(on_change(callback), seconds=self.throttle_seconds)
                        mixer.subscribe(key, filtered)
                        subscribed += 1
                    except (KeyError, ValueError):
                        pass
        except (KeyError, asyncio.TimeoutError):
            logger.debug("No mixer data available")

        logger.info("Subscribed to %d sensors", subscribed)
        return subscribed

    async def flush_loop(self) -> None:
        """Periodically flush the latest snapshot to the callback.

        Only pushes when at least one value has changed since the last flush.
        """
        while True:
            await asyncio.sleep(self.flush_interval)

            if self._updated and self._values:
                snapshot = self.snapshot()
                await self.flush_callback(snapshot)
                self._updated = False
                logger.info("Flushed %d data points", len(snapshot) - 1)


async def run_event_driven(
    serial_port: str,
    baudrate: int,
    flush_callback: Callable[[dict[str, Any]], Awaitable[None]],
    flush_interval: int = 10,
    throttle_seconds: int = 5,
) -> None:
    """Main entry point — connect, subscribe, flush on interval.

    Args:
        serial_port: Path to USB-RS485 adapter, e.g. "/dev/ttyUSB0"
        baudrate: Serial baudrate (default 115200)
        flush_callback: Async function that receives a snapshot dict each cycle
        flush_interval: Seconds between pushes to Firebase
        throttle_seconds: Minimum seconds between processing same sensor's updates
    """
    collector = EcoMaxCollector(
        flush_callback=flush_callback,
        flush_interval=flush_interval,
        throttle_seconds=throttle_seconds,
    )

    async with pyplumio.open_serial_connection(serial_port, baudrate=baudrate) as conn:
        ecomax = await conn.get("ecomax")
        logger.info("Connected to ecoMAX device")

        count = await collector.subscribe_all(ecomax)
        if count == 0:
            logger.error("No sensors found — check RS-485 connection")
            return

        logger.info(
            "Event-driven mode: flushing every %ds, throttle per sensor: %ds",
            flush_interval,
            throttle_seconds,
        )

        # Run flush loop and keep connection alive concurrently
        flush_task = asyncio.create_task(collector.flush_loop())
        try:
            await conn.wait_until_done()
        finally:
            flush_task.cancel()
