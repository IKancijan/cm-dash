# CM-Dash Project Conventions

This file is the source of truth for naming, structure, and patterns used across
the cm-dash project. **All Claude sessions must follow these conventions.**

---

## Naming

| Term | Meaning | Usage |
|------|---------|-------|
| **cmio** | Centrometal IO Service | The Python polling service running on the Pi (`cmio/` directory) |
| **CMCU** | Centrometal Control Unit | The physical ecoMAX 360i controller hardware |
| **GM3** | GM3 protocol | The RS-485 broadcast protocol used by CMCU. Keep as-is — it's the protocol name |
| **ecoNET300** | Original WiFi module | Legacy. Only referenced in `econet_monitor.py` and `econet-api-reference.md` |

- New code uses **cmio** and **CMCU**, not "polling service" or "ecoMAX"
- Don't rename `econet_monitor.py` or `econet-api-reference.md` — they're legacy tools for the ecoNET300 REST API
- Strings returned by the controller itself (e.g. `"ecoMAX360i"` in bus scan) stay as-is

---

## Firestore Structure

```
devices/{device_id}/
  ├── device_id              ← string (e.g. "196SDHKA551GCPM60ZJ42RA")
  ├── registered_at          ← ISO timestamp
  ├── ecosystem              ← array of bus devices [{address, type, firmware...}]
  ├── installation           ← installation config (circuits, dhw, buffer, hp_modules...)
  │
  ├── history/
  │   └── {YYYYMMDD_HHmmss}  ← append-only sensor log (UTC timestamps as doc IDs)
  │
  └── alarms/
      └── {YYYYMMDD_HHmmss}  ← alarm events (code + timestamp, written on change)

current/{device_id}          ← latest sensor snapshot (overwritten by cmio)
```

- **Device doc** (`devices/{id}`) — owned by `register.py`. Contains static identity and ecosystem info. Do NOT write live data here.
- **current/{id}** — owned by `cmio main.py`. Top-level collection. Overwritten on every flush. Contains only sensor fields + timestamp.
- **history/** — subcollection of device. Append-only. Doc IDs are UTC timestamps formatted as `YYYYMMDD_HHmmss`. Same shape as current. Only written when `write_history=True`.

---

## Broadcast Mapping Rules

- Every mapped index must be verified against `device_map_full.json` parameter names
- `999.0` float values mean "sensor not connected" — filter them out, don't push to Firebase
- When block structure changes (compressor on/off), invalidate affected indices
- Only push to Firebase when values actually change (event-driven, not interval-based)
- HP module temps (indices 1150-1182) use `int10` type: signed int16 ÷ 10 = °C

---

## cmio Service

- Runs on Raspberry Pi 4 Model B with USB-to-RS485 adapter
- Managed by systemd: `cmio.service`
- Config via `.env` file (see `.env.example`)
- `DEVICE_ID` is required — each Pi/heat pump gets a unique ID
- `SRC_ADDRESS` defaults to 200 — must not conflict with existing panel addresses on the bus
- RS-485 baudrate: 115200

---

## Web App (cm-dash-web)

- Reads live data from `devices/{id}/current/live`
- Reads device info from `devices/{id}` (device doc)
- Reads history from `devices/{id}/history/` ordered by doc ID (lexicographic = chronological)
