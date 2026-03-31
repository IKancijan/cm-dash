"""
Firestore Push — sends CMCU readings to Cloud Firestore.

All data is namespaced under devices/{device_id}/ so multiple
heat pumps can coexist in a single Firebase project.

Structure:
- devices/{device_id}              — device doc (info, ecosystem — written by register.py)
- devices/{device_id}/current      — latest sensor readings (overwritten each flush)
- devices/{device_id}/history      — subcollection, one doc per flush (append-only)
"""

import logging
from datetime import datetime, timezone
from typing import Any

import firebase_admin
from firebase_admin import credentials, firestore

logger = logging.getLogger(__name__)


def init_firebase(credentials_path: str) -> None:
    """Initialize Firebase Admin SDK for Firestore."""
    if firebase_admin._apps:
        logger.debug("Firebase already initialized")
        return

    cred = credentials.Certificate(credentials_path)
    firebase_admin.initialize_app(cred)
    logger.info("Firebase initialized (Firestore)")


def make_push_callback(device_id: str):
    """Create a push callback bound to a specific device_id.

    Returns an async callable with signature:
        push_readings(readings, write_history=False)

    - devices/{device_id}/current is ALWAYS written (dashboard needs fresh data)
    - history is only appended when write_history=True (controlled by caller)
    - alarms are written to devices/{device_id}/alarms/ when a NEW alarm appears

    Does NOT touch the device doc itself — that's managed by register.py.
    """
    db = firestore.client()
    device_ref = db.collection("devices").document(device_id)
    current_ref = device_ref.collection("current").document("live")
    history_ref = device_ref.collection("history")
    alarms_ref = device_ref.collection("alarms")

    # Track last alarm codes to detect transitions
    _last_alarm_codes = [set()]  # mutable container for closure

    async def push_readings(readings: dict[str, Any], write_history: bool = False) -> None:
        """Push readings to Firestore under devices/{device_id}/current/live."""
        doc = {**readings, "_source": "cmcu_reader"}

        # devices/{device_id}/current/live — overwrite with latest snapshot
        current_ref.set(doc)

        # devices/{device_id}/history/{YYYYMMDD_HHmmss} — append only when requested
        if write_history:
            ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            history_ref.document(ts).set(doc)
            logger.debug("Appended to devices/%s/history/%s", device_id, ts)

        # Alarm tracking: write to alarms/ when alarm state changes.
        # Two alarm slots: active_alarm_code (idx 170) and alarm_code_2 (idx 213).
        # active_alarm_count (idx 214) tells how many are active.
        alarm_codes = set()
        for field in ("active_alarm_code", "alarm_code_2", "centrometal_alarms"):
            code = readings.get(field, 0)
            if code and code > 0:
                alarm_codes.add(code)

        if alarm_codes != _last_alarm_codes[0]:
            now = datetime.now(timezone.utc)

            # New alarms that weren't in previous set
            new_alarms = alarm_codes - _last_alarm_codes[0]
            for code in new_alarms:
                alarm_ts = now.strftime("%Y%m%d_%H%M%S")
                alarm_doc = {
                    "code": code,
                    "timestamp": now.isoformat(),
                    "_source": "cmcu_reader",
                }
                alarms_ref.document(alarm_ts).set(alarm_doc)
                logger.warning(
                    "ALARM %d logged to devices/%s/alarms/%s",
                    code, device_id, alarm_ts,
                )

            # Alarms that cleared
            cleared_alarms = _last_alarm_codes[0] - alarm_codes
            for code in cleared_alarms:
                alarm_ts = now.strftime("%Y%m%d_%H%M%S")
                alarm_doc = {
                    "code": code,
                    "cleared": True,
                    "timestamp": now.isoformat(),
                    "_source": "cmcu_reader",
                }
                alarms_ref.document(alarm_ts).set(alarm_doc)
                logger.info(
                    "Alarm %d cleared, logged to devices/%s/alarms/%s",
                    code, device_id, alarm_ts,
                )

            _last_alarm_codes[0] = set(alarm_codes)

    return push_readings
