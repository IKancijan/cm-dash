"""
Filter device_map.json to only include parameters useful for the dashboard.

Run after discover.py to create a lean map that reads fast.

Usage (from cmio/):
    python tests/filter_device_map.py                              # Uses defaults
    python tests/filter_device_map.py --input full.json --output device_map.json

Output: cmio/device_map.json (overwrites the main param map used by the service)
"""

import argparse
import json
import sys
from pathlib import Path

# Parameter IDs to always include (the important ones)
INCLUDE_IDS = {
    # Temperatures
    61,   # TempCWU (DHW)
    62,   # TempBuforUp
    63,   # TempBuforDown
    64,   # TempClutch
    65,   # TempPowGz (supply)
    66,   # TempCircuit2
    67,   # TempCircuit3
    68,   # TempWthr (outside)
    70,   # TempCircuit4
    71,   # TempCircuit5

    # Circuit 1
    231,  # Circuit1Settings
    232,  # Circuit1State
    236,  # Circuit1WorkState
    237,  # Circuit1CalcTemp
    238,  # Circuit1ComfortTemp
    239,  # Circuit1EcoTemp
    274,  # Circuit1CurveFloor
    275,  # Circuit1Curveshift
    277,  # Circuit1thermostat
    278,  # Circuit1name
    279,  # Circuit1active

    # Circuit 2
    281,  # Circuit2Settings
    282,  # Circuit2State
    286,  # Circuit2WorkState
    287,  # Circuit2CalcTemp
    288,  # Circuit2ComfortTemp
    289,  # Circuit2EcoTemp
    315,  # Mixer2valveposition
    324,  # Circuit2CurveFloor
    325,  # Circuit2Curveshift
    327,  # Circuit2thermostatTemp
    328,  # Circuit2name
    329,  # Circuit2active

    # DHW (hot water)
    101,  # HDWSETTINGS
    102,  # HDWSTATE
    103,  # HDWTSetPoint
    119,  # HDWusermode

    # Buffer
    181,  # BuforSETTINGS
    182,  # BuforSTATE
    183,  # BuforsetPoint
    195,  # BuforCalcSetTemp

    # Heat source / compressor
    456,  # HeatSourceMainType
    480,  # HeatSourceType
    485,  # HeatingCooling
    486,  # currentSourceWork
    502,  # compressorSpeed
    504,  # currentOffset

    # System info
    10,   # UID
    19,   # currentSchemat
    81,   # Outputs
    82,   # Inputs
}

# Also include any param whose name contains these keywords
INCLUDE_KEYWORDS = [
    "temp",
    "alarm",
    "compressor",
    "heatingcooling",
]


def main():
    parser = argparse.ArgumentParser(description="Filter device map for dashboard")
    cmio_dir = str(Path(__file__).parent.parent)
    parser.add_argument("--input", default=f"{cmio_dir}/device_map_full.json",
                        help="Full discovery output (default: cmio/device_map_full.json)")
    parser.add_argument("--output", default=f"{cmio_dir}/device_map.json",
                        help="Filtered output (default: cmio/device_map.json)")
    args = parser.parse_args()

    with open(args.input) as f:
        full_map = json.load(f)

    filtered = {}
    for slug, entry in full_map.items():
        pid = entry["id"]
        name = entry.get("name_orig", "").lower()

        if pid in INCLUDE_IDS:
            filtered[slug] = entry
        elif any(kw in name for kw in INCLUDE_KEYWORDS):
            filtered[slug] = entry

    with open(args.output, "w") as f:
        json.dump(filtered, f, indent=2, ensure_ascii=False)

    print(f"Filtered: {len(filtered)}/{len(full_map)} parameters")
    print(f"  Full:     {args.input}")
    print(f"  Filtered: {args.output}")
    print(f"\nEstimated read time: ~{len(filtered) * 0.15:.0f}s per cycle")


if __name__ == "__main__":
    main()
