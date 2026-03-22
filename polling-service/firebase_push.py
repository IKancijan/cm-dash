"""
Firebase Push — sends ecoMAX readings to Firebase Realtime Database.

Stores both:
- /current  — latest readings (overwritten each cycle)
- /history/{date}/{timestamp} — append-only log for charts and analysis
"""

import logging
from datetime import datetime, timezone
from typing import Any

import firebase_admin
from firebase_admin import credentials, db

logger = logging.getLogger(__name__)


def init_firebase(credentials_path: str, database_url: str) -> None:
    """Initialize Firebase Admin SDK."""
    if firebase_admin._apps:
        logger.debug("Firebase already initialized")
        return

    cred = credentials.Certificate(credentials_path)
    firebase_admin.initialize_app(cred, {"databaseURL": database_url})
    logger.info("Firebase initialized (database: %s)", database_url)


async def push_readings(readings: dict[str, Any]) -> None:
    """Push a readings dict to Firebase.

    Writes to two locations:
    - /current — always the latest snapshot (for the live dashboard)
    - /history/YYYY-MM-DD/{push_id} — historical log (for charts)
    """
    timestamp = readings.get("timestamp", datetime.now(timezone.utc).isoformat())

    # /current — overwrite with latest
    current_ref = db.reference("/current")
    current_ref.set(readings)
    logger.debug("Updated /current")

    # /history/{date}/{push_id} — append
    date_str = timestamp[:10]  # "2026-03-21"
    history_ref = db.reference(f"/history/{date_str}")
    history_ref.push(readings)
    logger.debug("Appended to /history/%s", date_str)

    logger.info("Pushed %d data points to Firebase", len(readings) - 1)
