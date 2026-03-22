"""
Firestore Push — sends ecoMAX readings to Cloud Firestore.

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

    Returns an async callable suitable for the EcoMaxCollector flush callback.
    """
    db = firestore.client()
    device_ref = db.collection("devices").document(device_id)
    history_ref = device_ref.collection("history")

    async def push_readings(readings: dict[str, Any]) -> None:
        """Push readings to Firestore under devices/{device_id}."""
        timestamp = readings.get("timestamp", datetime.now(timezone.utc).isoformat())

        # devices/{device_id} — overwrite with latest snapshot
        device_ref.set(readings)
        logger.debug("Updated devices/%s", device_id)

        # devices/{device_id}/history/{auto_id} — append
        # Store timestamp as a Firestore-native datetime for querying
        history_doc = {**readings}
        history_ref.add(history_doc)
        logger.debug("Appended to devices/%s/history", device_id)

        logger.info("[%s] Pushed %d data points to Firestore", device_id, len(readings) - 1)

    return push_readings
