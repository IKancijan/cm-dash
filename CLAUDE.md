# CMHP Backend — Session Context

## Project Overview
Backend tooling for **CMHP** (Centrometal Heat Pump) dashboard. Includes a CLI monitor for the ecoNET300 REST API, a PyPlumIO-based polling service, and a CSV import tool for migrating from econet24.com.

**Repo:** https://github.com/kancijan/cm-dash
**Frontend repo:** https://github.com/kancijan/cm-dash-web

## Directory Structure
```
cm-dash/
  econet_monitor.py          # CLI tool for ecoNET300 HTTP API
  econet-api-reference.md    # Complete API reference document
  polling-service/
    ecomax_reader.py         # PyPlumIO polling service (serial RS-485)
    firebase_push.py         # Firestore writer module
    import_csv.py            # econet24 CSV to Firestore importer
    requirements.txt
    .env                     # FIREBASE_CREDENTIALS_PATH, DEVICE_SERIAL, etc.
  dump.json                  # API dumps (gitignored)
  dump_pump_on.json
  dump_pump_off2.json
  dump_pump_off3.json
  monitor_log.csv            # monitoring output (gitignored)
```

## econet_monitor.py — CLI Monitor

### Requirements
- Python 3.9+ (uses if/elif, not match/case)
- `requests` library
- ecoNET300 device on local network (if available)

### Commands
```bash
python3 econet_monitor.py --ip 192.168.1.180 status        # Full system status
python3 econet_monitor.py --ip 192.168.1.180 status --lang hr  # Croatian
python3 econet_monitor.py --ip 192.168.1.180 curve          # Heating curves (all enabled circuits)
python3 econet_monitor.py --ip 192.168.1.180 alarms --lang hr  # Alarm history
python3 econet_monitor.py --ip 192.168.1.180 alarms --code 10  # Filter by alarm code
python3 econet_monitor.py --ip 192.168.1.180 monitor --csv log.csv --interval 15  # Live monitoring
python3 econet_monitor.py --ip 192.168.1.180 get 119        # Get specific parameter
python3 econet_monitor.py --ip 192.168.1.180 set HDWTSetPoint 45  # Set parameter
python3 econet_monitor.py --ip 192.168.1.180 sysinfo        # System/network info
python3 econet_monitor.py --ip 192.168.1.180 dump -o out.json   # Full JSON dump
```

### Key Design Decisions
- `--lang` is a global flag (en/hr) applying to all commands
- `--timeout` default is 30s (editParams endpoint is slow)
- Circuit type (floor/radiator/fan-coil) detected dynamically from API
- Circuit active/inactive detected from temperature readings (0 or 999.0 = inactive)
- HP stale data flagged when compressor = 0 Hz (inlet/outlet temps unreliable)
- Water pump (PUMP_i) state from `informationParams[184]` (NOT 181 which is BuforSETTINGS)

### Alarm Codes
- Full EN + HR alarm code maps (100 codes)
- Codes 0-15: System sensor errors
- Codes 16-92: HP module alarm codes (E0-CP)
- Codes 93-98: Communication errors
- Code 99: Circuit 1 temp sensor error

## ecoNET300 API Reference

### Device Info
- **IP:** 192.168.1.180
- **Auth:** Basic auth (admin:admin)
- **Base URL:** `http://192.168.1.180/econet/`
- **Firmware:** S004.73 (controller), S004.43 (module)
- **Device ID:** 196SDHKA551GCPM60ZJ42RA

### Core Endpoints (working)
| Endpoint | Method | Purpose |
|----------|--------|---------|
| `regParams` | GET | Real-time sensors, schema, tiles |
| `editParams` | GET | All editable params, info params, sections (slow 10-30s) |
| `sysParams` | GET | System info, firmware, WiFi, alarms, network |
| `newParam?newParamName=X&newParamValue=Y` | GET | Write a parameter |
| `getSchedule` | GET | Read schedules |
| `password` | GET | Service password (SHA-512 hash) |
| `etpassword` | GET | ET service passwords (4 hashes) |
| `checkSoftwareUpdate` | GET | Check firmware updates |

