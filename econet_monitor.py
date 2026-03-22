"""
Centrometal MHP10R290CM Heat Pump Monitor & Controller
======================================================
Connects to the ecoNET300 local REST API to read sensor data,
monitor heating curves, and adjust parameters.

Usage:
    python econet_monitor.py status          # Print current system status
    python econet_monitor.py monitor         # Continuous monitoring loop
    python econet_monitor.py get <param_id>  # Read a specific parameter
    python econet_monitor.py set <param_id> <value>  # Write a parameter
    python econet_monitor.py curve           # Show heating curve settings
    python econet_monitor.py set-curve <circuit> <curve> <shift>  # Adjust heating curve

Examples:
    python econet_monitor.py status
    python econet_monitor.py set-curve 1 0.4 2    # Circuit 1: curve=0.4, shift=+2
    python econet_monitor.py set-curve 2 0.3 -1   # Circuit 2: curve=0.3, shift=-1
    python econet_monitor.py set 103 48            # Set DHW target to 48°C
    python econet_monitor.py monitor --interval 60 --csv heating_log.csv

Requirements:
    pip install requests
"""

import argparse
import csv
import json
import logging
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import requests

# =============================================================================
# Configuration — update these for your setup
# =============================================================================

ECONET_IP = "192.168.1.180"  # <-- CHANGE THIS to your ecoNET300 local IP
ECONET_USER = "admin"
ECONET_PASS = "admin"

BASE_URL = f"http://{ECONET_IP}"
AUTH = (ECONET_USER, ECONET_PASS)
TIMEOUT = 30

# =============================================================================
# Parameter maps for Centrometal MHP10R290CM
# =============================================================================

# Heating curve parameters per circuit — explicit mappings from API
# Each circuit has different param IDs; floor-type circuits have CurveFloor/Curveshift,
# radiator-type circuits may not have curve params.
CIRCUIT_PARAMS = {
    1: {
        "work_state": 236, "comfort_temp": 238, "eco_temp": 239,
        "hysteresis": 240, "base_temp": 261, "temp_reduction": 262,
        "curve": 274, "curve_shift": 275, "min_temp": 271, "max_temp": 272,
        "type_settings": 269,
    },
    2: {
        "work_state": 286, "comfort_temp": 288, "eco_temp": 289,
        "hysteresis": 290, "base_temp": 311, "temp_reduction": 312,
        "curve": 324, "curve_shift": 325, "min_temp": 321, "max_temp": 322,
        "type_settings": 319,
    },
    3: {
        "work_state": 336, "comfort_temp": 338, "eco_temp": 339,
        "base_temp": 361, "temp_reduction": 362,
        "min_temp": 341, "max_temp": 342,
        "type_settings": 369,
    },
    4: {
        "work_state": 944, "comfort_temp": 946, "eco_temp": 947,
        "base_temp": 969, "temp_reduction": 970,
        "min_temp": 949, "max_temp": 950,
        "type_settings": 977,
    },
    5: {
        "work_state": 995, "comfort_temp": 997, "eco_temp": 998,
        "base_temp": 1020, "temp_reduction": 1021,
        "min_temp": 1000, "max_temp": 1001,
        "type_settings": 1028,
    },
    6: {
        "work_state": None, "comfort_temp": 755, "eco_temp": 756,
        "base_temp": 763,
    },
    7: {
        "work_state": None, "comfort_temp": 805, "eco_temp": 806,
        "base_temp": 813,
    },
}

# Schema key prefixes → circuit type labels
CIRCUIT_TYPE_KEYS = {
    "podloga": {"en": "Floor Heating", "hr": "Podno grijanje"},
    "grzejnik": {"en": "Radiators", "hr": "Radijatori"},
    "klimakonwektor": {"en": "Fan-coil", "hr": "Ventilokonvektor"},
}

DHW_PARAMS = {
    "setpoint": 103,
    "hysteresis": 104,
    "user_mode": 119,       # 0=Off, 1=On, 2=Scheduled
    "start_loading": 115,
}

BUFFER_PARAMS = {
    "setpoint": 183,
    "hysteresis": 188,
}

# Heat pump output info params (from informationParams, read-only)
# Section 99517 = HP outputs 1: SV3, P_m, P_p, P_o, SV2, SV1
# Section 99518 = HP outputs 2: PUMP_i, IBH2, IBH1, AHS, ...
HP_INFO_PARAMS = {
    "water_pump": 184,      # Water pump PUMP_i (on/off)
    "mixer_pump": 64,       # Mixer/circulation pump (on/off)
    "comp_freq": 141,       # Compressor frequency (Hz)
    "comp_running": 142,    # Compressor running flag (0/1)
    "valve_step": 143,      # Expansion valve step
    "fan_speed": 144,       # Fan speed (RPM)
    "pressure1": 145,       # Pressure 1 (bar)
    "pressure2": 146,       # Pressure 2 (bar)
    "comp_current": 213,    # Compressor current (A)
}

SUMMER_PARAMS = {
    "summer_on": 702,   # Outside temp to enable summer mode
    "summer_off": 703,  # Outside temp to disable summer mode
}

WORK_STATE_MAP = {
    "en": {0: "Off", 1: "Day", 2: "Night", 3: "Scheduled"},
    "hr": {0: "Isklj.", 1: "Dan", 2: "Noć", 3: "Ukl. vremena"},
}
DHW_MODE_MAP = {
    "en": {0: "Off", 1: "On", 2: "Scheduled"},
    "hr": {0: "Isklj.", 1: "Uključeno", 2: "Ukl. vremena"},
}

