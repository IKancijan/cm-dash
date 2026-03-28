# Centrometal MHP10R290CM — ecoNET300 API Reference & Monitor

## System Overview

**Heat pump**: Centrometal MHP10R290CM (R290, 10kW, single-phase, high-temp)
**Controller**: HPCU360iCMP (touch screen panel + executive module)
**Controller firmware**: S004.73 (controller), S004.43 (ecoNET300), C100.01.50 (heat pump module)
**Serial**: 196SDHKA551GCPM60ZJ42RA
**Connection**: ecoNET300 (HPnet300CM) local REST API over HTTP

### Hardware Architecture (from HPCU360iCMP Technical Manual)

The HPCU360iCMP controller consists of two components:
- **Control panel**: Touch screen (480x272 px), 12 VDC, room-mountable, can act as room thermostat
- **Executive module**: Wall-mounted, 230 VAC, connects to pumps/servos/sensors, 6A rated

**Supported hydraulic schemes:**
- **Scheme 2**: Hydraulic crossover + DHW tank — crossover serves as low-loss header
- **Scheme 3** (this system): Buffer tank + DHW tank — buffer stores thermal energy

**Circuit architecture:**
- **Circuit 1** = Direct circuit (no mixer valve) — pump only, flow temp follows buffer directly. Preset temp auto-increases to guarantee heat for adjustable circuits.
- **Circuits 2–3** = Adjustable circuits (with mixer valve + servo) — independent temp control via mixing valve. Valve opening time configurable (90–255 sec typical).
- **Circuits 4–7** = Additional adjustable circuits (firmware support, require additional modules)

**Circuit types** (selectable per circuit):
- **Radiator** — standard radiator heating
- **Floor heating** — with max temp protection (controller caps at 55°C to prevent floor damage/burns)
- **Fan-coil** — heating/cooling via fan-coil unit. Note: when cooling mode active, fan-coil circuit has priority and won't heat.

**Temperature sensors:**
- CT-10: Standard sensor (-40 to +110°C), NTC 10K thermistor
- CT10-P: Outdoor sensor (-40 to +40°C), NTC 10K thermistor
- 999.0°C = no sensor connected

**Cascade support**: Up to 5 heat pumps via M-BUS (ModBus). Priority: pump group > start count > runtime.

### Current System Layout
- **Heat pump** (pompa_ciepla) → **Buffer tank** (Bufor, scheme 3)
- **Circuit 1**: Floor heating — DISABLED (configured but not active, Circuit1CurrentTemp = 0). Direct circuit, no mixer.
- **Circuit 2**: Floor heating (active) — adjustable circuit with mixer, pump & eSTER thermostat
- **DHW**: Domestic hot water tank (CWU) — DISABLED on physical controller
- Circuits 3–7: Configured in firmware but no sensors connected (999.0°C = no sensor)

### Important Notes on Data Reliability
- **schemaParams `is_visible` boolean** indicates visibility on the hydraulic diagram, NOT whether a circuit is enabled for heating. Use actual temperature readings to determine active circuits.
- **Circuit active detection**: `TempCircuit{N}` = 0 or 999.0 means circuit is inactive. Circuit 1 uses the key `Circuit1CurrentTemp` (not `TempCircuit1`).
- **Circuit type**: Determined dynamically from `Circuit{N}TypeSettings` params, not from schema key names. Both Circuit 1 and 2 are floor heating type on this system.
- **HP paused temps**: When compressor = 0 Hz, HP inlet/outlet and crossover temperatures are stale (residual heat, no water flow).

---

## API Endpoints

Base URL: `http://<econet300-ip>/econet/`
Auth: HTTP Basic (`admin`/`admin` by default)

### Core Data Endpoints

| Endpoint | Method | Purpose | Status |
|---|---|---|---|
| `regParams` | GET | Real-time sensor readings, schemaParams, tilesParams | Working |
| `editParams` | GET | All editable/choice/information params, sections structure | Working (slow, ~10-30s) |
| `sysParams` | GET | System info, firmware, WiFi, alarms, network status | Working |
| `newParam?newParamName=<ID>&newParamValue=<VALUE>` | GET | Write a parameter value | Working |
| `regParamsData` | GET | Additional reg data (extended readings) | Fails locally (needs cloud) |

### Schedule Endpoints

| Endpoint | Method | Purpose | Status |
|---|---|---|---|
| `getSchedule` | GET | Read schedules | Working (empty if none) |
| `setSchedule?scheduleType=&timeOfWeek=&values=&scheduleDev=` | GET | Write schedules | Untested |

