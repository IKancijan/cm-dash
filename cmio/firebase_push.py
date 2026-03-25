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

    Does NOT touch the device doc itself — that's managed by register.py.
    """
    db = firestore.client()
    device_ref = db.collection("devices").document(device_id)
    current_ref = device_ref.collection("current").document("live")
    history_ref = device_ref.collection("history")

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

    return push_readings
