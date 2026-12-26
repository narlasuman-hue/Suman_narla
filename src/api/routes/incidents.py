"""Recurring incident endpoints: import incidents, list repeats, record fixes."""

from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from src.catalog.database import get_db
from src.incidents import service
from src.incidents.importer import IncidentImportError, parse_export, to_naive_utc

router = APIRouter()

MAX_IMPORT_BYTES = 20 * 1024 * 1024


class FixRequest(BaseModel):
    description: str = Field(min_length=1)
    applied_at: Optional[datetime] = None  # Default: now


@router.post("/incidents", response_model=dict)
def import_incidents(
    rows: List[Dict[str, Any]],
    source: str = Query("import", min_length=1, max_length=100),
    db: Session = Depends(get_db),
):
    """Add or update incidents. Field names are matched as for file imports."""
    return service.import_incidents(db, rows, source)


@router.post("/incidents/import-file", response_model=dict)
def import_file(
    content: bytes = Body(media_type="application/octet-stream"),
    filename: str = Query(description="Its extension, .csv or .json, gives the format"),
    source: str = Query("import", min_length=1, max_length=100),
    date_format: Optional[str] = Query(None, description="strptime format for non-ISO dates"),
    db: Session = Depends(get_db),
):
    """Add or update incidents from an export file sent as the raw request body."""
    if len(content) > MAX_IMPORT_BYTES:
        raise HTTPException(status_code=413, detail="File is larger than 20 MB")
    try:
        rows = parse_export(filename, content)
    except IncidentImportError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return service.import_incidents(db, rows, source, date_format=date_format)


@router.post("/incidents/collect-job-failures", response_model=dict)
def collect_job_failures(db: Session = Depends(get_db)):
    """Record the catalog's failed job runs as incidents."""
    return service.collect_job_failures(db)


@router.get("/incidents/recurring", response_model=dict)
def list_recurring(
    days: int = Query(90, ge=1, le=3650),
    min_count: int = Query(2, ge=1),
    service_name: Optional[str] = Query(None, alias="service"),
    db: Session = Depends(get_db),
):
    """Repeated issues with suggested fixes, those most worth fixing first."""
    return service.recurring_report(db, days, min_count, service_name)


@router.get("/incidents/recurring/{issue_id}", response_model=dict)
def get_recurring(issue_id: int, db: Session = Depends(get_db)):
    """One issue with all its incidents and fixes."""
    detail = service.issue_detail(db, issue_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="Issue not found")
    return detail


@router.post("/incidents/recurring/{issue_id}/fixes", response_model=dict, status_code=201)
def add_fix(issue_id: int, request: FixRequest, db: Session = Depends(get_db)):
    """Record a permanent fix. Later incidents show whether it held."""
    applied_at = to_naive_utc(request.applied_at) if request.applied_at else None
    if service.record_fix(db, issue_id, request.description, applied_at) is None:
        raise HTTPException(status_code=404, detail="Issue not found")
    return service.issue_detail(db, issue_id)