# UI labels for status output
UI_LABELS = {
    "en": {
        # Status
        "title": "Centrometal MHP10R290CM — System Status",
        "timestamp": "Timestamp",
        "firmware": "Firmware",
        "temperatures": "Temperatures",
        "outside": "Outside",
        "buffer_bottom": "Buffer bottom",
        "buffer_top": "Buffer top",
        "dhw_tank": "DHW tank",
        "circuit_flow": "Circuit {n} flow",
        "circuit_thermo": "Circuit {n} thermo",
        "crossover": "Hydr. crossover",
        "hp_module": "Heat Pump Module",
        "water_inlet": "Water inlet",
        "water_outlet": "Water outlet",
        "compressor_freq": "Compressor freq",
        "onoff_state": "On/Off state",
        "water_pump": "Water pump",
        "hp_paused": "HP paused",
        "hp_stale_note": "* HP paused — temperatures may be stale",
        "heating_curves": "Heating Curves",
        "work_state": "Work state",
        "comfort_temp": "Comfort temp",
        "eco_temp": "Eco temp",
        "base_flow_temp": "Base flow temp",
        "curve": "Curve",
        "curve_shift": "Curve shift",
        "min_flow_temp": "Min flow temp",
        "max_flow_temp": "Max flow temp",
        "dhw": "Domestic Hot Water",
        "enabled": "Enabled",
        "yes": "Yes",
        "no": "No",
        "target": "Target",
        "tank_temp": "Tank temp",
        "buffer_tank": "Buffer Tank",
        "bottom_temp": "Bottom temp",
        "summer_mode": "Summer Mode",
        "enable_at": "Enable at",
        "disable_at": "Disable at",
        "outside_suffix": "outside",
        "recent_alarms": "Recent Alarms (last {n} of {total})",
        "alarms_hint": "Run 'alarms' command for full history.",
        "na": "n/a",
        # Curve command
        "curve_config": "Heating Curve Configuration",
        "curve_factor": "Curve factor",
        "range": "range",
        "temp_reduction": "Temp reduction",
        "to_adjust": "To adjust curve",
        "example": "Example",
        # Curve set
        "setting": "Setting",
        "confirm": "Confirm? (y/N): ",
        "aborted": "Aborted.",
        "done": "Done.",
        "done_verifying": "Done! Verifying...",
        "curve_is_now": "Curve is now",
        "shift_is_now": "Shift is now",
        # Alarms
        "active_alarms": "ACTIVE / RECENT ALARMS",
        "alarm_history": "Alarm History (showing {n} of {total})",
        "alarm_summary": "Summary by alarm code",
        "no_alarms": "No alarms in history.",
        "no_alarms_code": "No alarms with code {code}.",
        "unknown_alarm": "Unknown alarm ({code})",
        "unknown": "Unknown",
        "code": "Code",
        "service_tag": "[SERVICE]",
        # DHW
        "setting_dhw_mode": "Setting DHW mode to: {label} ({value})",
        "setting_dhw_temp": "Setting DHW target temperature to {temp}°C",
        "triggering_dhw": "Triggering one-time DHW load",
        "dhw_triggered": "Done. DHW one-time load triggered.",
        # Circuit
        "setting_circuit": "Setting {name} to: {label} ({value})",
        # Buffer
        "setting_buffer": "Setting buffer target temperature to {temp}°C",
        # Summer
        "setting_summer": "Setting summer mode: enable at {on}°C, disable at {off}°C",
        # Monitor
        "logging_to": "Logging to {path}",
        "monitoring": "Monitoring every {interval}s. Press Ctrl+C to stop.",
        "stopped": "Stopped.",
        # Param get/set
        "param_not_found": "Parameter {id} not found in any endpoint",
        "setting_param": "Setting param {id} = {value}",
        # Sysinfo
        "sysinfo_title": "Centrometal MHP10R290CM — System Information",
        "network": "Network",
        "wifi_status": "WiFi status",
        "wifi_ssid": "WiFi SSID",
        "wifi_security": "WiFi security",
        "wifi_quality": "WiFi quality",
        "wifi_signal": "WiFi signal",
        "lan_status": "LAN status",
        "eth0_addr": "LAN address",
        "wlan0_addr": "WiFi address",
        "cloud": "Cloud Server",
        "cloud_status": "Connection",
        "cloud_address": "Server address",
        "device_info": "Device Information",
        "controller_id": "Controller ID",
        "uid": "UID",
        "protocol_type": "Protocol type",
        "reg_refresh": "Polling interval",
        "firmware_versions": "Firmware Versions",
        "controller_fw": "Controller",
        "modules": "Modules",
        "panel_config": "Panel config",
        "connected": "Connected",
        "disconnected": "Disconnected",
        "seconds": "seconds",
        "web_login": "Web UI login",
    },
    "hr": {
        # Status
        "title": "Centrometal MHP10R290CM — Stanje sustava",
        "timestamp": "Vrijeme",
        "firmware": "Firmware",
        "temperatures": "Temperature",
        "outside": "Vanjska",
        "buffer_bottom": "Aku. spremnik dolje",
        "buffer_top": "Aku. spremnik gore",
        "dhw_tank": "PTV spremnik",
        "circuit_flow": "Krug {n} polaz",
        "circuit_thermo": "Krug {n} termostat",
        "crossover": "Hidr. skretnica",
        "hp_module": "Modul dizalice topline",
        "water_inlet": "Temp. povrata vode",
        "water_outlet": "Temp. polaza vode",
        "compressor_freq": "Frekv. kompresora",
        "onoff_state": "Stanje uklj./isklj.",
        "water_pump": "Vodena pumpa",
        "hp_paused": "DT pauzirana",
        "hp_stale_note": "* DT pauzirana — temperature mogu biti netočne",
        "heating_curves": "Krivulje grijanja",
        "work_state": "Način rada",
        "comfort_temp": "Dnevna temp",
        "eco_temp": "Noćna temp",
        "base_flow_temp": "Bazna temp. polaza",
        "curve": "Krivulja",
        "curve_shift": "Pomak krivulje",
        "min_flow_temp": "Min temp. polaza",
        "max_flow_temp": "Maks temp. polaza",
        "dhw": "Potrošna topla voda (PTV)",
        "enabled": "Omogućeno",
        "yes": "Da",
        "no": "Ne",
        "target": "Zadana temp",
        "tank_temp": "Temp. spremnika",
        "buffer_tank": "Akumulacijski spremnik",
        "bottom_temp": "Donja temp",
        "summer_mode": "Ljetni način",
        "enable_at": "Uklj. na",
        "disable_at": "Isklj. na",
        "outside_suffix": "vanjska",
        "recent_alarms": "Nedavni alarmi (zadnjih {n} od {total})",
        "alarms_hint": "Pokrenite 'alarms' naredbu za potpunu povijest.",
        "na": "n/d",
        # Curve command
        "curve_config": "Konfiguracija krivulje grijanja",
        "curve_factor": "Faktor krivulje",
        "range": "raspon",
        "temp_reduction": "Smanjenje temp",
        "to_adjust": "Za podešavanje",
        "example": "Primjer",
        # Curve set
        "setting": "Postavljanje",
        "confirm": "Potvrditi? (d/N): ",
        "aborted": "Prekinuto.",
        "done": "Gotovo.",
        "done_verifying": "Gotovo! Provjera...",
        "curve_is_now": "Krivulja je sada",
        "shift_is_now": "Pomak je sada",
        # Alarms
        "active_alarms": "AKTIVNI / NEDAVNI ALARMI",
        "alarm_history": "Povijest alarma (prikazano {n} od {total})",
        "alarm_summary": "Sažetak po kodu alarma",
        "no_alarms": "Nema alarma u povijesti.",
        "no_alarms_code": "Nema alarma s kodom {code}.",
        "unknown_alarm": "Nepoznat alarm ({code})",
        "unknown": "Nepoznato",
        "code": "Kod",
        "service_tag": "[SERVIS]",
        # DHW
        "setting_dhw_mode": "Postavljanje PTV načina na: {label} ({value})",
        "setting_dhw_temp": "Postavljanje zadane temp. PTV na {temp}°C",
        "triggering_dhw": "Pokretanje jednokratnog punjenja PTV",
        "dhw_triggered": "Gotovo. Jednokratno punjenje PTV pokrenuto.",
        # Circuit
        "setting_circuit": "Postavljanje {name} na: {label} ({value})",
        # Buffer
        "setting_buffer": "Postavljanje zadane temp. aku. spremnika na {temp}°C",
        # Summer
        "setting_summer": "Postavljanje ljetnog načina: uklj. na {on}°C, isklj. na {off}°C",
        # Monitor
        "logging_to": "Zapisivanje u {path}",
        "monitoring": "Praćenje svakih {interval}s. Pritisnite Ctrl+C za zaustavljanje.",
        "stopped": "Zaustavljeno.",
        # Param get/set
        "param_not_found": "Parametar {id} nije pronađen ni u jednom endpointu",
        "setting_param": "Postavljanje parametra {id} = {value}",
        # Sysinfo
        "sysinfo_title": "Centrometal MHP10R290CM — Informacije o sustavu",
        "network": "Mreža",
        "wifi_status": "WiFi status",
        "wifi_ssid": "WiFi SSID",
        "wifi_security": "WiFi sigurnost",
        "wifi_quality": "WiFi kvaliteta",
        "wifi_signal": "WiFi signal",
        "lan_status": "LAN status",
        "eth0_addr": "LAN adresa",
        "wlan0_addr": "WiFi adresa",
        "cloud": "Cloud poslužitelj",
        "cloud_status": "Veza",
        "cloud_address": "Adresa poslužitelja",
        "device_info": "Informacije o uređaju",
        "controller_id": "ID upravljačke jed.",
        "uid": "UID",
        "protocol_type": "Vrsta protokola",
        "reg_refresh": "Interval osvježavanja",
        "firmware_versions": "Verzije firmvera",
        "controller_fw": "Upravljačka jedinica",
        "modules": "Moduli",
        "panel_config": "Konfiguracija panela",
        "connected": "Povezano",
        "disconnected": "Nije povezano",
        "seconds": "sekundi",
        "web_login": "Web UI korisnik",
    },
}

# Circuit names per language



