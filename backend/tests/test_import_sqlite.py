import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "backend"))

ADMIN_URL = "postgresql://malstar:malstar@127.0.0.1:5432/postgres"
TEST_DB = "malstar_import_test"
TEST_URL = f"postgresql://malstar:malstar@127.0.0.1:5432/{TEST_DB}"
SHARED_URL = "postgresql://malstar:malstar@127.0.0.1:5432/malstar"


def _reset_pool():
    import db_engine

    pool = getattr(db_engine, "_pool", None)
    if pool is not None:
        pool.close()
        db_engine._pool = None


def _admin_connect():
    psycopg = pytest.importorskip("psycopg")
    try:
        conn = psycopg.connect(ADMIN_URL, autocommit=True)
    except Exception as error:
        pytest.skip(f"local Postgres is not available: {error}")
    return conn


@pytest.fixture
def import_db(monkeypatch):
    admin = _admin_connect()
    with admin.cursor() as cur:
        cur.execute(f'DROP DATABASE IF EXISTS "{TEST_DB}" WITH (FORCE)')
        cur.execute(f'CREATE DATABASE "{TEST_DB}"')
    admin.close()

    monkeypatch.setenv("DATABASE_URL", TEST_URL)
    monkeypatch.delenv("DATABASE_PATH", raising=False)
    _reset_pool()
    yield TEST_URL
    _reset_pool()

    admin = _admin_connect()
    with admin.cursor() as cur:
        cur.execute(f'DROP DATABASE IF EXISTS "{TEST_DB}" WITH (FORCE)')
    admin.close()


def _write_remarks_snapshot(path, rows):
    source = sqlite3.connect(path)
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
    source.executemany(
        """
        INSERT INTO CustomerRemarks
            (ID, CTRLOrgcode, Customer, CustomerLetters, Remark1, Remark2, Remark3, CreateTime, UpdateTime)
        VALUES (?, ?, ?, ?, ?, '', '', '2026-12-24 00:00:00', '2026-12-24 00:00:00')
        """,
        rows,
    )
    source.commit()
    source.close()


def test_import_sqlite_replaces_postgres_rows(tmp_path, import_db):
    psycopg = pytest.importorskip("psycopg")
    sqlite_path = tmp_path / "sample.db"
    _write_remarks_snapshot(
        sqlite_path,
        [(7, "HKG", "Imported Customer", "IMPORTEDCUSTOMER", "One")],
    )

    from import_sqlite import import_sqlite

    counts = import_sqlite(sqlite_path)
    assert counts["CustomerRemarks"] == 1

    with psycopg.connect(import_db) as conn:
        row = conn.execute(
            "SELECT ctrlorgcode, customer FROM customerremarks WHERE id = 7"
        ).fetchone()
        total = conn.execute("SELECT COUNT(*) FROM customerremarks").fetchone()[0]
    assert total == 1
    assert row == ("HKG", "Imported Customer")

    skipped = import_sqlite(sqlite_path)
    assert skipped == {"skipped": True}


def test_import_sqlite_does_not_touch_shared_database(tmp_path, import_db):
    psycopg = pytest.importorskip("psycopg")
    try:
        shared = psycopg.connect(SHARED_URL)
    except Exception as error:
        pytest.skip(f"shared local database is not available: {error}")

    before = shared.execute("SELECT COUNT(*) FROM customerremarks").fetchone()[0]

    sqlite_path = tmp_path / "sample.db"
    _write_remarks_snapshot(
        sqlite_path,
        [(7, "HKG", "Imported Customer", "IMPORTEDCUSTOMER", "One")],
    )
    from import_sqlite import import_sqlite

    import_sqlite(sqlite_path)

    after = shared.execute("SELECT COUNT(*) FROM customerremarks").fetchone()[0]
    shared.close()
    assert after == before


def test_failed_import_keeps_existing_ids_and_sequence(tmp_path, import_db):
    psycopg = pytest.importorskip("psycopg")
    from db import migrate

    migrate()
    with psycopg.connect(import_db) as conn:
        for index in range(1, 6):
            conn.execute(
                """
                INSERT INTO customerremarks
                    (ctrlorgcode, customer, customerletters, remark1, remark2, remark3, createtime, updatetime)
                VALUES ('HKG', %s, %s, 'Keep', '', '', '2026-12-24 00:00:00', '2026-12-24 00:00:00')
                """,
                (f"Existing {index}", f"EXISTING{index}"),
            )
        conn.commit()
        before_count = conn.execute("SELECT COUNT(*) FROM customerremarks").fetchone()[0]
        before_max = conn.execute("SELECT MAX(id) FROM customerremarks").fetchone()[0]
        before_seq = conn.execute(
            "SELECT last_value FROM customerremarks_id_seq"
        ).fetchone()[0]

    sqlite_path = tmp_path / "broken.db"
    _write_remarks_snapshot(
        sqlite_path,
        [(1, "HKG", "Imported Customer", "IMPORTEDCUSTOMER", "One")],
    )
    source = sqlite3.connect(sqlite_path)
    source.execute(
        """
        CREATE TABLE CaseFiles (
            ID INTEGER PRIMARY KEY,
            CaseID INTEGER NOT NULL,
            OriginalName TEXT NOT NULL,
            StoredName TEXT NOT NULL,
            Kind TEXT NOT NULL,
            Size INTEGER NOT NULL DEFAULT 0,
            UploadedAt TEXT NOT NULL
        )
        """
    )
    source.execute(
        """
        INSERT INTO CaseFiles
            (ID, CaseID, OriginalName, StoredName, Kind, Size, UploadedAt)
        VALUES (1, 999, 'missing.txt', 'missing.txt', 'note', 1, '2026-12-24 00:00:00')
        """
    )
    source.commit()
    source.close()

    from import_sqlite import import_sqlite

    with pytest.raises(Exception):
        import_sqlite(sqlite_path)

    with psycopg.connect(import_db) as conn:
        total = conn.execute("SELECT COUNT(*) FROM customerremarks").fetchone()[0]
        after_seq = conn.execute(
            "SELECT last_value FROM customerremarks_id_seq"
        ).fetchone()[0]
        conn.execute(
            """
            INSERT INTO customerremarks
                (ctrlorgcode, customer, customerletters, remark1, remark2, remark3, createtime, updatetime)
            VALUES ('HKG', 'After Failure', 'AFTERFAILURE', 'Next', '', '', '2026-12-24 00:00:00', '2026-12-24 00:00:00')
            """
        )
        next_id = conn.execute(
            "SELECT id FROM customerremarks WHERE customer = 'After Failure'"
        ).fetchone()[0]
        conn.commit()

    assert before_count == 8
    assert total == before_count
    assert after_seq == before_seq
    assert next_id == before_max + 1