### Remote Menu Endpoints (require cloud/uid)

| Endpoint | Params | Purpose |
|---|---|---|
| `rmStructure` | `?lang=` | Full controller menu tree |
| `rmParamsNames` | `?lang=` | Parameter names (localized) |
| `rmParamsDescs` | `?lang=` | Parameter descriptions (localized) |
| `rmParamsData` | — | All remote menu parameter values |
| `rmParamsEnums` | `?lang=` | Enum value labels |
| `rmParamsUnitsNames` | `?lang=` | Unit names (localized) |
| `rmCatsNames` | `?lang=` | Category names |
| `rmCatsDescs` | `?lang=` | Category descriptions |
| `rmCurrentDataParams` | `?lang=` | Current data display params |
| `rmCurrentDataParamsEdits` | — | Editable current params |
| `rmAlarmsNames` | `?lang=` | Alarm names (localized) |
| `rmLocksNames` | `?lang=` | Lock names |
| `rmExistingLangs` | — | Available languages list |
| `rmLangs` | — | Language list |
| `rmNewParam` | `?newParamIndex=&newParamValue=` | Write via remote menu index |
| `rmCurrNewParam` | `?newParamKey=&newParamValue=` | Write via current param key |
| `rmAccess` | `?password=` | Service menu password check |
| `rmSaveLang` | `?lang=` | Set language |

> **Note**: All `rm*` endpoints return errors locally. They require the econet24.com cloud
> connection with a `uid` parameter. The `regParamsData` endpoint also fails locally.

### Schema/Asset Endpoints

| Endpoint | Method | Purpose | Status |
|---|---|---|---|
| `getSchemaFromServer?name=` | GET | Get hydraulic schema SVG by name | Untested |
| `getEmSchemaFromServer?name=` | GET | Get EM schema SVG | Untested |
| `getProdLogoFromServer?name=` | GET | Get product logo | Untested |
| `runSchemaDownload?name=` | GET | Trigger schema download from cloud | Untested |

### System/Admin Endpoints

| Endpoint | Method | Purpose | Status |
|---|---|---|---|
| `setSysParams?ssid=&password=&security=&regRefresh=` | GET | Set WiFi/refresh params | Untested |
| `changePassword?oldUserName=&oldPassword=&newUserName=&newPassword=` | GET | Change web UI credentials | Untested |
| `password` | GET | Service password (returns SHA-512 hash) | Working |
| `etpassword` | GET | ET service passwords (4 hashed entries) | Working |
| `iwlist` | GET | Scan WiFi networks | Untested |
| `checkSoftwareUpdate` | GET | Check for firmware updates | Working |
| `updateSoftware` | GET | Trigger firmware update | Untested |
| `downloadImg` | GET | Download firmware image | Untested |
| `downloadConfig` | GET | Download config | Untested |

---

## Confirmed Sensor Readings (from regParams.curr)

| Field | Description | Example | Notes |
|---|---|---|---|
| `TempWthr` | Outside temperature | 12.8°C | |
| `TempBuforDown` | Buffer tank bottom | 22.4°C | |
| `TempBuforUp` | Buffer tank top | null | No sensor installed |
| `TempCWU` | DHW tank temperature | 10.9°C | |
| `Circuit1CurrentTemp` | Circuit 1 flow temperature | 0 | ⚠️ Key is NOT `TempCircuit1` |
| `TempCircuit2` | Circuit 2 flow temperature | 26.2°C | |
| `TempCircuit3`–`TempCircuit7` | Circuit 3–7 flow temperatures | 999.0 | 999.0 = no sensor |
| `Circuit2thermostatTemp` | Circuit 2 room thermostat | 19.0°C | |
| `Circuit1thermostat` | Circuit 1 thermostat | 0 | Not connected |
| `MODwaterinlettemp` | Heat pump water inlet | 24°C | ⚠️ Stale when compressor off |
| `MODwateroutlettemp` | Heat pump water outlet | 27°C | ⚠️ Stale when compressor off |
| `MODOperatingfrequency` | Compressor frequency | 41 Hz | 0 = paused |
| `MODONOFF` | Heat pump on/off state | 2 | See HP state values below |
| `MODONOFF2`–`MODONOFF5` | Additional HP modules state | 0 | For cascade setups |

### HP State Values (MODONOFF)

