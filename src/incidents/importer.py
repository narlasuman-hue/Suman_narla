"""Read incidents from CSV/JSON exports, whatever the ticketing system calls its columns."""

import csv
import io
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

# Accepted column names, compared in lower case with punctuation as "_".
COLUMNS = {
    "external_id": ("id", "number", "incident_id", "incident_number", "ticket_id", "key",
                    "issue_key", "event_id", "alert_id"),
    "title": ("title", "short_description", "summary", "subject", "name", "message"),
    "description": ("description", "details", "body"),
    "service": ("service", "business_service", "application", "cmdb_ci", "configuration_item",
                "component", "job_name", "host"),
    "severity": ("severity", "priority", "urgency", "impact"),
    "opened_at": ("opened_at", "opened", "created_at", "created", "created_on", "start_time",
                  "started_at", "sys_created_on", "timestamp"),
    "resolved_at": ("resolved_at", "resolved", "closed_at", "closed", "end_time", "ended_at"),
    "root_cause": ("root_cause", "cause", "rca"),
    "resolution": ("resolution", "resolution_notes", "close_notes", "fix"),
}  # fmt: skip

_SEVERITY_WORDS = {
    "critical": 1, "highest": 1, "blocker": 1, "high": 2, "major": 2, "medium": 3, "moderate": 3,
    "warning": 3, "low": 4, "minor": 4, "lowest": 5, "info": 5, "planning": 5,
}  # fmt: skip
_LIST_KEYS = ("incidents", "issues", "records", "result", "data")


class IncidentImportError(ValueError):
    """A file or row cannot be read as incidents."""


def read_file(path: Path) -> List[Any]:
    """Raw rows of a ``.csv`` or ``.json`` export."""
    return parse_export(path.name, path.read_bytes())


def parse_export(name: str, raw: bytes) -> List[Any]:
    """Raw rows of an export's content; the extension of ``name`` gives the format."""
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        content = raw.decode("cp1252", errors="replace")  # Common for exports made on Windows

    suffix = Path(name).suffix.lower()
    if suffix == ".csv":
        return list(csv.DictReader(io.StringIO(content, newline="")))
    if suffix != ".json":
        raise IncidentImportError(f"{name}: use a .csv or .json file")
    try:
        data = json.loads(content)
    except json.JSONDecodeError as e:
        raise IncidentImportError(f"{name}: invalid JSON ({e})") from e
    if isinstance(data, dict):
        data = next((data[k] for k in _LIST_KEYS if isinstance(data.get(k), list)), None)
    if not isinstance(data, list):
        raise IncidentImportError(f"{name}: expected a list of incidents")
    return data


def normalize_row(row: Any, date_format: Optional[str] = None) -> Dict[str, Any]:
    """Map a raw row to ``Incident`` fields, or raise ``IncidentImportError``."""
    if not isinstance(row, dict):
        raise IncidentImportError("not an object with named fields")
    values = {
        re.sub(r"[^a-z0-9]+", "_", str(k).lower()).strip("_"): _text(v) for k, v in row.items()
    }
    fields: Dict[str, Any] = {
        field: next((values[name] for name in names if values.get(name)), None)
        for field, names in COLUMNS.items()
    }
    missing = [f for f in ("external_id", "title", "opened_at") if not fields[f]]
    if missing:
        accepted = "; ".join(f"{f} (or {', '.join(COLUMNS[f][:4])})" for f in missing)
        raise IncidentImportError(f"missing {accepted}")

    fields["service"] = fields["service"] or "unknown"
    fields["severity"] = parse_severity(fields["severity"])
    fields["opened_at"] = parse_datetime(fields["opened_at"], date_format)
    if fields["resolved_at"]:
        fields["resolved_at"] = parse_datetime(fields["resolved_at"], date_format)
    return fields


def _text(value: Any) -> str:
    """Plain text of a field; nested objects use their display name."""
    if isinstance(value, dict):
        keys = ("display_value", "summary", "name", "value")
        value = next((value[k] for k in keys if value.get(k)), "")
    return "" if value is None else str(value).strip()


def parse_severity(value: Optional[str]) -> int:
    """1 (critical) to 5 from ``P1``, ``SEV2``, ``3 - Moderate``, ``High``...; default 3."""
    if not value:
        return 3
    digit = re.search(r"(?<!\d)[1-5](?!\d)", value)
    if digit:
        return int(digit.group())
    words = re.findall(r"[a-z]+", value.lower())
    return next((_SEVERITY_WORDS[w] for w in words if w in _SEVERITY_WORDS), 3)


def parse_datetime(value: str, date_format: Optional[str] = None) -> datetime:
    """Parse a time to naive UTC. Without an offset it is taken as UTC already."""
    try:
        if date_format:
            parsed = datetime.strptime(value, date_format)
        else:
            parsed = datetime.fromisoformat(re.sub(r"[zZ]$", "+00:00", value))
    except ValueError as e:
        expected = date_format or "ISO, e.g. 2026-01-31 14:05; set a date format for others"
        raise IncidentImportError(f"cannot read date {value!r} (expected {expected})") from e
    return to_naive_utc(parsed)


def to_naive_utc(value: datetime) -> datetime:
    """The catalog stores naive UTC times."""
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)
