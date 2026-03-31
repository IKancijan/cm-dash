"""Installation config — filters BROADCAST_MAP based on the actual installation.

Not every HPCU360iCMP installation has the same subsystems connected.
Circuits 3-7 may not exist, DHW may be disabled, etc. This class filters
the full broadcast map to only decode relevant data, reducing noise and
avoiding Firestore writes for nonexistent subsystems.

Generated automatically by register.py during device setup, or can be
hand-edited. If no config file exists, all categories are active (full
discovery mode) — the 999.0/255 decode-time filters still catch
physically unconnected sensors.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Optional, Union

logger = logging.getLogger(__name__)

# Default config: everything enabled, all 7 circuits
DEFAULTS = {
    "circuits": [1, 2, 3, 4, 5, 6, 7],
    "dhw_enabled": True,
    "buffer_enabled": True,
    "hp_modules": 1,
    "circulation_enabled": True,
    "energy_metering": True,
}

# Map from config keys to broadcast categories they control.
# Categories not listed here are always active (controller, econet, weather,
# heat_source, hp_sensor, hp_state, adc).
_CATEGORY_RULES = {
    "dhw_enabled": {"dhw"},
    "buffer_enabled": {"buffer"},
    "circulation_enabled": {"circulation"},
    "energy_metering": {"energy"},
}

# Categories that are always active regardless of config
ALWAYS_ACTIVE = {
    "controller", "econet", "weather", "heat_source",
    "hp_sensor", "hp_state", "adc",
}


class InstallationConfig:
    """Filter broadcast map based on actual installation.

    Loads from a JSON file (typically cmio/installation.json) or uses
    defaults. The config is also pushed to Firestore by register.py so
    the frontend knows which subsystems exist.
    """

    def __init__(self, config_path: Optional[Union[str, Path]] = None):
        self._config: dict[str, Any] = dict(DEFAULTS)

        if config_path is not None:
            path = Path(config_path)
            if path.exists():
                try:
                    with open(path) as f:
                        loaded = json.load(f)
                    self._config.update(loaded)
                    logger.info("Loaded installation config from %s", path)
                except (json.JSONDecodeError, OSError) as e:
                    logger.warning("Failed to load %s, using defaults: %s", path, e)
            else:
                logger.info("No installation config at %s, using defaults (all enabled)", path)

    @property
    def circuits(self) -> list[int]:
        """Active circuit numbers (1-7)."""
        return self._config.get("circuits", DEFAULTS["circuits"])

    @property
    def hp_modules(self) -> int:
        """Number of HP modules (1-4)."""
        return self._config.get("hp_modules", 1)

    def active_categories(self) -> set[str]:
        """Return the set of active broadcast categories."""
        cats = set(ALWAYS_ACTIVE)

        # Boolean-controlled categories
        for key, category_set in _CATEGORY_RULES.items():
            if self._config.get(key, True):
                cats.update(category_set)

        # Circuits are always included if any circuit is active
        if self.circuits:
            cats.add("circuit")
            cats.add("thermostat")

        return cats

    def filter_map(self, full_map: dict[int, tuple[str, str, str]]) -> dict[int, tuple[str, str, str]]:
        """Return only broadcast map entries matching active subsystems.

        Also filters out circuit-specific entries for inactive circuits.
        """
        active_cats = self.active_categories()
        active_circuits = set(self.circuits)
        max_hp = self.hp_modules

        filtered = {}
        for idx, (name, vtype, category) in full_map.items():
            # Skip categories that aren't active
            if category not in active_cats:
                continue

            # For circuit category, filter by circuit number
            if category == "circuit":
                circuit_num = _extract_circuit_number(name)
                if circuit_num is not None and circuit_num not in active_circuits:
                    continue

            # For hp_state, filter multi-module entries (hp2_, hp3_, hp4_)
            if category == "hp_state":
                module_num = _extract_hp_module_number(name)
                if module_num is not None and module_num > max_hp:
                    continue

            filtered[idx] = (name, vtype, category)

        return filtered

    def to_dict(self) -> dict[str, Any]:
        """Serialize for Firestore and JSON output."""
        return dict(self._config)

    def save(self, path: Union[str, Path]) -> None:
        """Write config to a JSON file."""
        path = Path(path)
        with open(path, "w") as f:
            json.dump(self._config, f, indent=2)
        logger.info("Saved installation config to %s", path)

    @classmethod
    def from_detected(cls, detected: dict[str, Any]) -> "InstallationConfig":
        """Create from auto-detected installation parameters.

        Called by register.py after reading key params from the controller.
        """
        config = cls()
        config._config.update(detected)
        return config


def _extract_circuit_number(name: str) -> Optional[int]:
    """Extract circuit number from a field name like 'circuit2_work_state'.

    Returns None if the field isn't circuit-specific (e.g. 'heating_work_state',
    'target_room_temp') — those are always included.
    """
    # Fields that apply to all circuits (not circuit-specific)
    if name in ("heating_work_state", "target_room_temp"):
        return None

    for n in range(1, 8):
        if f"circuit{n}" in name:
            return n
    return None


def _extract_hp_module_number(name: str) -> Optional[int]:
    """Extract HP module number from a field name like 'hp2_on_off'.

    Returns None for module 1 fields (always included).
    """
    for n in range(2, 5):
        if name.startswith(f"hp{n}_"):
            return n
    return None
