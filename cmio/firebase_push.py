"""
Firestore Push — sends CMCU readings to Cloud Firestore.

All data is namespaced under devices/{device_id}/ so multiple
heat pumps can coexist in a single Firebase project.

Collections:
- devices/{device_id}          — device doc with latest readings (overwritten)
- devices/{device_id}/history  — subcollection, one doc per flush (append-only)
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

    - /current doc is ALWAYS written (dashboard needs fresh data)
    - /history is only appended when write_history=True (controlled by caller)
    """
    db = firestore.client()
    device_ref = db.collection("devices").document(device_id)
    history_ref = device_ref.collection("history")

    async def push_readings(readings: dict[str, Any], write_history: bool = False) -> None:
        """Push readings to Firestore under devices/{device_id}."""
        doc = {**readings, "_source": "cmcu_reader"}

        # devices/{device_id} — always overwrite with latest snapshot
        device_ref.set(doc)

        # devices/{device_id}/history/{auto_id} — append only when requested
        if write_history:
            history_ref.add(doc)
            logger.debug("Appended to devices/%s/history", device_id)

    return push_readings
