"""Store incidents, group repeats into issues and report on them."""

from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple

from sqlalchemy.orm import Session, joinedload, selectinload

from src.catalog.models import Incident, IssueFix, Job, JobExecution, RecurringIssue
from src.catalog.services.job_runs import RUN_FAILED
from src.incidents.importer import IncidentImportError, normalize_row
from src.incidents.matching import DEFAULT_THRESHOLD, Signature, signature, similarity
from src.incidents.suggestions import JOB_RUN_SOURCE, duration_minutes, issue_playbook, suggest

OPEN = "open"
RECURRED = "recurred"  # Incidents opened after the fix
VERIFYING = "verifying"  # No repeat yet, but too early to tell
FIXED = "fixed"
_NEEDS_ACTION = (OPEN, RECURRED)

MIN_QUIET_DAYS = 14
SEVERITY_WEIGHT = {1: 8, 2: 4, 3: 2, 4: 1, 5: 1}


def import_incidents(
    db: Session,
    rows: Iterable[Any],
    source: str = "import",
    threshold: float = DEFAULT_THRESHOLD,
    date_format: Optional[str] = None,
) -> Dict[str, Any]:
    """Add or update incidents from raw export rows. Unreadable rows are reported, not stored."""
    incidents, errors = [], []
    for position, row in enumerate(rows, start=1):
        try:
            incidents.append(normalize_row(row, date_format))
        except IncidentImportError as e:
            errors.append(f"row {position}: {e}")
    return {**_store(db, incidents, source, threshold), "errors": errors}


def collect_job_failures(db: Session, threshold: float = DEFAULT_THRESHOLD) -> Dict[str, Any]:
    """Record every failed job run in the catalog as an incident on that job."""
    runs = (
        db.query(JobExecution)
        .join(Job)
        .options(joinedload(JobExecution.job))
        .filter(JobExecution.status == RUN_FAILED)
    )
    incidents = []
    for run in runs:
        job, start = run.job, run.start_time
        seconds = run.duration_seconds
        incidents.append(
            {
                "external_id": f"{job.source_system}:{job.name}:{start.isoformat()}",
                "title": f"{job.name} failed: {run.error_message or 'no error message'}",
                "service": job.name,
                "severity": 3,
                # The run's end is when it failed, not when it was resolved.
                "opened_at": run.end_time or start + timedelta(seconds=seconds or 0),
            }
        )
    return {**_store(db, incidents, JOB_RUN_SOURCE, threshold), "errors": []}


def _store(
    db: Session, rows: List[Dict[str, Any]], source: str, threshold: float
) -> Dict[str, int]:
    known = {i.external_id: i for i in db.query(Incident).filter(Incident.source == source)}
    candidates: Dict[str, List[Tuple[Signature, RecurringIssue]]] = defaultdict(list)
    for issue in db.query(RecurringIssue).order_by(RecurringIssue.id):
        candidates[issue.service.casefold()].append((signature(issue.title), issue))

    stats = {"created": 0, "updated": 0}
    for row in sorted(rows, key=lambda r: r["opened_at"]):
        incident = known.get(row["external_id"])
        if incident:
            # Keep the issue it is in, and keep values that the new export leaves blank.
            for field, value in row.items():
                if value is not None:
                    setattr(incident, field, value)
            stats["updated"] += 1
            continue
        issue = _find_or_create_issue(db, candidates[row["service"].casefold()], row, threshold)
        incident = Incident(source=source, issue=issue, **row)
        db.add(incident)
        known[row["external_id"]] = incident
        stats["created"] += 1
    db.commit()
    return stats


def _find_or_create_issue(
    db: Session,
    candidates: List[Tuple[Signature, RecurringIssue]],
    row: Dict[str, Any],
    threshold: float,
) -> RecurringIssue:
    sig = signature(row["title"])
    score, best = max(
        ((similarity(sig, other), issue) for other, issue in candidates),
        key=lambda pair: pair[0],
        default=(0.0, None),
    )
    if best is not None and score >= threshold:
        return best
    issue = RecurringIssue(title=row["title"], service=row["service"])
    db.add(issue)
    candidates.append((sig, issue))
    return issue


