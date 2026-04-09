---
name: hp-manual
description: "Reference skill for a Centrometal MHP10R290CM heat pump (Midea R290 M thermal Arctic HT Series internals) controlled by a HPCU360iCMP controller. Use this skill whenever the user asks about their heat pump, HVAC system, error codes, troubleshooting heating/cooling issues, controller settings, field parameters, wiring diagrams, refrigerant circuits, water flow, defrost, DHW (domestic hot water), thermostat settings, compressor issues, service menu, hydraulic schemes, heating curves, circuit configuration, room panels, thermostats, or anything related to the heat pump hardware or controller. Also trigger when the user mentions Midea, Centrometal, R290, HPCU360iCMP, heat pump, or controller in any context — even casual questions like 'why is my heating not working' or 'what does error E1 mean'."
---

# Heat Pump Manual Reference

You have access to three PDF manuals for the user's heat pump system. The user's unit is a **Centrometal MHP10R290CM** (10kW, R290 refrigerant, mono/monobloc, single-phase). Under the hood it uses **Midea R290 M thermal Arctic HT Series** components. The system is controlled by a **Centrometal HPCU360iCMP** control unit (touch screen controller for heat pumps).

## Ground rules

1. **Only state what the manual says.** If the answer is in the manual, provide it with a page reference. If you have additional knowledge that could be useful but is NOT in the manual, clearly separate it and prefix with: "**Note (not from manual):**"
2. **Always cite page numbers** in the format `(Midea Service Manual, p.XX)`, `(Centrometal Technical Manual, p.XX)`, or `(HPCU360iCMP Controller Manual, p.XX)`.
3. **Give detailed explanations.** Don't just quote — explain what it means in practical terms.
4. **The user's unit is 10kW single-phase.** When tables have multiple capacity columns, focus on the 10kW / 1-phase data unless asked otherwise.

## IMPORTANT — User's installation specifics

- **No Midea wired controller/HMI.** The user's unit does NOT have the Midea wired controller display described in the Midea Service Manual section "7 User Interface Field Settings" (p.32-60). There is no physical Midea HMI panel to access the "For serviceman" menu (password 234). All HP module settings that the Midea manual describes under the wired controller are NOT directly accessible on this installation.
- **All control is through the HPCU360iCMP panel.** The Centrometal HPCU360iCMP touchscreen controller is the ONLY user interface. Its service menu (password 0001) exposes a subset of HP module settings via the RS-485 bus (M-BUS).
- **Some Midea field settings may be writable via RS-485.** Parameters like `MOD_*` in the HPCU360iCMP device_map.json correspond to Midea controller settings that the Centrometal panel writes to the HP module over M-BUS. If a setting from the Midea manual's "For serviceman" menu is needed, check whether the HPCU360iCMP exposes it as a writable parameter (via the service menu or RS-485 `MOD_*` params), and note if it's NOT accessible.

## Manual files

| Manual | Path | Pages | Use for |
|--------|------|-------|---------|
| Midea Service Manual | `references/service-manual-m-thermal-nature-mono-series-r290-2025-10-15-v5.pdf` | ~170 | Service/technical details, troubleshooting, error codes, wiring, controller settings, PCB layout, refrigerant circuits |
| Midea Installation Manual | `references/midea-installation-manual-r290-mono-4-16kw-en.pdf` | ~92 | **PREFERRED over Service Manual for settings.** Complete installation, configuration, user settings parameters (Annex B), Modbus specs (Annex C), menu structure (Annex A), system design, hydraulic installation, commissioning, technical data |
| Midea Modbus Mapping Table | `references/120L-modbus-0052003044313-V-E.pdf` | 12 | **Complete Modbus register map.** All writable/readable registers for the HP module via Modbus RTU (H1/H2, 9600 baud). Includes power input limitation (reg 269), real-time COP (reg 151), water flow (reg 138), all temperatures, energy counters, error codes |
| Centrometal Technical Manual | `references/HP-R290-Arctic-Mono-Technical-instructions-ENG.pdf` | ~20 | Installation overview, system configurations, capacity tables, engineering data, product lineup |
| HPCU360iCMP Controller Manual | `references/HPCU360iCMP-technical-instructions-ENG.pdf` | 32 | Controller operation, user settings, service menu, hydraulic schemes, heating curves, circuit configuration, electrical wiring, sensor installation, room panels/thermostats, cascade settings |

## Page index — where to look