From web UI translations: 0=Cooling, 1=Heating, 2=Buffer, 3=DHW, but actual behavior observed:
- `0` = seen during active heating (compressor running)
- `2` = seen during pause/standby (compressor stopped)

> Note: regParams tile ID 1055 does NOT map to the same broadcast stream index.
> The real broadcast index for MODONOFF is TBD.

### Component Schema State (from regParams.schemaParams)

Each entry format: `[[[value, type, unit]], is_visible_on_schema, is_present_in_config]`

> ⚠️ **`is_visible_on_schema` does NOT mean the circuit is enabled for heating.**
> It only means the component is drawn on the hydraulic diagram.
> Use actual temperature readings to determine if a circuit is active.

| Key | Component | Visible | Type |
|---|---|---|---|
| `pompa_ciepla` | Heat pump | true | System |
| `Bufor` | Buffer tank | true | System |
| `grzanie_bufor` | Buffer heating | true | System |
| `mieszacz_bufor` | Buffer mixer | true | System |
| `podloga1` | Floor heating slot 1 | true | Circuit |
| `grzejnik2` | Radiator slot 2 | false | Circuit |
| `CWU` | DHW tank | **false** | DHW (disabled) |
| `grzanie_CWU` | DHW heating | **false** | DHW (disabled) |
| `pompa_CWU` | DHW pump | **false** | DHW (disabled) |
| `cyrkulacja_CWU` | DHW circulation | **false** | DHW (disabled) |
| `pompa_ON_podloga1` | Circuit 1 pump | true | Pump |
| `pompa_ON_grzejnik2` | Circuit 2 pump | true | Pump |
| `pompa_GZ` | Main circulation pump | true | Pump |
| `pompa_kociol_ON` | Boiler pump | true | Pump |
| `termostat2-en` | Circuit 2 thermostat enabled | true | Thermostat |
| `reakcja_termostat2-en` | Circuit 2 thermostat reaction | true (NO HEAT) | Thermostat |

### Schema Key Naming Convention
- `podloga` = floor heating (Polish: podłoga)
- `grzejnik` = radiator (Polish: grzejnik)
- `klimakonwektor` = fan-coil
- `CWU` = DHW (Polish: ciepła woda użytkowa)
- `Bufor` = buffer tank
- `pompa` = pump
- `mieszacz` = mixer
- `termostat` = thermostat
- `reakcja` = reaction/response
- `temp_` prefix = temperature display value on schema

---

## Confirmed Editable Parameters (from editParams.data)

### Circuit 1 — Floor Heating (DISABLED)

| ID | Name | Value | Min | Max | Description |
|---|---|---|---|---|---|
| 269 | Circuit1TypeSettings | 2 | — | — | Circuit type (dynamic, value 2 = floor on this system) |
| 236 | Circuit1WorkState | 1 | 0 | 3 | 0=Off, 1=Day, 2=Night, 3=Scheduled |
| 238 | Circuit1ComfortTemp | 18.0 | 10 | 35 | Day setpoint (°C) |
| 239 | Circuit1EcoTemp | 19.0 | 10 | 35 | Night setpoint (°C) |
| 240 | Circuit1DownHist | 0.5 | 0 | 5 | Hysteresis (°C) |
| 261 | Circuit1BaseTemp | 35 | 21 | 60 | Base flow temperature (°C) |
| 262 | Circuit1TempReduction | 5 | 0 | 20 | Temperature reduction (°C) |
| **274** | **Circuit1CurveFloor** | **0.3** | **0** | **4** | **Weather compensation curve** |
| **275** | **Circuit1Curveshift** | **0** | **-20** | **+20** | **Parallel curve shift** |
| 271 | Circuit1MinTempFloor | 20 | 10 | 37 | Minimum flow temp (°C) |
| 272 | Circuit1MaxTempFloor | 37 | 20 | 55 | Maximum flow temp (°C) |

### Circuit 2 — Floor Heating (ACTIVE)

