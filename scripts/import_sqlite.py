#!/usr/bin/env python3
"""Copy a MALSTAR SQLite database into the Postgres database in DATABASE_URL."""

import hashlib
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

PARENTS_FIRST = [
    "SchemaVersion",
    "CustomerRemarks",
    "ActivityLogs",
    "ToolkitFiles",
    "Sops",
    "SopSteps",
    "SopAttachments",
    "LeavePeople",
    "LeavePlans",
    "DashboardMeta",
    "DashboardBookings",
    "DashboardHandlerRoster",
    "DashboardReportSchedule",
    "RagChunks",
    "RagIndexState",
    "Cases",
    "CaseFiles",
    "LclImportMeta",
    "LclShipments",
    "IcbStations",
    "IcbImportMeta",
    "Unlocodes",
    "UnlocoImportMeta",
    "DeLclRecords",
    "DeLclImportMeta",
    "DeBoschRecords",
    "DeBoschImportMeta",
    "GcaBookings",
    "GcaFeedback",
    "GcaImportMeta",
    "TwPrefillShipments",
    "TwPrefillMeta",
    "FileBlobs",
]
BATCH = 1000


def import_sqlite(sqlite_path):
    url = (os.environ.get("DATABASE_URL") or "").strip()
    if not url.lower().startswith("postgres"):
        raise SystemExit("DATABASE_URL must be a Postgres URL.")
    path = Path(sqlite_path)
    if not path.is_file():
        raise SystemExit(f"SQLite file not found: {path}")

    from db import migrate

    migrate()

    import psycopg

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    snapshot_hash = digest.hexdigest()
    with psycopg.connect(url) as marker:
        with marker.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS importsnapshot (
                    id INTEGER PRIMARY KEY,
                    sha256 TEXT NOT NULL
                )
                """
            )
            cur.execute("SELECT sha256 FROM importsnapshot WHERE id = 1")
            row = cur.fetchone()
            if row and row[0] == snapshot_hash:
                print("snapshot already imported")
                return {"skipped": True}
        marker.commit()

    src = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    src.row_factory = sqlite3.Row
    present = {
        row[0]
        for row in src.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    tables = [name for name in PARENTS_FIRST if name in present]
    counts = {}
    sequence_tables = []
    try:
        with psycopg.connect(url) as dst:
            with dst.cursor() as cur:
                for table in reversed(tables):
                    cur.execute(f'DELETE FROM "{table.lower()}"')
                for table in tables:
                    cols = [row[1] for row in src.execute(f'PRAGMA table_info("{table}")')]
                    cur.execute(
                        """
                        SELECT column_name
                        FROM information_schema.columns
                        WHERE table_schema='public' AND table_name=%s
                        """,
                        (table.lower(),),
                    )
                    pg_cols = {row[0] for row in cur.fetchall()}
                    use_cols = [col for col in cols if col.lower() in pg_cols]
                    if not use_cols:
                        continue
                    rows = src.execute(f'SELECT {", ".join(use_cols)} FROM "{table}"')
                    insert = (
                        f'INSERT INTO "{table.lower()}" ({", ".join(col.lower() for col in use_cols)}) '
                        f'VALUES ({", ".join(["%s"] * len(use_cols))})'
                    )
                    copied = 0
                    batch = []
                    for row in rows:
                        batch.append(tuple(row[col] for col in use_cols))
                        if len(batch) >= BATCH:
                            cur.executemany(insert, batch)
                            copied += len(batch)
                            batch.clear()
                    if batch:
                        cur.executemany(insert, batch)
                        copied += len(batch)
                    if any(col.lower() == "id" for col in use_cols):
                        cur.execute("SELECT pg_get_serial_sequence(%s, 'id')", (table.lower(),))
                        seq = cur.fetchone()[0]
                        if seq:
                            sequence_tables.append(table.lower())
                    counts[table] = copied
                    print(f"{table}\t{copied}")
            with dst.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO importsnapshot (id, sha256) VALUES (1, %s)
                    ON CONFLICT (id) DO UPDATE SET sha256 = EXCLUDED.sha256
                    """,
                    (snapshot_hash,),
                )
            dst.commit()
    finally:
        src.close()

    # setval is not rolled back with the import transaction, so reset sequences
    # only after the copied rows and snapshot marker are committed.
    with psycopg.connect(url) as seq_conn:
        with seq_conn.cursor() as cur:
            for table in sequence_tables:
                cur.execute("SELECT pg_get_serial_sequence(%s, 'id')", (table,))
                seq = cur.fetchone()[0]
                if seq:
                    cur.execute(
                        f'SELECT setval(%s, COALESCE((SELECT MAX(id) FROM "{table}"), 1), true)',
                        (seq,),
                    )
        seq_conn.commit()
    return counts


def main():
    if len(sys.argv) != 2:
        raise SystemExit("Usage: import_sqlite.py <sqlite-file>")
    import_sqlite(sys.argv[1])


if __name__ == "__main__":
    main()
