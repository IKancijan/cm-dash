"""GM3 broadcast parser — decodes the continuous data stream from ecoMAX 360i.

The controller broadcasts all values in a cycle of frame pairs:
  0x40 (header) — 3 bytes: marker + offset(2 LE)
  0xC0 (data)   — variable: marker + offset(2 LE) + encoded values

Encoding rules (reverse-engineered):
  - 0xC1 and 0xC2 are value separators
  - Bytes between separators = one value (variable length)
  - Bare bytes (not 0xC1/0xC2) between separated values = individual BYTE params
  - 0xC0 is NOT a separator (appears in IEEE 754 floats like 998.0)

A full broadcast cycle covers offsets 0, 100, 200, 300, 400, 500.
"""

import asyncio
import logging
import struct
from datetime import datetime, timezone
from typing import Any, Callable, Awaitable, Optional

from .const import CMD_BROADCAST_DATA, CMD_BROADCAST_HEADER
from .transport import GM3SerialTransport

logger = logging.getLogger(__name__)

# Broadcast index → (name, value_type) mapping
# value_type: "float", "word", "byte", "str", "skip"
# Built from capture analysis + display cross-reference
BROADCAST_MAP: dict[int, tuple[str, str]] = {
    # Block 0 — device info + temperatures
    0:  ("firmware_version", "str"),
    1:  ("hardware_version", "str"),
    3:  ("product_type", "byte"),
    9:  ("serial_number", "str"),
    10: ("device_uid", "str"),
    11: ("protocol_version", "str"),
    12: ("board_revision", "str"),
    13: ("firmware_date", "str"),
    14: ("param_count", "word"),

    # Raw ADC values (indices 21-30)
    21: ("adc_0", "word"),
    22: ("adc_1", "word"),
    23: ("adc_2", "word"),
    24: ("adc_3", "word"),
    25: ("adc_4", "word"),
    26: ("adc_5", "word"),
    27: ("adc_6", "word"),
    28: ("adc_7", "word"),
    29: ("adc_8", "word"),
    30: ("adc_9", "word"),

    # Processed temperatures (IEEE 754 floats)
    31: ("temp_sensor_0", "float"),   # 999 = not connected
    32: ("temp_supply", "float"),     # heating supply / TempPowGz
    33: ("temp_sensor_2", "float"),   # 999 = not connected
    34: ("temp_outside", "float"),    # outside / TempWthr
    35: ("temp_sensor_4", "float"),   # 999 = not connected
    36: ("temp_return", "float"),     # return temp
    37: ("temp_weather", "float"),    # weather/outside (duplicate?)
    38: ("temp_sensor_7", "float"),   # 999 = not connected
    39: ("temp_sensor_8", "float"),   # 999 = not connected

    # Calculated/target temps
    51: ("temp_outside_2", "float"),  # outside temp repeat
    53: ("temp_return_2", "float"),   # return temp repeat
    54: ("temp_target", "float"),     # target/setpoint
    56: ("temp_supply_2", "float"),   # supply temp repeat
    58: ("temp_weather_2", "float"),  # weather repeat
    82: ("temp_target_2", "float"),   # another target

    # Block 300+
    315: ("temp_circuit2", "float"),  # Circuit 2 measured temp
    329: ("econet_firmware", "str"),   # ecoNET firmware version
    344: ("username", "str"),
}

# Temperature sentinel — means sensor not connected
TEMP_NOT_CONNECTED = 999.0


def parse_broadcast_payload(data: bytes) -> list[tuple[int, Any]]:
    """Parse a 0xC0 broadcast frame's data into (index, raw_value) pairs.

    Returns all values found, both mapped and unmapped.
    """
    if len(data) < 3:
        return []

    base_offset = struct.unpack("<H", data[1:3])[0]
    pos = 3
    param_idx = base_offset
    results: list[tuple[int, Any]] = []

    while pos < len(data):
        byte = data[pos]

        if byte in (0xC1, 0xC2):
            # Separator: value = all bytes until next separator
            pos += 1
            value_start = pos
            while pos < len(data) and data[pos] not in (0xC1, 0xC2):
                pos += 1
            value_bytes = data[value_start:pos]
            results.append((param_idx, value_bytes))
            param_idx += 1
        else:
            # Bare byte
            results.append((param_idx, bytes([byte])))
            param_idx += 1
            pos += 1

    return results