| ID | Name | Value | Min | Max | Description |
|---|---|---|---|---|---|
| 319 | Circuit2TypeSettings | 2 | — | — | Circuit type (dynamic, value 2 = floor on this system) |
| 286 | Circuit2WorkState | 1 | 0 | 3 | 0=Off, 1=Day, 2=Night, 3=Scheduled |
| 288 | Circuit2ComfortTemp | 20.0 | 10 | 35 | Day setpoint (°C) |
| 289 | Circuit2EcoTemp | 19.0 | 10 | 35 | Night setpoint (°C) |
| 290 | Circuit2DownHist | 1.0 | 0 | 5 | Hysteresis (°C) |
| 311 | Circuit2BaseTemp | 40 | 20 | 60 | Base flow temperature (°C) |
| 312 | Circuit2TempReduction | 0 | 0 | 20 | Temperature reduction (°C) |
| **324** | **Circuit2CurveFloor** | **0.2** | **0** | **4** | **Weather compensation curve** |
| **325** | **Circuit2Curveshift** | **+4** | **-20** | **+20** | **Parallel curve shift** |
| 321 | Circuit2MinSetTempFloor | 18 | 10 | 35 | Minimum flow temp (°C) |
| 322 | Circuit2MaxSetTempFloor | 35 | 18 | 55 | Maximum flow temp (°C) |

### Circuits 3–7 (Configured but no sensors)

| Circuit | TypeSettings ID | Type Value | Curve ID | Shift ID | Base Temp ID |
|---|---|---|---|---|---|
| 3 | 369 | 1 (radiator) | — | — | 361 |
| 4 | 977 | 1 (radiator) | — | — | 969 |
| 5 | 1028 | 1 (radiator) | — | — | 1020 |
| 6 | — | — | — | — | 763 |
| 7 | — | — | — | — | 813 |

### DHW (Domestic Hot Water) — DISABLED

| ID | Name | Value | Min | Max | Description |
|---|---|---|---|---|---|
| 103 | HDWTSetPoint | 45 | 5 | 60 | Target temperature (°C) |
| 104 | HDWTSetPointDownHist | 5 | 2 | 18 | Hysteresis (°C) |
| 119 | HDWusermode | 1 | 0 | 0 | ⚠️ NOT the real DHW on/off — minv=maxv=0, value unreliable |
| 115 | HDWStartOneLoading | 0 | — | — | Trigger one-time DHW load |

> **DHW enabled/disabled** is determined from `regParams.schemaParams.CWU` (second boolean).
> When disabled on the physical controller, `CWU`, `grzanie_CWU`, `pompa_CWU`, `cyrkulacja_CWU` are all `false`.

### Buffer Tank

| ID | Name | Value | Min | Max | Description |
|---|---|---|---|---|---|
| 183 | BuforsetPoint | 21 | 5 | 60 | Target temperature (°C) |
| 188 | BuforSetTempDownHist | 2 | — | — | Hysteresis (°C) |

### Summer Mode

| ID | Name | Value | Min | Max | Description |
|---|---|---|---|---|---|
| 702 | SummerOn | 19 | 17 | 30 | Enable summer mode at this outside temp |
| 703 | SummerOff | 17 | 0 | 19 | Disable summer mode at this outside temp |

### Weather Control & Heating Curves (from Technical Manual)

Flow temperature is calculated from the heating curve based on outdoor temperature. Proper curve selection is critical for room temperature stability.

**Heating curve guidelines:**
- Floor heating: **0.2–0.8**
- Low temperature radiator heating: **0.8–1.6**

**Heating curve tuning:**
- If outdoor temp drops and room temp *increases* → curve is too high, lower it
- If outdoor temp drops and room temp *also drops* → curve is too low, raise it
- If room temp is correct during frost but too low in warmer weather → increase curve shift, decrease curve
- If room temp is too low during frost but too high in warmer weather → decrease curve shift, increase curve

**Operating modes:**
- **Comfort (Day)**: Room temp = Preset comfort temperature
- **Eco (Night)**: Room temp = Preset economical temperature
- **Schedule**: Switches between Comfort/Eco based on time programs
- **Auto-Comfort**: Comfort during scheduled periods, circuit OFF outside them
- **Auto-Eco**: Eco during scheduled periods, circuit OFF outside them
- **Off**: Circuit disabled

**DHW modes:**
- **On**: DHW tank maintains preset temperature
- **Off**: DHW heating disabled
- **One-time load**: Single DHW charge cycle (useful when DHW normally off to save energy)

### Heat Pump Module Parameters

