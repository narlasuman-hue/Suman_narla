"""Tests for recurring incident detection, suggestions and fix tracking."""

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from click.testing import CliRunner
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from src.api.main import app
from src.catalog.database import get_db
from src.catalog.models import Base, Incident, Job, JobExecution
from src.incidents import cli as incidents_cli
from src.incidents import service
from src.incidents.importer import (
    IncidentImportError,
    normalize_row,
    parse_datetime,
    parse_severity,
    read_file,
)
from src.incidents.matching import DEFAULT_THRESHOLD, signature, similarity

SAMPLE = Path(__file__).parent.parent / "samples" / "sample_incidents.csv"
NOW = datetime(2026, 12, 20)


def _rows(*days, title="Disk full on etl-01", **extra):
    """One incident per number of days before NOW."""
    return [
        {
            "id": f"{title}-{d}",
            "title": title,
            "service": "etl",
            "opened_at": (NOW - timedelta(days=d)).isoformat(),
            **extra,
        }
        for d in days
    ]


def _only_issue(db, **kwargs):
    issues = service.recurring_report(db, now=NOW, **kwargs)["issues"]
    assert len(issues) == 1
    return issues[0]


@pytest.mark.parametrize(
    "a, b",
    [
        ("Disk full on web-01 at 95%", "ALERT: Disk full on web-02 at 97%"),
        ("Checkout HTTP 500 errors", "Checkout HTTP 500 error"),
        ("wf_sales failed: ORA-01652: unable to extend", "ORA-01652 in nightly load"),
        ("ABEND S0C7 in CRDTXN01", "CRDTXN01 abended S0C7 step 3"),
    ],
)
def test_similarity_same_problem(a, b):
    assert similarity(signature(a), signature(b)) >= DEFAULT_THRESHOLD


@pytest.mark.parametrize(
    "a, b",
    [
        ("Checkout API returning HTTP 500 errors", "Checkout API returning HTTP 404 errors"),
        ("High CPU usage above threshold now", "High memory usage above threshold now"),
        ("CRDTXN01 failed: ABEND S0C7", "CRDTXN01 failed: ABEND SB37"),
        ("TDLNSLD1 failed: CC 0008", "TDLNSLD1 failed: CC 0012"),
        ("12345", "67890"),
    ],
)
def test_similarity_different_problems(a, b):
    assert similarity(signature(a), signature(b)) < DEFAULT_THRESHOLD


@pytest.mark.parametrize(
    "value, expected",
    [("P1", 1), ("SEV2", 2), ("3 - Moderate", 3), ("High", 2), ("", 3), (None, 3), ("odd", 3)],
)
def test_parse_severity(value, expected):
    assert parse_severity(value) == expected


def test_parse_datetime_converts_to_utc():
    assert parse_datetime("2026-01-31T10:00:00+05:30") == datetime(2026, 1, 31, 4, 30)
    assert parse_datetime("2026-01-31T10:00:00Z") == datetime(2026, 1, 31, 10)
    assert parse_datetime("31/01/2026", "%d/%m/%Y") == datetime(2026, 1, 31)
    with pytest.raises(IncidentImportError):
        parse_datetime("31/01/2026")


def test_normalize_row_nested_json_fields():
    row = normalize_row(
        {
            "id": "Q1",
            "title": "Down",
            "created_at": "2026-01-01T00:00:00Z",
            "service": {"id": "S", "summary": "Payments"},
            "urgency": "high",
        }
    )
    assert (row["service"], row["severity"]) == ("Payments", 2)


def test_read_file_json_wrapper_and_windows_csv(tmp_path):
    wrapped = tmp_path / "a.json"
    wrapped.write_text(json.dumps({"incidents": [{"id": 1}]}))
    assert read_file(wrapped) == [{"id": 1}]
    windows = tmp_path / "b.csv"
    windows.write_bytes("id,title\n1,Caf\u00e9 down\n".encode("cp1252"))
    assert read_file(windows)[0]["title"] == "Caf\u00e9 down"


