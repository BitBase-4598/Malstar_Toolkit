import os
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.mkdtemp())
os.environ["MALSTAR_SKIP_DOTENV"] = "1"
os.environ.pop("DATABASE_URL", None)
os.environ["DATABASE_PATH"] = str(TMP / "malstar_test.db")
os.environ["UPLOAD_DIR"] = str(TMP / "uploads")
os.environ["LOG_PATH"] = str(TMP / "test.log")
os.environ["GCA_XLSX_PATH"] = str(TMP / "missing-gca.xlsx")
os.environ["LCL_XLSX_PATH"] = str(TMP / "missing-lcl.xlsx")
os.environ["UNLOCODE_CSV_PATH"] = str(TMP / "missing-unlocode.csv")
os.environ["DE_LCL_XLSX_PATH"] = str(TMP / "missing-delcl.xlsx")
os.environ["BOSCH_DE_XLSX_PATH"] = str(TMP / "missing-bosch-de.xlsx")
sys.path.insert(0, str(ROOT))

from flask import Flask
from werkzeug.exceptions import NotFound

from db import fts_ready, get_connection, migrate
from db_engine import table_exists
from config import SCHEMA_VERSION


from services.dashboard_analytics import (
    average_process_times,
    average_turn_times,
    build_dashboard_payload,
    format_minutes,
    is_gsc_mailbox,
    is_valid_time_usage,
    is_valid_turn_time,
    mean_minutes,
    minutes_between,
    parse_dashboard_record,
    save_handler_roster,
)
from services.ops_pdf import build_ops_pdf
from services.files_store import sanitize_preview_html, stored_path
from util import letters_only


def test_letters_only():
    assert letters_only("Maersk-Line 123") == "maerskline"
    assert letters_only("") == ""


def test_format_minutes():
    assert format_minutes(None) == ""
    assert format_minutes(17) == "17 min"
    assert format_minutes(120) == "2h"
    assert format_minutes(235) == "3h 55m"


def test_mean_minutes():
    assert mean_minutes([]) is None
    assert mean_minutes([10, 20, 30]) == (20.0, 3)
    assert mean_minutes([1.7, 2.3]) == (2.0, 2)


def _usage_item(process_minutes, status="Shipment Converted", handling="2026-08-21 08:10:00", converted="2026-08-21 08:40:00"):
    return {
        "emailStatus": status,
        "emailReceived": "2026-08-21 08:00:00",
        "handlingTime": handling,
        "bookingConvertedTime": converted,
        "handleWaitMinutes": 10,
        "processMinutes": process_minutes,
    }


def _turn_item(wait_minutes, process_minutes, status="Shipment Converted"):
    return {
        "emailStatus": status,
        "emailReceived": "2026-08-21 08:00:00",
        "handlingTime": "2026-08-21 08:10:00",
        "bookingConvertedTime": "2026-08-21 09:00:00",
        "handleWaitMinutes": wait_minutes,
        "processMinutes": process_minutes,
    }


def test_is_valid_time_usage():
    assert is_valid_time_usage(_usage_item(30))
    assert is_valid_time_usage(_usage_item(1.7))
    assert is_valid_time_usage(_usage_item(1440))
    assert not is_valid_time_usage(_usage_item(1.6))
    assert not is_valid_time_usage(_usage_item(1441))
    assert not is_valid_time_usage(_usage_item(30, status="Processing"))
    assert not is_valid_time_usage(_usage_item(30, converted=""))
    # Usage does not require I >= E.
    assert is_valid_time_usage({
        "emailStatus": "Shipment Converted",
        "emailReceived": "2026-08-21 09:00:00",
        "handlingTime": "2026-08-21 08:10:00",
        "bookingConvertedTime": "2026-08-21 08:40:00",
        "handleWaitMinutes": -50,
        "processMinutes": 30,
    })


def test_is_valid_turn_time():
    assert is_valid_turn_time(_turn_item(10, 50))
    assert is_valid_turn_time(_turn_item(0, 3))
    assert is_valid_turn_time(_turn_item(2880, 1440))
    assert not is_valid_turn_time(_turn_item(-1, 50))
    assert not is_valid_turn_time(_turn_item(2881, 50))
    assert not is_valid_turn_time(_turn_item(10, 2))
    assert not is_valid_turn_time(_turn_item(10, 1441))
    assert not is_valid_turn_time(_turn_item(10, 50, status="Processing"))


def test_average_process_times():
    items = [
        _usage_item(10),
        _usage_item(500),
        _usage_item(-12),
        _usage_item(2000),
        _usage_item(None),
        _usage_item(20, status="Processing"),
    ]
    assert average_process_times(items) == (255.0, 2)
    assert average_process_times([_usage_item(1)]) is None
    assert average_process_times([_usage_item(1441)]) is None


def test_average_turn_times():
    items = [
        _turn_item(10, 50),
        _turn_item(20, 3),
        _turn_item(30, 2),
        _turn_item(40, 50, status="Processing"),
    ]
    assert average_turn_times(items) == (15.0, 2)


def test_parse_dashboard_record():
    record, error = parse_dashboard_record({
        "orderNumber": "OD1",
        "date": "2026-08-21",
        "emailReceived": "2026-08-21 08:00:00",
        "handlingTime": "2026-08-21 08:10:00",
        "bookingConvertedTime": "2026-08-21 08:40:00",
    })
    assert error is None
    assert record["reportDate"] == "2026-08-21"
    assert record["processMinutes"] == 30
    assert minutes_between(
        __import__("datetime").datetime(2026, 8, 21, 8, 0, 0),
        __import__("datetime").datetime(2026, 8, 21, 8, 10, 0),
    ) == 10


def test_dashboard_mailbox_filter():
    migrate()
    with get_connection() as conn:
        conn.execute("DELETE FROM DashboardBookings")
        try:
            _assert_dashboard_mailbox_filter(conn)
        finally:
            conn.execute("DELETE FROM DashboardBookings")


def _assert_dashboard_mailbox_filter(conn):
    conn.executemany(
        """
        INSERT INTO DashboardBookings (
            OrderNumber, ShipmentNumber, MessageId, ReportDate, EmailReceived,
            EmailStatus, HandledBy, HandlingTime, BookingConvertedTime,
            Subject, Mailbox, HandleWaitMinutes, ProcessMinutes
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            ("A1", "", "", "2026-09-21", "", "Converted", "ann", "", "", "", "ops@example.com", None, 10),
            ("B1", "", "", "2026-09-22", "", "Processing", "bob", "", "", "", "desk@example.com", None, 20),
            ("C1", "", "", "2026-09-22", "", "Converted", "cara", "", "", "", "", None, 15),
        ],
    )
    payload = build_dashboard_payload(conn, "2026-09-21", "2026-09-29", "ops@example.com")
    assert payload["meta"]["mailboxes"] == ["desk@example.com", "ops@example.com"]
    assert payload["meta"]["hasBlankMailbox"] is True
    assert payload["meta"]["filteredCount"] == 1
    assert [row["orderNumber"] for row in payload["rows"]] == ["A1"]
    assert payload["kpis"]["total"] == 1
    blank = build_dashboard_payload(conn, "2026-09-21", "2026-09-29", "(blank)")
    assert [row["orderNumber"] for row in blank["rows"]] == ["C1"]
    both = build_dashboard_payload(
        conn, "2026-09-21", "2026-09-29", ["ops@example.com", "desk@example.com"]
    )
    assert [row["orderNumber"] for row in both["rows"]] == ["A1", "B1"]


def test_gsc_mailbox_spelling_and_split():
    assert is_gsc_mailbox("cuslcleur.szh@lns.maersk.com")
    assert not is_gsc_mailbox("CUSLCLLEUR.SZH@LnS.maersk.com")
    assert not is_gsc_mailbox("CN.South.MOF@lns.maersk.com")
    migrate()
    with get_connection() as conn:
        conn.execute("DELETE FROM DashboardBookings")
        conn.executemany(
            """
            INSERT INTO DashboardBookings (
                OrderNumber, ShipmentNumber, MessageId, ReportDate, EmailReceived,
                EmailStatus, HandledBy, HandlingTime, BookingConvertedTime,
                Subject, Mailbox, HandleWaitMinutes, ProcessMinutes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                ("G1", "S1", "M1", "2026-11-03", "2026-11-03 08:00:00", "AI-Booking: Converted",
                 "ann", "2026-11-03 08:10:00", "2026-11-03 08:20:00", "", "CUSLCLEUR.SZH@LnS.maersk.com", 10, 10),
                ("A1", "S2", "M2", "2026-11-03", "2026-11-03 08:00:00", "AI-Booking: Converted",
                 "bob", "2026-11-03 09:00:00", "2026-11-03 10:00:00", "", "CN.South.MOF@lns.maersk.com", 60, 60),
            ],
        )
        payload = build_dashboard_payload(conn, "2026-11-03", "2026-11-03")
        assert payload["compare"]["gsc"]["total"] == 1
        assert payload["compare"]["gsc"]["avgProcessLabel"] == "10.0 min"
        assert payload["compare"]["area"]["total"] == 1
        assert payload["compare"]["area"]["avgWaitCount"] == 1
        sections = [item["section"] for item in payload["conclusions"]]
        assert sections[:2] == ["Overview", "By handler"]
        assert payload["conclusions"][0]["period"] == "2026-11-03"
        assert "GSC" in payload["conclusions"][0]["keywords"]
        conn.execute("DELETE FROM DashboardBookings")


