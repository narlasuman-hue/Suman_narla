"""``python -m src.cli incidents ...``: find repeated incidents and track their fixes."""

from contextlib import closing
from pathlib import Path
from typing import Any, Dict, List, Optional

import click

from src.catalog.database import get_session, init_db
from src.incidents import service
from src.incidents.importer import IncidentImportError, read_file
from src.incidents.matching import DEFAULT_THRESHOLD

MAX_ERRORS_SHOWN = 10

threshold_option = click.option(
    "--threshold",
    type=click.FloatRange(0.1, 1.0),
    default=DEFAULT_THRESHOLD,
    show_default=True,
    help="How alike titles must be to count as a repeat. Only affects new incidents.",
)


@click.group()
def incidents():
    """Find repeated incidents, suggest fixes and check that they hold."""
    init_db()


@incidents.command("import")
@click.argument("file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--source", default="import", show_default=True, help="Name of the source system.")
@click.option("--date-format", help='For dates that are not ISO, e.g. "%d/%m/%Y %H:%M".')
@threshold_option
def import_command(file: Path, source: str, date_format: Optional[str], threshold: float):
    """Import a CSV or JSON export. Importing the same incident again updates it."""
    try:
        rows = read_file(file)
    except IncidentImportError as e:
        raise click.ClickException(str(e)) from e
    with closing(get_session()) as db:
        stats = service.import_incidents(db, rows, source, threshold, date_format)
    click.echo(f"{stats['created']} incidents added, {stats['updated']} updated")

    errors = stats["errors"]
    if errors:
        click.echo(f"{len(errors)} rows skipped:", err=True)
        for error in errors[:MAX_ERRORS_SHOWN]:
            click.echo(f"  {error}", err=True)
        if len(errors) > MAX_ERRORS_SHOWN:
            click.echo(f"  ... and {len(errors) - MAX_ERRORS_SHOWN} more", err=True)
        raise SystemExit(1)


@incidents.command("collect-jobs")
@threshold_option
def collect_jobs(threshold: float):
    """Record the catalog's failed job runs as incidents."""
    with closing(get_session()) as db:
        stats = service.collect_job_failures(db, threshold)
    click.echo(f"{stats['created']} failed runs added, {stats['updated']} updated")


@incidents.command()
@click.option("--days", type=click.IntRange(1, 3650), default=90, show_default=True)
@click.option("--min-count", type=click.IntRange(1), default=2, show_default=True)
@click.option("--service", "service_name", help="Only this service or job.")
@click.option("--output", type=click.Path(dir_okay=False, path_type=Path), help="Markdown file.")
def report(days: int, min_count: int, service_name: Optional[str], output: Optional[Path]):
    """Show repeated issues and suggested fixes, most worth fixing first."""
    with closing(get_session()) as db:
        text = render_report(service.recurring_report(db, days, min_count, service_name))
    if output:
        output.write_text(text + "\n", encoding="utf-8")
        click.echo(f"Report written to {output}")
    else:
        click.echo(text)


@incidents.command()
@click.argument("issue_id", type=int)
def show(issue_id: int):
    """Show one issue with all its incidents and fixes."""
    with closing(get_session()) as db:
        detail = service.issue_detail(db, issue_id)
    if detail is None:
        raise click.ClickException(f"No issue {issue_id}")
    lines = _render_issue(detail)
    lines += ["", "Fixes:"] if detail["fixes"] else []
    lines += [f"- {f['applied_at'][:10]}: {f['description']}" for f in detail["fixes"]]
    lines += ["", "Incidents:"]
    lines += [
        f"- {i['opened_at'][:16].replace('T', ' ')}  P{i['severity']}  "
        f"{i['external_id']}  {_line(i['title'])}"
        for i in detail["incidents"]
    ]
    click.echo("\n".join(lines))


@incidents.command()
@click.argument("issue_id", type=int)
@click.option("--note", required=True, help="What was changed.")
@click.option("--date", "applied_at", type=click.DateTime(), help="UTC. Default: now.")
def fix(issue_id: int, note: str, applied_at):
    """Record a permanent fix, so later reports show whether it held."""
    with closing(get_session()) as db:
        if service.record_fix(db, issue_id, note, applied_at) is None:
            raise click.ClickException(f"No issue {issue_id}")
        status = service.issue_detail(db, issue_id)["status"]
    click.echo(f"Fix recorded for issue {issue_id}. Status: {status}")


def render_report(report: Dict[str, Any]) -> str:
    """The report as Markdown that also reads well in a terminal."""
    lines = [
        f"# Recurring incidents, last {report['days']} days",
        "",
        f"- Incidents: {report['incidents']} "
        f"({report['previous_incidents']} in the {report['days']} days before)",
        f"- Repeats of an earlier incident: {report['repeat_incidents']} "
        f"({report['repeat_percent']}%)",
    ]
    if not report["issues"]:
        lines += ["", "No recurring issues found."]
    for issue in report["issues"]:
        lines += ["", *_render_issue(issue)]
    return "\n".join(lines)


def _render_issue(issue: Dict[str, Any]) -> List[str]:
    lines = [
        f"## Issue {issue['id']}: {_line(issue['title'])}",
        "",
        f"- Service: {_line(issue['service'])}",
        f"- Status: {issue['status']}",
        f"- Incidents: {issue['count']} (worst P{issue['worst_severity']}, "
        f"{issue['hours_lost']} hours to resolve in total)",
        f"- Seen: {issue['first_seen'][:10]} to {issue['last_seen'][:10]}",
    ]
    if issue["suggestions"]:
        lines += ["", "Suggestions:"]
        lines += [f"{n}. {_line(s)}" for n, s in enumerate(issue["suggestions"], start=1)]
    return lines


def _line(text: str) -> str:
    return " ".join(text.split())