def decode_value(raw: bytes, value_type: str) -> Any:
    """Decode raw bytes according to the expected type."""
    n = len(raw)

    if value_type == "str":
        null_pos = raw.find(b"\x00")
        if null_pos >= 0:
            return raw[:null_pos].decode("latin-1", errors="replace")
        return raw.decode("latin-1", errors="replace")

    if value_type == "float" and n == 4:
        return round(struct.unpack("<f", raw)[0], 2)

    if value_type == "word" and n >= 2:
        return struct.unpack("<H", raw[:2])[0]

    if value_type == "byte" and n >= 1:
        return raw[0]

    # Fallback: try to infer
    if n == 4:
        fval = struct.unpack("<f", raw)[0]
        if -100 < fval < 1000 and fval == fval:
            return round(fval, 2)
        return struct.unpack("<I", raw)[0]
    if n == 2:
        return struct.unpack("<H", raw)[0]
    if n == 1:
        return raw[0]

    return raw.hex()


class BroadcastReader:
    """Reads and decodes the continuous broadcast stream from ecoMAX 360i.

    Collects one full cycle of broadcasts (offsets 0-500+), decodes mapped
    values, and calls the flush callback with a snapshot.
    """

    def __init__(
        self,
        transport: GM3SerialTransport,
        flush_callback: Callable[[dict[str, Any]], Awaitable[None]],
        flush_interval: int = 10,
        include_unmapped: bool = False,
    ):
        self.transport = transport
        self.flush_callback = flush_callback
        self.flush_interval = flush_interval
        self.include_unmapped = include_unmapped
        self._values: dict[str, Any] = {}
        self._cycle_complete = False

    def snapshot(self) -> dict[str, Any]:
        """Current state of all collected values."""
        return {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            **self._values,
        }

    def _process_data_frame(self, data: bytes) -> None:
        """Decode a 0xC0 frame and update internal values."""
        raw_values = parse_broadcast_payload(data)

        for idx, raw in raw_values:
            mapping = BROADCAST_MAP.get(idx)
            if mapping:
                name, vtype = mapping
                value = decode_value(raw, vtype)
                # Filter out not-connected sentinel
                if vtype == "float" and value == TEMP_NOT_CONNECTED:
                    continue
                self._values[name] = value
            elif self.include_unmapped and len(raw) == 4:
                # Include unmapped floats for debugging
                fval = struct.unpack("<f", raw)[0]
                if -100 < fval < 1000 and fval == fval and fval != 0:
                    self._values[f"unknown_{idx}"] = round(fval, 2)

    async def run(self) -> None:
        """Main loop: read broadcast frames, flush on interval."""
        logger.info("Broadcast reader started (flush every %ds)", self.flush_interval)

        prev_values: dict[str, Any] = {}
        last_flush = asyncio.get_event_loop().time()
        last_offset = -1

        while True:
            frame = await self.transport.read_frame(timeout=5.0)
            if not frame:
                continue

            if frame.cmd == CMD_BROADCAST_HEADER and len(frame.data) >= 3:
                offset = struct.unpack("<H", frame.data[1:3])[0]
                # Detect cycle restart
                if offset == 0 and last_offset > 0:
                    self._cycle_complete = True
                last_offset = offset

            elif frame.cmd == CMD_BROADCAST_DATA:
                self._process_data_frame(frame.data)

            # Flush on interval if we have data
            now = asyncio.get_event_loop().time()
            if now - last_flush >= self.flush_interval and self._values:
                if self._values != prev_values:
                    await self.flush_callback(self.snapshot())
                    prev_values = self._values.copy()
                    logger.info("Flushed %d values", len(self._values))
                last_flush = now