def test_handler_roster_drops_people_outside_the_list():
    migrate()
    with get_connection() as conn:
        conn.execute("DELETE FROM DashboardBookings")
        conn.execute("DELETE FROM DashboardHandlerRoster")
        conn.executemany(
            """
            INSERT INTO DashboardBookings (
                OrderNumber, ReportDate, EmailStatus, HandledBy, HandleWaitMinutes, ProcessMinutes
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            [
                ("H1", "2026-11-03", "AI-Booking: Converted", "qing.huang@lns.maersk.com", 10, 10),
                ("H2", "2026-11-03", "AI-Booking: Converted", "someone.else@lns.maersk.com", 10, 10),
            ],
        )
        payload = build_dashboard_payload(conn, "2026-11-03", "2026-11-03")
        labels = [item["label"] for item in payload["series"]["byHandler"]]
        assert labels == ["qing.huang"]
        assert "qing.huang" in payload["meta"]["handlerRoster"]
        save_handler_roster(conn, "someone.else\nqing.huang")
        custom = build_dashboard_payload(conn, "2026-11-03", "2026-11-03")
        assert [item["label"] for item in custom["series"]["byHandler"]] == [
            "qing.huang",
            "someone.else",
        ]
        conn.execute("DELETE FROM DashboardBookings")
        conn.execute("DELETE FROM DashboardHandlerRoster")


_BOOKING_INSERT = """
    INSERT INTO DashboardBookings (
        OrderNumber, ShipmentNumber, MessageId, ReportDate, EmailReceived,
        EmailStatus, HandledBy, HandlingTime, BookingConvertedTime,
        Subject, Mailbox, HandleWaitMinutes, ProcessMinutes
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""
_GSC = "CUSLCL.SZH@LnS.maersk.com"
_AREA = "CN.South.MOF@lns.maersk.com"


def _booking(order, mid, mailbox, process, status="AI-Booking: Converted",
             handler="qing.huang@lns.maersk.com", shipment="S", received_hour=8):
    received = f"2026-11-04 {received_hour:02d}:00:00"
    handled = f"2026-11-04 {received_hour:02d}:10:00"
    converted_hour, converted_min = divmod(received_hour * 60 + 10 + process, 60)
    converted = f"2026-11-04 {converted_hour:02d}:{converted_min:02d}:00"
    return (order, shipment, mid, "2026-11-04", received, status, handler,
            handled, converted, "", mailbox, 10, process)


def _payload_for(rows):
    migrate()
    with get_connection() as conn:
        conn.execute("DELETE FROM DashboardBookings")
        conn.execute("DELETE FROM DashboardHandlerRoster")
        conn.executemany(_BOOKING_INSERT, rows)
        try:
            return build_dashboard_payload(conn, "2026-11-04", "2026-11-04")
        finally:
            conn.execute("DELETE FROM DashboardBookings")


def _lead(payload, kind):
    return next(item["lead"] for item in payload["conclusions"] if item["kind"] == kind)


def test_converted_status_rejects_negations():
    from services.dashboard_analytics import is_converted_status

    for good in ("Converted", "Shipment Converted", "AI-Booking: Converted"):
        assert is_converted_status(good), good
    for bad in ("Not converted", "Non-converted", "Unconverted", "AI-Booking: Not Converted", "Processing", ""):
        assert not is_converted_status(bad), bad


def test_overview_lead_follows_the_numbers():
    gsc_wins = _payload_for([
        _booking("G1", "M1", _GSC, 10),
        _booking("A1", "M2", _AREA, 40),
        _booking("A2", "M3", _AREA, 40, status="Processing"),
    ])
    assert _lead(gsc_wins, "overview") == (
        "GSC converted a larger share of bookings (100.0% vs 50.0%) and processed them faster (10.0 vs 40.0 min)."
    )
    area_wins = _payload_for([
        _booking("G1", "M1", _GSC, 40),
        _booking("G2", "M2", _GSC, 40, status="Processing"),
        _booking("A1", "M3", _AREA, 10),
    ])
    lead = _lead(area_wins, "overview")
    assert lead.startswith("Area converted a larger share")
    assert "GSC converted a larger" not in lead
    split = _payload_for([
        _booking("G1", "M1", _GSC, 10),
        _booking("G2", "M2", _GSC, 10, status="Processing"),
        _booking("A1", "M3", _AREA, 40),
    ])
    assert _lead(split, "overview") == (
        "Area converted a larger share of bookings (100.0% vs 50.0%), but GSC processed faster (10.0 vs 40.0 min)."
    )
    only_gsc = _payload_for([_booking("G1", "M1", _GSC, 10)])
    assert _lead(only_gsc, "overview") == "Only GSC mailboxes received bookings in this period."


def test_volume_and_flagged_leads_follow_the_numbers():
    payload = _payload_for([
        _booking("A1", "M1", _AREA, 10, received_hour=14),
        _booking("A2", "M2", _AREA, 10, received_hour=15),
        _booking("A3", "M3", _AREA, 10, received_hour=9, shipment=""),
    ])
    assert _lead(payload, "by-hour") == "67% of mail arrives after noon."
    flagged = _lead(payload, "flagged")
    assert "Missing shipment" in flagged or "Highest process-time" in flagged


def test_flagged_count_is_not_capped():
    rows = [_booking(f"O{i}", f"M{i}", _AREA, 10, shipment="") for i in range(55)]
    payload = _payload_for(rows)
    assert len(payload["flagged"]) == 55
    flagged_note = next(item for item in payload["conclusions"] if item["kind"] == "flagged")
    assert flagged_note["text"].startswith("55 flagged")


def test_repeated_rows_count_once_but_stay_visible():
    payload = _payload_for([
        _booking("O1", "M1", _GSC, 10),
        _booking("O1", "M1", _GSC, 10),          # exact repeat of the same booking
        _booking("O2", "M1", _GSC, 20),          # same email, different order: real booking
        _booking("O3", "", _AREA, 30),           # no message id: always kept
        _booking("O4", "", _AREA, 30),
    ])
    assert payload["kpis"]["total"] == 4
    assert payload["kpis"]["repeatRows"] == 1
    assert payload["compare"]["gsc"]["total"] == 2
    assert payload["meta"]["filteredCount"] == 5
    assert len(payload["rows"]) == 5
    assert sum(row["isRepeat"] for row in payload["rows"]) == 1
    reasons = {reason for row in payload["flagged"] for reason in row["reasons"]}
    assert "Duplicate message id" in reasons


def test_handler_variants_merge_into_one_bar():
    payload = _payload_for([
        _booking("O1", "M1", _GSC, 10, handler="Qing.Huang@lns.maersk.com"),
        _booking("O2", "M2", _GSC, 30, handler="qing.huang@maersk.com"),
        _booking("O3", "M3", _GSC, 20, handler="nathan.li@lns.maersk.com"),
    ])
    assert payload["series"]["byHandler"] == [
        {"label": "qing.huang", "count": 2},
        {"label": "nathan.li", "count": 1},
    ]
    process = {item["label"]: item["minutes"] for item in payload["series"]["processByHandler"]}
    assert process == {"qing.huang": 20.0, "nathan.li": 20.0}


def test_ops_pdf_contains_gsc_and_area():
    migrate()
    with get_connection() as conn:
        payload = build_dashboard_payload(conn, "2026-11-03", "2026-11-03")
    pdf = build_ops_pdf(payload)
    assert pdf.startswith(b"%PDF-1.4")
    assert b"GSC" in pdf
    assert b"Area" in pdf


def test_migrate_schema_version_once():
    migrate()
    with get_connection() as conn:
        version = conn.execute("SELECT Version FROM SchemaVersion WHERE ID=1").fetchone()[0]
        count = conn.execute("SELECT COUNT(*) FROM CustomerRemarks").fetchone()[0]
        assert version == SCHEMA_VERSION
        columns = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(Cases)").fetchall()
        }
        assert "BookingOrderId" in columns
        assert "ShipmentNumber" in columns
    assert count == 3
    migrate()
    with get_connection() as conn:
        count_again = conn.execute("SELECT COUNT(*) FROM CustomerRemarks").fetchone()[0]
    assert count_again == 3


def test_migrate_existing_schema_8_adds_lcl_shipment_id():
    migrate()
    with get_connection() as conn:
        conn.execute("UPDATE SchemaVersion SET Version=8 WHERE ID=1")
        conn.commit()
    migrate()
    with get_connection() as conn:
        version = conn.execute("SELECT Version FROM SchemaVersion WHERE ID=1").fetchone()[0]
        assert version == SCHEMA_VERSION
        index = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='index' AND name='idx_lcl_shipment_id'"
        ).fetchone()
        assert index is not None


def test_stored_path_rejects_traversal():
    migrate()
    flask_app = Flask(__name__)
    with flask_app.app_context():
        try:
            stored_path("../secret.txt")
            raised = False
        except NotFound:
            raised = True
    assert raised


def test_sanitize_preview_html_strips_xss():
    cleaned = sanitize_preview_html(
        '<p>Safe</p><img src=x onerror="alert(1)">'
        '<a href="javascript:alert(1)">x</a>'
        '<script>alert(1)</script><p onclick="evil()">Ok</p>'
    )
    lowered = cleaned.casefold()
    assert "safe" in lowered
    assert "ok" in lowered
    assert "onerror" not in lowered
    assert "onclick" not in lowered
    assert "javascript:" not in lowered
    assert "<script" not in lowered
    assert "<img" not in lowered


def test_api_health_leave_dashboard():
    from app import app

    client = app.test_client()
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.get_json()["success"] is True
    people = client.get("/api/leave-people")
    assert people.status_code == 200
    leave = client.get("/api/leave-plans?year=2026&month=8")
    assert leave.status_code == 200
    dashboard = client.get("/api/dashboard")
    assert dashboard.status_code == 200
    assert "kpis" in dashboard.get_json()["data"]
    lcl_filters = client.get("/api/lcl/filters")
    assert lcl_filters.status_code == 200
    assert "years" in lcl_filters.get_json()["data"]
    lcl_dash = client.get("/api/lcl/dashboard")
    assert lcl_dash.status_code == 200
    lcl_data = lcl_dash.get_json()["data"]
    assert "summary" in lcl_data
    assert "map" in lcl_data
    icb = client.get("/api/icb")
    assert icb.status_code == 200
    unloco = client.get("/api/unlocode")
    assert unloco.status_code == 200
    delcl = client.get("/api/de-lcl")
    assert delcl.status_code == 200
    debosch = client.get("/api/de-bosch")
    assert debosch.status_code == 200
    gca = client.get("/api/gca/summary")
    assert gca.status_code == 200
    assert "kpis" in gca.get_json()["data"]


def test_audit_writes_sqlite_and_json():
    migrate()
    from config import LOG_PATH
    from logging_util import audit

    audit("record.create", summary="CQN / Demo Customer A", resource_id="1")
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM ActivityLogs ORDER BY ID DESC LIMIT 1").fetchone()
    assert row["ActionCode"] == "record.create"
    assert row["Outcome"] == "success"
    assert row["Module"] == "records"
    assert "T" in row["Timestamp"] and row["Timestamp"].endswith("Z")
    lines = Path(LOG_PATH).read_text(encoding="utf-8").strip().splitlines()
    payload = json.loads(lines[-1])
    assert payload["event"] == "record.create"
    assert payload["outcome"] == "success"
    assert payload["level"] == "INFO"


def test_activity_log_failure_filter():
    migrate()
    from logging_util import audit
    from app import app

    audit("record.create", "failure", summary="duplicate key")
    audit("record.create", summary="ok row")
    client = app.test_client()
    data = client.get("/api/activity-logs?outcome=failure").get_json()["data"]
    assert data
    assert all(item["outcome"] in ("failure", "exception") for item in data)
    assert any(item["detail"] == "duplicate key" for item in data)


def test_activity_log_action_filter_returns_200():
    migrate()
    from logging_util import audit
    from app import app

    audit("record.create", summary="CQN / Demo Customer A", resource_id="1")
    client = app.test_client()
    response = client.get("/api/activity-logs?action=record")
    assert response.status_code == 200
    body = response.get_json()
    assert body["success"] is True
    assert any("record" in str(item.get("action") or "").lower() or "record" in str(item.get("actionCode") or "").lower() for item in body["data"])