# Alarm codes extracted from ecoNET300 web UI EN translations (ta* keys)
# Mapping: alarm code → description
ALARM_CODES = {
    0: "Outside temperature sensor error",
    1: "No communication with the controller",
    2: "No compatibility of programs",
    3: "Panel temperature sensor error",
    4: "DHW sensor error",
    5: "Upper buffer temperature sensor error",
    6: "Lower buffer temperature sensor error",
    7: "Circuit 2 temperature sensor error",
    8: "Circuit 3 temperature sensor error",
    9: "Anti-freeze active",
    10: "Source sensor error",
    11: "No communication with eSTER thermostat",
    12: "No communication with thermostat circuit 1",
    13: "No communication with thermostat circuit 2",
    14: "No communication with thermostat circuit 3",
    15: "Hydraulic crossover temperature sensor error",
    16: "Alarm code E0",
    17: "Alarm code E1",
    18: "Alarm code E2",
    19: "Alarm code E3",
    20: "Alarm code E4",
    21: "Alarm code E5",
    22: "Alarm code E6",
    23: "Alarm code E7",
    24: "Alarm code E8",
    25: "Alarm code E9",
    26: "Alarm code EA",
    27: "Alarm code Eb",
    28: "Alarm code EC",
    29: "Alarm code Ed",
    30: "Alarm code EE",
    31: "Alarm code EF",
    32: "Alarm code EH",
    33: "Alarm code EL",
    34: "Alarm code EP",
    35: "Alarm code P0",
    36: "Alarm code P1",
    37: "Alarm code P2",
    38: "Alarm code P3",
    39: "Alarm code P4",
    40: "Alarm code P5",
    41: "Alarm code P6",
    42: "Alarm code P7",
    43: "Alarm code P8",
    44: "Alarm code P9",
    45: "Alarm code PA",
    46: "Alarm code A0",
    47: "Alarm code Pb",
    48: "Alarm code PC",
    49: "Alarm code Pd",
    50: "Alarm code Pe",
    51: "Alarm code PF",
    52: "Alarm code PH",
    53: "Alarm code PL",
    54: "Alarm code PP",
    55: "Alarm code H0",
    56: "Alarm code H1",
    57: "Alarm code H2",
    58: "Alarm code H3",
    59: "Alarm code H4",
    60: "Alarm code H5",
    61: "Alarm code H6",
    62: "Alarm code H7",
    63: "Alarm code H8",
    64: "Alarm code H9",
    65: "Alarm code HA",
    66: "Alarm code Hb",
    67: "Alarm code HC",
    68: "Alarm code Hd",
    69: "Alarm code HE",
    70: "Alarm code HF",
    71: "Alarm code HH",
    72: "Alarm code HL",
    73: "Alarm code HP",
    74: "Alarm code C0",
    75: "Alarm code C1",
    76: "Alarm code C2",
    77: "Alarm code C3",
    78: "Alarm code C4",
    79: "Alarm code C5",
    80: "Alarm code C6",
    81: "Alarm code C7",
    82: "Alarm code C8",
    83: "Alarm code C9",
    84: "Alarm code CA",
    85: "Alarm code Cb",
    86: "Alarm code CC",
    87: "Alarm code Cd",
    88: "Alarm code CE",
    89: "Alarm code CF",
    90: "Alarm code CH",
    91: "Alarm code CL",
    92: "Alarm code CP",
    93: "Communication error (E2)",
    94: "Communication error (E2)",
    95: "Communication error (E2)",
    96: "Communication error (E2)",
    97: "Communication error (E2)",
    98: "Communication error (E2)",
    99: "Circuit 1 temperature sensor error",
}

ALARM_CODES_HR = {
    0: "Greška osjetnika vanjske temperature",
    1: "Nema komunikacije s upravljačkom jedinicom",
    2: "Nema kompatibilnosti softvera",
    3: "Greška osjetnika temperature panela",
    4: "Greška osjetnika temperature PTV",
    5: "Greška osjetnika temperature aku. sp. gore",
    6: "Greška osjetnika temperature aku. sp. dolje",
    7: "Greška osjetnika temperature polaza kruga 2",
    8: "Greška osjetnika temperature polaza kruga 3",
    9: "Aktivna zaštita od smrzavanja",
    10: "Greška osjetnika izvora topline",
    11: "Nema komunikacije s termostatom",
    12: "Nema komunikacija s termostatom kruga 1",
    13: "Nema komunikacija s termostatom kruga 2",
    14: "Nema komunikacija s termostatom kruga 3",
    15: "Greška osjetnika temperature hidr. skretnice",
    16: "Kod alarma E0", 17: "Kod alarma E1", 18: "Kod alarma E2",
    19: "Kod alarma E3", 20: "Kod alarma E4", 21: "Kod alarma E5",
    22: "Kod alarma E6", 23: "Kod alarma E7", 24: "Kod alarma E8",
    25: "Kod alarma E9", 26: "Kod alarma EA", 27: "Kod alarma Eb",
    28: "Kod alarma EC", 29: "Kod alarma Ed", 30: "Kod alarma EE",
    31: "Kod alarma EF", 32: "Kod alarma EH", 33: "Kod alarma EL",
    34: "Kod alarma EP", 35: "Kod alarma P0", 36: "Kod alarma P1",
    37: "Kod alarma P2", 38: "Kod alarma P3", 39: "Kod alarma P4",
    40: "Kod alarma P5", 41: "Kod alarma P6", 42: "Kod alarma P7",
    43: "Kod alarma P8", 44: "Kod alarma P9", 45: "Kod alarma PA",
    46: "Kod alarma A0", 47: "Kod alarma Pb", 48: "Kod alarma PC",
    49: "Kod alarma Pd", 50: "Kod alarma Pe", 51: "Kod alarma PF",
    52: "Kod alarma PH", 53: "Kod alarma PL", 54: "Kod alarma PP",
    55: "Kod alarma H0", 56: "Kod alarma H1", 57: "Kod alarma H2",
    58: "Kod alarma H3", 59: "Kod alarma H4", 60: "Kod alarma H5",
    61: "Kod alarma H6", 62: "Kod alarma H7", 63: "Kod alarma H8",
    64: "Kod alarma H9", 65: "Kod alarma HA", 66: "Kod alarma Hb",
    67: "Kod alarma HC", 68: "Kod alarma Hd", 69: "Kod alarma HE",
    70: "Kod alarma HF", 71: "Kod alarma HH", 72: "Kod alarma HL",
    73: "Kod alarma HP", 74: "Kod alarma C0", 75: "Kod alarma C1",
    76: "Kod alarma C2", 77: "Kod alarma C3", 78: "Kod alarma C4",
    79: "Kod alarma C5", 80: "Kod alarma C6", 81: "Kod alarma C7",
    82: "Kod alarma C8", 83: "Kod alarma C9", 84: "Kod alarma CA",
    85: "Kod alarma Cb", 86: "Kod alarma CC", 87: "Kod alarma Cd",
    88: "Kod alarma CE", 89: "Kod alarma CF", 90: "Kod alarma CH",
    91: "Kod alarma CL", 92: "Kod alarma CP",
    93: "Greška komunikacije (E2)", 94: "Greška komunikacije (E2)",
    95: "Greška komunikacije (E2)", 96: "Greška komunikacije (E2)",
    97: "Greška komunikacije (E2)", 98: "Greška komunikacije (E2)",
    99: "Greška osjetnika temperature polaza kruga 1",
}

ALARM_LANG_MAP = {"en": ALARM_CODES, "hr": ALARM_CODES_HR}

# =============================================================================
# API Client
# =============================================================================

logger = logging.getLogger("econet")


class EconetAPIError(Exception):
    pass