def test_import_sample_groups_repeats(db):
    stats = service.import_incidents(db, read_file(SAMPLE))
    assert stats == {"created": 16, "updated": 0, "errors": []}
    report = service.recurring_report(db, now=NOW)
    assert [(i["service"], i["count"]) for i in report["issues"]] == [
        ("checkout-api", 3),
        ("etl-server", 5),
        ("reporting", 5),
    ]
    assert (report["incidents"], report["repeat_incidents"]) == (16, 10)


def test_suggestions_state_evidence(db):
    service.import_incidents(db, read_file(SAMPLE))
    issues = {i["service"]: i for i in service.recurring_report(db, now=NOW)["issues"]}
    disk = "\n".join(issues["etl-server"]["suggestions"])
    assert '"Log rotation disabled" (named in 3 of 5)' in disk
    assert "5 of 5 recorded resolutions look like workarounds" in disk
    assert "between 02:00 and 02:59" in disk
    assert "storage space" in disk
    cpu = "\n".join(issues["reporting"]["suggestions"])
    assert "No root cause" in cpu
    assert "raise the alert threshold" in cpu
    assert "workaround" not in cpu


def test_import_again_updates_without_blanking(db):
    row = _rows(5, root_cause="Log rotation off")[0]
    service.import_incidents(db, [row])
    stats = service.import_incidents(db, [{**row, "root_cause": "", "resolution": "Fixed"}])
    assert (stats["created"], stats["updated"]) == (0, 1)
    incident = db.query(Incident).one()
    assert (incident.root_cause, incident.resolution) == ("Log rotation off", "Fixed")


def test_import_same_id_twice_in_one_file(db):
    assert service.import_incidents(db, _rows(5, 5))["updated"] == 1


def test_import_reports_bad_rows_and_keeps_good_ones(db):
    rows = [*_rows(5), {"title": "no id"}, {**_rows(4)[0], "opened_at": "soon"}, "text"]
    stats = service.import_incidents(db, rows)
    assert stats["created"] == 1
    assert [e.split(":")[0] for e in stats["errors"]] == ["row 2", "row 3", "row 4"]


def test_same_title_on_other_service_is_another_issue(db):
    service.import_incidents(db, _rows(5, 6) + [{**_rows(7)[0], "service": "web"}])
    assert _only_issue(db)["count"] == 2


def test_fix_status_verifying_then_fixed(db):
    service.import_incidents(db, _rows(40, 45, 50))
    issue_id = _only_issue(db)["id"]
    service.record_fix(db, issue_id, "Added logrotate", NOW - timedelta(days=5))
    issue = _only_issue(db)
    assert (issue["status"], issue["suggestions"]) == ("verifying", [])
    service.record_fix(db, issue_id, "Added logrotate", NOW - timedelta(days=30))
    assert _only_issue(db)["status"] == "fixed"


def test_fix_status_recurred_after_new_incident(db):
    service.import_incidents(db, _rows(100, 110))
    issue_id = _only_issue(db, days=120)["id"]
    service.record_fix(db, issue_id, "Bigger disk", NOW - timedelta(days=60))
    service.import_incidents(db, _rows(10))
    issue = _only_issue(db)  # One incident in the window is enough after a failed fix
    assert (issue["status"], issue["incidents_since_fix"]) == ("recurred", 1)
    assert "did not hold" in issue["suggestions"][0]


def test_report_compares_with_previous_period(db):
    service.import_incidents(db, _rows(1, 2, 35, 40, 45))
    report = service.recurring_report(db, days=30, now=NOW)
    assert (report["incidents"], report["previous_incidents"]) == (2, 3)