def test_get_list_does_not_audit():
    migrate()
    from app import app

    with get_connection() as conn:
        before = conn.execute("SELECT COUNT(*) FROM ActivityLogs").fetchone()[0]
    client = app.test_client()
    response = client.get("/api/customer-remarks")
    assert response.status_code == 200
    with get_connection() as conn:
        after = conn.execute("SELECT COUNT(*) FROM ActivityLogs").fetchone()[0]
    assert after == before


def test_remarks_search_matches_orgcode():
    migrate()
    from app import app

    client = app.test_client()
    by_code = client.get("/api/customer-remarks?q=CQN").get_json()
    assert by_code["pagination"]["total"] >= 1
    assert all(row["ctrlOrgcode"] == "CQN" for row in by_code["data"])
    by_name = client.get("/api/customer-remarks?q=Demo").get_json()
    assert by_name["pagination"]["total"] >= 1
    assert any("demo" in row["customer"].casefold() for row in by_name["data"])


def test_unhandled_api_exception_is_audited():
    migrate()
    from app import create_app

    test_app = create_app()

    def boom():
        raise RuntimeError("boom-test")

    test_app.add_url_rule("/api/__test-boom", endpoint="test_boom_exc", view_func=boom)
    client = test_app.test_client()
    response = client.get("/api/__test-boom")
    assert response.status_code == 500
    body = response.get_json()
    assert body["success"] is False
    assert response.headers.get("X-Request-ID")
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM ActivityLogs WHERE ActionCode='server.exception' ORDER BY ID DESC LIMIT 1"
        ).fetchone()
    assert row is not None
    assert row["Outcome"] == "exception"
    assert "boom-test" in row["Summary"]


def test_cases_crud_and_status():
    migrate()
    from app import app

    client = app.test_client()
    missing = client.post("/api/cases", json={"name": "Only name"})
    assert missing.status_code == 400
    assert "Booking order ID or shipment number" in missing.get_json()["message"]
    neither = client.post("/api/cases", json={
        "category": "Human Error",
        "description": "No identifier",
    })
    assert neither.status_code == 400
    blank = client.post("/api/cases", json={"bookingOrderId": "   ", "shipmentNumber": " "})
    assert blank.status_code == 400
    booking_only = client.post("/api/cases", json={
        "bookingOrderId": "BK-1001",
        "description": "Booking only",
    })
    assert booking_only.status_code == 201
    booking_body = booking_only.get_json()["data"]
    assert booking_body["bookingOrderId"] == "BK-1001"
    assert booking_body["shipmentNumber"] == ""
    assert booking_body["category"] == ""
    shipment_only = client.post("/api/cases", json={"shipmentNumber": "SHP-2002"})
    assert shipment_only.status_code == 201
    shipment_body = shipment_only.get_json()["data"]
    assert shipment_body["shipmentNumber"] == "SHP-2002"
    assert shipment_body["bookingOrderId"] == ""
    assert shipment_body["description"] == ""
    by_booking = client.get("/api/cases?q=BK-1001").get_json()["data"]
    assert any(item["id"] == booking_body["id"] for item in by_booking)
    by_shipment = client.get("/api/cases?q=SHP-2002").get_json()["data"]
    assert any(item["id"] == shipment_body["id"] for item in by_shipment)
    by_note = client.get("/api/cases?q=Booking only").get_json()["data"]
    assert any(item["id"] == booking_body["id"] for item in by_note)
    created = client.post("/api/cases", json={
        "bookingOrderId": "BK-GZ",
        "category": "Human Error",
        "description": "POR was read as Guangzhou",
    })
    assert created.status_code == 201
    body = created.get_json()["data"]
    assert body["status"] == "pending_review"
    assert body["category"] == "Human Error"
    assert body["description"] == "POR was read as Guangzhou"
    assert body["bookingOrderId"] == "BK-GZ"
    assert body["hbl"] == ""
    case_id = body["id"]
    listed = client.get("/api/cases?q=Guangzhou").get_json()["data"]
    assert any(item["id"] == case_id for item in listed)
    cleared = client.put(f"/api/cases/{case_id}", json={
        "bookingOrderId": "",
        "shipmentNumber": "  ",
        "description": "POR was read as Guangzhou",
    })
    assert cleared.status_code == 400
    patched = client.patch(f"/api/cases/{case_id}/status", json={"status": "closed"})
    assert patched.status_code == 200
    assert patched.get_json()["data"]["status"] == "closed"
    deleted = client.delete(f"/api/cases/{case_id}")
    assert deleted.status_code == 200
    missing_get = client.get(f"/api/cases/{case_id}")
    assert missing_get.status_code == 404


def test_cases_export_xlsx():
    from io import BytesIO

    from openpyxl import load_workbook

    migrate()
    from app import app

    client = app.test_client()
    created = client.post("/api/cases", json={
        "bookingOrderId": "BK-EXPORT-1",
        "shipmentNumber": "SHP-EXPORT-1",
        "email": "export@example.com",
        "description": "Export me",
        "status": "reviewed",
    })
    assert created.status_code == 201
    response = client.get("/api/cases/export")
    assert response.status_code == 200
    assert "spreadsheetml" in (response.mimetype or "")
    book = load_workbook(BytesIO(response.data))
    sheet = book.active
    headers = [cell.value for cell in sheet[1]]
    assert "Booking order ID" in headers
    assert "Shipment number" in headers
    assert "Description" in headers
    assert "File count" in headers
    assert "Status" in headers
    rows = list(sheet.iter_rows(min_row=2, values_only=True))
    assert any(row[headers.index("Booking order ID")] == "BK-EXPORT-1" for row in rows)
    matched = next(row for row in rows if row[headers.index("Booking order ID")] == "BK-EXPORT-1")
    assert matched[headers.index("Status")] == "Reviewed"
    assert matched[headers.index("Description")] == "Export me"
    filtered = client.get("/api/cases/export?q=BK-EXPORT-1")
    assert filtered.status_code == 200
    filtered_book = load_workbook(BytesIO(filtered.data))
    assert filtered_book.active.max_row >= 2


def test_case_list_pagination():
    migrate()
    from app import app

    client = app.test_client()
    for index in range(1, 26):
        created = client.post("/api/cases", json={
            "bookingOrderId": f"PAGECASE-{index:02d}",
            "email": f"page{index}@example.com",
            "description": f"Paging sample {index}",
        })
        assert created.status_code == 201
    first = client.get("/api/cases?q=PAGECASE-&page=1&pageSize=10")
    assert first.status_code == 200
    body = first.get_json()
    assert body["pagination"]["total"] == 25
    assert body["pagination"]["page"] == 1
    assert body["pagination"]["pageSize"] == 10
    assert body["pagination"]["totalPages"] == 3
    assert len(body["data"]) == 10
    second = client.get("/api/cases?q=PAGECASE-&page=2&pageSize=10").get_json()
    assert len(second["data"]) == 10
    assert {item["id"] for item in body["data"]}.isdisjoint({item["id"] for item in second["data"]})
    last = client.get("/api/cases?q=PAGECASE-&page=3&pageSize=10").get_json()
    assert len(last["data"]) == 5
    assert last["pagination"]["total"] == 25
    found = client.get("/api/cases?q=page12@example.com&pageSize=10").get_json()
    assert found["pagination"]["total"] == 1
    assert found["data"][0]["email"] == "page12@example.com"


def test_case_file_upload_png_xlsx():
    import base64
    from io import BytesIO

    from openpyxl import Workbook

    migrate()
    from app import app

    client = app.test_client()
    created = client.post("/api/cases", json={
        "shipmentNumber": "SHP-FILE",
        "category": "Defects",
        "description": "Attach demo",
    }).get_json()["data"]
    case_id = created["id"]
    png = bytes.fromhex(
        "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
        "0000000a49444154789c63000100000500010d0a2db40000000049454e44ae426082"
    )
    image = client.post(
        f"/api/cases/{case_id}/files",
        data={"file": (BytesIO(png), "screenshot.png")},
        content_type="multipart/form-data",
    )
    assert image.status_code == 201
    image_body = image.get_json()["data"]
    assert image_body["kind"] == "image"
    preview = client.get(f"/api/cases/{case_id}/files/{image_body['id']}/preview")
    assert preview.status_code == 200
    preview_body = preview.get_json()["data"]
    assert preview_body["kind"] == "image"
    assert preview_body["url"].endswith("/content")
    content = client.get(preview_body["url"])
    assert content.status_code == 200
    assert content.mimetype == "image/png"
    workbook = Workbook()
    sheet = workbook.active
    sheet["A1"] = "HBL"
    sheet["B1"] = "HBL-FILE"
    buffer = BytesIO()
    workbook.save(buffer)
    excel = client.post(
        f"/api/cases/{case_id}/files",
        data={"file": (BytesIO(buffer.getvalue()), "correction.xlsx")},
        content_type="multipart/form-data",
    )
    assert excel.status_code == 201
    assert excel.get_json()["data"]["kind"] == "xlsx"
    pasted = client.post(
        f"/api/cases/{case_id}/files",
        json={"filename": "pasted.png", "content": base64.b64encode(png).decode("ascii")},
    )
    assert pasted.status_code == 201
    assert pasted.get_json()["data"]["kind"] == "image"
    detail = client.get(f"/api/cases/{case_id}").get_json()["data"]
    assert detail["fileCount"] == 3
    with get_connection() as conn:
        library = conn.execute("SELECT COUNT(*) FROM ToolkitFiles").fetchone()[0]
    assert library == 0


def test_case_review_keeps_locked_fields():
    migrate()
    from app import app
    from db import get_connection
    from services.cases import create_case
    from util import now_stamp

    stamp = now_stamp()
    with get_connection() as conn:
        created = create_case(
            conn,
            {
                "status": "pending_review",
                "startTime": stamp,
                "completionTime": "",
                "email": "a@b.com",
                "name": "COSCO",
                "hbl": "HBL1",
                "bookingOrderId": "BK-SEED",
                "shipmentNumber": "",
                "wronglyIdentified": "",
                "incorrect": "",
                "corrected": "",
                "causeOfError": "",
                "receivedDate": "",
                "adjustedHbl": "",
                "gscPic": "",
                "week": "",
                "date": "",
                "category": "Human Error",
                "description": "Needs check",
                "action": "",
            },
        )
    case_id = created["id"]
    client = app.test_client()
    needs_identifier = client.put(f"/api/cases/{case_id}", json={
        "status": "reviewed",
        "category": "Defects",
        "description": "Checked",
        "bookingOrderId": "",
        "shipmentNumber": "",
        "name": "HACKED",
        "email": "evil@x.com",
        "hbl": "NOPE",
    })
    assert needs_identifier.status_code == 400
    updated = client.put(f"/api/cases/{case_id}", json={
        "status": "reviewed",
        "category": "Defects",
        "description": "Checked",
        "bookingOrderId": "BK-IMPORT",
        "name": "HACKED",
        "email": "evil@x.com",
        "hbl": "NOPE",
    })
    assert updated.status_code == 200
    data = updated.get_json()["data"]
    assert data["name"] == "COSCO"
    assert data["email"] == "evil@x.com"
    assert data["hbl"] == "HBL1"
    assert data["bookingOrderId"] == "BK-IMPORT"
    assert data["status"] == "reviewed"
    assert data["category"] == "Defects"
    assert data["description"] == "Checked"
    rejected = client.put(f"/api/cases/{case_id}", json={"category": "Not a real category"})
    assert rejected.status_code == 400


