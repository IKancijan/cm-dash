"""
econet24 CSV Import — imports historical data exported from econet24.com into Firestore.

Users migrating from econet24.com can export their device telemetry as CSV,
then use this script to import it into the CM-Dash Firestore database.
Imported data uses the same collection structure as the live polling service.

Usage:
    python import_csv.py <csv_file>                        # device ID from filename
    python import_csv.py <csv_file> --device-id pump-home  # override device ID
    python import_csv.py <csv_file> --dry-run              # preview without writing
    python import_csv.py <csv_file> --timezone Europe/Berlin
"""

import argparse
import csv
import json
import logging
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Optional
from zoneinfo import ZoneInfo

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass  # dotenv is optional for dry-run

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("csv-import")

# ---------------------------------------------------------------------------
# Column mapping: econet24 CSV header → normalized Firestore field name.
#
# Fields that match ecomax_reader.py sensor names are mapped directly.
# HP-specific fields get an hp_ prefix to avoid future collisions.
# ---------------------------------------------------------------------------

COLUMN_MAP = {
    # Timestamp (special handling)
    "Time": "__timestamp__",

    # Temperature sensors — matching ecomax_reader.py names
    "Outdoor sensor": "outside_temp",
    "Buffer lower temp.": "lower_buffer_temp",
    "Buffer upper temp.": "upper_buffer_temp",
    "Current DHW temp.": "water_heater_temp",

    # Heat pump specific
    "Water inlet temp.": "hp_water_inlet_temp",
    "Water outlet temp.": "hp_water_outlet_temp",
    "Operating frequency": "hp_compressor_freq",
    "Heat pump 1 state": "hp1_state",
    "Heat pump 2 state": "hp2_state",
    "Heat pump 3 state": "hp3_state",
    "Heat pump 4 state": "hp4_state",
    "Heat pump 5 state": "hp5_state",

    # Circuit thermostat temperatures
    "Current thermostat temp.-circuit 1": "thermostat_temp_circuit1",
    "Current thermostat temp.-circuit 2": "thermostat_temp_circuit2",
    "Current thermostat temp.-circuit 3": "thermostat_temp_circuit3",
    "Current thermostat temp.-circuit 4": "thermostat_temp_circuit4",
    "Current thermostat temp.-circuit 5": "thermostat_temp_circuit5",
    "Current thermostat temp.-circuit 6": "thermostat_temp_circuit6",
    "Current thermostat temp.-circuit 7": "thermostat_temp_circuit7",

    # Circuit flow temperatures
    "Circuit 1- temperature": "circuit1_flow_temp",
    "Circuit 2- temperature": "circuit2_flow_temp",
    "Circuit 3- temperature": "circuit3_flow_temp",
    "Circuit 4- temperature": "circuit4_flow_temp",
    "Circuit 5- temperature": "circuit5_flow_temp",
    "Circuit 6- temperature": "circuit6_flow_temp",
    "Circuit 7- temperature": "circuit7_flow_temp",
}


def slugify_column(col_name: str) -> str:
    """Convert an unknown CSV column header to a snake_case field name."""
    s = col_name.lower()
    s = re.sub(r"[^a-z0-9]+", "_", s)
    s = s.strip("_")
    return s


def map_column(col_name: str) -> Optional[str]:
    """Map a CSV column header to a Firestore field name.

    Returns None for the timestamp column (handled separately).
    """
    mapped = COLUMN_MAP.get(col_name)
    if mapped == "__timestamp__":
        return None  # handled separately
    if mapped:
        return mapped
    return slugify_column(col_name)


def convert_value(raw: str) -> Any:
    """Convert a raw CSV string value to the appropriate Python type.

    - Empty strings → None (caller should skip)
    - Whole numbers → int (e.g., state=2, freq=41)
    - Decimals → float (e.g., temp=22.5)
    - Anything else → original string
    """
    raw = raw.strip()
    if not raw:
        return None
    try:
        f = float(raw)
        if f == int(f) and "." not in raw:
            return int(f)
        return f
    except ValueError:
        return raw


def parse_timestamp(time_str: str, local_tz: ZoneInfo) -> Optional[datetime]:
    """Parse a CSV timestamp string and convert to UTC."""
    time_str = time_str.strip()
    if not time_str:
        return None
    try:
        naive = datetime.strptime(time_str, "%Y-%m-%d %H:%M:%S")
        local_dt = naive.replace(tzinfo=local_tz)
        return local_dt.astimezone(ZoneInfo("UTC"))
    except ValueError:
        return None


def extract_device_id(csv_path: str) -> str:
    """Extract device ID from econet24 CSV filename.

    Filename pattern: {device_serial}_{export_start}_{export_end}.csv
    """
    stem = Path(csv_path).stem
    parts = stem.split("_")
    if parts:
        return parts[0]
    return stem