def test_collect_job_failures_once(db):
    job = Job(name="CRDTXN01", source_system="MAINFRAME")
    for days, status, error in (
        (1, "FAILED", "ABEND S0C7"),
        (2, "SUCCESS", None),
        (3, "FAILED", "ABEND S0C7"),
        (4, "FAILED", "ABEND SB37"),
    ):
        job.executions.append(
            JobExecution(
                start_time=NOW - timedelta(days=days),
                status=status,
                duration_seconds=60,
                error_message=error,
            )
        )
    db.add(job)
    db.flush()
    assert service.collect_job_failures(db)["created"] == 3
    assert service.collect_job_failures(db)["created"] == 0
    issue = _only_issue(db)
    assert (issue["service"], issue["count"], issue["category"]) == (
        "CRDTXN01",
        2,
        "bad input data",
    )


@pytest.fixture
def client(tmp_path):
    """API client with one session per request, as in production."""
    engine = create_engine(f"sqlite:///{tmp_path / 'api.db'}")
    Base.metadata.create_all(engine)

    def override_get_db():
        with sessionmaker(bind=engine)() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_api_flow(client):
    now = datetime.utcnow()
    rows = [
        {
            "id": str(d),
            "title": "Disk full",
            "service": "etl",
            "opened_at": (now - timedelta(days=d)).isoformat(),
        }
        for d in (3, 5)
    ]
    assert client.post("/api/v1/incidents", json=rows).json()["created"] == 2
    issue = client.get("/api/v1/incidents/recurring?service=ETL").json()["issues"][0]
    url = f"/api/v1/incidents/recurring/{issue['id']}"
    assert len(client.get(url).json()["incidents"]) == 2

    response = client.post(f"{url}/fixes", json={"description": "Added logrotate"})
    assert (response.status_code, response.json()["status"]) == (201, "verifying")
    assert client.post(f"{url}/fixes", json={"description": ""}).status_code == 422
    assert client.get("/api/v1/incidents/recurring/999999").status_code == 404
    assert client.post(
        "/api/v1/incidents/recurring/999999/fixes", json={"description": "x"}
    ).status_code == 404  # fmt: skip


def test_api_import_file(client):
    def upload(name, content, **params):
        return client.post(
            "/api/v1/incidents/import-file",
            params={"filename": name, **params},
            content=content,
            headers={"Content-Type": "application/octet-stream"},
        )

    assert upload("export.CSV", SAMPLE.read_bytes()).json()["created"] == 16
    result = upload("a.csv", b"id,title,opened\n1,Down,31/01/2026\n", date_format="%d/%m/%Y")
    assert result.json() == {"created": 1, "updated": 0, "errors": []}
    assert upload("a.xlsx", b"x").status_code == 400
    assert upload("a.json", b"{").status_code == 400


@pytest.fixture
def run_cli(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'incidents.db'}")
    monkeypatch.setattr(incidents_cli, "init_db", lambda: Base.metadata.create_all(engine))
    monkeypatch.setattr(incidents_cli, "get_session", sessionmaker(bind=engine))
    return lambda *args: CliRunner().invoke(incidents_cli.incidents, [str(a) for a in args])


def test_cli_flow(run_cli, tmp_path):
    result = run_cli("import", SAMPLE)
    assert (result.exit_code, "16 incidents added" in result.output) == (0, True)
    output = tmp_path / "report.md"
    assert run_cli("report", "--days", 3650, "--output", output).exit_code == 0
    assert "Log rotation disabled" in output.read_text()
    result = run_cli("fix", 1, "--note", "Enabled log rotation", "--date", "2026-11-20")
    assert "Status: recurred" in result.output
    assert "Enabled log rotation" in run_cli("show", 1).output
    assert run_cli("show", 999).exit_code == 1


def test_cli_import_errors(run_cli, tmp_path):
    bad = tmp_path / "bad.csv"
    bad.write_text("id,title,opened\n1,Down,31/01/2026\n")
    result = run_cli("import", bad)
    assert (result.exit_code, "row 1: cannot read date" in result.output) == (1, True)
    assert run_cli("import", bad, "--date-format", "%d/%m/%Y").exit_code == 0
    wrong = tmp_path / "bad.txt"
    wrong.write_text("x")
    assert run_cli("import", wrong).exit_code == 1