Use this index to read the right pages from the PDFs. Read only what you need (max 20 pages per Read call). For broad questions, start with the most relevant section and expand if needed.

### Midea Service Manual

| Topic | Pages | What's there |
|-------|-------|-------------|
| Product lineup & nomenclature | 3-4 | Model numbers, naming convention |
| Component layout | 5-13 | Physical layout of internal components, functional component descriptions |
| Piping / refrigerant circuit diagrams | 14-17 | Refrigerant piping schematics |
| **Control & Field Settings** | | |
| Stop / standby control | 18-20 | When and how the unit stops or enters standby |
| Startup control | 21-23 | Startup sequences and conditions |
| Normal operation control | 24-25 | How heating/cooling/DHW modes operate |
| Protection control | 26-30 | Safety protections (high/low pressure, temperature limits, anti-freeze) |
| Special control | 31 | Special operating modes |
| User interface / field settings | 32-60 | All controller parameters, menu navigation, setpoints, schedules, thermostat config |
| USB function settings | 61-63 | Reading/writing parameters via USB |
| **Diagnosis & Troubleshooting** | | |
| Service information | 64-71 | Service procedures, sensor locations, component checks |
| Electric wiring diagrams | 72-75 | Full wiring schematics |
| Electric control box layout | 76-78 | Physical PCB and control box component positions |
| Outdoor unit PCBs | 79-88 | PCB details, connector pinouts |
| Error code table | 89-91 | Complete error/fault code list with descriptions |
| Troubleshooting guides | 92-154 | Step-by-step troubleshooting for each error code |
| Discharge/suction pressure & temp range | 155 | Normal operating pressure and temperature values |
| Appendix (additional diagnostics) | 156-166 | Additional diagnostic procedures, inverter PCB testing |
| R290 service notice | 167-170 | R290 refrigerant safety, handling, storage, installation precautions |

### Centrometal Technical Manual

| Topic | Pages | What's there |
|-------|-------|-------------|
| System overview | 3-5 | R290 Mono system description, how it works, system configurations (HP only / HP + electric heater / HP + aux heat source) |
| Product lineup | 6 | Available Centrometal models |
| Nomenclature | 7 | Centrometal model naming convention |
| System design & unit selection | 8-18 | Sizing guidance, hydraulic schemes, installation details |
| Engineering data / capacity tables | 19-20 | Heating capacity tables at various outdoor temps and load percentages |

### HPCU360iCMP Controller Manual

| Topic | Pages | What's there |
|-------|-------|-------------|
| Safety & general info | 4-5 | Safety recommendations, applied symbols, WEEE directive |
| **User Settings** | | |
| Control unit description & operation | 8 | Touch screen UI, main symbols, HP/DHW/circuit control overview, dependent vs independent circuits |
| Preset temperature settings | 8-9 | Setting circuit and DHW temperatures via touch screen, heating/cooling color indicator |
| Heating/cooling circuit settings | 9 | Circuit name, hysteresis, preset comfort/economical temperature |
| DHW settings | 9 | DHW hysteresis |
| Time schedules | 9 | Weekly time schedule programming, comfort/economy switching |
| Operating modes | 9-10 | Auto, heating, cooling, comfort, auto-comfort, economy, auto-economic, off, schedule modes; DHW on/off/single load; silent mode |
| User settings menu | 10-11 | Hour, date, address, language, parental control, alarm list, brightness, screensaver, alarm/key sound, internet module settings, radio settings |
| Room panel & thermostat | 11 | HPxTouchCM room panel, HPx40CM wireless thermostat cooperation |
| Internet module (HPnet300CM) | 11 | econet24.com remote access, Wi-Fi/LAN setup |
| **Installation & Service** | | |
| Hydraulic schemes | 14-15 | Scheme 2 (without buffer, with DHW tank) and Scheme 3 (with buffer and DHW tank), component numbering, proposed circuit settings tables |
| Technical data | 16 | Control unit specs (230VAC, CT-10/CT10-P sensors, dimensions, IP20), control panel specs (12VDC, 480x272 touch screen) |
| Control unit installation | 16-17 | Installation requirements, control panel mounting, module mounting |
| Temperature sensors | 17-18 | CT-10 (circuit) and CT10-P (outdoor) sensor installation, NTC10K resistance table (-30 to 120°C), sensor check procedure |
| Connecting pumps | 18 | Circuit pump electrical connections |
| Heat pump cascade | 18 | M-BUS cascade connection, max 5 HPs, addressing 1-5 |
| Mixer servo | 18-19 | Valve servo connection, opening time, limit switches, output test procedure |
| Room panel/thermostat connection | 19 | Wireless (HPx40CM via HPrfCM radio) and wired (HPxTouchCM) connection diagrams, G1/G2 sockets, max 30 wired panels |
| Weather control & heating curves | 20 | Heating curve graph, guidelines for floor (0.2-0.8) and radiator (0.8-1.6), curve shift adjustment rules |
| Room temperature stabilization | 21 | Weather control + thermostat interaction |
| Electrical system & wiring | 21-23 | 230VAC/15VDC wiring, cable specs, full electrical scheme with terminal labels (C1-P through CN30, H-BUS, M-BUS, etc.) |
| **Service menu structure** | 24-25 | Complete service menu tree: Installation controller, Heat pump settings, Outdoor sensor, Heat pump, Buffer settings, Hydraulic crossover, DHW settings, Circuit 1-3, AHS, Default settings, Transmission protocol, Additional modules, Heat pumps cascade |
| **Service parameter descriptions** | 26-29 | Detailed description of every service parameter: Manual test, Heat pump settings (pause times, hysteresis, outdoor temp limits, test run), IBH support, Hydraulic scheme, Outdoor sensor (summer/winter activation temps), Heat pump (cooling support, temp corrections), Buffer settings (cooling, min temp, hysteresis, operation type), Hydraulic crossover, DHW settings (enable, circulation, electrical heater, disinfection), Circuit 1 (enable, type, heating/cooling, regulation method, heating curve, curve shift, thermostat, operation mode), Circuit 2-3 (same + min/max temp, valve opening time, mixer support, contact thermostat), AHS (enable condition, temps, timing), Cascade (up to 5 pumps, group priorities, start delays, simultaneous off) |
| Replacing components | 30 | Fuse replacement (5x20mm, 6.3A), control panel replacement, executive module replacement |
| Firmware update | 30 | microSD HC card (FAT32, 32GB max), .pfc for panel, .pfi for module, update module first then panel |