class EconetClient:
    """Client for the ecoNET300 local REST API."""

    def __init__(self, base_url: str = BASE_URL, auth: tuple = AUTH):
        self.base_url = base_url.rstrip("/")
        self.auth = auth
        self.session = requests.Session()
        self.session.auth = self.auth

    def get_reg_params(self) -> dict:
        """Fetch real-time sensor readings from /econet/regParams."""
        r = self.session.get(
            f"{self.base_url}/econet/regParams", timeout=TIMEOUT
        )
        r.raise_for_status()
        return r.json()

    def get_edit_params(self) -> dict:
        """Fetch editable parameters from /econet/editParams."""
        r = self.session.get(
            f"{self.base_url}/econet/editParams", timeout=TIMEOUT
        )
        r.raise_for_status()
        return r.json()

    def set_param(self, param_id: int, value: Any) -> bool:
        """
        Write a parameter value via /econet/newParam.

        Uses PUT method with query params as discovered by the
        OpenEnergyMonitor community.
        """
        url = f"{self.base_url}/econet/newParam"
        params = {
            "newParamName": str(param_id),
            "newParamValue": str(value),
            "_": "UID",
        }
        r = self.session.put(url, params=params, timeout=TIMEOUT)
        r.raise_for_status()
        logger.info(f"Set param {param_id} = {value} (HTTP {r.status_code})")
        return r.status_code == 200

    def get_param_value(self, edit_data: dict, param_id) -> Any:
        """Extract a parameter value from editParams data."""
        if param_id is None:
            return None
        key = str(param_id)
        if "data" in edit_data and key in edit_data["data"]:
            return edit_data["data"][key].get("value")
        return None

    def get_param_info(self, edit_data: dict, param_id) -> Optional[dict]:
        """Extract full parameter info from editParams data."""
        if param_id is None:
            return None
        key = str(param_id)
        if "data" in edit_data and key in edit_data["data"]:
            return edit_data["data"][key]
        return None

    def get_sys_params(self) -> dict:
        """Fetch system parameters from /econet/sysParams."""
        r = self.session.get(
            f"{self.base_url}/econet/sysParams", timeout=TIMEOUT
        )
        r.raise_for_status()
        return r.json()

    def get_schema_active(self, reg_data: dict, key: str) -> Optional[bool]:
        """Check if a component is active from regParams.schemaParams."""
        schema = reg_data.get("schemaParams", {})
        entry = schema.get(key)
        if isinstance(entry, list) and len(entry) >= 2:
            return entry[1]
        return None

    def _get_circuit_temp(self, reg_data: dict, circuit_num: int):
        """Get circuit temperature from regParams.curr.

        The API uses inconsistent naming:
          Circuit 1: 'Circuit1CurrentTemp'
          Circuits 2-7: 'TempCircuit{N}'
        """
        curr = reg_data.get("curr", {})
        # Try both naming conventions
        temp = curr.get(f"TempCircuit{circuit_num}")
        if temp is None:
            temp = curr.get(f"Circuit{circuit_num}CurrentTemp")
        return temp

    def _is_circuit_active(self, reg_data: dict, circuit_num: int) -> bool:
        """Determine if a circuit is actively running.

        A circuit is active if it has a real temperature reading
        (not 0 = disconnected, not 999.0 = no sensor).
        """
        temp = self._get_circuit_temp(reg_data, circuit_num)
        if temp is None:
            return False
        try:
            t = float(temp)
            return t != 0 and t != 999.0
        except (ValueError, TypeError):
            return False

    def get_circuit_info(self, reg_data: dict, circuit_num: int, lang: str = "en") -> dict:
        """Detect circuit type and active state.

        Active state is determined by actual temperature readings (not schema visibility).
        Circuit type is determined by matching schema temp keys to circuit temps,
        or by checking schema keys like podloga{N}, grzejnik{N}, klimakonwektor{N}.
        """
        schema = reg_data.get("schemaParams", {})
        active = self._is_circuit_active(reg_data, circuit_num)
        circuit_temp = self._get_circuit_temp(reg_data, circuit_num)

        # Try to determine type by matching schema temperature to circuit temperature
        if circuit_temp is not None:
            try:
                ct = float(circuit_temp)
            except (ValueError, TypeError):
                ct = None

            if ct is not None and ct != 0 and ct != 999.0:
                for prefix, labels in CIRCUIT_TYPE_KEYS.items():
                    for n in range(1, 8):
                        temp_key = f"temp_{prefix}{n}"
                        temp_entry = schema.get(temp_key)
                        if not isinstance(temp_entry, list) or len(temp_entry) < 1:
                            continue

                        inner = temp_entry[0]
                        if isinstance(inner, list) and len(inner) > 0:
                            inner = inner[0]
                        try:
                            schema_temp = float(inner) if inner not in (None, "---") else None
                        except (ValueError, TypeError):
                            schema_temp = None

                        if schema_temp is not None:
                            try:
                                if abs(schema_temp - ct) < 1.0:
                                    return {
                                        "type": labels.get(lang, labels["en"]),
                                        "active": active,
                                        "schema_key": f"{prefix}{n}",
                                    }
                            except (ValueError, TypeError):
                                pass

        # Fallback: check schema keys by circuit number
        for prefix, labels in CIRCUIT_TYPE_KEYS.items():
            key = f"{prefix}{circuit_num}"
            entry = schema.get(key)
            if isinstance(entry, list) and len(entry) >= 2:
                return {
                    "type": labels.get(lang, labels["en"]),
                    "active": active,
                    "schema_key": key,
                }

        return {
            "type": {"en": "Unknown", "hr": "Nepoznato"}.get(lang, "Unknown"),
            "active": active,
            "schema_key": None,
        }

    def get_circuit_name(self, reg_data: dict, circuit_num: int, lang: str = "en") -> str:
        """Build a dynamic circuit name like 'Circuit 2 — Floor Heating'."""
        info = self.get_circuit_info(reg_data, circuit_num, lang)
        prefix = {"en": "Circuit", "hr": "Krug"}.get(lang, "Circuit")
        name = f"{prefix} {circuit_num} — {info['type']}"
        if not info["active"]:
            inactive = {"en": "not active", "hr": "neaktivan"}.get(lang, "not active")
            name += f" ({inactive})"
        return name

    def get_info_param(self, edit_data: dict, info_id: int) -> Any:
        """Extract a value from informationParams."""
        key = str(info_id)
        if "informationParams" in edit_data and key in edit_data["informationParams"]:
            entry = edit_data["informationParams"][key]
            if isinstance(entry, list) and len(entry) > 1:
                # Format: [visible, [[value, type, unit]]]
                inner = entry[1]
                if isinstance(inner, list) and len(inner) > 0:
                    return inner[0][0]
        return None


# =============================================================================
# Display helpers
# =============================================================================

def print_header(title: str):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}")


def print_section(title: str):
    print(f"\n--- {title} ---")


def get_labels(lang: str = "en") -> dict:
    """Get UI labels for the given language."""
    return UI_LABELS.get(lang, UI_LABELS["en"])


def format_temp(val: Any, lang: str = "en") -> str:
    L = get_labels(lang)
    if val is None or val == "---" or val == 999.0:
        return L["na"]
    try:
        return f"{float(val):.1f}°C"
    except (ValueError, TypeError):
        return str(val)


# =============================================================================
# Commands
# =============================================================================

