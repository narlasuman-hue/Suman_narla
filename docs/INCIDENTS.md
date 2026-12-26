# Recurring Incidents

Finds incidents that keep coming back, suggests how to stop them, and checks whether the fix held.

## Try it

The catalog database is used (`DATABASE_URL`). To try it without PostgreSQL:

```bash
export DATABASE_URL=sqlite:///incidents.db   # Windows: set DATABASE_URL=sqlite:///incidents.db
python -m src.cli incidents import samples/sample_incidents.csv
python -m src.cli incidents report
```

## Web page

Open **Recurring Incidents** (`/incidents`) in the web app to import a file, collect failed job
runs, review issues and record fixes. The commands below do the same from a terminal.

## Workflow

1. **Load incidents**, again whenever there is new data. An incident that is already stored is
   updated, not duplicated.
   ```bash
   python -m src.cli incidents import export.csv --source servicenow
   python -m src.cli incidents collect-jobs    # failed job runs already in the catalog
   ```
   Use the same `--source` for the same system every time. If your ticketing system also opens
   tickets for failed jobs, use only one of the two commands, or those failures count twice.
2. **Review** what repeats. Add `--output report.md` to share it.
   ```bash
   python -m src.cli incidents report --days 90
   python -m src.cli incidents show 1
   ```
3. **Fix** the cause, and record what you changed.
   ```bash
   python -m src.cli incidents fix 1 --note "Enabled log rotation" --date 2026-11-20
   ```
4. **Check** later reports for the status of the issue:

| Status | Meaning |
|---|---|
| `open` | No fix recorded |
| `verifying` | No repeat since the fix, but too early to tell |
| `fixed` | Quiet for at least 14 days and twice the usual gap between incidents |
| `recurred` | Incidents were opened after the fix, so it did not hold |

## Input files

CSV, or JSON holding a list of incidents. Common column names are recognised, including
those of ServiceNow and Jira exports; the full list is `COLUMNS` in `src/incidents/importer.py`.

| Field | Required | Example column names |
|---|---|---|
| Id | yes | `id`, `number`, `issue key` |
| Title | yes | `title`, `short description`, `summary` |
| Opened | yes | `opened`, `created`, `start time` |
| Service | no, but repeats are only matched within one service | `service`, `configuration item`, `component` |
| Severity | no (default 3) | `priority`, `severity`, `urgency` |
| Resolved, root cause, resolution | no, but they improve the suggestions | `resolved`, `cause`, `close notes` |

Dates must be ISO (`2026-01-31 14:05`), or pass `--date-format "%d/%m/%Y %H:%M"`. Times without an
offset are read as UTC. Rows that cannot be read are listed and skipped, and the command exits
with 1.

## How it works

- **Grouping:** two incidents are the same issue when they are on the same service and their
  titles share at least 60% of their words (`--threshold`). Host numbers, ids and percentages are
  ignored. Different error codes (`S0C7` and `SB37`, HTTP 500 and 404) or failure types (CPU and
  memory) are never grouped; the same abend, Oracle or DB2 code always is.
- **Suggestions:** rules, not AI. They use the recorded root causes, repeated workarounds such
  as restarts, time of day, short low-severity alerts, fixes that did not hold, and a playbook for
  common failure types (`PLAYBOOKS` in `src/incidents/suggestions.py`, meant to be extended).
- **Order:** issues needing action first, then by the severity-weighted number of incidents
  (P1 = 8, P2 = 4, P3 = 2, P4 and P5 = 1).

An incident stays in the issue it was first put in, so issue numbers are stable. There is no
command yet to merge or split issues.

## API

| Endpoint | Purpose |
|---|---|
| `POST /api/v1/incidents?source=` | Import a JSON list of incidents |
| `POST /api/v1/incidents/import-file?filename=&source=&date_format=` | Import a CSV or JSON file sent as the request body |
| `POST /api/v1/incidents/collect-job-failures` | Record failed job runs |
| `GET /api/v1/incidents/recurring?days=90&min_count=2&service=` | Report |
| `GET /api/v1/incidents/recurring/{id}` | One issue with its incidents and fixes |
| `POST /api/v1/incidents/recurring/{id}/fixes` | Record a fix: `{"description": "...", "applied_at": "..."}` |
