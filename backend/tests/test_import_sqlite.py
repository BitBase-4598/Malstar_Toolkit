import os
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "backend"))


def _postgres_url():
    return "postgresql://malstar:malstar@127.0.0.1:5432/malstar"


def test_import_sqlite_replaces_postgres_rows(tmp_path, monkeypatch):
    psycopg = pytest.importorskip("psycopg")
    try:
        psycopg.connect(_postgres_url()).close()
    except Exception as error:
        pytest.skip(f"local Postgres is not available: {error}")

    sqlite_path = tmp_path / "sample.db"
    source = sqlite3.connect(sqlite_path)
    source.execute(
        """
        CREATE TABLE CustomerRemarks (
            ID INTEGER PRIMARY KEY,
            CTRLOrgcode TEXT NOT NULL,
            Customer TEXT NOT NULL,
            CustomerLetters TEXT NOT NULL DEFAULT '',
            Remark1 TEXT NOT NULL DEFAULT '',
            Remark2 TEXT NOT NULL DEFAULT '',
            Remark3 TEXT NOT NULL DEFAULT '',
            CreateTime TEXT,
            UpdateTime TEXT
        )
        """
    )
    source.execute(
        """
        INSERT INTO CustomerRemarks
            (ID, CTRLOrgcode, Customer, CustomerLetters, Remark1, Remark2, Remark3, CreateTime, UpdateTime)
        VALUES (7, 'HKG', 'Imported Customer', 'IMPORTEDCUSTOMER', 'One', '', '', '2026-12-24 00:00:00', '2026-12-24 00:00:00')
        """
    )
    source.commit()
    source.close()

    monkeypatch.setenv("DATABASE_URL", _postgres_url())
    monkeypatch.delenv("DATABASE_PATH", raising=False)

    from import_sqlite import import_sqlite

    counts = import_sqlite(sqlite_path)
    assert counts["CustomerRemarks"] == 1

    with psycopg.connect(_postgres_url()) as conn:
        row = conn.execute(
            "SELECT ctrlorgcode, customer FROM customerremarks WHERE id = 7"
        ).fetchone()
        total = conn.execute("SELECT COUNT(*) FROM customerremarks").fetchone()[0]
    assert total == 1
    assert row == ("HKG", "Imported Customer")
