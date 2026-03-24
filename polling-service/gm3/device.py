"""GM3 device — high-level read/write interface for ecoMAX 360i controllers."""

import asyncio
import json
import logging
import struct
from pathlib import Path
from typing import Any, Optional

from .const import (
    ADDR_BOILER,
    ADDR_THERMOSTAT,
    CMD_PING,
    CMD_READ_VAL,
    CMD_SCAN,
    CMD_WRITE_FORCE,
    RESP_READ,
    RESP_READ_VAL,
    RESP_SCAN,
    TYPE_MAP,
)
from .protocol import GM3Frame, GM3Parameter
from .transport import GM3SerialTransport

logger = logging.getLogger(__name__)


class GM3Device:
    """Interface to an ecoMAX 360i controller over RS-485.

    Provides methods to:
    - Ping the controller
    - Discover all parameters (auto-discovery scan)
    - Read parameter values by slug name
    - Write parameter values
    - Read all mapped parameters in one batch
    """

    def __init__(
        self,
        transport: GM3SerialTransport,
        dest: int = ADDR_BOILER,
        src: int = ADDR_THERMOSTAT,
    ):
        self.transport = transport
        self.dest = dest
        self.src = src
        self._session_id = 0
        self._params: dict[str, GM3Parameter] = {}
        self._param_by_id: dict[int, GM3Parameter] = {}

    def load_device_map(self, path: str | Path) -> int:
        """Load parameter definitions from a device_map.json file.

        Returns the number of parameters loaded.
        """
        path = Path(path)
        with open(path) as f:
            raw = json.load(f)

        self._params.clear()
        self._param_by_id.clear()

        for slug, entry in raw.items():
            type_info = TYPE_MAP.get(entry.get("type_id", 0))
            type_name = type_info[0] if type_info else entry.get("type", "UNKNOWN")

            param = GM3Parameter(
                id=entry["id"],
                name=entry.get("name_orig", slug),
                slug=slug,
                unit=entry.get("unit", ""),
                type_id=entry.get("type_id", 0),
                type_name=type_name,
                exponent=entry.get("exponent", 0),
                readable=entry.get("readable", True),
                writable=entry.get("writable", False),
            )
            self._params[slug] = param
            self._param_by_id[param.id] = param

        logger.info("Loaded %d parameters from %s", len(self._params), path)
        return len(self._params)

    @property
    def parameters(self) -> dict[str, GM3Parameter]:
        """All loaded parameter definitions."""
        return self._params

    async def ping(self, timeout: float = 5.0) -> bool:
        """Send a ping and wait for response. Returns True if controller responds."""
        frame = GM3Frame(dest=self.dest, src=self.src, cmd=CMD_PING, data=b"")
        await self.transport.send_frame(frame)

        resp = await self.transport.read_frame(timeout=timeout)
        if resp and resp.cmd == (CMD_PING | 0x80):
            logger.info("Ping OK from device %d", resp.src)
            return True
        logger.warning("Ping timeout")
        return False

    async def read_value(
        self, slug: str, retries: int = 3, timeout: float = 3.0
    ) -> Optional[Any]:
        """Read a single parameter value by slug name."""
        param = self._params.get(slug)
        if not param:
            logger.warning("Unknown parameter: %s", slug)
            return None

        for attempt in range(retries):
            self._session_id = (self._session_id + 1) & 0xFFFF
            payload = struct.pack("<BH", 0x01, param.id)
            frame = GM3Frame(
                dest=self.dest, src=self.src, cmd=CMD_READ_VAL, data=payload
            )
            await self.transport.send_frame(frame)

            resp = await self.transport.read_frame(timeout=timeout)
            if resp and resp.cmd == RESP_READ_VAL and len(resp.data) > 3:
                # Response: status(1) + param_id(2) + value(N)
                resp_id = struct.unpack("<H", resp.data[1:3])[0]
                if resp_id == param.id:
                    raw_value = resp.data[3:]
                    return param.decode_value(raw_value)

            if attempt < retries - 1:
                await asyncio.sleep(0.2 * (attempt + 1))

        logger.warning("Failed to read %s after %d retries", slug, retries)
        return None

    async def write_value(
        self,
        slug: str,
        value: Any,
        user: str = "USER-000",
        password: str = "4095",
        retries: int = 3,
    ) -> bool:
        """Write a value to a parameter. Returns True on success."""
        param = self._params.get(slug)
        if not param:
            logger.warning("Unknown parameter: %s", slug)
            return False
        if not param.writable:
            logger.warning("Parameter %s is read-only", slug)
            return False

        encoded = param.encode_value(value)
        payload = (
            user.encode("latin-1") + b"\x00"
            + password.encode("latin-1") + b"\x00"
            + b"\x01"
            + struct.pack("<H", param.id)
            + encoded
        )

        for attempt in range(retries):
            frame = GM3Frame(
                dest=self.dest, src=self.src, cmd=CMD_WRITE_FORCE, data=payload
            )
            await self.transport.send_frame(frame)

            # Read back to verify
            await asyncio.sleep(0.3)
            readback = await self.read_value(slug, retries=1, timeout=2.0)
            if readback is not None:
                logger.info("Wrote %s = %s (readback: %s)", slug, value, readback)
                return True

            if attempt < retries - 1:
                await asyncio.sleep(0.3)

        logger.warning("Failed to write %s after %d retries", slug, retries)
        return False

    async def read_all(self, timeout_per_param: float = 2.0) -> dict[str, Any]:
        """Read all mapped parameters. Returns a dict of slug → value.

        Skips parameters that fail to read.
        """
        readings: dict[str, Any] = {}

        for slug, param in self._params.items():
            if not param.readable:
                continue
            value = await self.read_value(slug, retries=2, timeout=timeout_per_param)
            if value is not None:
                readings[slug] = value

        logger.info("Read %d/%d parameters", len(readings), len(self._params))
        return readings

    async def discover(
        self,
        max_index: int = 1500,
        batch_size: int = 10,
        empty_threshold: int = 15,
        timeout: float = 3.0,
    ) -> list[GM3Parameter]:
        """Scan the controller for all available parameters.

        Sends CMD_SCAN in batches. Stops after `empty_threshold` consecutive
        empty responses. Returns a list of discovered GM3Parameter objects.
        """
        discovered: list[GM3Parameter] = []
        empty_streak = 0

        for start_idx in range(0, max_index, batch_size):
            payload = struct.pack("<BH", batch_size, start_idx)
            frame = GM3Frame(
                dest=self.dest, src=self.src, cmd=CMD_SCAN, data=payload
            )
            await self.transport.send_frame(frame)

            resp = await self.transport.read_frame(timeout=timeout)
            if not resp or resp.cmd != RESP_SCAN:
                empty_streak += 1
                if empty_streak >= empty_threshold:
                    logger.info("Stopping scan: %d consecutive empty batches", empty_streak)
                    break
                continue

            # Parse scan response
            params = self._parse_scan_response(resp.data, start_idx)
            if params:
                empty_streak = 0
                discovered.extend(params)
                for p in params:
                    logger.debug("  [%d] %s (%s) %s", p.id, p.name, p.type_name, p.unit)
            else:
                empty_streak += 1
                if empty_streak >= empty_threshold:
                    break

            await asyncio.sleep(0.05)

        logger.info("Discovery complete: %d parameters found", len(discovered))
        return discovered

    def _parse_scan_response(
        self, data: bytes, start_idx: int
    ) -> list[GM3Parameter]:
        """Parse a CMD_SCAN response payload into parameters."""
        params: list[GM3Parameter] = []
        if len(data) < 3:
            return params

        count = data[0]
        base_id = struct.unpack("<H", data[1:3])[0]
        offset = 3

        for i in range(count):
            if offset >= len(data):
                break

            # Name (null-terminated)
            end = data.find(b"\x00", offset)
            if end == -1:
                break
            name = data[offset:end].decode("latin-1", errors="replace")
            offset = end + 1

            # Unit (null-terminated)
            end = data.find(b"\x00", offset)
            if end == -1:
                break
            unit = data[offset:end].decode("latin-1", errors="replace")
            offset = end + 1

            if offset + 2 > len(data):
                break

            # Exponent (signed byte)
            exponent = struct.unpack("<b", data[offset : offset + 1])[0]
            offset += 1

            # Info byte: bits 0-3 = type, bit 4 = readable, bit 5 = writable
            info = data[offset]
            offset += 1

            type_id = info & 0x0F
            readable = bool(info & 0x10)
            writable = bool(info & 0x20)

            type_info = TYPE_MAP.get(type_id)
            type_name = type_info[0] if type_info else "UNKNOWN"

            slug = self._slugify(name)
            param = GM3Parameter(
                id=base_id + i,
                name=name,
                slug=slug,
                unit=unit,
                type_id=type_id,
                type_name=type_name,
                exponent=exponent,
                readable=readable,
                writable=writable,
            )
            params.append(param)

        return params

    @staticmethod
    def _slugify(name: str) -> str:
        """Convert a parameter name to a slug (lowercase, underscores)."""
        import re
        slug = name.lower().strip()
        slug = re.sub(r"[^a-z0-9]+", "_", slug)
        slug = slug.strip("_")
        return slug