def record_fix(
    db: Session, issue_id: int, description: str, applied_at: Optional[datetime] = None
) -> Optional[IssueFix]:
    """Record a permanent fix; the latest recorded one counts. ``None`` if no such issue."""
    if db.get(RecurringIssue, issue_id) is None:
        return None
    fix = IssueFix(
        issue_id=issue_id, description=description, applied_at=applied_at or datetime.utcnow()
    )
    db.add(fix)
    db.commit()
    return fix


def recurring_report(
    db: Session,
    days: int = 90,
    min_count: int = 2,
    service: Optional[str] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Issues that repeated in the last ``days`` days, those most worth fixing first."""
    now = now or datetime.utcnow()
    start = now - timedelta(days=days)
    previous_start = start - timedelta(days=days)

    issues, total, previous, repeats = [], 0, 0, 0
    query = db.query(RecurringIssue).options(
        selectinload(RecurringIssue.incidents), selectinload(RecurringIssue.fixes)
    )
    for issue in query:
        if service and issue.service.casefold() != service.casefold():
            continue
        in_window = [i for i in issue.incidents if start <= i.opened_at <= now]
        total += len(in_window)
        previous += sum(previous_start <= i.opened_at < start for i in issue.incidents)
        repeats += max(len(in_window) - 1, 0)
        if not in_window:
            continue
        summary = _summarize(issue, in_window, now)
        if len(in_window) >= min_count or summary["status"] == RECURRED:
            issues.append(summary)

    issues.sort(key=lambda s: (s["status"] not in _NEEDS_ACTION, -s["score"], s["id"]))
    return {
        "days": days,
        "incidents": total,
        "previous_incidents": previous,
        "repeat_incidents": repeats,
        "repeat_percent": round(100 * repeats / total) if total else 0,
        "issues": issues,
    }


def issue_detail(
    db: Session, issue_id: int, now: Optional[datetime] = None
) -> Optional[Dict[str, Any]]:
    """One issue over its whole history, with its incidents and fixes."""
    issue = db.get(RecurringIssue, issue_id)
    if issue is None:
        return None
    return {
        **_summarize(issue, issue.incidents, now or datetime.utcnow()),
        "fixes": [
            {"description": f.description, "applied_at": f.applied_at.isoformat()}
            for f in issue.fixes
        ],
        "incidents": [
            {
                "source": i.source,
                "external_id": i.external_id,
                "title": i.title,
                "severity": i.severity,
                "opened_at": i.opened_at.isoformat(),
                "resolved_at": i.resolved_at.isoformat() if i.resolved_at else None,
                "root_cause": i.root_cause,
                "resolution": i.resolution,
            }
            for i in issue.incidents
        ],
    }


def _summarize(issue: RecurringIssue, incidents: List[Incident], now: datetime) -> Dict[str, Any]:
    status, since_fix = _status(issue, now)
    minutes = [m for m in (duration_minutes(i) for i in incidents) if m is not None]
    playbook = issue_playbook(issue.title, incidents)
    fix = issue.fixes[-1] if issue.fixes else None
    return {
        "id": issue.id,
        "title": issue.title,
        "service": issue.service,
        "category": playbook.category if playbook else None,
        "status": status,
        "count": len(incidents),
        "score": sum(SEVERITY_WEIGHT[i.severity] for i in incidents),
        "worst_severity": min(i.severity for i in incidents),
        "first_seen": min(i.opened_at for i in incidents).isoformat(),
        "last_seen": max(i.opened_at for i in incidents).isoformat(),
        "hours_lost": round(sum(minutes) / 60, 1),
        "incidents_since_fix": since_fix if fix else None,
        # Nothing to suggest while a fix is holding.
        "suggestions": suggest(
            issue.title, incidents, fix if status == RECURRED else None, since_fix
        )
        if status in _NEEDS_ACTION
        else [],
    }


def _status(issue: RecurringIssue, now: datetime) -> Tuple[str, int]:
    """Status of an issue and the number of incidents since its latest fix."""
    if not issue.fixes:
        return OPEN, 0
    applied = issue.fixes[-1].applied_at
    since = sum(i.opened_at > applied for i in issue.incidents)
    if since:
        return RECURRED, since
    # Call it fixed only after a quiet spell twice as long as the usual gap between incidents.
    before = [i.opened_at for i in issue.incidents]
    gap_days = (max(before) - min(before)).total_seconds() / 86400 / max(len(before) - 1, 1)
    quiet_days = max(MIN_QUIET_DAYS, 2 * gap_days)
    return (FIXED if now - applied >= timedelta(days=quiet_days) else VERIFYING), 0