| ID | Name | Value | Description |
|---|---|---|---|
| 1060 | MODFunctionsetting | 0 | Function setting |
| 1075 | MODTestrun | 0 | Test run mode |
| 1101 | MODtintervalC | 5 | Cooling interval (min) |
| 1102 | MODdT1SC | 5 | Cooling delta T |
| 1104 | MODT4cmax | 52 | Max outdoor temp allowing cooling |
| 1105 | MODT4cmin | 10 | Min outdoor temp allowing cooling |
| 1106 | MODtintervalH | 5 | Heating interval (min) |
| 1107 | MODdT1SH | 4 | Heating delta T |
| 1109 | MODT4hmax | 25 | Max outdoor temp allowing heating |
| 1110 | MODT4hmin | -20 | Min outdoor temp allowing heating |
| 1092 | MODTIntervalDHW | 5 | DHW compressor restart delay (min) |
| 1093 | MODT4DHWmax | 43 | Max outdoor temp for DHW mode |
| 1094 | MODT4DHWmin | -10 | Min outdoor temp for DHW mode |
| 1214 | centrometal_disinfection | 0 | Legionella disinfection settings |

### Circulation

| ID | Name | Value | Min | Max | Description |
|---|---|---|---|---|---|
| 433 | CirculationTempStart | 30 | 20 | 60 | Start temperature (°C) |
| 434 | CirculationTimework | 20 | 1 | 100 | Work time (min) |
| 435 | CirculationTimestop | 10 | 1 | 100 | Pause time (min) |

### AHS (Additional Heat Source)

| ID | Name | Value | Description |
|---|---|---|---|
| — | AHS enable | choiceParam | Enable/disable additional heat source |
| — | AHS enable condition | choiceParam | Mode: Time, Delta, or Outdoor temp |

**AHS modes** (from technical manual):
- **Time**: AHS activates after set time if HP can't reach target. Requires outdoor temp below threshold.
- **Delta**: AHS activates if supply temp doesn't rise by 1°C within set time. Requires outdoor temp below threshold.
- **Outdoor temp**: AHS activates when outdoor temp drops below set threshold. Configurable set temp during AHS operation + hysteresis.

### IBH (Internal Backup Heater)

| ID | Name | Description |
|---|---|---|
| 1089 | MODParametersettings2 | IBH parameter bitmask |

**IBH settings** (from technical manual):
- IBH support enable — enable/disable flow heater support
- Outdoor temp for enable IBH — below this value, IBH activates
- Temp outlet diff for enable IBH (dT1) — delta of set vs current supply temp above which IBH activates
- IBH1 time delay, IBH1-2 time delay — set per HP manufacturer recommendations

### Legionella Disinfection

| ID | Name | Value | Description |
|---|---|---|---|
| 1214 | centrometal_disinfection | 0 | Disinfection settings bitmask |

**Disinfection options** (from technical manual):
- Support: OFF / AHS / DHW heater
- Preset temperature during disinfection
- Starting hour and start day of week
- "Only AHS" option when AHS selected

---

## Information Parameters (Read-Only, from editParams.informationParams)

### Identified Parameters

| ID | Description | Example (off) | Example (on) | Section |
|---|---|---|---|---|
| 11 | DHW temperature | 10.9 | — | Status |
| 21 | HP condenser/flow temp | 21.0 | 21.0 | Status |
| 22 | HP outlet temp | 21.0 | 26.0 | Status |
| 31 | Unknown flag | 1 | 0 | Status |
| 33 | HP outlet temp (integer) | 22 | 26 | Status |
| 34 | Outside temp (from HP) | 11.4 | 12.0 | Status |
| 42 | Buffer/flow temp | 19.9 | 21.0 | Status |
| 43 | HP outlet temp | 21.0 | 26.0 | Status |
| 61 | Circuit 2 flow temp | 21.9 | 21.1 | 99506 |
| 62 | HP outlet temp | 26.59 | 26.54 | 99506 |
| 64 | Mixer pump state | off | on | 99506 |
| **184** | **Water pump PUMP_i** | **off** | **on** | **99518** |
| 141 | Compressor frequency | 0 | 36 | 99516 |
| 142 | Compressor running flag | 0 | 1 | 99516 |
| 143 | Expansion valve step | 480 | 440 | 99516 |
| 144 | Fan speed (RPM) | 0 | 520 | 99516 |
| 145 | Refrigerant pressure 1 (kPa ÷100) | 7.2 | 8.8 | 99515 |
| 146 | Refrigerant pressure 2 (kPa ÷100) | 6.8 | 6.1 | 99515 |
| 151–156 | HP temp sensors (T1, T2, T2B, TW_in, TW_out, T3) | varies | varies | 99515 |
| 161–164 | HP detailed (freq, current, valve, fan) | varies | varies | 99516 |
| 185 | Unknown relay state | off | on | 99518 |
| 191 | Unknown state (HP related) | off | on | 99519 |
| 212 | Unknown state | on | on | — |
| 213 | Compressor current | 0 | 52 | — |

