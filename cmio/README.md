# CMIO — Centrometal IO Service

Reads sensor data from Centrometal control units (CMCU) via RS-485 using the GM3 protocol, and pushes it to Firestore for the web dashboard.

**CMIO stores raw data only.** All data interpretation (state labels, blended temps, online status) belongs in the frontend.

## Setup

```bash
cd ~/cm-dash/cmio
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # Edit with your device ID and Firebase credentials
python register.py     # Register device info in Firestore (run once)
```

## Usage

```bash
python main.py                       # Run event-driven reader
python main.py --no-firebase         # Print to stdout (for testing)
python main.py --device-id pump-cabin
```

## Firestore Data Schema

All fields written to `devices/{device_id}/current/live` and `devices/{device_id}/history/{timestamp}`.

Every field below is **raw broadcast data** — no computed or derived values.

### Sensor Fields (from BROADCAST_MAP)

| Field | Type | Unit | Source | Description |
|-------|------|------|--------|-------------|
| `circuit2_current_temp` | float | °C | ADC | Circuit 2 current temperature |
| `crossover_temp_heating` | float | °C | ADC | Heating crossover temperature |
| `current_offset` | float | °C | Broadcast | Temperature offset |
| `dhw_current_temp` | float | °C | ADC | DHW (domestic hot water) tank temperature |
| `eco_mode` | int | — | Broadcast | Eco mode raw value (0=off, 64=on-1, 192=on-2) |
| `heating_source_pump` | int | — | Broadcast | Circulation pump state (0=off, 1=on) |
| `heating_work_state` | int | — | Broadcast | Work state (0=Off, 1=Comfort, 2=Eco, 3=Auto) |
| `hp_compressor_freq` | int | Hz | HP module | Compressor operating frequency (0=stopped) |
| `hp_current_amps` | int | A | HP module | Compressor current draw |
| `hp_discharge_temp` | int | °C | HP module | Discharge temperature |
| `hp_fan_rpm` | int | RPM | HP module | Fan speed |
| `hp_fins_temp` | int | °C | HP module | Evaporator fins surface temperature |
| `hp_flap_valve_step` | int | step | HP module | Flap valve position |
| `hp_high_pressure` | int | kPa | HP module | High-side refrigerant pressure |
| `hp_low_pressure` | int | kPa | HP module | Low-side refrigerant pressure |
| `hp_suction_temp` | int | °C | HP module | Suction temperature |
| `hp_t1_flow_temp` | int | °C | HP module | Main flow temperature (T1) |
| `hp_t3_temp` | int | °C | HP module | Air heat exchanger temperature (T3) |
| `hp_t4_outdoor_temp` | int | °C | HP module | Outdoor temperature (T4) — most reliable outside temp |
| `hp_tb1_temp` | int | °C | HP module | TB1 sensor (255 = not connected) |
| `hp_tb2_temp` | int | °C | HP module | TB2 sensor |
| `hp_valve_step` | int | step | HP module | Expansion valve position |
| `hp_water_inlet_temp_mod` | int | °C | HP module | Water inlet temp (HP module reading, whole °C) |
| `hp_water_outlet_temp_mod` | int | °C | HP module | Water outlet temp (HP module reading, whole °C) |
| `target_room_temp` | float | °C | Broadcast | Room/comfort temperature setpoint |
| `thermostat_temp_circuit2` | float | °C | Broadcast | Circuit 2 room thermostat reading |
| `weather_temp_adc` | float | °C | ADC | Weather sensor (precise but can glitch during block shifts) |

### Metadata Fields

| Field | Type | Description |
|-------|------|-------------|
| `timestamp` | string | ISO 8601 UTC timestamp of the reading |
| `_source` | string | Always `"cmcu_reader"` (added by firebase_push) |

### Not-Connected Sensors

These fields are defined in the broadcast map but filtered out when the sensor is not physically connected:

| Field | Condition |
|-------|-----------|
| `water_heater_temp` | ADC reads 999.0 (no sensor) |
| `lower_buffer_temp` | ADC reads 999.0 (no sensor) |
| `hp_water_outlet_temp` | ADC reads 999.0 (no sensor) |
| `circuit1_current_temp` | ADC reads 999.0 (no sensor) |
| `hp_tb1_temp` | Word value 255 (not connected) |
| `hp_low_pressure` | May be absent if HP module not reporting |
| `hp_suction_temp` | May be absent if HP module not reporting |

### Notes for Frontend

- All temperature fields from ADC sensors are **float** (e.g., 31.65°C)
- All temperature fields from HP module are **int** (whole °C, e.g., 35°C)
- Fields may be **absent** if the sensor is not connected — always handle missing fields
- All derivation logic (hp state, outside temp blending, eco mode labels, online status) belongs in the frontend

### Frontend Derivation Guide

These fields were previously computed by CMIO but are now the frontend's responsibility:

| Derived Field | Logic | Raw Fields Used |
|---------------|-------|-----------------|
| HP state | `hp_compressor_freq > 0` → heating | `hp_compressor_freq` |
| Heating pump running | `heating_source_pump > 0` | `heating_source_pump` |
| Outside temp (blended) | Use `hp_t4_outdoor_temp` as base; prefer `weather_temp_adc` if within ±2°C | `hp_t4_outdoor_temp`, `weather_temp_adc` |
| Eco mode label | 0→off, 64→on-1, 192→on-2 | `eco_mode` |
| HP module online | `hp_t1_flow_temp` is present | `hp_t1_flow_temp` |

## Directory Structure

```
cmio/
├── main.py              # Entry point
├── cmcu_reader.py       # Broadcast reader wrapper
├── firebase_push.py     # Firestore writer
├── register.py          # Device registration (run once)
├── scan_bus.py          # RS-485 bus scanner
├── gm3/                 # GM3 protocol library
├── device_map.json      # Parameter definitions
├── tests/               # Diagnostic scripts (see tests/README.md)
└── import/              # Data migration tools (see import/README.md)
```
