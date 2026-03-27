# CMIO Test & Diagnostic Scripts

Scripts for debugging the RS-485 bus, validating broadcast mappings, and discovering controller parameters. All scripts must be run from the `cmio/` directory with the venv activated.

## Prerequisites

```bash
cd ~/cm-dash/cmio
source venv/bin/activate
sudo systemctl stop cmio   # Free the serial port
```

## Scripts

### discover.py
Scans the controller for all available parameters via CMD_SCAN. Run once per new device to generate `device_map.json`.

```bash
python tests/discover.py
python tests/discover.py --output tests/results/discover/my_device.json
```

**Output:** `tests/results/discover/`

### capture_broadcast.py
Captures raw broadcast frames and decodes them using the c1/c2 separator protocol. Shows all values with type inference.

```bash
python tests/capture_broadcast.py
python tests/capture_broadcast.py --cycles 3 --port /dev/ttyUSB0
```

**Output:** `tests/results/capture_broadcast/`

### diagnose_broadcast.py
Validates the current BROADCAST_MAP against live data. Checks that mapped indices decode correctly and finds unmapped values that might be useful.

```bash
python tests/diagnose_broadcast.py
```

**Output:** `tests/results/diagnose_broadcast/`

### compare_panel.py
Compares panel CSV export values against broadcast data in real-time. Used to verify sensor name mappings (panel provides authoritative parameter names).

```bash
python tests/compare_panel.py
```

**Requires:** A panel CSV export with known values to compare against. Edit the `PANEL_VALUES` dict in the script.

**Output:** `tests/results/compare_panel/`

### filter_device_map.py
Filters `device_map_full.json` down to only the parameters needed for the dashboard. Run after discover.py.

```bash
python tests/filter_device_map.py
python tests/filter_device_map.py --input device_map_full.json --output device_map.json
```

## Results

Script outputs are saved to `tests/results/{script_name}/`. This directory is gitignored except for reference captures.