### Firmware/Version Info

| ID | Value | Description |
|---|---|---|
| 121 | S004.73 | Controller firmware version |
| 122 | S004.43 | ecoNET300 firmware version |
| 123 | C100.01.50 | Heat pump module version |
| 124 | 196SDHKA551GCPM60ZJ42RA | Serial number |
| 125 | H1.0.0 | Hardware version |
| 126 | 1006909351 | Device ID |
| 131 | 3.2.3881 | System version |

### Data Scan Register Mapping (Physical Controller)

The physical controller's "Data scan" screen shows numbered registers. Known mappings:

| Register | Description | API Source |
|---|---|---|
| 1 | Outside temperature | curr.TempWthr |
| 2 | Season mode (Winter/Summer) | — |
| 3 | Hydraulic crossover state | — |
| 8 | HP state (Pause/Heating/etc.) | curr.MODONOFF |
| 9–12 | Various temperatures | — |
| 13 | Compressor frequency (Hz) | curr.MODOperatingfrequency |
| 14 | Compressor current (A) | info[213] |
| 15 | Expansion valve step (P) | info[143] |
| 16 | Fan speed (RPM) | info[144] |
| 17 | Refrigerant pressure 1 (kPa) | info[145] × 100 |
| 18 | Refrigerant pressure 2 (kPa) | info[146] × 100 |
| **19** | **Water pump PUMP_i (ON/OFF)** | **info[184]** |
| 57 | Unknown state (OFF) | — |
| 58 | Temperature (-5°C) | — |
| 59 | Unknown state (OFF) | — |
| 60 | Temperature (10°C) | — |
| 61 | Controller firmware | S004.73 |
| 62 | HP module version | C100.01.50 |
| 63 | ecoNET300 firmware | S004.43 |

---

## System Parameters (from sysParams)

| Field | Example | Description |
|---|---|---|
| `protocolType` | `gm3_pomp` | Communication protocol |
| `regType` | — | Controller type |
| `controllerID` | `ecoMAX360i` | Controller model identifier |
| `modulePanelSoftVer` | `S004.73_1.50` | Panel + HP module firmware |
| `moduleASoftVer` | `S004.43` | ecoNET300 module firmware |
| `ecosrvSoftVer` | `3.2.3881` | ecoNET300 software version |
| `softVer` | `S004.73` | Current firmware version |
| `uid` | `196SDHKA551GCPM60ZJ42RA` | Device serial / UID |
| `login` | `admin` | Current web UI username |
| `password` | `admin` | Current web UI password |
| `wlan0` | `192.168.1.180` | WiFi IP address |
| `eth0` | `0.0.0.0` | Ethernet IP (not connected) |
| `ssid` | — | Connected WiFi network |
| `encryption` | — | WiFi security type |
| `signal` | `-60` | WiFi signal strength (dBm) |
| `quality` | `66` | WiFi quality (%) |
| `wifi` | `true` | WiFi connected |
| `lan` | `true` | LAN connected |
| `mainSrv` | `true/false` | Cloud server connection |
| `regRefresh` | `5` | Data refresh interval (seconds) |
| `remoteMenu` | `false` | Remote menu support |
| `regAllowed` | `true` | Device registration allowed |
| `schemaID` | `4` | System schema ID |
| `regProd` | `100` | Product registration ID |
| `routerType` | `mr3020-v3` | ecoNET300 hardware type |
| `settingsVer` | `39098` | Settings version counter |
| `prodLogo` | `100` | Product logo ID |

### Alarm History (from sysParams.alarms)

Array of alarm events: `{code, fromDate, toDate, service}`

Known alarm codes from this system:

| Code | EN Description | HR Description |
|---|---|---|
| 1 | No communication with the controller | Nema komunikacije s upravljačkom jedinicom |
| 8 | Circuit 3 temperature sensor error | Greška osjetnika temperature polaza kruga 3 |
| 10 | Source sensor error | Greška osjetnika izvora topline |
| 11 | No communication with eSTER thermostat | Nema komunikacije s termostatom |
| 25 | Alarm code E9 (HP module) | Kod alarma E9 |
| 36 | Alarm code P1 (HP module) | Kod alarma P1 |
| 78 | Alarm code C4 (HP module) | Kod alarma C4 |
| 99 | Circuit 1 temperature sensor error | Greška osjetnika temperature polaza kruga 1 |
| 100 | Unknown (not in UI translations) | — |

