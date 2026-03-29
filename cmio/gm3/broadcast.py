"""GM3 broadcast parser — decodes the continuous data stream from Centrometal control units.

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

# Temperature sentinel — means sensor not connected
TEMP_NOT_CONNECTED = 999.0

# Broadcast index → (name, value_type, category) mapping
# category: "info" (static, sent once), "sensor" (dynamic, every flush)
# value_type: "float", "word", "byte", "str"
BROADCAST_MAP: dict[int, tuple[str, str, str]] = {
    # --- Device info (static, reported once) ---
    0:  ("firmware_version", "str", "info"),
    1:  ("hardware_version", "str", "info"),
    9:  ("serial_number", "str", "info"),
    10: ("device_uid", "str", "info"),
    12: ("board_revision", "str", "info"),
    13: ("firmware_date", "str", "info"),

    # =====================================================================
    # ADCA/ADCB sensors — controller's analog inputs (float °C)
    # 999.0 = sensor not connected (filtered out automatically)
    #
    # VERIFIED against simultaneous panel CSV + broadcast capture (2026-03-26 17:33)
    # Panel #1:  Weather temp    = 3.24  → idx 37 = 3.16 ✓
    # Panel #5:  DHW current     = 10.65 → idx 34 = 10.63 ✓
    # Panel #46: Circuit 2 curr  = 15.43 → idx 32 = 15.41 ✓
    # Panel #37: Crossover temp  = 12.61 → idx 36 = 12.50 ✓
    # =====================================================================
    31: ("water_heater_temp", "float", "sensor"),      # ADCA0 — panel #35 buffer upper (not connected: 999)
    32: ("circuit2_current_temp", "float", "sensor"),  # ADCA1 — panel #46 Circuit 2 current temp
    33: ("lower_buffer_temp", "float", "sensor"),      # ADCA2 — panel #36 buffer lower (not connected: 999)
    34: ("dhw_current_temp", "float", "sensor"),       # ADCA3 — panel #5 DHW (domestic hot water) tank temp
    35: ("hp_water_outlet_temp", "float", "sensor"),   # ADCA4 — panel #24 Water outlet (not connected: 999)
    36: ("crossover_temp_heating", "float", "sensor"), # ADCA5 — panel #37 Preset crossover temp (heating)
    37: ("weather_temp_adc", "float", "sensor"),        # ADCA6 — panel #1 Weather temp (unstable during block shifts, use hp_t4 instead)
    # 38: ADCA7 — not connected
    39: ("circuit1_current_temp", "float", "sensor"),  # ADCB0 — panel #43 Circuit 1 current temp (not connected: 999)

    # =====================================================================
    # Calculated / target temps (block 0, indices 50-90)
    # WARNING: indices in this range shift when compressor toggles on/off.
    # Block change detection invalidates these during transitions.
    # =====================================================================
    82: ("target_room_temp", "float", "sensor"),       # Room/comfort setpoint

    # =====================================================================
    # Work states (block 100)
    # Values: 0=Off, 1=Comfort, 2=Eco, 3=Auto
    # =====================================================================
    139: ("heating_work_state", "byte", "sensor"),     # panel #2 Work state (Winter/Summer)

    # =====================================================================
    # Pump & mode states
    # =====================================================================
    463: ("heating_source_pump", "byte", "sensor"),    # HeatSourceMainPumpState: 0=off, 1=on
    1048: ("eco_mode", "word", "sensor"),              # 0=off, 64=on-1, 192=on-2
    # 1055: NOT MODONOFF — broadcast indices ≠ regParams tile IDs.
    #       Stays 0 even when compressor is running. Real MODONOFF TBD.

    # =====================================================================
    # Heat pump operational (blocks 400-600)
    # Only present when HP module is active
    # =====================================================================
    504: ("current_offset", "float", "sensor"),        # currentoffset (°C)
    # Thermostat indices 524-535 are handled dynamically in _process_cycle()
    # because the active index shifts with block structure changes.

    # =====================================================================
    # HP metrics — compressor, fan, pressures (block 1100+)
    # Midea sensor codes in comments. Op param # from service manual p60.
    # =====================================================================
    1144: ("hp_compressor_freq", "word", "sensor"),    # Op#7  compressor frequency (Hz)
    1145: ("hp_current_amps", "word", "sensor"),       # Op#37 DC current (A, whole) — lower than AC mains current
    1146: ("hp_valve_step", "word", "sensor"),         # Op#9  EXV expansion valve (steps, 0-480)
    1170: ("hp_load_percent", "word", "sensor"),       # Op#33 MOD_Load_output — HP load percentage
    1180: ("hp_high_pressure", "word", "sensor"),      # Op#15 P1 high-side pressure (kPa)
    1181: ("hp_low_pressure", "word", "sensor"),       # Op#16 P2 low-side pressure (kPa)
    1206: ("hp_flap_valve_step", "word", "sensor"),    # EXV secondary reading (480 = standby)
    1207: ("hp_fan_rpm", "word", "sensor"),            # Op#8  fan speed (RPM)

    # =====================================================================
    # HP module temperatures (raw INT = whole °C)
    # VERIFIED against live panel readings 2026-03-28
    # Midea sensor codes from service manual Table 3-7.1
    # =====================================================================

    # Block 1100 — verified sensors
    1150: ("hp_evaporator_temp", "word", "sensor"),       # Op#12 T3 — evaporator/fins bottom temp ✓
    1151: ("hp_t4_outdoor_temp", "word", "sensor"),       # Op#13 T4 — outdoor ambient temp ✓
    1152: ("hp_discharge_temp", "word", "sensor"),        # Op#10 Tp — compressor discharge pipe temp ✓
    1154: ("hp_water_outlet_temp", "word", "sensor"),     # Op#20 Tw_out — plate HX water outlet temp ✓
    # 1149: REMOVED — unclear value, doesn't match T1 or setpoint consistently
    # 1153: REMOVED — showed 24 when Tw_in=25, not reliable
    # 1155: REMOVED — always 255 (not connected)
    # 1156: REMOVED — always 3, unknown sensor
    # 1157: REMOVED — always 0, not a real sensor

    # Discovery-confirmed sensors (param IDs = broadcast indices)
    1171: ("hp_t1_water_temp", "word", "sensor"),         # Op#21 T1 — final leaving water temp ✓
    1172: ("hp_water_inlet_temp", "word", "sensor"),      # Op#19 Tw_in / T1B — plate HX water inlet temp ✓
    1173: ("hp_t2_liquid_temp", "word", "sensor"),        # Op#18 T2 — plate HX liquid pipe temp ✓
    1174: ("hp_t2b_gas_temp", "word", "sensor"),          # Op#17 T2B — plate HX gas pipe temp ✓

    1182: ("hp_suction_temp", "word", "sensor"),          # Op#11 Th — suction/return-air pipe temp ✓

    # =====================================================================
    # Network info
    # =====================================================================
    329: ("econet_firmware", "str", "info"),
}


def parse_broadcast_payload(data: bytes) -> list[tuple[int, bytes]]:
    """Parse a 0xC0 broadcast frame's data into (index, raw_bytes) pairs."""
    if len(data) < 3:
        return []

    base_offset = struct.unpack("<H", data[1:3])[0]
    pos = 3
    param_idx = base_offset
    results: list[tuple[int, bytes]] = []

    while pos < len(data):
        byte = data[pos]

        if byte in (0xC1, 0xC2):
            pos += 1
            value_start = pos
            while pos < len(data) and data[pos] not in (0xC1, 0xC2):
                pos += 1
            results.append((param_idx, data[value_start:pos]))
            param_idx += 1
        else:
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

    if value_type == "float":
        if n == 4:
            val = struct.unpack("<f", raw)[0]
            # Sanity check: must be a reasonable number
            if val != val:  # NaN
                return None
            return round(val, 2)
        return None  # wrong size for float

    if value_type == "int10" and n >= 2:
        # Signed INT from HP module, value = raw / 10 to get °C
        val = struct.unpack("<h", raw[:2])[0]
        return round(val / 10, 1)

    if value_type == "word" and n >= 2:
        return struct.unpack("<H", raw[:2])[0]

    if value_type == "byte" and n >= 1:
        return raw[0]

    return None