def cmd_status(client: EconetClient, lang: str = "en"):
    """Print full system status."""
    reg = client.get_reg_params()
    edit = client.get_edit_params()
    curr = reg.get("curr", {})
    L = get_labels(lang)
    ws_map = WORK_STATE_MAP.get(lang, WORK_STATE_MAP["en"])
    ft = lambda v: format_temp(v, lang)

    print_header(L["title"])
    print(f"  {L['timestamp']}: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"  {L['firmware']}:  {curr.get('PS', 'unknown')}")

    # Sensors
    print_section(L["temperatures"])
    print(f"  {L['outside']:20s} {ft(curr.get('TempWthr'))}")
    print(f"  {L['buffer_bottom']:20s} {ft(curr.get('TempBuforDown'))}")
    print(f"  {L['buffer_top']:20s} {ft(curr.get('TempBuforUp'))}")
    print(f"  {L['dhw_tank']:20s} {ft(curr.get('TempCWU'))}")
    print(f"  {L['circuit_flow'].format(n=2):20s} {ft(curr.get('TempCircuit2'))}")
    print(f"  {L['circuit_thermo'].format(n=2):20s} {ft(curr.get('Circuit2thermostatTemp'))}")

    # Heat pump module
    print_section(L["hp_module"])
    comp_freq = curr.get("MODOperatingfrequency")
    hp_running = comp_freq is not None and comp_freq > 0
    stale = "" if hp_running else " *"

    # Get crossover temp from schemaParams (temp_sprzeglo)
    crossover_temp = None
    schema = reg.get("schemaParams", {})
    sprzeglo = schema.get("temp_sprzeglo")
    if isinstance(sprzeglo, list) and len(sprzeglo) > 0:
        inner = sprzeglo[0]
        if isinstance(inner, list) and len(inner) > 0:
            inner = inner[0]
        try:
            crossover_temp = float(inner) if inner not in (None, "---") else None
        except (ValueError, TypeError):
            pass

    print(f"  {L['water_inlet']:20s} {ft(curr.get('MODwaterinlettemp'))}{stale}")
    print(f"  {L['water_outlet']:20s} {ft(curr.get('MODwateroutlettemp'))}{stale}")
    if crossover_temp is not None:
        print(f"  {L['crossover']:20s} {ft(crossover_temp)}{stale}")
    print(f"  {L['compressor_freq']:20s} {comp_freq if comp_freq is not None else L['na']} Hz")
    print(f"  {L['onoff_state']:20s} {curr.get('MODONOFF', L['na'])}")
    water_pump = client.get_info_param(edit, HP_INFO_PARAMS["water_pump"])
    if water_pump is not None:
        pump_on = str(water_pump).lower() in ("1", "on")
        print(f"  {L['water_pump']:20s} {'ON' if pump_on else 'OFF'}")
    if not hp_running:
        print(f"\n  {L['hp_stale_note']}")

    # Heating curves — only show active circuits
    print_section(L["heating_curves"])
    for cnum, cparams in CIRCUIT_PARAMS.items():
        cinfo = client.get_circuit_info(reg, cnum, lang)
        if not cinfo["active"]:
            continue

        base_val = client.get_param_value(edit, cparams.get("base_temp"))
        ws_id = cparams.get("work_state")
        ws_val = client.get_param_value(edit, ws_id) if ws_id else None
        ws_label = ws_map.get(ws_val, str(ws_val)) if ws_val is not None else L["na"]
        comfort = client.get_param_value(edit, cparams.get("comfort_temp"))
        eco = client.get_param_value(edit, cparams.get("eco_temp"))
        min_t = client.get_param_value(edit, cparams.get("min_temp"))
        max_t = client.get_param_value(edit, cparams.get("max_temp"))
        curve_val = client.get_param_value(edit, cparams.get("curve"))
        shift_val = client.get_param_value(edit, cparams.get("curve_shift"))

        print(f"\n  {client.get_circuit_name(reg, cnum, lang)}")
        print(f"    {L['work_state']:20s} {ws_label}")
        print(f"    {L['comfort_temp']:20s} {ft(comfort)}")
        print(f"    {L['eco_temp']:20s} {ft(eco)}")
        print(f"    {L['base_flow_temp']:20s} {ft(base_val)}")
        if curve_val is not None:
            print(f"    {L['curve']:20s} {curve_val}")
        if shift_val is not None:
            print(f"    {L['curve_shift']:20s} {shift_val}")
        if min_t is not None:
            print(f"    {L['min_flow_temp']:20s} {ft(min_t)}")
        if max_t is not None:
            print(f"    {L['max_flow_temp']:20s} {ft(max_t)}")

    # DHW
    print_section(L["dhw"])
    dhw_active = client.get_schema_active(reg, "CWU")
    dhw_sp = client.get_param_value(edit, DHW_PARAMS["setpoint"])
    print(f"  {L['enabled']:20s} {L['yes'] if dhw_active else L['no']}")
    print(f"  {L['target']:20s} {ft(dhw_sp)}")
    print(f"  {L['tank_temp']:20s} {ft(curr.get('TempCWU'))}")

    # Buffer
    print_section(L["buffer_tank"])
    buf_sp = client.get_param_value(edit, BUFFER_PARAMS["setpoint"])
    print(f"  {L['target']:20s} {ft(buf_sp)}")
    print(f"  {L['bottom_temp']:20s} {ft(curr.get('TempBuforDown'))}")

    # Summer mode
    print_section(L["summer_mode"])
    s_on = client.get_param_value(edit, SUMMER_PARAMS["summer_on"])
    s_off = client.get_param_value(edit, SUMMER_PARAMS["summer_off"])
    print(f"  {L['enable_at']:20s} {ft(s_on)} {L['outside_suffix']}")
    print(f"  {L['disable_at']:20s} {ft(s_off)} {L['outside_suffix']}")

    # Recent alarms
    try:
        sys_data = client.get_sys_params()
        alarms = sys_data.get("alarms", [])
        recent = alarms[:5]
        if recent:
            print_section(L["recent_alarms"].format(n=len(recent), total=len(alarms)))
            for a in recent:
                print(format_alarm(a, lang))
            print(f"\n  {L['alarms_hint']}")
    except requests.RequestException:
        pass

    print()


def cmd_curve(client: EconetClient, lang: str = "en"):
    """Show detailed heating curve info for all circuits."""
    reg = client.get_reg_params()
    edit = client.get_edit_params()

    L = get_labels(lang)

    print_header(L["curve_config"])

    for cnum, cparams in CIRCUIT_PARAMS.items():
        cinfo = client.get_circuit_info(reg, cnum, lang)
        if not cinfo["active"]:
            continue

        base_val = client.get_param_value(edit, cparams.get("base_temp"))
        reduction_id = cparams.get("temp_reduction")
        reduction = client.get_param_value(edit, reduction_id) if reduction_id else None
        min_t = client.get_param_value(edit, cparams.get("min_temp"))
        max_t = client.get_param_value(edit, cparams.get("max_temp"))
        curve_id = cparams.get("curve")
        shift_id = cparams.get("curve_shift")
        curve_val = client.get_param_value(edit, curve_id) if curve_id else None
        shift_val = client.get_param_value(edit, shift_id) if shift_id else None

        print(f"\n  {client.get_circuit_name(reg, cnum, lang)}")
        if curve_val is not None:
            info = client.get_param_info(edit, curve_id)
            print(f"    {L['curve_factor']:20s} {curve_val}  ({L['range']}: {info['minv']}–{info['maxv']})")
        if shift_val is not None:
            print(f"    {L['curve_shift']:20s} {shift_val}°C  ({L['range']}: -20 — +20)")
        if base_val is not None:
            print(f"    {L['base_flow_temp']:20s} {base_val}°C")
        if reduction is not None:
            print(f"    {L['temp_reduction']:20s} {reduction}°C")
        if min_t is not None:
            print(f"    {L['min_flow_temp']:20s} {min_t}°C")
        if max_t is not None:
            print(f"    {L['max_flow_temp']:20s} {max_t}°C")
        print()
        if curve_id and shift_id:
            print(f"    {L['to_adjust']:14s}  python econet_monitor.py set-curve {cnum} <curve> <shift>")
            print(f"    {L['example']:14s}  python econet_monitor.py set-curve {cnum} {curve_val} {shift_val}")

    print()


def cmd_set_curve(client: EconetClient, circuit: int, curve: float, shift: int, lang: str = "en"):
    """Adjust the heating curve for a circuit."""
    L = get_labels(lang)
    if circuit not in CIRCUIT_PARAMS:
        print(f"Error: circuit must be one of {list(CIRCUIT_PARAMS.keys())}")
        sys.exit(1)

    cparams = CIRCUIT_PARAMS[circuit]

    # Check that this circuit has curve params
    curve_id = cparams.get("curve")
    shift_id = cparams.get("curve_shift")
    if not curve_id or not shift_id:
        print(f"Error: Circuit {circuit} does not have heating curve parameters.")
        sys.exit(1)

    # Validate ranges
    if not (0.0 <= curve <= 4.0):
        print(f"Error: curve must be between 0.0 and 4.0 (got {curve})")
        sys.exit(1)
    if not (-20 <= shift <= 20):
        print(f"Error: shift must be between -20 and +20 (got {shift})")
        sys.exit(1)

    reg = client.get_reg_params()
    circuit_name = client.get_circuit_name(reg, circuit, lang)
    print(f"{L['setting']} {circuit_name}:")
    print(f"  {L['curve']}:  {curve}")
    print(f"  {L['curve_shift']}:  {shift}")
    print()

    # Confirm before writing
    confirm = input(L["confirm"]).strip().lower()
    if confirm not in ("y", "d"):
        print(L["aborted"])
        return

    client.set_param(curve_id, curve)
    client.set_param(shift_id, shift)
    print(L["done_verifying"])
    time.sleep(2)

    edit = client.get_edit_params()
    new_curve = client.get_param_value(edit, curve_id)
    new_shift = client.get_param_value(edit, shift_id)
    print(f"  {L['curve_is_now']}:  {new_curve}")
    print(f"  {L['shift_is_now']}:  {new_shift}")


def cmd_get(client: EconetClient, param_id: int, lang: str = "en"):
    """Read a single parameter from editParams, regParams, and informationParams."""
    L = get_labels(lang)
    edit = client.get_edit_params()
    reg = client.get_reg_params()

    found = False

    # Check editParams.data
    info = client.get_param_info(edit, param_id)
    if info:
        print(f"--- editParams.data[{param_id}] ---")
        print(json.dumps(info, indent=2))
        found = True

    # Check informationParams
    info_val = client.get_info_param(edit, param_id)
    if info_val is not None:
        print(f"--- editParams.informationParams[{param_id}] ---")
        raw = edit["informationParams"].get(str(param_id))
        print(json.dumps(raw, indent=2))
        found = True

    # Check regParams.curr by scanning for matching keys
    curr = reg.get("curr", {})
    key = str(param_id)
    if key in curr:
        print(f"--- regParams.curr[{param_id}] ---")
        print(json.dumps(curr[key], indent=2))
        found = True

    if not found:
        print(L["param_not_found"].format(id=param_id))


def cmd_set(client: EconetClient, param_id: int, value: str, lang: str = "en"):
    """Write a single parameter."""
    L = get_labels(lang)
    # Try to cast to number
    try:
        if "." in value:
            typed_value = float(value)
        else:
            typed_value = int(value)
    except ValueError:
        typed_value = value

    print(L["setting_param"].format(id=param_id, value=typed_value))
    confirm = input(L["confirm"]).strip().lower()
    if confirm not in ("y", "d"):
        print(L["aborted"])
        return

    client.set_param(param_id, typed_value)
    print(L["done"])


def cmd_monitor(client: EconetClient, interval: int, csv_path: Optional[str], lang: str = "en"):
    """Continuous monitoring loop with optional CSV logging."""
    L = get_labels(lang)
    csv_file = None
    csv_writer = None

    fieldnames = [
        "timestamp",
        "outside_temp",
        "buffer_bottom",
        "buffer_top",
        "dhw_temp",
        "hp_inlet",
        "hp_outlet",
        "compressor_freq",
        "hp_state",
        "hp_running",
        "water_pump",
        "delta_t",
        "circuit1_flow",
        "circuit2_flow",
        "circuit2_thermostat",
        "c1_curve",
        "c1_shift",
        "c2_curve",
        "c2_shift",
        "c1_work_state",
        "c2_work_state",
        "dhw_target",
        "buffer_target",
    ]

    if csv_path:
        file_exists = Path(csv_path).exists()
        csv_file = open(csv_path, "a", newline="")
        csv_writer = csv.DictWriter(csv_file, fieldnames=fieldnames)
        if not file_exists:
            csv_writer.writeheader()
        print(L["logging_to"].format(path=csv_path))

    print(L["monitoring"].format(interval=interval) + "\n")

    try:
        while True:
            try:
                reg = client.get_reg_params()
                edit = client.get_edit_params()
                curr = reg.get("curr", {})

                now = datetime.now()

                # Compute delta-T and running state
                hp_inlet = curr.get("MODwaterinlettemp")
                hp_outlet = curr.get("MODwateroutlettemp")
                comp_freq = curr.get("MODOperatingfrequency")
                hp_running = comp_freq is not None and comp_freq > 0
                delta_t = None
                if hp_running and hp_inlet is not None and hp_outlet is not None:
                    try:
                        delta_t = round(float(hp_outlet) - float(hp_inlet), 1)
                    except (ValueError, TypeError):
                        pass

                # Circuit work states
                c1_ws = client.get_param_value(edit, CIRCUIT_PARAMS[1]["work_state"])
                c2_ws = client.get_param_value(edit, CIRCUIT_PARAMS[2]["work_state"])

                # Water pump state
                water_pump = client.get_info_param(edit, HP_INFO_PARAMS["water_pump"])

                row = {
                    "timestamp": now.isoformat(),
                    "outside_temp": curr.get("TempWthr"),
                    "buffer_bottom": curr.get("TempBuforDown"),
                    "buffer_top": curr.get("TempBuforUp"),
                    "dhw_temp": curr.get("TempCWU"),
                    "hp_inlet": hp_inlet,
                    "hp_outlet": hp_outlet,
                    "compressor_freq": comp_freq,
                    "hp_state": curr.get("MODONOFF"),
                    "hp_running": hp_running,
                    "water_pump": water_pump,
                    "delta_t": delta_t,
                    "circuit1_flow": curr.get("Circuit1CurrentTemp"),
                    "circuit2_flow": curr.get("TempCircuit2"),
                    "circuit2_thermostat": curr.get("Circuit2thermostatTemp"),
                    "c1_curve": client.get_param_value(edit, 274),
                    "c1_shift": client.get_param_value(edit, 275),
                    "c2_curve": client.get_param_value(edit, 324),
                    "c2_shift": client.get_param_value(edit, 325),
                    "c1_work_state": WORK_STATE_MAP["en"].get(c1_ws, str(c1_ws)),
                    "c2_work_state": WORK_STATE_MAP["en"].get(c2_ws, str(c2_ws)),
                    "dhw_target": client.get_param_value(edit, DHW_PARAMS["setpoint"]),
                    "buffer_target": client.get_param_value(edit, BUFFER_PARAMS["setpoint"]),
                }

                # Print compact status line
                pump_on = str(water_pump).lower() in ("1", "on") if water_pump is not None else False
                pump_str = f" P={'ON' if pump_on else 'OFF'}" if water_pump is not None else ""
                if hp_running:
                    dt_str = f" ΔT={delta_t}°C" if delta_t is not None else ""
                    hp_str = (
                        f"HP={row['hp_inlet']}→{row['hp_outlet']}°C "
                        f"@{row['compressor_freq']}Hz{dt_str}{pump_str}"
                    )
                else:
                    hp_str = f"HP=paused @0Hz{pump_str}"
                print(
                    f"[{now.strftime('%H:%M:%S')}] "
                    f"Out={format_temp(row['outside_temp'])} "
                    f"Buf={format_temp(row['buffer_bottom'])} "
                    f"DHW={format_temp(row['dhw_temp'])} "
                    f"{hp_str} "
                    f"C2={format_temp(row['circuit2_flow'])} "
                    f"Thermo={format_temp(row['circuit2_thermostat'])}"
                )

                if csv_writer:
                    csv_writer.writerow(row)
                    csv_file.flush()

            except requests.RequestException as e:
                print(f"[{datetime.now().strftime('%H:%M:%S')}] Connection error: {e}")

            time.sleep(interval)

    except KeyboardInterrupt:
        print(f"\n{L['stopped']}")
    finally:
        if csv_file:
            csv_file.close()


def cmd_dump(client: EconetClient, output_file: Optional[str] = None):
    """Dump raw JSON from both endpoints for debugging."""
    reg = client.get_reg_params()
    edit = client.get_edit_params()
    output = "--- /econet/regParams ---\n"
    output += json.dumps(reg, indent=2)
    output += "\n\n--- /econet/editParams ---\n"
    output += json.dumps(edit, indent=2)

    if output_file:
        with open(output_file, "w") as f:
            f.write(output)
        print(f"Dumped to {output_file} ({len(output)} bytes)")
    else:
        print(output)


def cmd_sysinfo(client: EconetClient, lang: str = "en"):
    """Show system information: network, firmware, cloud connection."""
    L = get_labels(lang)
    sys_data = client.get_sys_params()

    conn_status = lambda v: L["connected"] if v else L["disconnected"]

    # WiFi security mode labels
    sec_modes = {"wep": "WEP", "psk": "WPA Personal", "psk2": "WPA2 Personal", "none": "None"}

    print_header(L["sysinfo_title"])

    # Network
    print_section(L["network"])
    wifi_on = sys_data.get("wifi", False)
    lan_on = sys_data.get("lan", False)
    print(f"  {L['wifi_status']:22s} {conn_status(wifi_on)}")
    ssid = sys_data.get("ssid", "")
    if ssid:
        encryption = sys_data.get("encryption", "")
        quality = sys_data.get("quality", "")
        signal = sys_data.get("signal", "")
        print(f"  {L['wifi_ssid']:22s} {ssid}")
        print(f"  {L['wifi_security']:22s} {sec_modes.get(encryption, encryption)}")
        if quality:
            print(f"  {L['wifi_quality']:22s} {quality}%")
        if signal:
            print(f"  {L['wifi_signal']:22s} {signal} dBm")
    wlan0 = sys_data.get("wlan0")
    if wlan0:
        print(f"  {L['wlan0_addr']:22s} {wlan0}")
    print(f"  {L['lan_status']:22s} {conn_status(lan_on)}")
    eth0 = sys_data.get("eth0")
    if eth0:
        print(f"  {L['eth0_addr']:22s} {eth0}")

    # Cloud server
    print_section(L["cloud"])
    main_srv = sys_data.get("mainSrv", False)
    ecosrv_addr = sys_data.get("ecosrvAddr", "")
    ecosrv_port = sys_data.get("ecosrvPort", "")
    ecosrv_https = sys_data.get("ecosrvHttps", False)
    print(f"  {L['cloud_status']:22s} {conn_status(main_srv)}")
    if ecosrv_addr:
        proto = "https" if ecosrv_https else "http"
        print(f"  {L['cloud_address']:22s} {proto}://{ecosrv_addr}:{ecosrv_port}")

    # Device info
    print_section(L["device_info"])
    print(f"  {L['controller_id']:22s} {sys_data.get('controllerID', L['na'])}")
    print(f"  {L['uid']:22s} {sys_data.get('uid', L['na'])}")
    protocol = sys_data.get("protocolType", L["na"])
    print(f"  {L['protocol_type']:22s} {protocol}")
    reg_refresh = sys_data.get("regRefresh")
    if reg_refresh is not None:
        print(f"  {L['reg_refresh']:22s} {reg_refresh} {L['seconds']}")
    login = sys_data.get("login", "")
    if login:
        print(f"  {L['web_login']:22s} {login}")

    # Firmware versions
    print_section(L["firmware_versions"])
    soft_ver = sys_data.get("softVer", L["na"])
    print(f"  {L['controller_fw']:22s} {soft_ver}")

    # Module versions
    modules_vers = sys_data.get("modulesVers")
    if modules_vers and isinstance(modules_vers, list):
        for i, mv in enumerate(modules_vers):
            if isinstance(mv, dict):
                name = mv.get("name", f"Module {i+1}")
                ver = mv.get("ver", mv.get("version", L["na"]))
                print(f"  {name:22s} {ver}")
            elif isinstance(mv, str) and mv:
                print(f"  {L['modules']} {i+1:14s} {mv}")
    else:
        # Fallback to individual module fields
        for key in ("moduleASoftVer", "moduleBSoftVer", "moduleCSoftVer",
                     "moduleLambdaSoftVer", "moduleEcoSTERSoftVer", "modulePanelSoftVer"):
            val = sys_data.get(key)
            if val:
                label = key.replace("SoftVer", "").replace("module", "Module ")
                print(f"  {label:22s} {val}")

    panel_ver = sys_data.get("panelVer")
    if panel_ver:
        print(f"  {L['panel_config']:22s} {panel_ver}")

    print()


def format_alarm(alarm: dict, lang: str = "en") -> str:
    """Format a single alarm entry for display."""
    code = alarm.get("code", "?")
    from_dt = alarm.get("fromDate", "?")
    to_dt = alarm.get("toDate", "?")
    service = alarm.get("service", False)
    L = get_labels(lang)
    codes = ALARM_LANG_MAP.get(lang, ALARM_CODES)
    desc = codes.get(code, L["unknown_alarm"].format(code=code))

    # Calculate duration
    duration = ""
    try:
        t_from = datetime.strptime(from_dt, "%Y-%m-%d %H:%M:%S")
        t_to = datetime.strptime(to_dt, "%Y-%m-%d %H:%M:%S")
        delta = t_to - t_from
        secs = int(delta.total_seconds())
        if secs < 60:
            duration = f"{secs}s"
        elif secs < 3600:
            duration = f"{secs // 60}m {secs % 60}s"
        elif secs < 86400:
            duration = f"{secs // 3600}h {(secs % 3600) // 60}m"
        else:
            duration = f"{secs // 86400}d {(secs % 86400) // 3600}h"
    except (ValueError, TypeError):
        pass

    svc = f" {L['service_tag']}" if service else ""
    return f"  {L['code']} {code:>3}  {desc}\n         {from_dt}  →  {to_dt}  ({duration}){svc}"


def cmd_alarms(client: EconetClient, count: int, code_filter: Optional[int], lang: str = "en"):
    """Show alarm history from sysParams."""
    sys_data = client.get_sys_params()
    alarms = sys_data.get("alarms", [])

    L = get_labels(lang)

    if not alarms:
        print(L["no_alarms"])
        return

    if code_filter is not None:
        alarms = [a for a in alarms if a.get("code") == code_filter]
        if not alarms:
            print(L["no_alarms_code"].format(code=code_filter))
            return

    # Check for currently active alarms (toDate very close to now or ongoing)
    now = datetime.now()
    active = []
    for a in alarms:
        try:
            t_to = datetime.strptime(a["toDate"], "%Y-%m-%d %H:%M:%S")
            # If alarm ended less than 2 minutes ago, consider it potentially active
            if (now - t_to).total_seconds() < 120:
                active.append(a)
        except (ValueError, TypeError, KeyError):
            pass

    codes = ALARM_LANG_MAP.get(lang, ALARM_CODES)

    if active:
        print_header(L["active_alarms"])
        for a in active:
            print(format_alarm(a, lang))

    shown = alarms[:count]
    print_header(L["alarm_history"].format(n=len(shown), total=len(alarms)))

    # Group by date for readability
    current_date = ""
    for a in shown:
        alarm_date = a.get("fromDate", "")[:10]
        if alarm_date != current_date:
            current_date = alarm_date
            print(f"\n  --- {current_date} ---")
        print(format_alarm(a, lang))

    # Summary: count by code
    print_section(L["alarm_summary"])
    code_counts = {}
    for a in alarms:
        c = a.get("code", "?")
        code_counts[c] = code_counts.get(c, 0) + 1
    for c, cnt in sorted(code_counts.items(), key=lambda x: -x[1]):
        desc = codes.get(c, L["unknown"])
        print(f"  {L['code']} {c:>3}: {cnt}x  — {desc}")

    print()


def cmd_dhw(client: EconetClient, mode: str, lang: str = "en"):
    """Set DHW user mode (on/off/scheduled)."""
    L = get_labels(lang)
    mode_map = {"off": 0, "on": 1, "scheduled": 2}
    value = mode_map[mode]
    dhw_map = DHW_MODE_MAP.get(lang, DHW_MODE_MAP["en"])
    label = dhw_map[value]
    print(L["setting_dhw_mode"].format(label=label, value=value))
    confirm = input(L["confirm"]).strip().lower()
    if confirm not in ("y", "d"):
        print(L["aborted"])
        return
    client.set_param(DHW_PARAMS["user_mode"], value)
    print(L["done"])


def cmd_dhw_temp(client: EconetClient, temp: float, lang: str = "en"):
    """Set DHW target temperature."""
    L = get_labels(lang)
    if not (5 <= temp <= 60):
        print(f"Error: temperature must be between 5 and 60°C (got {temp})")
        sys.exit(1)
    print(L["setting_dhw_temp"].format(temp=temp))
    confirm = input(L["confirm"]).strip().lower()
    if confirm not in ("y", "d"):
        print(L["aborted"])
        return
    client.set_param(DHW_PARAMS["setpoint"], temp)
    print(L["done"])


def cmd_dhw_boost(client: EconetClient, lang: str = "en"):
    """Trigger a one-time DHW load."""
    L = get_labels(lang)
    print(L["triggering_dhw"])
    confirm = input(L["confirm"]).strip().lower()
    if confirm not in ("y", "d"):
        print(L["aborted"])
        return
    client.set_param(DHW_PARAMS["start_loading"], 1)
    print(L["dhw_triggered"])


def cmd_circuit(client: EconetClient, circuit: int, mode: str, lang: str = "en"):
    """Set circuit work state."""
    L = get_labels(lang)
    if circuit not in CIRCUIT_PARAMS:
        print(f"Error: circuit must be one of {list(CIRCUIT_PARAMS.keys())}")
        sys.exit(1)
    mode_map = {"off": 0, "day": 1, "night": 2, "scheduled": 3}
    value = mode_map[mode]
    ws_map = WORK_STATE_MAP.get(lang, WORK_STATE_MAP["en"])
    label = ws_map[value]
    cparams = CIRCUIT_PARAMS[circuit]
    reg = client.get_reg_params()
    circuit_name = client.get_circuit_name(reg, circuit, lang)
    print(L["setting_circuit"].format(name=circuit_name, label=label, value=value))
    confirm = input(L["confirm"]).strip().lower()
    if confirm not in ("y", "d"):
        print(L["aborted"])
        return
    client.set_param(cparams["work_state"], value)
    print(L["done"])


def cmd_buffer(client: EconetClient, temp: float, lang: str = "en"):
    """Set buffer tank target temperature."""
    L = get_labels(lang)
    if not (5 <= temp <= 60):
        print(f"Error: temperature must be between 5 and 60°C (got {temp})")
        sys.exit(1)
    print(L["setting_buffer"].format(temp=temp))
    confirm = input(L["confirm"]).strip().lower()
    if confirm not in ("y", "d"):
        print(L["aborted"])
        return
    client.set_param(BUFFER_PARAMS["setpoint"], temp)
    print(L["done"])


def cmd_summer(client: EconetClient, on_temp: float, off_temp: float, lang: str = "en"):
    """Set summer mode thresholds."""
    L = get_labels(lang)
    if not (17 <= on_temp <= 30):
        print(f"Error: summer-on temp must be 17–30°C (got {on_temp})")
        sys.exit(1)
    if not (0 <= off_temp <= 19):
        print(f"Error: summer-off temp must be 0–19°C (got {off_temp})")
        sys.exit(1)
    if off_temp >= on_temp:
        print(f"Error: summer-off ({off_temp}) must be lower than summer-on ({on_temp})")
        sys.exit(1)
    print(L["setting_summer"].format(on=on_temp, off=off_temp))
    confirm = input(L["confirm"]).strip().lower()
    if confirm not in ("y", "d"):
        print(L["aborted"])
        return
    client.set_param(SUMMER_PARAMS["summer_on"], on_temp)
    client.set_param(SUMMER_PARAMS["summer_off"], off_temp)
    print(L["done"])


# =============================================================================
# CLI
# =============================================================================

def main():
    # Shared parent parser for --lang so it works before or after subcommand
    lang_parent = argparse.ArgumentParser(add_help=False)
    lang_parent.add_argument(
        "--lang", choices=["en", "hr"], default="en",
        help="Language for alarm descriptions and labels (default: en)"
    )

    parser = argparse.ArgumentParser(
        description="Centrometal MHP10R290CM Heat Pump Monitor & Controller",
        parents=[lang_parent]
    )
    parser.add_argument(
        "--ip", default=ECONET_IP,
        help="ecoNET300 IP address (default: from config)"
    )
    parser.add_argument(
        "--user", default=ECONET_USER, help="HTTP auth username"
    )
    parser.add_argument(
        "--pass", dest="password", default=ECONET_PASS, help="HTTP auth password"
    )
    parser.add_argument(
        "-v", "--verbose", action="store_true", help="Enable debug logging"
    )

    sub = parser.add_subparsers(dest="command")

    sub.add_parser("status", help="Print current system status", parents=[lang_parent], conflict_handler="resolve")
    sub.add_parser("curve", help="Show heating curve settings")
    p_dump = sub.add_parser("dump", help="Dump raw JSON from both endpoints")
    p_dump.add_argument(
        "-o", "--output", type=str, default=None,
        help="Output file path (default: print to stdout)"
    )
    sub.add_parser("sysinfo", help="Show system info: network, firmware, cloud")

    p_alarms = sub.add_parser("alarms", help="Show alarm history", parents=[lang_parent], conflict_handler="resolve")
    p_alarms.add_argument(
        "-n", "--count", type=int, default=20,
        help="Number of alarms to show (default: 20)"
    )
    p_alarms.add_argument(
        "--code", type=int, default=None,
        help="Filter by alarm code"
    )

    p_get = sub.add_parser("get", help="Read a specific parameter")
    p_get.add_argument("param_id", type=int)

    p_set = sub.add_parser("set", help="Write a parameter value")
    p_set.add_argument("param_id", type=int)
    p_set.add_argument("value", type=str)

    p_sc = sub.add_parser("set-curve", help="Adjust heating curve")
    p_sc.add_argument("circuit", type=int, choices=[1, 2])
    p_sc.add_argument("curve", type=float, help="Curve factor (0.0–4.0)")
    p_sc.add_argument("shift", type=int, help="Curve shift (-20 to +20)")

    p_dhw = sub.add_parser("dhw", help="Set DHW mode (on/off/scheduled)")
    p_dhw.add_argument("mode", choices=["on", "off", "scheduled"])

    p_dhwt = sub.add_parser("dhw-temp", help="Set DHW target temperature")
    p_dhwt.add_argument("temp", type=float, help="Target temperature (5–60°C)")

    sub.add_parser("dhw-boost", help="Trigger one-time DHW load")

    p_circ = sub.add_parser("circuit", help="Set circuit work state")
    p_circ.add_argument("circuit", type=int, choices=[1, 2])
    p_circ.add_argument("mode", choices=["off", "day", "night", "scheduled"])

    p_buf = sub.add_parser("buffer", help="Set buffer tank target temperature")
    p_buf.add_argument("temp", type=float, help="Target temperature (5–60°C)")

    p_sum = sub.add_parser("summer", help="Set summer mode thresholds")
    p_sum.add_argument("on_temp", type=float, help="Enable summer at this outside temp (17–30°C)")
    p_sum.add_argument("off_temp", type=float, help="Disable summer at this outside temp (0–19°C)")

    p_mon = sub.add_parser("monitor", help="Continuous monitoring")
    p_mon.add_argument(
        "--interval", type=int, default=60,
        help="Poll interval in seconds (default: 60)"
    )
    p_mon.add_argument(
        "--csv", type=str, default=None,
        help="Path to CSV file for logging"
    )

    args = parser.parse_args()

    if args.verbose:
        logging.basicConfig(level=logging.DEBUG)
    else:
        logging.basicConfig(level=logging.INFO)

    if not args.command:
        parser.print_help()
        sys.exit(0)

    # Override config from CLI args
    base_url = f"http://{args.ip}"
    auth = (args.user, args.password)
    client = EconetClient(base_url=base_url, auth=auth)

    cmd = args.command
    lang = args.lang
    if cmd == "status":
        cmd_status(client, lang)
    elif cmd == "curve":
        cmd_curve(client, lang)
    elif cmd == "set-curve":
        cmd_set_curve(client, args.circuit, args.curve, args.shift, lang)
    elif cmd == "get":
        cmd_get(client, args.param_id, lang)
    elif cmd == "set":
        cmd_set(client, args.param_id, args.value, lang)
    elif cmd == "dhw":
        cmd_dhw(client, args.mode, lang)
    elif cmd == "dhw-temp":
        cmd_dhw_temp(client, args.temp, lang)
    elif cmd == "dhw-boost":
        cmd_dhw_boost(client, lang)
    elif cmd == "circuit":
        cmd_circuit(client, args.circuit, args.mode, lang)
    elif cmd == "buffer":
        cmd_buffer(client, args.temp, lang)
    elif cmd == "summer":
        cmd_summer(client, args.on_temp, args.off_temp, lang)
    elif cmd == "monitor":
        cmd_monitor(client, args.interval, args.csv, lang)
    elif cmd == "alarms":
        cmd_alarms(client, args.count, args.code, lang)
    elif cmd == "dump":
        cmd_dump(client, args.output)
    elif cmd == "sysinfo":
        cmd_sysinfo(client, lang)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