### Full Alarm Code Reference

- Codes 0–15, 99: Controller-level alarms with descriptive names
- Codes 16–34: HP module E-codes (E0–EP)
- Codes 35–54: HP module P-codes (P0–PP)
- Codes 55–73: HP module H-codes (H0–HP)
- Codes 74–92: HP module C-codes (C0–CP)
- Codes 93–98: Communication errors (E2)
- Mapping formula: alarm code N → web UI translation key `ta{hex(N+1)}`
- Full EN + HR mappings in `ALARM_CODES` and `ALARM_CODES_HR` dicts in `econet_monitor.py`

---

## editParams Structure Reference

The `editParams` response contains multiple sub-structures:

### editableParams
Numeric parameters with `[register, type, editable, min?, max?, step?]`.

### choiceParams
Boolean/enum parameters with bitmask operations: `[register, {choice_index: [set_bits, clear_bits]}, current_state]`.

### informationParams
Read-only display values: `[visible, [[value, type, unit]]]`. Type/unit codes from web UI translations:
- Unit 0 = no unit, 1 = °C, 2 = %, 3 = sec, 4 = min, 5 = h, 17 = Hz, 18 = MPa, 23 = Hz(?), 25 = RPM(?), 26 = P(?)

### sections
UI sections grouping params: `[null, is_visible, [[type, key], ...]]`
- Type `"0"` = editableParams key
- Type `"1"` = choiceParams key
- Type `"7"` = informationParams key
- Type `"8"` = sub-section reference
- Type `"RO"` = informationParams key (read-only display)

### HP Information Sections

| Section | Description | Info Param Keys |
|---|---|---|
| 99515 | HP 1 — Temperature sensors | 151–156 (T1, T2, T2B, TW_in, TW_out, T3) |
| 99516 | HP 1 — Compressor data | 161–164 (freq, current, valve step, fan) |
| 99517 | HP outputs 1 — Valves/pumps | 171–176 (SV3, P_m, P_p, P_o, SV2, SV1) |
| 99518 | HP outputs 2 — Pump/heaters | 181–186 (includes PUMP_i at 184) |
| 99519 | HP stats | 191–195 |

### HP Output Params Detail (from on/off comparison dumps)

**Section 99517 — HP Outputs 1 (Valves & Pumps):**

| Info | Description | Off | On |
|---|---|---|---|
| 171 | SV3 solenoid valve | off | — |
| 172 | Mixed pump P_m | off | — |
| 173 | Return water pump P_p | off | — |
| 174 | External water pump P_o | off | — |
| 175 | SV2 solenoid valve | off | — |
| 176 | SV1 solenoid valve | off | — |

**Section 99518 — HP Outputs 2 (Pump & Heaters):**

| Info | Description | Off | On | Notes |
|---|---|---|---|---|
| 181 | Unknown | off | off | NOT PUMP_i (does not change with HP cycle) |
| 182 | Unknown | off | off | |
| 183 | Unknown | off | off | |
| **184** | **Water pump PUMP_i** | **off** | **on** | **Confirmed via Data scan reg 19** |
| 185 | Unknown relay | off | on | Turns on/off with HP cycle |
| 186 | Unknown | off | off | |

**Section 99519 — HP Stats:**

| Info | Description | Off | On | Notes |
|---|---|---|---|---|
| 191 | Unknown state | off | on | Turns on/off with HP cycle |
| 192–195 | Unknown | off | off | |

**Other params that change during HP operation:**

| Info | Description | Off | On |
|---|---|---|---|
| 31 | Unknown flag | 1 | 0 |
| 64 | Mixer pump (section 99506) | off | on |
| 142 | Compressor running flag | 0 | 1 |
| 212 | Unknown state | off | on |
| 213 | Compressor current (A) | 0 | 52 |

---

## Example API Calls

### Read all sensor data
```bash
curl -u admin:admin http://192.168.1.180/econet/regParams | python -m json.tool
```

### Read all parameters
```bash
curl -u admin:admin http://192.168.1.180/econet/editParams | python -m json.tool
```

### Set heating curve (Circuit 2 floor — active circuit)
```bash
# Set curve factor to 0.3
curl -u admin:admin "http://192.168.1.180/econet/newParam?newParamName=324&newParamValue=0.3"

# Set curve shift to +3
curl -u admin:admin "http://192.168.1.180/econet/newParam?newParamName=325&newParamValue=3"
```