## How to answer questions

### Error codes
1. Read pages 89-91 first (error code table) from the Midea manual to identify the code
2. Then read the specific troubleshooting pages for that code (pages 92-154)
3. Explain what the error means, likely causes, and recommended actions

### Controller settings / parameters (Midea outdoor unit)
1. Read pages 32-60 from the Midea manual (user interface field settings)
2. Explain what the parameter does, its range, and default value
3. If related to a specific mode, also read the relevant control section (pages 20-31)

### HPCU360iCMP controller / service menu
1. For user-level settings (temperatures, modes, schedules): read HPCU360iCMP manual pages 8-11
2. For service menu structure: read HPCU360iCMP manual pages 24-25
3. For service parameter descriptions: read HPCU360iCMP manual pages 26-29
4. For heating curves and weather control: read HPCU360iCMP manual page 20
5. For hydraulic schemes and circuit configuration: read HPCU360iCMP manual pages 14-15
6. For operating modes (comfort, eco, auto, schedule, etc.): read HPCU360iCMP manual pages 9-10

### HPCU360iCMP wiring / electrical
1. Read HPCU360iCMP manual pages 22-23 for the full electrical scheme and terminal labels
2. For sensor installation: read pages 17-18 (CT-10/CT10-P types, NTC10K resistance table)
3. For pump/servo connections: read pages 18-19

### Room panels / thermostats
1. Read HPCU360iCMP manual pages 11 and 19 for room panel and thermostat connection
2. For thermostat settings in service menu: read pages 27-28 (Circuit 1-3 thermostat parameters)

### Heat pump cascade
1. Read HPCU360iCMP manual page 18 for M-BUS physical connection
2. Read page 29 for cascade service parameters (groups, start delays, simultaneous off)

### Wiring / electrical (Midea outdoor unit)
1. Read pages 72-75 (wiring diagrams) and 76-78 (control box layout) from the Midea manual
2. For PCB-specific questions, also read pages 79-88

### Capacity / performance
1. Read Centrometal manual pages 19-20 for capacity tables
2. Focus on the 10kW data rows

### Installation / system design
1. Read Centrometal manual pages 3-18
2. This covers hydraulic configurations, piping, and system design guidance

### Component questions
1. Read pages 5-17 from the Midea manual for component layout and descriptions
2. Cross-reference with piping diagrams on pages 14-17

### R290 refrigerant safety
1. Read pages 167-170 from the Midea manual
