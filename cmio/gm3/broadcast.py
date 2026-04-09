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

# Categories that contain static device info (not live sensor data).
# These are collected once during registration and skipped in the broadcast cycle.
STATIC_CATEGORIES = {"controller", "econet"}

# Broadcast index → (name, value_type, category) mapping
#
# Categories are derived from the HPCU360iCMP device_map.json parameter groups:
#   controller  — Device identity, firmware, hardware (static, reported once)
#   adc         — Hardwired NTC probe sensors on controller analog inputs
#   buffer      — Buffer tank temperatures
#   dhw         — Domestic hot water tank temperature
#   circuit     — Heating circuit temps and states (circuits 1-7)
#   heat_source — Heat source pump, compressor PID, flow control
#   thermostat  — Room thermostat readings (wireless zone sensors)
#   weather     — Outdoor temperature sensor
#   econet      — ecoNET300 network module info
#   hp_sensor   — HP module temperature readback (Midea T-sensors)
#   hp_state    — HP module operational readback (freq, amps, pressures, errors)
#   energy      — Energy metering, work time counters
#   circulation — DHW circulation pump state
#
# value_type: "float", "word", "byte", "str"
#
# The full map includes ALL readings any HPCU360iCMP installation could have.
# Use InstallationConfig to filter down to the active subsystems at runtime.
# Unconnected sensors are also filtered at decode time (999.0 for floats,
# 255/65535 for words).