def test_leave_name_mapping_and_half_day():
    from io import BytesIO

    from openpyxl import Workbook

    from services.leave import LEAVE_PEOPLE, replace_leave_people_from_workbook

    migrate()
    from app import app

    client = app.test_client()
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Name Mapping"
    sheet.append(["Handled By", "Name"])
    sheet.append(["wenjie.yan@maersk.com", "Wenjie Yan"])
    sheet.append(["qing.huang@lns.maersk.com", "Qing Huang"])
    sheet.append(["jeff.yang@lns.maersk.com", "Jeff Yang"])
    sheet.append(["ailsa.he@lns.maersk.com", "Ailsa He"])
    sheet.append(["celia.liu@lns.maersk.com", "Celia Liu"])
    sheet.append(["Human Error", None])
    buffer = BytesIO()
    workbook.save(buffer)
    result, error = replace_leave_people_from_workbook(buffer.getvalue())
    assert error is None
    listed = client.get("/api/leave-people").get_json()["data"]
    names = [row["name"] for row in listed]
    assert set(LEAVE_PEOPLE).issubset(names)
    assert "Celia Liu" in names
    assert "Jane Li" in names
    assert "Jeff Yang" not in names
    assert "Ailsa He" not in names
    created = client.post("/api/leave-plans", json={
        "person": "Wenjie Yan",
        "leaveDate": "2026-08-12",
        "leaveType": "half day",
        "status": "planned",
    })
    assert created.status_code == 201
    assert created.get_json()["data"]["leaveType"] == "half_day"
    logs = client.get("/api/activity-logs?module=leave").get_json()["data"]
    assert any("Wenjie Yan" in (row.get("summary") or "") and "Half day" in (row.get("summary") or "") for row in logs)
    edited = client.put(f"/api/leave-plans/{created.get_json()['data']['id']}", json={
        "person": "Jane Li",
        "leaveDate": "2026-08-12",
        "leaveType": "annual",
        "status": "confirmed",
    })
    assert edited.status_code == 200
    removed = client.delete(f"/api/leave-plans/{created.get_json()['data']['id']}")
    assert removed.status_code == 200
    logs = client.get("/api/activity-logs?module=leave").get_json()["data"]
    assert len(logs) >= 3
    rejected = client.post("/api/leave-plans", json={
        "person": "Wenjie Yan",
        "leaveDate": "2026-08-13",
        "leaveType": "vacation",
        "status": "planned",
    })
    assert rejected.status_code == 400
    on_duty = client.post("/api/leave-plans", json={
        "person": "Wenjie Yan",
        "leaveDate": "2026-08-14",
        "leaveType": "on duty",
        "status": "planned",
        "remark": "Cover SZ1 desk",
    })
    assert on_duty.status_code == 201
    assert on_duty.get_json()["data"]["leaveType"] == "on_duty"
    assert on_duty.get_json()["data"]["remark"] == "Cover SZ1 desk"
    exported = client.get("/api/leave-plans/export?year=2026&month=8")
    assert exported.status_code == 200
    assert "spreadsheetml" in (exported.mimetype or "")
    from openpyxl import load_workbook
    book = load_workbook(BytesIO(exported.data))
    assert "Calendar" in book.sheetnames
    assert "Plans" in book.sheetnames
    plan_rows = [row for row in book["Plans"].iter_rows(min_row=2, values_only=True) if row[0]]
    assert any(row[2] == "On duty" and row[4] == "Cover SZ1 desk" for row in plan_rows)


def test_replace_cases_from_gca_workbook():
    from io import BytesIO

    from openpyxl import Workbook

    from db import get_connection
    from services.cases import replace_cases_from_gca_workbook

    migrate()
    from app import app

    client = app.test_client()
    client.post("/api/cases", json={
        "bookingOrderId": "BK-SEED",
        "category": "Defects",
        "description": "seed to replace",
    })
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "AreaFeedbackList"
    sheet.append([
        "Start time", "Name", "HBL#", "Wrongly identify field", "Incorrect", "Corrected",
        "GSC PIC", "Week", "Date", "Category", "Description", "Action",
    ])
    sheet.append([
        "2026-03-01 09:15:00", "COSCO", "SZX1234567", "POR", "Guangzhou", "Shenzhen",
        0, "#N/A", "2026-03-01", "Human error", "Wrong POR", "Fixed",
    ])
    sheet.append([
        "2026-03-02 10:00:00", "Test user", "HBLTEST", "POD", "A", "B",
        "PIC", 12, "2026-03-02", "Test", "Ignore this", "",
    ])
    sheet.append([
        "2026-03-03 11:00:00", "ONE", "HBLFALLBACK", "Commodity", "Toys", "Electronics",
        "Ann", 13, "2026-03-03", "Defects", "", "",
    ])
    eur = workbook.create_sheet("AreaFeedbackList_EUR")
    eur.append(["HBL#", "Category", "Description", "Date"])
    eur.append(["EURHBL001", "System Enhancements", "EUR lane note", "2026-03-04"])
    buffer = BytesIO()
    workbook.save(buffer)
    result, error = replace_cases_from_gca_workbook(buffer.getvalue())
    assert error is None
    assert result["imported"] == 3
    assert result["skipped"] == 1
    listed = client.get("/api/cases").get_json()["data"]
    assert len(listed) == 3
    by_hbl = {row["hbl"]: row for row in listed}
    assert "seed to replace" not in {row["description"] for row in listed}
    assert by_hbl["SZX1234567"]["category"] == "Human Error"
    assert by_hbl["SZX1234567"]["gscPic"] == ""
    assert by_hbl["SZX1234567"]["week"] == ""
    assert by_hbl["HBLFALLBACK"]["description"] == "Commodity. Toys → Electronics"
    assert by_hbl["EURHBL001"]["category"] == "System Enhancements"
    assert by_hbl["SZX1234567"]["bookingOrderId"] == ""
    assert by_hbl["SZX1234567"]["shipmentNumber"] == ""
    blocked = client.put(
        f"/api/cases/{by_hbl['SZX1234567']['id']}",
        json={"description": "edited without an identifier"},
    )
    assert blocked.status_code == 400
    saved = client.put(
        f"/api/cases/{by_hbl['SZX1234567']['id']}",
        json={"description": "edited", "shipmentNumber": "SHP-GCA"},
    )
    assert saved.status_code == 200
    saved_body = saved.get_json()["data"]
    assert saved_body["shipmentNumber"] == "SHP-GCA"
    assert saved_body["hbl"] == "SZX1234567"
    assert saved_body["description"] == "edited"


def test_lcl_import_requires_xlsx():
    from io import BytesIO
    from zipfile import ZipFile

    migrate()
    from app import app

    client = app.test_client()
    missing = client.post("/api/lcl/import")
    assert missing.status_code == 400
    csv_file = client.post(
        "/api/lcl/import",
        data={"file": (BytesIO(b"not excel"), "lcl.csv")},
        content_type="multipart/form-data",
    )
    assert csv_file.status_code == 400
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr("xl/workbook.xml", "<workbook/>")
    fake = client.post(
        "/api/lcl/import",
        data={"file": (BytesIO(buffer.getvalue()), "lcl.xlsx")},
        content_type="multipart/form-data",
    )
    assert fake.status_code == 400
    assert "raw sheet" in fake.get_json()["message"].lower() or "pivot cache" in fake.get_json()["message"].lower()