### Set DHW target temperature
```bash
curl -u admin:admin "http://192.168.1.180/econet/newParam?newParamName=103&newParamValue=48"
```

### Set buffer target temperature
```bash
curl -u admin:admin "http://192.168.1.180/econet/newParam?newParamName=183&newParamValue=25"
```

---

## Python Monitor Script

See `econet_monitor.py` — a CLI tool for monitoring and controlling the system.

```bash
pip install requests

# Status overview
python3 econet_monitor.py status
python3 econet_monitor.py --lang hr status    # Croatian

# Heating curves (all active circuits)
python3 econet_monitor.py curve

# Set heating curve
python3 econet_monitor.py set-curve 2 0.3 3   # Circuit 2, curve=0.3, shift=+3

# Alarm history
python3 econet_monitor.py alarms --lang hr
python3 econet_monitor.py alarms --code 10    # Filter by code

# System info
python3 econet_monitor.py sysinfo

# Live monitoring with CSV
python3 econet_monitor.py monitor --interval 30 --csv log.csv

# Get/set individual parameters
python3 econet_monitor.py get 183             # Read buffer setpoint
python3 econet_monitor.py set 183 25          # Set buffer to 25°C

# Raw dump to file
python3 econet_monitor.py dump -o dump.json
```

---

## Web UI Translation Keys

The ecoNET300 web UI JS contains localized translations. Key prefixes:
- `ta*` — Alarm descriptions (hex-indexed: alarm code N → key `ta{hex(N+1)}`)
- `tv*` — Value labels (mode names, yes/no, day names, circuit types)
- `td*` — UI element descriptions (section headers, param labels)
- `tu*` — Unit names (°C, %, Hz, kPa, etc.)

Available languages: EN, HR (and others via cloud)

---

## Electrical Connections (from Technical Manual)

Key terminal layout:
- **Terminals 1–22**: Mains 230 VAC devices (pumps, servos, heaters, valves)
- **Terminals 23–50**: Low-voltage signals (max 15 VDC) — sensors, thermostats, communication
- **G1**: Control panel / room panel connection
- **H-BUS**: CN30 contact of heat pump (HomeBus communication)
- **M-BUS**: Heat pump cascade (ModBus communication)
- **IM**: HPnet300CM Internet module (ecoNET300)

Key components on electrical scheme:
- **3WV**: 3-way switching valve for heat buffer/DHW tank
- **C2-P, C3-P**: Circuit 2/3 water pumps
- **C2-M, C3-M**: Circuit 2/3 mixing valve servos
- **C2-S, C3-S**: Circuit 2/3 temperature sensors (CT-10)
- **CP**: DHW circulation pump
- **DHWH**: DHW tank heater
- **AHS**: Additional heat source relay
- **PS1, PS2**: Switches (On-Off type) for adjustable circuits 2/3
- **BH, BL**: Upper/lower buffer temperature sensors
- **DHW-S**: DHW tank temperature sensor
- **CP-S**: Outdoor temperature sensor (CT10-P)

## Resources

| Resource | URL |
|---|---|
| HPCU360iCMP Technical Manual (EN) | /Users/infinum/Downloads/HPCU360iCMP-technical-instructions-ENG.pdf |
| Full ecoNET300 parameter list | https://gist.github.com/LeeNuss/accef83caf6c2294c0eb8e43867c04e7 |
| OpenEnergyMonitor HP290 thread | https://community.openenergymonitor.org/t/reading-onboard-data-from-grant-aerona-hp290-homeassistant/29271 |
| emonHub ecoNET300 interfacer | https://github.com/dconlon/emonhub/blob/local-production/src/interfacers/EmonHubEconet300Interfacer.py |
| econet-mqtt-publisher (Docker) | https://github.com/mikewhitby/econet-mqtt-publisher |
| ecoNET300 HA integration (LeeNuss) | https://github.com/LeeNuss/ecoNET-300-Home-Assistant-Integration |
| ecoNET300 HA integration (jontofront) | https://github.com/jontofront/ecoNET-300-Home-Assistant-Integration |
| elektroda.com forum thread | https://www.elektroda.com/rtvforum/topic3346727-300.html |
| econet24.com portal | https://www.econet24.com |
| Centrometal R290 technical manual | https://www.centrometal.hr/_SHOP/files/products/Heat-pumps/ENG/HP-R290-Arctic-Mono-Technical-instructions-ENG.pdf |

---

*Confirmed against live API data and HPCU360iCMP technical manual — March 23, 2026*
