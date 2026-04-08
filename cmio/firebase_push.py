"""
Firestore Push — sends CMCU readings to Cloud Firestore.

All data is namespaced under devices/{device_id}/ so multiple
heat pumps can coexist in a single Firebase project.

Structure:
- devices/{device_id}              — device doc (info, ecosystem — written by register.py)
- devices/{device_id}/current      — latest sensor readings (overwritten each flush)
- devices/{device_id}/history      — subcollection, one doc per flush (append-only)
- devices/{device_id}/alarms       — one doc per alarm occurrence (started_at/ended_at)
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
    - alarms are tracked with started_at/ended_at per alarm occurrence

    Does NOT touch the device doc itself — that's managed by register.py.
    """
    db = firestore.client()
    device_ref = db.collection("devices").document(device_id)
    current_ref = device_ref.collection("current").document("live")
    history_ref = device_ref.collection("history")
    alarms_ref = device_ref.collection("alarms")

    # Track active alarms as {code: doc_id} — maps alarm code to its Firestore doc ID.
    # Populated on startup from Firestore to prevent duplicate docs on restart.
    _active_alarms: dict[int, str] = {}

    # Startup recovery: load any currently active alarm docs from Firestore
    try:
        active_docs = alarms_ref.where("active", "==", True).get()
        for doc in active_docs:
            data = doc.to_dict()
            code = data.get("code")
            if code is not None:
                _active_alarms[code] = doc.id
                logger.info("Recovered active alarm %d (doc %s) from Firestore", code, doc.id)
    except Exception as e:
        logger.warning("Failed to recover active alarms from Firestore: %s", e)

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

        # Alarm tracking: one doc per alarm with started_at/ended_at.
        # Two alarm slots: active_alarm_code (idx 170) and alarm_code_2 (idx 213).
        current_codes = set()
        for field in ("active_alarm_code", "alarm_code_2", "centrometal_alarms"):
            code = readings.get(field, 0)
            if code and code > 0:
                current_codes.add(code)

        prev_codes = set(_active_alarms.keys())

        # New alarms — create doc with started_at
        for code in current_codes - prev_codes:
            now = datetime.now(timezone.utc)
            doc_id = now.strftime("%Y%m%d_%H%M%S")
            alarm_doc = {
                "code": code,
                "started_at": now.isoformat(),
                "active": True,
                "_source": "cmcu_reader",
            }
            alarms_ref.document(doc_id).set(alarm_doc)
            _active_alarms[code] = doc_id
            logger.warning(
                "ALARM %d started → devices/%s/alarms/%s",
                code, device_id, doc_id,
            )

        # Cleared alarms — update existing doc with ended_at
        for code in prev_codes - current_codes:
            doc_id = _active_alarms.pop(code, None)
            if doc_id:
                now = datetime.now(timezone.utc)
                alarms_ref.document(doc_id).update({
                    "ended_at": now.isoformat(),
                    "active": False,
                })
                logger.info(
                    "ALARM %d ended → devices/%s/alarms/%s",
                    code, device_id, doc_id,
                )

    return push_readings