def test_lcl_failed_import_keeps_existing_rows():
    from io import BytesIO
    from zipfile import ZipFile

    from openpyxl import Workbook

    migrate()
    from app import app

    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO LclShipments (ShipmentID, Direction, Year, MonthName, JobBranch, DestCtry)
            VALUES ('KEEP-ME', 'Export', '2026', 'January', 'SZ1', 'DE')
            """
        )
        conn.execute(
            """
            INSERT INTO LclImportMeta (ID, Filename, ImportedAt, ExportCount, ImportCount)
            VALUES (1, 'old.xlsx', '2026-01-01 00:00:00', 1, 0)
            """
        )
    client = app.test_client()
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr("xl/workbook.xml", "<workbook/>")
    fake = client.post(
        "/api/lcl/import",
        data={"file": (BytesIO(buffer.getvalue()), "lcl.xlsx")},
        content_type="multipart/form-data",
    )
    assert fake.status_code == 400
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Raw"
    sheet.append(["Nope", "Still no"])
    payload = BytesIO()
    workbook.save(payload)
    bad_headers = client.post(
        "/api/lcl/import",
        data={"file": (BytesIO(payload.getvalue()), "lcl.xlsx")},
        content_type="multipart/form-data",
    )
    assert bad_headers.status_code == 400
    with get_connection() as conn:
        row = conn.execute("SELECT ShipmentID FROM LclShipments").fetchone()
        assert row["ShipmentID"] == "KEEP-ME"
        meta = conn.execute("SELECT Filename FROM LclImportMeta WHERE ID=1").fetchone()
        assert meta["Filename"] == "old.xlsx"
        assert not table_exists(conn, "LclShipments_staging")


def test_lcl_import_raw_sheet_headers():
    from io import BytesIO

    from openpyxl import Workbook

    migrate()
    from app import app

    with get_connection() as conn:
        conn.execute("DELETE FROM LclShipments")
        conn.execute(
            "INSERT INTO LclShipments (ShipmentID, Direction) VALUES ('KEEP-ME', 'Export')"
        )

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Raw"
    sheet.append([
        "Shipment ID",
        "Job Branch",
        "Dest Ctry",
        "Weight",
        "Volume",
        "Dimension",
        "Chargeable",
        "Shipment Controlling Party Name",
        "Direction",
        "Month Name",
        "Count of Bosch",
        "Year",
        "Year Month",
        "Country Full Name",
    ])
    sheet.append([
        "EXP1", "SZ1", "DE", 100, 1.2, "1 x 100 x 80 x 60", 1.2,
        "ACME", "Export", "January", 1, 2026, "2026-01", "Germany",
    ])
    sheet.append([
        "IMP1", "SH1", "US", 80, 0.8, "1 x 80 x 60 x 50", 0.8,
        "BETA", "Import", "February", 0, 2026, "2026-02", "United States",
    ])
    payload = BytesIO()
    workbook.save(payload)
    client = app.test_client()
    imported = client.post(
        "/api/lcl/import",
        data={"file": (BytesIO(payload.getvalue()), "LCL_Volume_Analysis.xlsx")},
        content_type="multipart/form-data",
    )
    assert imported.status_code == 200
    body = imported.get_json()
    assert body["success"] is True
    assert body["data"]["exportCount"] == 1
    assert body["data"]["importCount"] == 1
    assert body["data"]["total"] == 2
    with get_connection() as conn:
        ids = {row[0] for row in conn.execute("SELECT ShipmentID FROM LclShipments")}
        assert ids == {"KEEP-ME", "EXP1", "IMP1"}
        assert not table_exists(conn, "LclShipments_staging")
        assert body["data"]["inserted"] == 2
        assert body["data"]["updated"] == 0
        assert body["data"]["storedTotal"] == 3


def _lcl_raw_workbook(headers, rows, sheet_name="Raw"):
    from io import BytesIO

    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = sheet_name
    sheet.append(headers)
    for row in rows:
        sheet.append(row)
    payload = BytesIO()
    workbook.save(payload)
    return payload.getvalue()


def test_lcl_import_accepts_shipmentid_header():
    from io import BytesIO

    migrate()
    from app import app

    payload = _lcl_raw_workbook(
        [
            "ShipmentID",
            "JobBranch",
            "DestCtry",
            "Weight",
            "Volume",
            "Dimension",
            "Chargeable",
            "Shipment Controlling Party Name",
            "Direction",
            "MonthName",
            "Count of Bosch",
            "Year",
            "YearMonth",
            "Country Full Name",
        ],
        [
            [
                "SID-1", "SZ1", "DE", 90, 1.1, "1 x 90 x 70 x 50", 1.1,
                "ACME", "Export", "March", 0, 2026, "2026-03", "Germany",
            ],
        ],
    )
    client = app.test_client()
    imported = client.post(
        "/api/lcl/import",
        data={"file": (BytesIO(payload), "lcl.xlsx")},
        content_type="multipart/form-data",
    )
    assert imported.status_code == 200
    body = imported.get_json()
    assert body["data"]["inserted"] == 1
    with get_connection() as conn:
        row = conn.execute(
            "SELECT JobBranch, DestCtry, Volume FROM LclShipments WHERE ShipmentID=?",
            ("SID-1",),
        ).fetchone()
        assert row["JobBranch"] == "SZ1"
        assert row["DestCtry"] == "DE"
        assert row["Volume"] == 1.1


def test_lcl_import_upserts_by_shipment_id():
    from io import BytesIO

    migrate()
    from app import app
    from services.lcl import clear_lcl_cache

    with get_connection() as conn:
        conn.execute("DELETE FROM LclShipments")
        conn.execute("DELETE FROM LclImportMeta")
        conn.execute(
            """
            INSERT INTO LclShipments (
                ShipmentID, Direction, Year, MonthName, JobBranch, DestCtry, CountryName,
                Customer, IsBosch, Weight, Volume
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ("EXP1", "Export", "2025", "January", "SZ1", "DE", "Germany", "OLD", 0, 10, 0.2),
        )
    clear_lcl_cache()
    first = _lcl_raw_workbook(
        [
            "Shipment ID",
            "Job Branch",
            "Dest Ctry",
            "Weight",
            "Volume",
            "Dimension",
            "Chargeable",
            "Shipment Controlling Party Name",
            "Direction",
            "Month Name",
            "Count of Bosch",
            "Year",
            "Year Month",
            "Country Full Name",
        ],
        [
            [
                "EXP1", "SH1", "NL", 120, 2.5, "1 x 100 x 80 x 60", 2.5,
                "ACME", "Export", "April", 1, 2026, "2026-04", "Netherlands",
            ],
            [
                "NEW-2", "SIN", "US", 80, 0.8, "1 x 80 x 60 x 50", 0.8,
                "BETA", "Import", "May", 0, 2026, "2026-05", "United States",
            ],
            [
                "", "SZ1", "FR", 10, 0.1, "1 x 10 x 10 x 10", 0.1,
                "SKIP", "Export", "June", 0, 2026, "2026-06", "France",
            ],
        ],
    )
    client = app.test_client()
    imported = client.post(
        "/api/lcl/import",
        data={"file": (BytesIO(first), "lcl-update.xlsx")},
        content_type="multipart/form-data",
    )
    assert imported.status_code == 200
    body = imported.get_json()
    assert body["data"]["inserted"] == 1
    assert body["data"]["updated"] == 1
    assert body["data"]["skipped"] == 1
    assert body["data"]["storedTotal"] == 2
    assert "updated" in body["message"].lower()
    with get_connection() as conn:
        rows = {
            row["ShipmentID"]: row
            for row in conn.execute(
                "SELECT ShipmentID, JobBranch, DestCtry, Volume, Customer, Year FROM LclShipments"
            ).fetchall()
        }
        assert set(rows) == {"EXP1", "NEW-2"}
        assert rows["EXP1"]["JobBranch"] == "SH1"
        assert rows["EXP1"]["DestCtry"] == "NL"
        assert rows["EXP1"]["Volume"] == 2.5
        assert rows["EXP1"]["Customer"] == "ACME"
        assert rows["EXP1"]["Year"] == "2026"
        assert rows["NEW-2"]["JobBranch"] == "SIN"
        filters = client.get("/api/lcl/filters").get_json()["data"]
        assert filters["meta"]["total"] == 2
        assert filters["meta"]["filename"] == "lcl-update.xlsx"