def parse_csv(csv_path: str, timezone_str: str) -> tuple[list[tuple[str, dict]], list[str]]:
    """Parse an econet24 CSV file into a list of (doc_id, doc_data) tuples.

    Returns:
        (documents, field_names) where documents is a list of (doc_id, dict) tuples
        and field_names is the union of all field names seen.
    """
    local_tz = ZoneInfo(timezone_str)
    documents = []
    all_fields = set()
    skipped = 0

    with open(csv_path, "r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f, delimiter=";")

        if "Time" not in (reader.fieldnames or []):
            logger.error("CSV has no 'Time' column. Found columns: %s", reader.fieldnames)
            sys.exit(1)

        for row_num, row in enumerate(reader, start=2):
            ts = parse_timestamp(row.get("Time", ""), local_tz)
            if ts is None:
                logger.warning("Row %d: unparseable timestamp '%s', skipping", row_num, row.get("Time", ""))
                skipped += 1
                continue

            doc = {
                "timestamp": ts.isoformat(),
                "_source": "csv_import",
            }

            for col_name, raw_value in row.items():
                if col_name == "Time":
                    continue
                field = map_column(col_name)
                if field is None:
                    continue
                value = convert_value(raw_value)
                if value is not None:
                    doc[field] = value
                    all_fields.add(field)

            # Only add if we have at least one data field beyond timestamp + _source
            if len(doc) > 2:
                doc_id = ts.strftime("%Y%m%d_%H%M%S")
                documents.append((doc_id, doc))

    if skipped:
        logger.warning("Skipped %d rows with invalid timestamps", skipped)

    return documents, sorted(all_fields)


def dry_run_report(
    csv_path: str,
    device_id: str,
    documents: list[tuple[str, dict]],
    field_names: list[str],
    timezone_str: str,
):
    """Print a summary of what would be imported."""
    print("=" * 60)
    print("  DRY RUN — no data will be written")
    print("=" * 60)
    print(f"  CSV file:    {csv_path}")
    print(f"  Device ID:   {device_id}")
    print(f"  Timezone:    {timezone_str}")
    print(f"  Rows parsed: {len(documents)}")
    print(f"  Fields:      {len(field_names)}")

    if documents:
        first_ts = documents[0][1]["timestamp"]
        last_ts = documents[-1][1]["timestamp"]
        print(f"  Date range:  {first_ts} → {last_ts}")

    print(f"\n  Firestore path: devices/{device_id}/history/")
    print(f"  Document IDs:   YYYYMMDD_HHMMSS (deterministic, safe to re-run)")

    print("\n--- Field names ---")
    for f in field_names:
        source = "ecomax_reader" if f in {
            "outside_temp", "lower_buffer_temp", "upper_buffer_temp",
            "water_heater_temp", "heating_temp", "return_temp",
        } else "hp_specific"
        print(f"  {f:<35} ({source})")

    if documents:
        print("\n--- Sample document (first row) ---")
        print(json.dumps(documents[0][1], indent=2))

    print()


def import_to_firestore(
    device_id: str,
    documents: list[tuple[str, dict]],
    batch_size: int,
):
    """Write documents to Firestore using batched writes."""
    from firebase_admin import firestore

    db = firestore.client()
    history_ref = db.collection("devices").document(device_id).collection("history")

    batch = db.batch()
    committed = 0

    for i, (doc_id, doc_data) in enumerate(documents, start=1):
        doc_ref = history_ref.document(doc_id)
        batch.set(doc_ref, doc_data)

        if i % batch_size == 0:
            batch.commit()
            committed += batch_size
            logger.info("  Committed %d / %d documents...", committed, len(documents))
            batch = db.batch()

    # Commit remaining
    remainder = len(documents) % batch_size
    if remainder:
        batch.commit()
        committed += remainder

    # Write the latest snapshot as the device document (for real-time dashboard)
    if documents:
        latest_data = documents[-1][1]
        device_ref = db.collection("devices").document(device_id)
        device_ref.set(latest_data)
        logger.info("Updated devices/%s with latest snapshot", device_id)

    logger.info("Import complete: %d documents → devices/%s/history/", committed, device_id)


def main():
    parser = argparse.ArgumentParser(
        description="Import econet24 CSV export into CM-Dash Firestore",
        epilog="CSV files are semicolon-delimited exports from econet24.com",
    )
    parser.add_argument(
        "csv_file",
        help="Path to the econet24 CSV export file",
    )
    parser.add_argument(
        "--device-id",
        help="Device ID for Firestore (default: extracted from filename)",
    )
    parser.add_argument(
        "--timezone",
        default="Europe/Zagreb",
        help="IANA timezone for CSV timestamps (default: Europe/Zagreb)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Parse and preview without writing to Firestore",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=400,
        help="Documents per Firestore batch commit (default: 400)",
    )
    args = parser.parse_args()

    # Validate CSV file exists
    if not os.path.isfile(args.csv_file):
        logger.error("File not found: %s", args.csv_file)
        sys.exit(1)

    # Determine device ID
    device_id = args.device_id or extract_device_id(args.csv_file)
    if not device_id:
        logger.error("Could not determine device ID. Use --device-id to specify.")
        sys.exit(1)

    # Parse CSV
    logger.info("Parsing %s ...", args.csv_file)
    documents, field_names = parse_csv(args.csv_file, args.timezone)

    if not documents:
        logger.error("No valid rows found in CSV.")
        sys.exit(1)

    logger.info("Parsed %d rows with %d fields", len(documents), len(field_names))

    if args.dry_run:
        dry_run_report(args.csv_file, device_id, documents, field_names, args.timezone)
        return

    # Initialize Firebase and import
    from firebase_push import init_firebase

    creds_path = os.getenv("FIREBASE_CREDENTIALS_PATH", "")
    if not creds_path:
        logger.error("FIREBASE_CREDENTIALS_PATH not set in .env")
        sys.exit(1)

    init_firebase(creds_path)
    logger.info("Importing %d documents to devices/%s/history/ ...", len(documents), device_id)
    import_to_firestore(device_id, documents, args.batch_size)


if __name__ == "__main__":
    main()
