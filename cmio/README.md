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
| `hp_discharge_temp` | int | °C | HP Tp | Compressor discharge pipe temp |
| `hp_evaporator_temp` | int | °C | HP T3 | Evaporator/fins bottom temp (outdoor HX) |
| `hp_fan_rpm` | int | RPM | HP module | Fan speed |
| `hp_flap_valve_step` | int | step | HP module | Flap valve position (480=standby) |
| `hp_high_pressure` | int | kPa | HP P1 | High-side refrigerant pressure |
| `hp_low_pressure` | int | kPa | HP P2 | Low-side refrigerant pressure |
| `hp_suction_temp` | int | °C | HP Th | Suction/return-air pipe temp ✓ |
| `hp_t1_water_temp` | int | °C | HP T1 | Final water outlet temp ✓ |
| `hp_t2_liquid_temp` | int | °C | HP T2 | Plate HX refrigerant liquid pipe temp ✓ |
| `hp_t2b_gas_temp` | int | °C | HP T2B | Plate HX refrigerant gas pipe temp ✓ |
| `hp_t4_outdoor_temp` | int | °C | HP T4 | Outdoor ambient temp — most reliable ✓ |
| `hp_valve_step` | int | step | HP module | EXV expansion valve position (0-480) |
| `room_temp_circuit2` | float | °C | Thermostat | Circuit 2 room thermostat reading (actual room temp) |
| `target_room_temp` | float | °C | Broadcast | Room/comfort temperature setpoint |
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
| HP module online | `hp_t1_water_temp` field exists | `hp_t1_water_temp` |
| COP | `(flow_m3h × ΔT × 1163) / (hp_current_amps × 230 × 1.6)` | `hp_water_inlet_temp`, `hp_water_outlet_temp`, `hp_current_amps` |

COP notes: ΔT = `hp_water_outlet_temp - hp_water_inlet_temp`. Flow rate not in broadcast — user-configured constant (~1.2 m³/h). `hp_current_amps` is DC side, multiply by ~1.6 for AC estimate. Only calculate when `hp_compressor_freq > 0`.

## Debug API

Local HTTP server for live broadcast data access. Disabled by default.

### Setup

```bash
# Install aiohttp (one-time)
cd ~/cm-dash/cmio
source venv/bin/activate
pip install aiohttp

# Add to .env
echo -e "\nAPI_ENABLED=true\nAPI_PORT=8080\nAPI_WRITES_ENABLED=false" >> .env

# Restart service
sudo systemctl restart cmio

# Verify
curl http://localhost:8080/api/health
```

### Configuration (.env)

```
API_ENABLED=true               # start the HTTP server (default: false)
API_PORT=8080                  # listen port (default: 8080)
API_WRITES_ENABLED=false       # allow POST /api/write (default: false)
```

### Endpoints

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/health` | Liveness check, uptime, cycle count, sensor count |
| GET | `/api/snapshot` | Current mapped sensor state (same data as Firestore) |
| GET | `/api/raw` | All broadcast values from last cycle (mapped + unmapped) |
| GET | `/api/raw/{index}` | Single broadcast index with raw hex + decoded value |
| GET | `/api/blocks` | Block structure (offsets, sizes) |
| POST | `/api/write` | Write parameter (requires `API_WRITES_ENABLED=true`) |

### Write endpoint

```bash
curl -X POST http://pi:8080/api/write \
  -H "Content-Type: application/json" \
  -d '{"param": "HDWTSetPoint", "value": 45}'
```

## Directory Structure

```
cmio/
├── main.py              # Entry point
├── cmcu_reader.py       # Broadcast reader wrapper
├── firebase_push.py     # Firestore writer
├── api.py               # Debug HTTP API (opt-in via .env)
├── register.py          # Device registration (run once)
├── scan_bus.py          # RS-485 bus scanner
├── gm3/                 # GM3 protocol library
├── device_map.json      # Parameter definitions
├── tests/               # Diagnostic scripts (see tests/README.md)
└── import/              # Data migration tools (see import/README.md)
```