BROADCAST_MAP: dict[int, tuple[str, str, str]] = {

    # =====================================================================
    # CONTROLLER — device identity (static, reported once)
    # Device map IDs 0-18
    # =====================================================================
    0:  ("firmware_version", "str", "controller"),
    1:  ("hardware_version", "str", "controller"),
    9:  ("serial_number", "str", "controller"),
    10: ("device_uid", "str", "controller"),
    12: ("board_revision", "str", "controller"),
    13: ("firmware_date", "str", "controller"),

    # =====================================================================
    # ADC — controller's analog sensor inputs (float °C)
    # Device map IDs 31-39 (ADCA0-ADCA7, ADCB0)
    # 999.0 = sensor not connected (filtered out automatically)
    #
    # VERIFIED against simultaneous panel CSV + broadcast capture (2026-03-26)
    # Panel #1:  Weather temp    = 3.24  → idx 37 = 3.16 ✓
    # Panel #5:  DHW current     = 10.65 → idx 34 = 10.63 ✓
    # Panel #46: Circuit 2 curr  = 15.43 → idx 32 = 15.41 ✓
    # Panel #37: Crossover temp  = 12.61 → idx 36 = 12.50 ✓
    # =====================================================================
    31: ("water_heater_temp", "float", "buffer"),       # ADCA0 — buffer upper temp (999.0 if no sensor)
    32: ("circuit2_current_temp", "float", "circuit"),   # ADCA1 — Circuit 2 current temp
    33: ("lower_buffer_temp", "float", "buffer"),        # ADCA2 — buffer lower temp (999.0 if no sensor)
    34: ("dhw_current_temp", "float", "dhw"),            # ADCA3 — DHW tank temp
    35: ("adc_water_outlet_temp", "float", "adc"),       # ADCA4 — Water outlet (999.0 if no sensor)
    36: ("crossover_temp_heating", "float", "heat_source"),  # ADCA5 — Heating crossover temp
    37: ("weather_temp_adc", "float", "weather"),        # ADCA6 — Weather sensor (can glitch during block shifts)
    # 38: ADCA7 — not connected on any known installation
    39: ("circuit1_current_temp", "float", "circuit"),   # ADCB0 — Circuit 1 current temp (999.0 if no sensor)

    # =====================================================================
    # CIRCUIT — calculated temps & target temps (block 0, indices 50-90)
    # WARNING: indices in this range shift when compressor toggles on/off.
    # Block change detection invalidates these during transitions.
    # Device map IDs 61-73 (TempCWU, TempBuforUp/Down, TempCircuit2-7, TempWthr)
    # =====================================================================
    82: ("target_room_temp", "float", "circuit"),        # Room/comfort setpoint

    # =====================================================================
    # DHW — domestic hot water state
    # Device map IDs 101-139
    # =====================================================================
    102: ("dhw_state", "byte", "dhw"),                   # HDWSTATE — DHW subsystem state

    # =====================================================================
    # BUFFER — buffer tank state
    # Device map IDs 181-221
    # =====================================================================
    182: ("buffer_state", "byte", "buffer"),              # BuforSTATE

    # =====================================================================
    # CIRCUIT — work states for all circuits
    # Device map: Circuit{N}WorkState, Circuit{N}CalcTemp, Circuit{N}active
    # Values: 0=Off, 1=Comfort, 2=Eco, 3=Auto
    # =====================================================================
    139: ("heating_work_state", "byte", "circuit"),       # WS1 — primary work state (Winter/Summer)
    236: ("circuit1_work_state", "byte", "circuit"),      # Circuit1WorkState
    237: ("circuit1_calc_temp", "float", "circuit"),      # Circuit1CalcTemp — calculated supply temp
    279: ("circuit1_active", "byte", "circuit"),          # Circuit1active — 0=inactive, 1=active
    286: ("circuit2_work_state", "byte", "circuit"),      # Circuit2WorkState
    287: ("circuit2_calc_temp", "float", "circuit"),      # Circuit2CalcTemp
    314: ("circuit2_mixer_state", "byte", "circuit"),     # Circuit2MixerState

    # Circuits 3-7 — typically not connected but included for completeness
    # Circuit 3
    370: ("circuit3_thermostat_settings", "byte", "circuit"),  # Circuit3ThermostatSettings
    899: ("circuit3_thermostat_temp", "float", "circuit"),     # Circuit3thermostatTemp
    901: ("circuit3_active", "byte", "circuit"),               # Circuit3active

    # Circuit 4
    944: ("circuit4_work_state", "byte", "circuit"),      # Circuit4WorkState
    945: ("circuit4_calc_temp", "float", "circuit"),      # Circuit4CalcTemp
    985: ("circuit4_thermostat_temp", "float", "circuit"),# Circuit4thermostatTemp
    987: ("circuit4_active", "byte", "circuit"),          # Circuit4active

    # Circuit 5
    995: ("circuit5_work_state", "byte", "circuit"),      # Circuit5WorkState
    996: ("circuit5_calc_temp", "float", "circuit"),      # Circuit5CalcTemp
    1036: ("circuit5_thermostat_temp", "float", "circuit"),  # Circuit5thermostatTemp
    1038: ("circuit5_active", "byte", "circuit"),         # Circuit5active

    # Circuit 6
    753: ("circuit6_work_state", "byte", "circuit"),      # Circuit6WorkState
    754: ("circuit6_calc_temp", "float", "circuit"),      # Circuit6CalcTemp
    779: ("circuit6_thermostat_temp", "float", "circuit"),# Circuit6thermostatTemp
    781: ("circuit6_active", "byte", "circuit"),          # Circuit6active

    # Circuit 7 (no workstate/calctemp in device map — smaller param set)
    829: ("circuit7_thermostat_temp", "float", "circuit"),# Circuit7thermostatTemp

    # =====================================================================
    # HEAT_SOURCE — pump, compressor control, flow, preset temps
    # Device map IDs 456-523
    # =====================================================================
    463: ("heating_source_pump", "byte", "heat_source"),  # HeatSourceMainPumpState: 0=off, 1=on
    485: ("heating_cooling", "byte", "heat_source"),      # HeatingCooling mode setting
    486: ("current_source_work", "byte", "heat_source"),  # currentSourceWork — active heat source
    495: ("heating_or_cooling", "byte", "heat_source"),   # HeatingOrCooling — current mode
    502: ("compressor_speed", "word", "heat_source"),     # compressorSpeed (%)
    504: ("current_offset", "float", "heat_source"),      # currentOffset (°C)
    519: ("lack_flow_state", "byte", "heat_source"),      # lackFlowState — flow alarm
    612: ("current_flow", "float", "heat_source"),        # currentFlow — water flow meter reading

    # =====================================================================
    # THERMOSTAT — room thermostat readings (wireless zone sensors)
    # Device map IDs 524-555
    # Handled dynamically in _process_cycle() because the active index
    # shifts with block structure changes (scan 524-535 for first valid).
    # =====================================================================
    # (dynamic — see _process_cycle thermostat scan)

    # =====================================================================
    # CIRCULATION — DHW circulation pump
    # Device map IDs 431-453
    # =====================================================================
    432: ("circulation_state", "byte", "circulation"),    # CirculationState

    # =====================================================================
    # ENERGY — energy metering, work time counters
    # Device map IDs 914-925
    # =====================================================================
    917: ("periodic_energy", "float", "energy"),          # periodicEnergy (kWh)
    918: ("total_energy", "float", "energy"),             # totalEnergy (kWh)
    919: ("work_time", "float", "energy"),                # workTime (h)
    921: ("periodic_work_time", "float", "energy"),       # periodicWorkTime (h)

    # =====================================================================
    # ECO MODE — operating mode setting
    # Device map ID 1060 (MOD_Function_setting)
    # =====================================================================
    1048: ("eco_mode", "word", "heat_source"),            # 0=off, 64=on-1, 192=on-2
    # 1055: NOT MODONOFF — broadcast indices ≠ regParams tile IDs.
    #       Stays 0 even when compressor is running. Real MODONOFF TBD.

    # =====================================================================
    # ECONET — ecoNET300 network module
    # Device map IDs 350, 376-389
    # =====================================================================
    329: ("econet_firmware", "str", "econet"),

    # =====================================================================
    # HP_STATE — HP module operational readback
    # Device map IDs 1144-1148, 1158-1170, 1205-1207
    # Names from device_map.json (GM3 CMD_SCAN), cross-referenced with
    # Midea Modbus mapping table (120L-modbus-0052003044313-V-E.pdf).
    #
    # IMPORTANT: GM3 broadcast indices ≠ Modbus register addresses.
    # The Centrometal controller repackages Midea data in its own order.
    # ecoNET informationParams IDs are yet another separate numbering.
    # =====================================================================
    1144: ("hp_compressor_freq", "word", "hp_state"),     # MOD_Operating_frequency — Hz ✓
    1145: ("hp_operating_mode", "word", "hp_state"),      # MOD_Operating_mode — 0=off, 2=cooling, 3=heating
    1146: ("hp_exv_step", "word", "hp_state"),            # MOD_Fan_speed (device_map name misleading) — actually EXV1 valve steps
    1147: ("hp_capacity_req", "word", "hp_state"),        # MOD_Capasity_requirement
    1148: ("hp_revised_energy_req", "word", "hp_state"),  # MOD_Revised_energy_requirements
    1158: ("hp_error_code", "word", "hp_state"),          # MOD_P6_error_code
    1159: ("hp_odu_current", "word", "hp_state"),         # MOD_ODU_current — outdoor unit gross current (A)
    1160: ("hp_odu_voltage", "word", "hp_state"),         # MOD_ODU_VOLTAGE — outdoor unit gross voltage (V)
    1161: ("hp_pmv_opening", "word", "hp_state"),         # MOD_PMV_opening_degree
    1162: ("hp_model", "word", "hp_state"),               # MOD_Model
    1163: ("hp_program_version", "word", "hp_state"),     # MOD_Program_version
    1164: ("hp_current_error", "word", "hp_state"),       # MOD_Current_error
    1165: ("hp_error_1", "word", "hp_state"),             # MOD_Error_1 (history)
    1166: ("hp_error_2", "word", "hp_state"),             # MOD_Error_2 (history)
    1167: ("hp_error_3", "word", "hp_state"),             # MOD_Error_3 (history)
    1168: ("hp_status_bit1", "word", "hp_state"),         # MOD_status_bit1
    1169: ("hp_status_bit2", "word", "hp_state"),         # MOD_status_bit2
    1170: ("hp_load_percent", "word", "hp_state"),        # MOD_Load_output — HP load %
    1179: ("hp_horsepower", "word", "hp_state"),          # MOD_HP
    1183: ("hp_unit_type", "word", "hp_state"),           # MOD_Unit_Type
    1205: ("hp_compressor_rpm", "word", "hp_state"),      # compressorRPMSpeed (RPM)
    1206: ("hp_valve_step", "word", "hp_state"),          # valveStep — EXV position (steps, 480=standby)
    1207: ("hp_fan_rpm", "word", "hp_state"),             # fanSpeed (RPM)

    # =====================================================================
    # HP_SENSOR — HP module temperature & sensor readback (raw INT = whole °C)
    # Device map IDs 1149-1182
    # Cross-referenced with Midea Modbus mapping table.
    # Sensor abbreviations from Annex E of Midea Installation Manual.
    # =====================================================================
    1149: ("hp_settings_temp", "word", "hp_sensor"),      # MOD_Settings_TEMP — target temp sent to HP
    1150: ("hp_evaporator_temp", "word", "hp_sensor"),    # T3 — heat exchanger (evaporator) temp ✓
    1151: ("hp_t4_outdoor_temp", "word", "hp_sensor"),    # T4 — outdoor ambient temp ✓
    1152: ("hp_discharge_temp", "word", "hp_sensor"),     # Tp — compressor discharge temp ✓
    1153: ("hp_water_inlet_temp_mod", "word", "hp_sensor"),  # MOD_water_inlet_temp — Tw_in from HP module
    1154: ("hp_water_outlet_temp", "word", "hp_sensor"),  # MOD_water_outlet_temp — Tw_out from HP module ✓
    1155: ("hp_tb1_temp", "word", "hp_sensor"),           # Tbt1 — buffer tank top temp (255=not connected)
    1156: ("hp_tb2_temp", "word", "hp_sensor"),           # Tbt2 — buffer tank bottom temp
    1157: ("hp_fins_surface_temp", "word", "hp_sensor"),  # MOD_Fins_surface_temperature

    # Discovery-confirmed sensors (param IDs match broadcast indices)
    1171: ("hp_t1_water_temp", "word", "hp_sensor"),      # T1 — IBH/AHS outlet water temp ✓
    1172: ("hp_water_inlet_temp", "word", "hp_sensor"),   # T1B — plate HX water inlet temp ✓
    1173: ("hp_t2_liquid_temp", "word", "hp_sensor"),     # T2 — plate HX refrigerant liquid side temp ✓
    1174: ("hp_t2b_gas_temp", "word", "hp_sensor"),       # T2B — plate HX refrigerant gas side temp ✓
    1175: ("hp_t5_temp", "word", "hp_sensor"),            # T5 — DHW tank temp
    1176: ("hp_ta_temp", "word", "hp_sensor"),            # Ta — indoor ambient temp (room temp control)
    1177: ("hp_dc_bus_current", "word", "hp_sensor"),     # MOD_Current_1 — DC bus current (×10 = A)
    1178: ("hp_dc_bus_voltage", "word", "hp_sensor"),     # MOD_Current_2 — DC bus voltage (÷10 = V)

    1180: ("hp_high_pressure", "word", "hp_sensor"),      # P1 — high-side refrigerant pressure (kPa)
    1181: ("hp_low_pressure", "word", "hp_sensor"),       # P2 — low-side refrigerant pressure (kPa)
    1182: ("hp_suction_temp", "word", "hp_sensor"),       # Th — compressor suction temp ✓

    # =====================================================================
    # HP_STATE — multi-module cascade readback (modules 2-5)
    # Device map IDs 1226-1253
    # Only present on installations with multiple HP modules.
    # =====================================================================
    1226: ("hp2_on_off", "word", "hp_state"),             # MOD_ON_OFF2
    1227: ("hp3_on_off", "word", "hp_state"),             # MOD_ON_OFF3
    1228: ("hp4_on_off", "word", "hp_state"),             # MOD_ON_OFF4

    # =====================================================================
    # ALARMS — controller alarm state
    # Discovered via broadcast analysis: idx 170 and 213 hold active alarm
    # code, idx 214 holds active alarm count. idx 1216 does NOT reflect
    # panel-level alarms (stays 0 even when alarms are active).
    # =====================================================================
    170: ("active_alarm_code", "byte", "heat_source"),     # Active alarm code (0=none, 10=source sensor, etc.)
    213: ("alarm_code_2", "byte", "heat_source"),          # Second alarm code slot
    214: ("active_alarm_count", "byte", "heat_source"),    # Number of active alarms
    1216: ("centrometal_alarms", "word", "heat_source"),    # HP-level alarm register (often 0)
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
        active_map: Optional[dict[int, tuple[str, str, str]]] = None,
    ):
        self.transport = transport
        self.flush_callback = flush_callback
        self.history_interval = history_interval
        self.write_lock = asyncio.Lock()  # Held during writes to pause broadcast reads
        self._sensors: dict[str, Any] = {}

        # Use filtered map if provided, otherwise full BROADCAST_MAP
        self._active_map = active_map if active_map is not None else BROADCAST_MAP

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
            for idx, (name, _, cat) in self._active_map.items():
                if cat in STATIC_CATEGORIES:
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
            mapping = self._active_map.get(idx)
            if not mapping:
                continue

            name, vtype, category = mapping
            if category in STATIC_CATEGORIES:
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
