"""GM3 device — high-level read/write interface for CMCU controllers."""

import asyncio
import json
import logging
import struct
from pathlib import Path
from typing import Any, Optional

from .const import (
    ADDR_BOILER,
    ADDR_BROADCAST,
    ADDR_PANEL,
    ADDR_PI,
    CMD_BROADCAST_DATA,
    CMD_BROADCAST_HEADER,
    CMD_PANEL_STATE,
    CMD_PING,
    CMD_READ_VAL,
    CMD_SCAN,
    CMD_WRITE_FORCE,
    ECO_OFF,
    ECO_ON_1,
    ECO_ON_2,
    PANEL_AUTH_PASS,
    PANEL_AUTH_USER,
    PANEL_STATE_DEFAULT,
    RESP_PING,
    RESP_READ_VAL,
    RESP_SCAN,
    SCAN_ID_CIRCUIT_1,
    SCAN_ID_CIRCUIT_2,
    SCAN_ID_CIRCUIT_3,
    SCAN_ID_CIRCUIT_4,
    SCAN_ID_ECO_MODE,
    SCAN_ID_HP_START,
    TYPE_MAP,
)
from .protocol import GM3Frame, GM3Parameter
from .transport import GM3SerialTransport

logger = logging.getLogger(__name__)


class GM3Device:
    """Interface to a CMCU controller over RS-485.

    The controller requires a PING handshake to register before it responds
    to SCAN/READ/WRITE commands. Use src address != any real panel (default: 200).
    """

    def __init__(
        self,
        transport: GM3SerialTransport,
        dest: int = ADDR_BOILER,
        src: int = ADDR_PI,
    ):
        self.transport = transport
        self.dest = dest
        self.src = src
        self._registered = False
        self._params: dict[str, GM3Parameter] = {}
        self._param_by_id: dict[int, GM3Parameter] = {}

    def load_device_map(self, path: str | Path) -> int:
        """Load parameter definitions from a device_map.json file."""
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
        return self._params

    async def _read_response(self, expected_cmd: int, timeout: float = 3.0) -> Optional[GM3Frame]:
        """Read frames, skipping broadcasts, until we get the expected response or timeout."""
        deadline = asyncio.get_event_loop().time() + timeout
        while True:
            remaining = deadline - asyncio.get_event_loop().time()
            if remaining <= 0:
                return None
            frame = await self.transport.read_frame(timeout=min(remaining, 1.0))
            if not frame:
                continue
            # Skip broadcasts
            if frame.cmd in (CMD_BROADCAST_HEADER, CMD_BROADCAST_DATA):
                continue
            # Skip PING frames that aren't responses (our echo + real panel pings)
            if frame.cmd == CMD_PING and frame.src != self.dest:
                continue
            if frame.cmd == expected_cmd:
                return frame
            # Return any non-broadcast response from the controller
            if frame.src == self.dest:
                return frame

    async def register(self, timeout: float = 10.0, retries: int = 3) -> bool:
        """Register with the controller via PING handshake.

        Must be called before SCAN/READ/WRITE commands will work.
        Retries multiple times since the bus is noisy with broadcasts.
        """
        for attempt in range(retries):
            # Drain pending broadcast traffic
            while True:
                f = await self.transport.read_frame(timeout=0.2)
                if not f:
                    break

            frame = GM3Frame(dest=self.dest, src=self.src, cmd=CMD_PING)
            await self.transport.send_frame(frame)

            resp = await self._read_response(RESP_PING, timeout=timeout / retries)
            if resp:
                logger.info("Registered with controller (src=%d)", self.src)
                self._registered = True
                return True

            logger.warning("Registration attempt %d/%d failed, retrying...", attempt + 1, retries)
            await asyncio.sleep(0.5)

        logger.error("Registration failed after %d attempts — no PING response", retries)
        return False

    async def _ensure_registered(self) -> bool:
        if not self._registered:
            return await self.register()
        return True

    async def read_value(
        self, slug: str, retries: int = 3, timeout: float = 3.0
    ) -> Optional[Any]:
        """Read a single parameter value by slug name."""
        if not await self._ensure_registered():
            return None

        param = self._params.get(slug)
        if not param:
            logger.warning("Unknown parameter: %s", slug)
            return None

        for attempt in range(retries):
            payload = struct.pack("<BH", 0x01, param.id)
            frame = GM3Frame(
                dest=self.dest, src=self.src, cmd=CMD_READ_VAL, data=payload
            )
            await self.transport.send_frame(frame)

            resp = await self._read_response(RESP_READ_VAL, timeout=timeout)
            if resp and len(resp.data) >= 3:
                resp_id = struct.unpack("<H", resp.data[1:3])[0]
                if resp_id == param.id:
                    raw_value = resp.data[3:]
                    if raw_value:
                        return param.decode_value(raw_value)
                    return 0  # empty payload = zero value
                else:
                    logger.debug("ID mismatch: expected %d, got %d", param.id, resp_id)
            elif resp:
                logger.debug("Short response for %s: cmd=0x%02X len=%d data=%s",
                             slug, resp.cmd, len(resp.data), resp.data.hex())

            if attempt < retries - 1:
                await asyncio.sleep(0.1 * (attempt + 1))

        logger.warning("Failed to read %s after %d retries", slug, retries)
        return None

    async def read_value_by_id(
        self, param_id: int, retries: int = 3, timeout: float = 3.0
    ) -> Optional[bytes]:
        """Read a raw value by parameter ID. Returns raw bytes."""
        if not await self._ensure_registered():
            return None

        for attempt in range(retries):
            payload = struct.pack("<BH", 0x01, param_id)
            frame = GM3Frame(
                dest=self.dest, src=self.src, cmd=CMD_READ_VAL, data=payload
            )
            await self.transport.send_frame(frame)

            resp = await self._read_response(RESP_READ_VAL, timeout=timeout)
            if resp and len(resp.data) > 3:
                resp_id = struct.unpack("<H", resp.data[1:3])[0]
                if resp_id == param_id:
                    return resp.data[3:]

            if attempt < retries - 1:
                await asyncio.sleep(0.2 * (attempt + 1))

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
        if not await self._ensure_registered():
            return False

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
        """Read all mapped parameters. Returns a dict of slug -> value."""
        if not await self._ensure_registered():
            return {}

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
        """Scan the controller for all available parameters."""
        if not await self._ensure_registered():
            return []

        discovered: list[GM3Parameter] = []
        empty_streak = 0

        for start_idx in range(0, max_index, batch_size):
            payload = struct.pack("<BH", batch_size, start_idx)
            frame = GM3Frame(
                dest=self.dest, src=self.src, cmd=CMD_SCAN, data=payload
            )
            await self.transport.send_frame(frame)

            resp = await self._read_response(RESP_SCAN, timeout=timeout)
            if not resp:
                empty_streak += 1
                if empty_streak >= empty_threshold:
                    logger.info("Stopping scan: %d consecutive empty batches", empty_streak)
                    break
                continue

            params = self._parse_scan_response(resp.data, start_idx)
            if params:
                empty_streak = 0
                discovered.extend(params)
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

            end = data.find(b"\x00", offset)
            if end == -1:
                break
            name = data[offset:end].decode("latin-1", errors="replace")
            offset = end + 1

            end = data.find(b"\x00", offset)
            if end == -1:
                break
            unit = data[offset:end].decode("latin-1", errors="replace")
            offset = end + 1

            if offset + 2 > len(data):
                break

            exponent = struct.unpack("<b", data[offset : offset + 1])[0]
            offset += 1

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
        import re
        slug = name.lower().strip()
        slug = re.sub(r"[^a-z0-9]+", "_", slug)
        slug = slug.strip("_")
        return slug

    # ---- HP Control Commands ----
    # These impersonate the panel (src=ADDR_PANEL) to send control commands.
    # The controller only accepts mode/start commands from the panel address.

    async def _send_panel_state(self, count: int = 5, interval: float = 0.5) -> None:
        """Send 0x68 panel state broadcasts to prime the controller."""
        for _ in range(count):
            frame = GM3Frame(
                dest=ADDR_BROADCAST, src=ADDR_PANEL,
                cmd=CMD_PANEL_STATE, data=PANEL_STATE_DEFAULT,
            )
            await self.transport.send_frame(frame)
            await asyncio.sleep(interval)

    async def _panel_write(self, scan_id: int, value_bytes: bytes) -> bool:
        """Send a CMD_WRITE_FORCE as the panel with proper auth."""
        auth = (
            PANEL_AUTH_USER.encode("latin-1") + b"\x00"
            + PANEL_AUTH_PASS.encode("latin-1") + b"\x00"
        )
        payload = auth + struct.pack("<BH", 1, scan_id) + value_bytes
        frame = GM3Frame(
            dest=self.dest, src=ADDR_PANEL,
            cmd=CMD_WRITE_FORCE, data=payload,
        )
        await self.transport.send_frame(frame)
        # Response may be lost in broadcast traffic — that's OK
        resp = await self._read_response(0xA9, timeout=2.0)
        if resp and resp.data != b"\x7f":
            return True
        return False  # May still have worked even without response

    async def hp_start(self, circuits: list[int] | None = None) -> bool:
        """Start the heat pump with optional circuit enables.

        Args:
            circuits: List of circuit numbers to enable (1-4).
                      If None, enables circuits 1+2, disables 3+4 (default).
        """
        if circuits is None:
            circuits = [1, 2]

        logger.info("Starting HP (circuits=%s)...", circuits)

        # Step 1: Prime with panel state broadcasts
        await self._send_panel_state()

        # Step 2: HP START trigger
        await self._panel_write(SCAN_ID_HP_START, struct.pack("<I", 1))
        await asyncio.sleep(3)

        # Step 3: Enable/disable circuits
        circuit_map = {
            1: SCAN_ID_CIRCUIT_1,
            2: SCAN_ID_CIRCUIT_2,
            3: SCAN_ID_CIRCUIT_3,
            4: SCAN_ID_CIRCUIT_4,
        }
        for num, scan_id in circuit_map.items():
            val = 1 if num in circuits else 0
            await self._panel_write(scan_id, struct.pack("<I", val))

        # Step 4: Hammer enabled circuits (panel does this)
        for num in circuits:
            scan_id = circuit_map.get(num)
            if scan_id:
                for _ in range(5):
                    await self._panel_write(scan_id, struct.pack("<I", 1))

        logger.info("HP start sequence sent")
        return True

    async def hp_stop(self) -> bool:
        """Stop the heat pump."""
        logger.info("Stopping HP...")
        await self._send_panel_state()
        await self._panel_write(SCAN_ID_HP_START, struct.pack("<I", 0))
        logger.info("HP stop sent")
        return True

    async def set_eco_mode(self, mode: str) -> bool:
        """Set eco mode. mode: 'off', 'on-1', 'on-2'."""
        eco_map = {"off": ECO_OFF, "on-1": ECO_ON_1, "on-2": ECO_ON_2}
        value = eco_map.get(mode)
        if value is None:
            logger.error("Invalid eco mode: %s (use 'off', 'on-1', 'on-2')", mode)
            return False

        logger.info("Setting eco mode: %s", mode)
        await self._send_panel_state()
        await self._panel_write(SCAN_ID_ECO_MODE, struct.pack("<H", value))
        # Send twice like the panel does
        await self._panel_write(SCAN_ID_ECO_MODE, struct.pack("<H", value))
        logger.info("Eco mode set to %s", mode)
        return True
