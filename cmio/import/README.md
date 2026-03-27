# CMIO Data Import Tools

## import_csv.py

Imports historical data exported from econet24.com into Firestore. For users migrating from the econet24 cloud platform to CM-Dash.

### Usage

```bash
cd ~/cm-dash/cmio
source venv/bin/activate
python import/import_csv.py <csv_file>
python import/import_csv.py <csv_file> --device-id pump-home
python import/import_csv.py <csv_file> --dry-run
python import/import_csv.py <csv_file> --timezone Europe/Zagreb
```

### CSV Format

The script expects CSV files exported from econet24.com. The device ID is auto-extracted from the filename (format: `deviceid_YYYYMMDD.csv`), or can be overridden with `--device-id`.

### Firestore Structure

Imported data goes to `devices/{device_id}/history/{YYYYMMDD_HHmmss}`, matching the same structure that CMIO uses for live data.

### Options

- `--device-id` — Override auto-detected device ID
- `--dry-run` — Preview without writing to Firestore
- `--timezone` — Source timezone for timestamps (default: UTC)
- `--batch-size` — Firestore batch write size (default: 500)