### Remote Menu Endpoints (need cloud/uid)
rmStructure, rmParamsNames, rmParamsDescs, rmParamsData, rmParamsEnums,
rmParamsUnitsNames, rmCatsNames, rmCatsDescs, rmCurrentDataParams,
rmCurrentDataParamsEdits, rmAlarmsNames, rmLocksNames, rmExistingLangs,
rmLangs, rmNewParam, rmCurrNewParam, rmAccess, rmSaveLang

### System Endpoints
setSysParams, changePassword, iwlist, updateSoftware, downloadImg,
downloadConfig, getSchemaFromServer, getEmSchemaFromServer

### Key regParams Fields
```
curr.TempWthr              — Outside temperature
curr.TempBuforDown         — Buffer bottom temp
curr.TempBuforUp           — Buffer top temp (null if no sensor)
curr.TempCWU               — DHW tank temp
curr.TempCircuit2          — Circuit 2 flow temp
curr.Circuit2thermostatTemp — Circuit 2 thermostat
curr.MODwaterinlettemp     — HP water inlet
curr.MODwateroutlettemp    — HP water outlet
curr.MODOperatingfrequency — Compressor frequency (Hz)
curr.MODONOFF              — HP on/off state (0=Heating, 2=Pause — counterintuitive)
```

### Key editParams Parameters
| ID | Name | Value | Range |
|----|------|-------|-------|
| 261 | Circuit1BaseTemp | 35 | 21-60 |
| 274 | Circuit1CurveFloor | 0.3 | 0-4 |
| 275 | Circuit1Curveshift | 0 | -20 to 20 |
| 311 | Circuit2BaseTemp | 40 | 20-60 |
| 324 | Circuit2CurveFloor | 0.2 | 0-4 |
| 325 | Circuit2Curveshift | 4 | -20 to 20 |
| 103 | HDWTSetPoint | 45 | 5-60 |
| 183 | BuforsetPoint | 21 | 5-60 |
| 702 | SummerOn | 19 | 17-30 |
| 703 | SummerOff | 17 | 0-19 |

### informationParams Key Mappings
| Info ID | Meaning | Values |
|---------|---------|--------|
| 141 | Compressor frequency | 0-120 |
| 142 | Compressor running flag | 0/1 |
| 143 | Valve step | number |
| 144 | Fan speed | number |
| 145 | Pressure 1 | kPa |
| 146 | Pressure 2 | kPa |
| 184 | PUMP_i (water pump) | on/off |
| 213 | Compressor current | A |

### schemaParams — Component State
Second boolean = visible on hydraulic schema (NOT necessarily active for heating)
- `podloga1`: true — Circuit 1 floor heating on schema
- `CWU`: false — DHW disabled
- `grzanie_CWU`: false — DHW heating disabled
- `pompa_CWU`: false — DHW pump disabled
- `Bufor`: true — Buffer active
- `pompa_ciepla`: true — Heat pump active

### User's System
- Circuit 1: Floor heating — DISABLED (Circuit1CurrentTemp = 0)
- Circuit 2: Floor heating — ACTIVE (TempCircuit2 = real values)
- DHW: DISABLED (all CWU schema entries = false)
- Buffer: Active, target 21C
- Circuits 3-7: Not connected (temp = 999.0)

## Polling Service

### ecomax_reader.py
- Uses PyPlumIO for serial RS-485 connection to ecoMAX controller
- Event-driven: subscribes to sensor changes
- Pushes to Firestore via firebase_push.py
- Config via .env file

### import_csv.py
- Imports econet24.com CSV exports to Firestore
- Auto-extracts device ID from filename
- Creates both history subcollection docs AND parent device doc (latest snapshot)
- Deterministic doc IDs (safe for re-runs)
- Batched writes (500 per batch)

### Firebase
- **Project:** cm-dash-61f56
- **Credentials:** polling-service/firebase-credentials.json
- **Service account:** firebase-adminsdk-fbsvc@cm-dash-61f56.iam.gserviceaccount.com
- **Required role:** Cloud Datastore User (NOT just Realtime Database)

## Technical Manual Reference
- **HPCU360iCMP Technical Instructions** (PDF) at ~/Downloads/
- Heating curve formula: T_flow = T_base + curve_factor * (T_base - T_outside)
- Service password for physical panel: 0001
- rmAccess password: unknown (0001 doesn't work for web remote menu)