class BroadcastReader:
    """Event-driven broadcast reader for Centrometal control units.

    Listens to the GM3 broadcast stream and pushes to Firestore only when
    sensor values actually change. Includes a heartbeat to prove liveness.

    Architecture:
    - /current doc: updated on every change (dashboard needs fresh data)
    - /history subcollection: appended at most once per history_interval

    Timing:
    - min_interval (2s): don't push faster than this even if values change rapidly
    - heartbeat_interval (60s): push at least this often even if nothing changed
    - history_interval (60s): append to history at most this often
    """

    MIN_INTERVAL = 2        # Minimum seconds between pushes
    HEARTBEAT_INTERVAL = 60  # Maximum seconds between pushes (liveness)

    def __init__(
        self,
        transport: GM3SerialTransport,
        flush_callback: Callable[..., Awaitable[None]],
        history_interval: int = 60,
    ):
        self.transport = transport
        self.flush_callback = flush_callback
        self.history_interval = history_interval
        self.write_lock = asyncio.Lock()  # Held during writes to pause broadcast reads
        self._sensors: dict[str, Any] = {}

        # Block tracking: detect structure changes between cycles
        self._prev_block_sizes: dict[int, int] = {}
        self._cycle_block_sizes: dict[int, int] = {}
        self._cycle_raw: list[tuple[int, bytes]] = []  # all (idx, raw) for current cycle

        # Debug API: raw data from last complete cycle (ALL indices, not just mapped)
        self._last_cycle_raw: dict[int, bytes] = {}

        # Health metrics
        self.cycle_count: int = 0
        self.last_push_time: float = 0.0
        self.start_time: float = 0.0

    def snapshot(self) -> dict[str, Any]:
        """Current raw sensor state with timestamp.

        Returns only raw broadcast data — no derived/computed fields.
        All data interpretation (state labels, blended temps, online status)
        belongs in the frontend.

        Note: device_info is NOT included here — it lives in
        devices/{device_id}.info (written by register.py).
        """
        data = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            **self._sensors,
        }

        return data

    def raw_snapshot(self) -> dict[str, Any]:
        """All broadcast values from the last complete cycle, including unmapped indices.

        Returns dict keyed by index (as string), each with raw hex, decoded value,
        and the mapped field name if one exists.
        """
        result = {}
        for idx, raw in sorted(self._last_cycle_raw.items()):
            n = len(raw)
            entry: dict[str, Any] = {"raw_hex": raw.hex(), "size": n}

            # Decode based on size
            if n == 1:
                entry["byte"] = raw[0]
            elif n == 2:
                entry["word"] = struct.unpack("<H", raw[:2])[0]
            elif n == 4:
                entry["float"] = round(struct.unpack("<f", raw)[0], 2)
                entry["dword"] = struct.unpack("<I", raw)[0]
            elif b"\x00" in raw:
                null = raw.find(b"\x00")
                entry["str"] = raw[:null].decode("latin-1", errors="replace")
            else:
                entry["bytes"] = list(raw)

            # Add mapped name if exists
            mapping = BROADCAST_MAP.get(idx)
            if mapping:
                entry["name"] = mapping[0]
                entry["type"] = mapping[1]

            result[str(idx)] = entry
        return result

    def block_info(self) -> dict[str, Any]:
        """Current block structure: offsets, sizes, and whether any changed."""
        return {
            "blocks": {
                str(k): v for k, v in sorted(self._prev_block_sizes.items())
            },
            "total_indices": sum(self._prev_block_sizes.values()),
        }

    def health(self) -> dict[str, Any]:
        """Health and status info for the API."""
        import time
        now = time.time()
        return {
            "status": "ok" if self._sensors else "waiting",
            "uptime_s": round(now - self.start_time, 1) if self.start_time else 0,
            "cycles": self.cycle_count,
            "sensors_count": len(self._sensors),
            "last_push_ago_s": round(now - self.last_push_time, 1) if self.last_push_time else None,
            "blocks": len(self._prev_block_sizes),
            "raw_indices": len(self._last_cycle_raw),
        }

    def _collect_data_frame(self, data: bytes) -> None:
        """Parse a 0xC0 frame and buffer raw values for end-of-cycle processing."""
        if len(data) < 3:
            return
        offset = struct.unpack("<H", data[1:3])[0]
        raw_values = parse_broadcast_payload(data)
        self._cycle_block_sizes[offset] = len(raw_values)
        self._cycle_raw.extend(raw_values)

    def _process_cycle(self) -> None:
        """Process a complete broadcast cycle: invalidate changed blocks, update sensors."""
        self.cycle_count += 1

        # Store ALL raw values for debug API (before any filtering)
        self._last_cycle_raw = {idx: raw for idx, raw in self._cycle_raw}

        # Find blocks that changed size or disappeared
        changed_blocks: set[int] = set()

        if self._prev_block_sizes:
            # Blocks that disappeared
            for offset in self._prev_block_sizes:
                if offset not in self._cycle_block_sizes:
                    changed_blocks.add(offset)

            # Blocks that changed size
            for offset, size in self._cycle_block_sizes.items():
                prev_size = self._prev_block_sizes.get(offset)
                if prev_size is not None and prev_size != size:
                    changed_blocks.add(offset)

        # Indices exempt from block invalidation — hardwired ADC sensors
        # that never shift position even when block 0 changes size.
        # Block 0 size changes because calculated temps (idx 50-90) shift
        # when compressor toggles, but ADC inputs (31-39) are always stable.
        STABLE_INDICES = set(range(31, 40))  # ADCA0-ADCA7 + ADCB0

        # Invalidate sensors from changed/disappeared blocks
        if changed_blocks:
            invalidated = []
            for idx, (name, _, cat) in BROADCAST_MAP.items():
                if cat == "info":
                    continue
                if idx in STABLE_INDICES:
                    continue
                block_offset = (idx // 100) * 100
                if block_offset in changed_blocks and name in self._sensors:
                    del self._sensors[name]
                    invalidated.append(name)

            if invalidated:
                logger.warning(
                    "Block structure changed (blocks %s), invalidated: %s",
                    sorted(changed_blocks),
                    invalidated,
                )

        # Now apply this cycle's values — but SKIP values from changed blocks
        # (their indices are unreliable until the structure stabilizes)
        for idx, raw in self._cycle_raw:
            mapping = BROADCAST_MAP.get(idx)
            if not mapping:
                continue

            name, vtype, category = mapping
            if category == "info":
                continue

            # Skip values from blocks that changed size this cycle
            block_offset = (idx // 100) * 100
            if block_offset in changed_blocks:
                continue

            value = decode_value(raw, vtype)
            if value is None:
                continue

            # Filter not-connected sensors
            if vtype == "float" and value == TEMP_NOT_CONNECTED:
                self._sensors.pop(name, None)
                continue
            if vtype == "word" and value in (255, 65535):  # 0xFF / 0xFFFF = not connected
                self._sensors.pop(name, None)
                continue

            self._sensors[name] = value

        # Dynamic thermostat scan: indices 524-535 shift with block structure.
        # Scan the range for the first valid float that isn't 999.0 (not connected).
        # THERMOSTAT_100 to THERMOSTAT_111 — one is the active circuit 2 thermostat.
        thermostat_found = False
        for idx, raw in self._cycle_raw:
            if 524 <= idx <= 535 and len(raw) == 4:
                val = struct.unpack("<f", raw)[0]
                if val != val:  # NaN
                    continue
                val = round(val, 2)
                if val != TEMP_NOT_CONNECTED and 5.0 <= val <= 40.0:
                    self._sensors["room_temp_circuit2"] = val
                    thermostat_found = True
                    break
        if not thermostat_found:
            self._sensors.pop("room_temp_circuit2", None)

        # Save block sizes for next cycle comparison
        self._prev_block_sizes = self._cycle_block_sizes.copy()
        self._cycle_block_sizes = {}
        self._cycle_raw = []

    async def run(self) -> None:
        """Main loop: event-driven push on change with heartbeat."""
        logger.info(
            "Broadcast reader started (event-driven, heartbeat=%ds, history=%ds)",
            self.HEARTBEAT_INTERVAL,
            self.history_interval,
        )

        import time
        self.start_time = time.time()

        prev_sensors: dict[str, Any] = {}
        last_push = 0.0
        last_history = 0.0
        last_offset = -1

        while True:
            async with self.write_lock:
                frame = await self.transport.read_frame(timeout=5.0)
            if not frame:
                continue

            cycle_complete = False

            if frame.cmd == CMD_BROADCAST_HEADER and len(frame.data) >= 3:
                offset = struct.unpack("<H", frame.data[1:3])[0]
                if offset == 0 and last_offset > 0:
                    cycle_complete = True
                last_offset = offset

            elif frame.cmd == CMD_BROADCAST_DATA:
                self._collect_data_frame(frame.data)

            if not cycle_complete:
                continue

            # Cycle complete — process all buffered data
            self._process_cycle()

            if not self._sensors:
                continue

            # Decide whether to push
            now = asyncio.get_event_loop().time()
            changed = self._sensors != prev_sensors
            min_ok = (now - last_push) >= self.MIN_INTERVAL
            heartbeat_due = (now - last_push) >= self.HEARTBEAT_INTERVAL

            if (changed and min_ok) or heartbeat_due:
                history_due = (now - last_history) >= self.history_interval
                await self.flush_callback(self.snapshot(), write_history=history_due)
                prev_sensors = self._sensors.copy()
                last_push = now
                self.last_push_time = time.time()

                if history_due:
                    last_history = now

                reason = "change" if changed else "heartbeat"
                logger.info(
                    "Pushed %d values (%s%s)",
                    len(self._sensors),
                    reason,
                    " +history" if history_due else "",
                )