def test_lcl_dimension_and_summary():
    from services.lcl import build_map, build_summary, clear_lcl_cache, parse_dimension
    from db import get_connection

    pieces, length, width, height = parse_dimension(" 2 x 120 x 80 x 60")
    assert pieces == 2
    assert length == 120
    migrate()
    with get_connection() as conn:
        conn.execute("DELETE FROM LclShipments")
        conn.execute("DELETE FROM LclImportMeta")
        conn.execute(
            """
            INSERT INTO LclShipments (
                ShipmentID, Direction, Year, MonthName, JobBranch, DestCtry, CountryName,
                Customer, IsBosch, Weight, Volume, DimensionRaw, Pieces, DimL, DimW, DimH, Chargeable
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ("S1", "Export", "2026", "May", "SIN", "DE", "Germany", "BOSCH", 1, 100, 0.5, "1 x 0 x 0 x 0", 1, 0, 0, 0, 0.5),
        )
        conn.execute(
            """
            INSERT INTO LclShipments (
                ShipmentID, Direction, Year, MonthName, JobBranch, DestCtry, CountryName,
                Customer, IsBosch, Weight, Volume, DimensionRaw, Pieces, DimL, DimW, DimH, Chargeable
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ("S2", "Export", "2026", "May", "SIN", "NL", "Netherlands", "PUMA", 0, 200, 1.5, "2 x 0 x 0 x 0", 2, 0, 0, 0, 1.5),
        )
    clear_lcl_cache()
    data = build_summary({"year": "2026"})
    assert data["kpis"]["shipments"] == 2
    assert data["kpis"]["avgVolume"] == 1.0
    assert data["byYearMonth"]["years"]
    assert data["byYearMonth"]["years"]
    mapped = build_map({"year": "2026"})
    points = mapped["points"] if isinstance(mapped, dict) else mapped
    codes = {item["iso2"] for item in points}
    assert "DE" in codes
    assert "NL" in codes
    assert mapped["arrows"]


def test_icb_csv_import_and_search():
    from io import BytesIO

    migrate()
    from app import app

    csv_bytes = (
        "Country,Location,CW1 Branch,CW1 UNLOCO Code (Consol),CW1 Group Code,CW1 Group Name,CW1 Agent Code,ICB Code\n"
        "Denmark ,Aarhus ,AAR,DKAAR,GR-AAR-FES,Denmark Export Sea (MAE),DAMDENAAR,DAMDENAAR\n"
        'México,Mexico,MX1,"MXLZC\nMXZLO",GR-MX1-FES,Mexico Station Export LCL (MAE),DAMLOGMEX,DAMLOGMEX\n'
        "Bangladesh,Dhaka,DAC,BDCGP,GR-DAC-FIS,Bangladesh Import Sea (MAE),APMGLODAC,APMGLODAC\n"
        "Chile,Santiago,SC1,CLSAI,GR-SC1-FES,Santiago Export Sea,MAELOGVAP,MAELOGVAP (as customer)\n"
    ).encode("utf-8")
    client = app.test_client()
    imported = client.post(
        "/api/icb/import",
        data={"file": (BytesIO(csv_bytes), "ICB.csv")},
        content_type="multipart/form-data",
    )
    assert imported.status_code == 200
    body = imported.get_json()
    assert body["success"] is True
    assert body["data"]["rowCount"] == 4
    aar = client.get("/api/icb?q=AAR").get_json()
    assert aar["pagination"]["total"] == 1
    assert aar["data"][0]["branch"] == "AAR"
    assert aar["data"][0]["icbCode"] == "DAMDENAAR"
    mexico = client.get("/api/icb?q=MXLZC").get_json()["data"][0]
    assert "MXLZC" in mexico["unloco"]
    assert "MXZLO" in mexico["unloco"]
    assert "\n" not in mexico["unloco"]
    inbound = client.get("/api/icb?q=Dhaka").get_json()["data"][0]
    assert inbound["direction"] == "import"
    chile = client.get("/api/icb?q=MAELOGVAP").get_json()["data"][0]
    assert chile["icbCode"] == "MAELOGVAP"
    assert "as customer" in chile["notes"]
    with get_connection() as conn:
        assert fts_ready(conn, "IcbStationsFts", "IcbStations")


def test_unloco_csv_import_and_search():
    from io import BytesIO

    migrate()
    from app import app

    csv_bytes = (
        "Rl PortName,UN Code,Rl Rn NKCountryCode,Country name,LCL Category,"
        "Is Ocean Primary Code,Rl IsActive,Rl IsSystem,Rl HasAirport,Rl HasSeaport,"
        "Rl HasRail,Rl HasRoad,Rl HasPost,Rl HasCustomsLodge,Rl HasUnload,Rl HasStore,"
        "Rl HasTerminal,Rl HasDischarge,Rl HasOutport,Rl HasBorderCrossing\n"
        "Lannion,FRLAI,FR,France,Door,TRUE,TRUE,TRUE,TRUE,TRUE,FALSE,FALSE,FALSE,FALSE,FALSE,FALSE,FALSE,FALSE,FALSE,FALSE\n"
        "Aarhus,DKAAR,DK,Denmark,Port,TRUE,TRUE,TRUE,FALSE,TRUE,FALSE,TRUE,FALSE,FALSE,FALSE,FALSE,FALSE,FALSE,FALSE,FALSE\n"
    ).encode("utf-8")
    client = app.test_client()
    imported = client.post(
        "/api/unlocode/import",
        data={"file": (BytesIO(csv_bytes), "UNLOCODE.csv")},
        content_type="multipart/form-data",
    )
    assert imported.status_code == 200
    body = imported.get_json()
    assert body["success"] is True
    assert body["data"]["rowCount"] == 2
    found = client.get("/api/unlocode?q=FRLAI").get_json()
    assert found["pagination"]["total"] == 1
    row = found["data"][0]
    assert row["unCode"] == "FRLAI"
    assert row["portName"] == "Lannion"
    airport = next(flag for flag in row["flags"] if flag["id"] == "hasAirport")
    seaport = next(flag for flag in row["flags"] if flag["id"] == "hasSeaport")
    road = next(flag for flag in row["flags"] if flag["id"] == "hasRoad")
    assert airport["on"] is True
    assert seaport["on"] is True
    assert road["on"] is False
    denmark = client.get("/api/unlocode?q=Aarhus").get_json()["data"][0]
    assert denmark["unCode"] == "DKAAR"
    by_country = client.get("/api/unlocode?q=France").get_json()
    assert by_country["pagination"]["total"] == 1
    assert by_country["data"][0]["unCode"] == "FRLAI"
    by_code = client.get("/api/unlocode?q=DK").get_json()
    assert by_code["data"][0]["unCode"] == "DKAAR"
    category_only = client.get("/api/unlocode?q=Door").get_json()
    assert category_only["pagination"]["total"] == 0
    with get_connection() as conn:
        search_text = conn.execute("SELECT SearchText FROM Unlocodes WHERE UnCode='FRLAI'").fetchone()[0]
        assert "Door" not in search_text
        assert fts_ready(conn, "UnlocodesFts", "Unlocodes")
    empty = client.get("/api/unlocode").get_json()
    assert empty["pagination"]["total"] == 2


def test_icb_and_unloco_create_record():
    migrate()
    from app import app

    client = app.test_client()
    icb = client.post(
        "/api/icb",
        json={"country": "Chile", "branch": "VAP", "icbCode": "TESTICB01", "groupCode": "CL-FES"},
    )
    assert icb.status_code == 201
    assert icb.get_json()["data"]["icbCode"] == "TESTICB01"
    assert icb.get_json()["data"]["direction"] == "export"
    listed = client.get("/api/icb?q=TESTICB01").get_json()
    assert listed["pagination"]["total"] >= 1
    missing = client.post("/api/icb", json={"location": "only location"})
    assert missing.status_code == 400
    icb_id = icb.get_json()["data"]["id"]
    updated = client.put(
        f"/api/icb/{icb_id}",
        json={"country": "Chile", "branch": "VAP", "icbCode": "TESTICB99", "groupCode": "CL-FIS"},
    )
    assert updated.status_code == 200
    assert updated.get_json()["data"]["icbCode"] == "TESTICB99"
    assert updated.get_json()["data"]["direction"] == "import"
    gone = client.delete(f"/api/icb/{icb_id}")
    assert gone.status_code == 200
    assert client.get("/api/icb?q=TESTICB99").get_json()["pagination"]["total"] == 0
    assert client.delete(f"/api/icb/{icb_id}").status_code == 404

    unloco = client.post(
        "/api/unlocode",
        json={"countryCode": "CL", "countryName": "Chile", "unCode": "CLVAP", "portName": "Valparaiso"},
    )
    assert unloco.status_code == 201
    assert unloco.get_json()["data"]["unCode"] == "CLVAP"
    found = client.get("/api/unlocode?q=CLVAP").get_json()
    assert found["pagination"]["total"] == 1
    assert found["data"][0]["portName"] == "Valparaiso"
    unloco_id = unloco.get_json()["data"]["id"]
    renamed = client.put(
        f"/api/unlocode/{unloco_id}",
        json={"countryCode": "CL", "countryName": "Chile", "unCode": "CLVAP", "portName": "Valparaíso"},
    )
    assert renamed.status_code == 200
    assert renamed.get_json()["data"]["portName"] == "Valparaíso"
    deleted = client.delete(f"/api/unlocode/{unloco_id}")
    assert deleted.status_code == 200
    assert client.get("/api/unlocode?q=CLVAP").get_json()["pagination"]["total"] == 0
    empty = client.post("/api/unlocode", json={"countryCode": "CL"})
    assert empty.status_code == 400


def test_debosch_xlsx_import_and_search():
    from io import BytesIO

    from openpyxl import Workbook

    migrate()
    from app import app

    workbook = Workbook()
    sheet = workbook.active
    sheet.append([
        "Full Name",
        "Address 1",
        "UNLOCO",
        "Organization Code",
        "Maersk - BE Code",
        "Maersk - CMD Code",
        "Maersk - BP Code",
        "City",
        "Postcode",
    ])
    sheet.append([
        "BOSCH & SCHORLE GMBH",
        "ROTENWALDSTR., 100",
        "DESTR",
        "BOSSCHSTR",
        "DEBOSCHSC0",
        "DE01167643",
        "20060211",
        "STUTTGART",
        "70197",
    ])
    sheet.append([
        "ROBERT BOSCH GMBH",
        "ROBERT-BOSCH-PLATZ 1",
        "DEGRZ",
        "ROBBOSGRZ",
        "DEROBBOS01",
        "DE00000001",
        "10000001",
        "GERLINGEN",
        "70839",
    ])
    payload = BytesIO()
    workbook.save(payload)
    payload.seek(0)

    client = app.test_client()
    imported = client.post(
        "/api/de-bosch/import",
        data={"file": (payload, "Bosch-DE.xlsx")},
        content_type="multipart/form-data",
    )
    assert imported.status_code == 200
    body = imported.get_json()
    assert body["success"] is True
    assert body["data"]["rowCount"] == 2

    by_org = client.get("/api/de-bosch?q=BOSSCHSTR").get_json()
    assert by_org["pagination"]["total"] == 1
    assert by_org["data"][0]["fullName"] == "BOSCH & SCHORLE GMBH"
    assert by_org["data"][0]["unloco"] == "DESTR"
    assert by_org["data"][0]["city"] == "STUTTGART"

    by_city = client.get("/api/de-bosch?q=Gerlingen").get_json()
    assert by_city["pagination"]["total"] == 1
    assert by_city["data"][0]["organizationCode"] == "ROBBOSGRZ"
    assert by_city["data"][0]["postcode"] == "70839"

    by_be = client.get("/api/de-bosch?q=DEBOSCHSC0").get_json()
    assert by_be["pagination"]["total"] == 1

    created = client.post(
        "/api/de-bosch",
        json={"fullName": "BOSCH TEST GMBH", "organizationCode": "BOSTEST", "city": "MUNICH", "unloco": "DEMUC"},
    )
    assert created.status_code == 201
    record_id = created.get_json()["data"]["id"]
    updated = client.put(
        f"/api/de-bosch/{record_id}",
        json={"fullName": "BOSCH TEST GMBH", "organizationCode": "BOSTEST", "city": "BERLIN", "unloco": "DEBER"},
    )
    assert updated.status_code == 200
    assert updated.get_json()["data"]["city"] == "BERLIN"
    deleted = client.delete(f"/api/de-bosch/{record_id}")
    assert deleted.status_code == 200
    assert client.get("/api/de-bosch?q=BOSTEST").get_json()["pagination"]["total"] == 0
    empty = client.post("/api/de-bosch", json={"city": "HAMBURG"})
    assert empty.status_code == 400


def test_delcl_xlsx_import_and_search():
    from io import BytesIO

    from openpyxl import Workbook

    migrate()
    from app import app

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Senator FMO, STR, DUS"
    sheet.append(["consignee", "Consignee Name", "Orga code", "Remark", "Senator", "Delivery Agent"])
    sheet.append(["ACME01", "Acme Logistics", "ORG-AA", "door delivery", "FMO", "Agent North"])
    sheet.append(["BETA02", "Beta Freight", "ORG-BB", "hold at depot", "STR", "Agent South"])
    incomplete = workbook.create_sheet("STR")
    incomplete.append(["consignee", "Consignee Name"])
    incomplete.append(["SKIP01", "Should not import"])
    payload = BytesIO()
    workbook.save(payload)
    payload.seek(0)

    client = app.test_client()
    imported = client.post(
        "/api/de-lcl/import",
        data={"file": (payload, "DE-LCL.xlsx")},
        content_type="multipart/form-data",
    )
    assert imported.status_code == 200
    body = imported.get_json()
    assert body["success"] is True
    assert body["data"]["rowCount"] == 2

    by_orga = client.get("/api/de-lcl?q=ORG-AA").get_json()
    assert by_orga["pagination"]["total"] == 1
    assert by_orga["data"][0]["consigneeName"] == "Acme Logistics"
    assert by_orga["data"][0]["senator"] == "FMO"

    by_senator = client.get("/api/de-lcl?q=STR").get_json()
    assert by_senator["pagination"]["total"] == 1
    assert by_senator["data"][0]["orgaCode"] == "ORG-BB"

    by_name = client.get("/api/de-lcl?q=Beta Freight").get_json()
    assert by_name["pagination"]["total"] == 1
    assert by_name["data"][0]["deliveryAgent"] == "Agent South"

    skipped = client.get("/api/de-lcl?q=SKIP01").get_json()
    assert skipped["pagination"]["total"] == 0

    listed = client.get("/api/de-lcl").get_json()
    assert listed["pagination"]["total"] == 2

    created = client.post(
        "/api/de-lcl",
        json={"consignee": "GAMMA03", "consigneeName": "Gamma Cargo", "orgaCode": "ORG-CC", "senator": "DUS"},
    )
    assert created.status_code == 201
    assert created.get_json()["data"]["orgaCode"] == "ORG-CC"
    record_id = created.get_json()["data"]["id"]
    updated = client.put(
        f"/api/de-lcl/{record_id}",
        json={"consignee": "GAMMA03", "consigneeName": "Gamma Cargo GmbH", "orgaCode": "ORG-CC", "senator": "DUS"},
    )
    assert updated.status_code == 200
    assert updated.get_json()["data"]["consigneeName"] == "Gamma Cargo GmbH"
    deleted = client.delete(f"/api/de-lcl/{record_id}")
    assert deleted.status_code == 200
    assert client.get("/api/de-lcl?q=ORG-CC").get_json()["pagination"]["total"] == 0
    empty = client.post("/api/de-lcl", json={"remark": "only remark"})
    assert empty.status_code == 400


def test_gca_xlsx_import_summary_and_hbl_join():
    from datetime import datetime
    from io import BytesIO

    from openpyxl import Workbook

    migrate()
    from app import app

    workbook = Workbook()
    sz1 = workbook.active
    sz1.title = "SZ1"
    sz1.append(["Date", "#", "Order ID", "Booking ID", "Name", "Status", "Remark", "UID", "SCM", "HBL", "HBL#"])
    sz1.append([datetime(2026, 8, 1), 1, "OD1", "B1", "Alice", "Converted", None, "U1", "Bosch", None, "SZ10000001"])
    sz1.append([datetime(2026, 8, 2), 2, "OD2", "B2", "Bob", "Cancelled", "missing POR", "U2", None, None, "SZ10000002"])
    eur = workbook.create_sheet("SZ EUR")
    eur.append(["Date", "#", "Order ID", "Booking ID", "Name", "Status", "Remark", "UID", "SCM", "HBL", "HBL#"])
    eur.append([datetime(2026, 8, 1), 1, "OD3", "B3", "Cara", "Converted", None, "U3", None, None, "SZ10000003"])
    feedback = workbook.create_sheet("AreaFeedbackList")
    feedback.append([
        "Id", "Start time", "Email", "Name", "HBL#", "Wrongly identify field", "Incorrect ", "Corrected",
        "Cause of Error (Optional)", "GSC PIC", "Date", "Category",
    ])
    feedback.append([
        1, datetime(2026, 8, 1, 9, 0), "a@b.com", "Planner", "26SZ10000001",
        "[Party] - Shipper", "old", "new", "Misunderstanding", "Alice", datetime(2026, 8, 1), "Human error",
    ])
    feedback.append([
        2, datetime(2026, 8, 1, 9, 5), "a@b.com", "Planner", "TEST",
        "[Pre-fix Branch]", "SH1", "SZ1", "Test", 0, datetime(2026, 8, 1), "Test",
    ])
    eur_fb = workbook.create_sheet("AreaFeedbackList_EUR")
    eur_fb.append([
        "Id", "Name", "HBL#", "Wrongly identify field", "Incorrect ", "Corrected",
        "Cause of Error (Optional)", "GSC PIC", "Date", "Category",
    ])
    eur_fb.append([
        1, "Xie", "26SZ10000003", "[Service Information] - Incoterm", "FOB", "EXW",
        "Misunderstanding", "Cara", datetime(2026, 8, 1), "Defects",
    ])
    buffer = BytesIO()
    workbook.save(buffer)
    client = app.test_client()
    imported = client.post(
        "/api/gca/import",
        data={"file": (BytesIO(buffer.getvalue()), "gca.xlsx")},
        content_type="multipart/form-data",
    )
    assert imported.status_code == 200
    assert imported.get_json()["data"]["bookingCount"] == 3
    assert imported.get_json()["data"]["feedbackCount"] == 3
    summary = client.get("/api/gca/summary").get_json()["data"]
    assert summary["kpis"]["received"] == 3
    assert summary["kpis"]["converted"] == 2
    assert summary["kpis"]["cancelled"] == 1
    assert summary["kpis"]["feedbackCount"] == 2
    europe = client.get("/api/gca/summary?lane=europe").get_json()["data"]
    assert europe["kpis"]["received"] == 1
    bookings = client.get("/api/gca/bookings?q=OD1").get_json()["data"]
    assert bookings[0]["hbl"] == "SZ10000001"
    assert bookings[0]["feedbackCount"] == 1
    joined = client.get("/api/gca/feedback?q=SZ10000001").get_json()["data"]
    assert joined[0]["hblKey"] == "SZ10000001"
    assert joined[0]["orderId"] == "OD1"
    assert joined[0]["category"] == "Human Error"


def test_ask_empty_index_returns_without_reindex():
    migrate()
    from app import app

    client = app.test_client()
    status = client.get("/api/ask/status")
    assert status.status_code == 200
    payload = status.get_json()["data"]
    assert "indexing" in payload
    asked = client.post("/api/ask", json={"question": "how to book an LCL shipment"})
    assert asked.status_code == 200
    body = asked.get_json()
    assert body["success"] is True
    assert body["data"]["mode"] in ("retrieve", "indexing", "generate")


def test_gateway_get_timeout_is_raised_for_heavy_reads():
    from gateway import GET_TIMEOUT, WRITE_TIMEOUT, _forward_timeout

    assert _forward_timeout("api/lcl/dashboard", "GET") == GET_TIMEOUT
    assert _forward_timeout("api/unlocode", "GET") == GET_TIMEOUT
    assert _forward_timeout("api/lcl/import", "POST") == WRITE_TIMEOUT


_TW_HEADER = (
    "Shipper,Shipper Full Name,Consignee,Consignee Full Name,Origin,Dest.,"
    "Incoterm,Svc. lvl.,HBL Dlv. Mode,Pickup CFS,Pickup Agent,Dlv. Agent,"
    "Controlling Agent,Controlling Customer,Shipment Stackability,Business Unit,"
    "Planned Discharge,Shipment ID,Consignee Address,Consignee Address 1,"
    "CN Address 2,CN City,CN State,CN Country/Region,Consignor Address 1,"
    "CR Address 2,CR City,CR State,CR Country/Region"
)


def _tw_row(shipper, consignee, origin, dest, pickup, shipment):
    return ",".join([
        shipper, shipper + " NAME", consignee, consignee + " NAME", origin, dest,
        "FOB", "STD", "CFS/CFS", pickup, "DAMTAITPE1", "DAMGERHAM",
        "DAMGERHAM", consignee, "Yes", "SCM", dest, shipment,
        "", "1 Street", "", "City", "", "DE", "9 Road", "", "Town", "", "TW",
    ])


def test_tw_prefill_suggest_and_rejected_csv():
    from io import BytesIO

    from app import create_app

    migrate()
    client = create_app().test_client()
    lines = [_TW_HEADER]
    for index in range(12):
        lines.append(_tw_row("KORINTTPE", "FORLOGBER", "TWTYN", "DEBRV", "INFLOGTPE1", f"S{index}"))
    for index in range(10):
        lines.append(_tw_row("KHHSHP", "KHHCEE", "TWKHH", "DEHAM", "INFLOGTPE1", f"K{index}"))
    for index in range(2):
        lines.append(_tw_row("OTHERSHP", "OTHERCEE", "TWKHH", "DEHAM", "OTHERCFS", f"T{index}"))
    payload = ("\n".join(lines) + "\n").encode("utf-8")
    imported = client.post(
        "/api/tw-prefill/import",
        data={"file": (BytesIO(payload), "tw.csv")},
    )
    assert imported.status_code == 200, imported.get_json()
    assert imported.get_json()["data"]["added"] == 24
    assert imported.get_json()["data"]["skipped"] == 0
    assert imported.get_json()["data"]["rowCount"] == 24

    hit = client.get("/api/tw-prefill/suggest?shipper=KORINTTPE&origin=TWTYN&dest=DEBRV")
    body = hit.get_json()
    combo = body["combos"][0]
    assert combo["consignee"] == "FORLOGBER"
    assert combo["pickupCfs"] == "INFLOGTPE1"
    assert combo["pickupAgent"] == "DAMTAITPE1"
    assert combo["deliveryAgent"] == "DAMGERHAM"
    assert combo["controllingAgent"] == "DAMGERHAM"
    assert combo["controllingCustomer"] == "FORLOGBER"
    assert combo["incoterm"] == "FOB"
    assert combo["confidence"] == "高"
    assert combo["count"] == 12

    origin_only = client.get("/api/tw-prefill/suggest?origin=TWKHH")
    ranked = origin_only.get_json()["fields"]["pickupCfs"]
    assert ranked[0]["value"] == "INFLOGTPE1"
    assert ranked[0]["count"] == 10

    blank = client.get("/api/tw-prefill/suggest")
    assert blank.get_json()["combos"] == []

    rejected = client.post(
        "/api/tw-prefill/import",
        data={"file": (BytesIO(b"Shipper,Consignee\nA,B\n"), "bad.csv")},
    )
    assert rejected.status_code == 400
    assert "Dest." in rejected.get_json()["message"]
    kept = client.get("/api/tw-prefill/suggest?shipper=KORINTTPE")
    assert kept.get_json()["total"] == 12

    import base64
    encoded = base64.b64encode(payload).decode("ascii")
    via_json = client.post(
        "/api/tw-prefill/import",
        json={"filename": "Book1.csv", "content": encoded},
    )
    assert via_json.status_code == 200, via_json.get_json()
    assert via_json.get_json()["data"]["added"] == 0
    assert via_json.get_json()["data"]["skipped"] == 24
    assert via_json.get_json()["data"]["rowCount"] == 24

    extra = ("\n".join([_TW_HEADER, _tw_row("NEWSHIP", "NEWCEE", "TWKHH", "NLRTM", "INFLOGTPE1", "NEW1")]) + "\n").encode()
    appended = client.post(
        "/api/tw-prefill/import",
        data={"file": (BytesIO(extra), "extra.csv")},
    )
    assert appended.status_code == 200, appended.get_json()
    assert appended.get_json()["data"]["added"] == 1
    assert appended.get_json()["data"]["rowCount"] == 25
    still = client.get("/api/tw-prefill/suggest?shipper=KORINTTPE&origin=TWTYN&dest=DEBRV")
    assert still.get_json()["combos"][0]["count"] == 12


def _dash_csv_row(order, mid, date, mailbox=_GSC, process=10, status="AI-Booking: Converted"):
    received = f"{date} 08:00:00"
    handled = f"{date} 08:10:00"
    converted_hour, converted_min = divmod(8 * 60 + 10 + process, 60)
    converted = f"{date} {converted_hour:02d}:{converted_min:02d}:00"
    return {
        "orderNumber": order,
        "shipmentNumber": "S",
        "messageId": mid,
        "date": date,
        "emailReceived": received,
        "emailStatus": status,
        "handledBy": "qing.huang@lns.maersk.com",
        "handlingTime": handled,
        "bookingConvertedTime": converted,
        "subject": "",
        "mailbox": mailbox,
    }


def test_dashboard_append_merges_history_and_counts_unique_bookings():
    from app import app

    migrate()
    with get_connection() as conn:
        conn.execute("DELETE FROM DashboardBookings")
        conn.execute("DELETE FROM DashboardMeta")
    client = app.test_client()
    first = client.post("/api/dashboard/import", json={
        "filename": "week1.csv",
        "records": [
            _dash_csv_row("A1", "M1", "2026-11-03", process=10),
            _dash_csv_row("B1", "M2", "2026-11-04", process=20),
        ],
    })
    assert first.status_code == 200, first.get_json()
    assert first.get_json()["data"]["kpis"]["total"] == 2
    appended = client.post("/api/dashboard/import", json={
        "filename": "week2.csv",
        "append": True,
        "records": [
            _dash_csv_row("B1", "M2", "2026-11-04", process=20),
            _dash_csv_row("C1", "M3", "2026-11-05", process=30),
        ],
    })
    assert appended.status_code == 200, appended.get_json()
    data = appended.get_json()["data"]
    assert data["meta"]["rowCount"] == 4
    assert data["meta"]["dateMin"] == "2026-11-03"
    assert data["meta"]["dateMax"] == "2026-11-05"
    assert data["kpis"]["total"] == 3
    assert data["kpis"]["repeatRows"] == 1
    assert data["kpis"]["avgProcessMinutes"] == 20.0
    replaced = client.post("/api/dashboard/import", json={
        "filename": "fresh.csv",
        "records": [_dash_csv_row("C1", "M3", "2026-11-05", process=30)],
    })
    assert replaced.status_code == 200, replaced.get_json()
    fresh = replaced.get_json()["data"]
    assert fresh["meta"]["rowCount"] == 1
    assert fresh["kpis"]["total"] == 1
    assert [row["orderNumber"] for row in fresh["rows"]] == ["C1"]
    with get_connection() as conn:
        conn.execute("DELETE FROM DashboardBookings")
        conn.execute("DELETE FROM DashboardMeta")


def test_tw_prefill_book_export_aliases():
    from app import create_app

    migrate()
    client = create_app().test_client()
    header = (
        "Shipper,Shipper Full Name,Consignee,Consignee Full Name,Origin,Dest.,"
        "INCO,Service Level,HBL Dlv. Mode,Pickup CFS,Pickup Agent,Dlv. Agent,"
        "Controlling Agent,Controlling Customer,Shipment Stackability,Business Unit,"
        "Planned Discharge,Shipment ID,Consignee Address,Consignee Address 1,"
        "Consignee Address 2,CN City,CN State,CN Country/Region,Consignor Address 1,"
        "Consignor Address 2,CR City,CR State,CR Country/Region"
    )
    row = _tw_row("NEWSZX", "NEWCEE", "CNSNZ", "TRIZT", "SHEZHESZX69", "S26SSZ1")
    imported = client.post(
        "/api/tw-prefill/import",
        json={"filename": "BOOK2.csv", "csv": f"{header}\n{row}\n"},
    )
    assert imported.status_code == 200, imported.get_json()
    assert imported.get_json()["data"]["added"] == 1
    hit = client.get("/api/tw-prefill/suggest?shipper=NEWSZX&origin=CNSNZ&dest=TRIZT")
    combo = hit.get_json()["combos"][0]
    assert combo["incoterm"] == "FOB"
    assert combo["svcLevel"] == "STD"
    assert combo["pickupCfs"] == "SHEZHESZX69"


def test_password_gate_blocks_until_unlock():
    previous_password = os.environ.get("ADMIN_PASSWORD")
    os.environ["ADMIN_PASSWORD"] = "toolkit-pass"
    try:
        from app import create_app

        client = create_app().test_client()
        blocked = client.get("/api/leave-people")
        assert blocked.status_code == 401
        page = client.get("/")
        assert page.status_code == 200
        assert b"shared password" in page.data
        denied = client.post("/api/unlock", json={"password": "wrong"})
        assert denied.status_code == 401
        unlocked = client.post("/api/unlock", json={"password": "toolkit-pass"})
        assert unlocked.status_code == 200
        people = client.get("/api/leave-people")
        assert people.status_code == 200
        home = client.get("/")
        assert home.status_code == 200
        assert b"shared password" not in home.data
    finally:
        if previous_password is None:
            os.environ.pop("ADMIN_PASSWORD", None)
        else:
            os.environ["ADMIN_PASSWORD"] = previous_password


def test_unlock_cookie_uses_remarks_prefix():
    previous_password = os.environ.get("ADMIN_PASSWORD")
    os.environ["ADMIN_PASSWORD"] = "toolkit-pass"
    try:
        from app import create_app

        client = create_app().test_client()
        unlocked = client.post(
            "/api/unlock",
            json={"password": "toolkit-pass"},
            headers={
                "X-Forwarded-Prefix": "/remarks",
                "X-Forwarded-For": "203.0.113.9",
            },
            environ_base={"REMOTE_ADDR": "127.0.0.1"},
        )
        assert unlocked.status_code == 200
        cookie = unlocked.headers.get("Set-Cookie") or ""
        assert "Path=/remarks" in cookie
        status = client.get("/api/unlock")
        assert status.get_json()["required"] is True
    finally:
        if previous_password is None:
            os.environ.pop("ADMIN_PASSWORD", None)
        else:
            os.environ["ADMIN_PASSWORD"] = previous_password


def test_unlock_limit_ignores_spoofed_forwarded_for():
    previous_password = os.environ.get("ADMIN_PASSWORD")
    os.environ["ADMIN_PASSWORD"] = "toolkit-pass"
    try:
        from access_gate import _failures
        from app import create_app

        _failures.clear()
        client = create_app().test_client()
        for index in range(8):
            denied = client.post(
                "/api/unlock",
                json={"password": "wrong"},
                headers={"X-Forwarded-For": f"198.51.100.{index}"},
                environ_base={"REMOTE_ADDR": "203.0.113.10"},
            )
            assert denied.status_code == 401
        locked = client.post(
            "/api/unlock",
            json={"password": "wrong"},
            headers={"X-Forwarded-For": "198.51.100.99"},
            environ_base={"REMOTE_ADDR": "203.0.113.10"},
        )
        assert locked.status_code == 429
    finally:
        if previous_password is None:
            os.environ.pop("ADMIN_PASSWORD", None)
        else:
            os.environ["ADMIN_PASSWORD"] = previous_password


def test_azure_lockout_uses_platform_client_ip():
    previous_password = os.environ.get("ADMIN_PASSWORD")
    previous_site = os.environ.get("WEBSITE_SITE_NAME")
    os.environ["ADMIN_PASSWORD"] = "toolkit-pass"
    os.environ["WEBSITE_SITE_NAME"] = "malstar-azure"
    try:
        from access_gate import _failures
        from app import create_app

        _failures.clear()
        client = create_app().test_client()
        for _index in range(8):
            denied = client.post(
                "/api/unlock",
                json={"password": "wrong"},
                headers={"Client-Ip": "203.0.113.10:4444", "X-Forwarded-For": "198.51.100.1"},
                environ_base={"REMOTE_ADDR": "10.0.0.8"},
            )
            assert denied.status_code == 401
        locked = client.post(
            "/api/unlock",
            json={"password": "wrong"},
            headers={"Client-Ip": "203.0.113.10:4444"},
            environ_base={"REMOTE_ADDR": "10.0.0.8"},
        )
        assert locked.status_code == 429
        other = client.post(
            "/api/unlock",
            json={"password": "wrong"},
            headers={"Client-Ip": "203.0.113.11:5555"},
            environ_base={"REMOTE_ADDR": "10.0.0.8"},
        )
        assert other.status_code == 401
    finally:
        if previous_password is None:
            os.environ.pop("ADMIN_PASSWORD", None)
        else:
            os.environ["ADMIN_PASSWORD"] = previous_password
        if previous_site is None:
            os.environ.pop("WEBSITE_SITE_NAME", None)
        else:
            os.environ["WEBSITE_SITE_NAME"] = previous_site


def test_unlock_session_ends_when_password_changes():
    previous_password = os.environ.get("ADMIN_PASSWORD")
    os.environ["ADMIN_PASSWORD"] = "toolkit-pass"
    try:
        from app import create_app

        client = create_app().test_client()
        unlocked = client.post("/api/unlock", json={"password": "toolkit-pass"})
        assert unlocked.status_code == 200
        assert client.get("/api/leave-people").status_code == 200
        os.environ["ADMIN_PASSWORD"] = "rotated-pass"
        assert client.get("/api/leave-people").status_code == 401
    finally:
        if previous_password is None:
            os.environ.pop("ADMIN_PASSWORD", None)
        else:
            os.environ["ADMIN_PASSWORD"] = previous_password


def test_root_page_survives_a_cookie_before_migration():
    previous_password = os.environ.get("ADMIN_PASSWORD")
    previous_db = os.environ.get("DATABASE_PATH")
    os.environ["ADMIN_PASSWORD"] = "toolkit-pass"
    empty_db = TMP / "empty-before-migrate.db"
    if empty_db.exists():
        empty_db.unlink()
    os.environ["DATABASE_PATH"] = str(empty_db)
    try:
        import malstar_server
        from app import create_app

        malstar_server._migrated = False
        client = create_app().test_client()
        client.set_cookie("malstar_access", "stale-token")
        page = client.get("/")
        assert page.status_code == 200
        assert b"shared password" in page.data
    finally:
        if previous_password is None:
            os.environ.pop("ADMIN_PASSWORD", None)
        else:
            os.environ["ADMIN_PASSWORD"] = previous_password
        if previous_db is None:
            os.environ.pop("DATABASE_PATH", None)
        else:
            os.environ["DATABASE_PATH"] = previous_db
        import malstar_server
        malstar_server._migrated = False
        from db import migrate
        migrate()
        malstar_server._migrated = True


def test_published_app_stays_locked_without_password():
    previous_password = os.environ.get("ADMIN_PASSWORD")
    previous_app_id = os.environ.get("CURSOR_APP_ID")
    os.environ.pop("ADMIN_PASSWORD", None)
    os.environ["CURSOR_APP_ID"] = "app_test"
    try:
        from app import create_app

        client = create_app().test_client()
        blocked = client.get("/api/cases")
        assert blocked.status_code == 503
        page = client.get("/")
        assert page.status_code == 200
        assert b"locked until its password is set" in page.data
    finally:
        if previous_password is None:
            os.environ.pop("ADMIN_PASSWORD", None)
        else:
            os.environ["ADMIN_PASSWORD"] = previous_password
        if previous_app_id is None:
            os.environ.pop("CURSOR_APP_ID", None)
        else:
            os.environ["CURSOR_APP_ID"] = previous_app_id


def test_page_exception_keeps_the_gate_and_logs():
    previous_password = os.environ.get("ADMIN_PASSWORD")
    os.environ["ADMIN_PASSWORD"] = "toolkit-pass"
    try:
        from app import create_app

        app = create_app()

        @app.get("/boom-page")
        def boom_page():
            raise RuntimeError("page failed")

        client = app.test_client()
        signed_out = client.get("/boom-page")
        assert signed_out.status_code == 200
        assert b"shared password" in signed_out.data

        unlocked = client.post("/api/unlock", json={"password": "toolkit-pass"})
        assert unlocked.status_code == 200
        failed = client.get("/boom-page")
        assert failed.status_code == 500
        assert b"shared password" not in failed.data
    finally:
        if previous_password is None:
            os.environ.pop("ADMIN_PASSWORD", None)
        else:
            os.environ["ADMIN_PASSWORD"] = previous_password


if __name__ == "__main__":
    names = [name for name, value in list(globals().items()) if name.startswith("test_") and callable(value)]
    failed = 0
    for name in names:
        try:
            globals()[name]()
            print(f"PASS {name}")
        except Exception as error:
            failed += 1
            print(f"FAIL {name}: {error}")
    raise SystemExit(failed)
