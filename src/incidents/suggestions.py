"""Suggest how to stop an issue from recurring.

Suggestions come from two places: the issue's own history (recorded root causes,
workarounds, timing, fixes that did not hold) and a small playbook of common
failure types. Each one states the evidence behind it.
"""

import re
from collections import Counter
from statistics import median
from typing import List, NamedTuple, Optional, Sequence

from src.catalog.models import Incident, IssueFix

JOB_RUN_SOURCE = "job_run"

MIN_FOR_TIMING = 4
TIMING_SHARE = 0.6
MIN_FOR_NOISE = 5
NOISE_MINUTES = 10


class Playbook(NamedTuple):
    category: str
    pattern: "re.Pattern[str]"
    advice: str


def _playbook(category: str, pattern: str, advice: str) -> Playbook:
    return Playbook(category, re.compile(pattern, re.IGNORECASE), advice)


# First match wins, so specific failures come before generic ones.
PLAYBOOKS = (
    _playbook(
        "certificate expiry",
        r"\b(certificate|cert|ssl|tls)\b",
        "Automate certificate renewal and alert 30 days before expiry.",
    ),
    _playbook(
        "bad input data",
        r"\bS0C7\b|not recognized|format mismatch|rejected \d+ records|stl_load_errors"
        r"|invalid (data|number|date)|conversion error",
        "Validate the input before the load: check types, record length and nulls, send bad rows "
        "to a reject table, and agree a data contract with the producer.",
    ),
    _playbook(
        "duplicate rows",
        r"\bduplicate\b|unique constraint|SQL0803N|ORA-00001",
        "Make the load safe to rerun: remove duplicates in staging and use MERGE/upsert on the "
        "business key instead of a plain INSERT.",
    ),
    _playbook(
        "storage space",
        r"\bS[BDE]37\b|\b(disk|filesystem|tablespace|temp segment|spool space)\b|no space left",
        "Add retention or cleanup for what fills the space, size it from the growth trend, and "
        "alert on days until full rather than a fixed percentage.",
    ),
    _playbook(
        "memory",
        r"\b(memory|oom|oomkilled|heap)\b|\bS(80A|878)\b",
        "Profile memory use over time to tell a leak from an undersized limit. Fix the leak, or "
        "resize and split the work into smaller partitions.",
    ),
    _playbook(
        "database locking",
        r"\b(deadlock|lock wait|lock timeout|blocking session)",
        "Find the competing statements, access tables in one consistent order, shorten "
        "transactions, and move conflicting batch jobs apart.",
    ),
    _playbook(
        "connection limits",
        r"connection pool|too many connections|connections? exhausted|max(imum)? connections",
        "Look for leaked connections and slow queries first, then set pool sizes so that all "
        "clients together stay under the server limit.",
    ),
    _playbook(
        "missing input or late upstream",
        r"\bS013\b|\b(file|dataset|input)\b.*\b(not found|missing)\b|missing (file|input|dataset)",
        "Trigger the job on data arrival instead of a fixed time, and alert the upstream owner "
        "when the input is late.",
    ),
    _playbook(
        "access or credentials",
        r"\bS913\b|\b(password|credentials?|permission denied|access denied|unauthori[sz]ed"
        r"|token expired|login failed)\b",
        "Use a managed service account with automated credential rotation, and alert before "
        "credentials expire.",
    ),
    _playbook(
        "network or DNS",
        r"\b(dns|network|packet loss|connection (refused|reset))\b|name resolution",
        "Check the network path and its redundancy, and add retries with backoff on the client.",
    ),
    _playbook(
        "timeout or slowness",
        r"\bS[35]22\b|\b(time[- ]?out|timed out|latency|slow|response time)\b",
        "Trace where the time goes, tune the slowest query or dependency, and set timeouts and "
        "retries from measured behaviour.",
    ),
    _playbook(
        "queue backlog",
        r"\b(queue|backlog|consumer lag)\b",
        "Scale consumers on queue depth, and route messages that keep failing to a dead-letter "
        "queue.",
    ),
    _playbook(
        "CPU load",
        r"\b(cpu|load average)\b",
        "Identify the process or query behind the peaks, then tune it, move it off-peak, or "
        "autoscale.",
    ),
    _playbook(
        "bad release or configuration",
        r"\b(deploy(ment)?|release|rollback|misconfigur\w*)\b",
        "Add a pre-release check that catches this failure, release gradually, and roll back "
        "automatically on errors.",
    ),
)

_WORKAROUND = re.compile(
    r"\b(restart\w*|reboot\w*|re-?ran|re-?run\w*|bounced|recycled|killed|cleared"
    r"|clean(ed|up)|deleted|purged|manual(ly)?)\b",
    re.IGNORECASE,
)


def find_playbook(text: Optional[str]) -> Optional[Playbook]:
    """The playbook for the failure type ``text`` describes, if any."""
    return next((p for p in PLAYBOOKS if text and p.pattern.search(text)), None)


def issue_playbook(title: str, incidents: Sequence[Incident]) -> Optional[Playbook]:
    """The playbook for an issue: from its title, else the most common in its incidents."""
    found = find_playbook(title)
    if found:
        return found
    matches = Counter(
        p
        for p in (find_playbook(f"{i.root_cause or ''} {i.description or ''}") for i in incidents)
        if p
    )
    return matches.most_common(1)[0][0] if matches else None


def suggest(
    title: str,
    incidents: Sequence[Incident],
    failed_fix: Optional[IssueFix] = None,
    since_fix: int = 0,
) -> List[str]:
    """Suggestions for one issue, the most specific to its history first."""
    suggestions = []
    if failed_fix:
        suggestions.append(
            f"The fix applied on {failed_fix.applied_at:%Y-%m-%d} did not hold "
            f'("{failed_fix.description}"): {since_fix} incident(s) since. '
            "Revisit the root cause before trying again."
        )
    suggestions.append(_root_cause(incidents))
    playbook = issue_playbook(title, incidents)
    if playbook:
        suggestions.append(f"Common fix for {playbook.category}: {playbook.advice}")
    optional = (_workaround(incidents), _timing(incidents), _noise(incidents))
    return suggestions + [s for s in optional if s]


def _root_cause(incidents: Sequence[Incident]) -> str:
    causes = [i.root_cause.strip() for i in incidents if i.root_cause and i.root_cause.strip()]
    if not causes:
        return (
            f"No root cause is recorded for any of the {len(incidents)} incidents. "
            "Do one root cause analysis for the group and assign an owner."
        )
    top, count = Counter(c.casefold() for c in causes).most_common(1)[0]
    shown = next(c for c in causes if c.casefold() == top)
    return f'Fix the recorded root cause: "{shown}" (named in {count} of {len(incidents)}).'


def _workaround(incidents: Sequence[Incident]) -> Optional[str]:
    resolutions = [i.resolution for i in incidents if i.resolution and i.resolution.strip()]
    workarounds = [r for r in resolutions if _WORKAROUND.search(r)]
    if len(workarounds) < 2 or len(workarounds) * 2 < len(resolutions):
        return None
    return (
        f"{len(workarounds)} of {len(resolutions)} recorded resolutions look like workarounds "
        f'(e.g. "{workarounds[-1].strip()}"). Automate the workaround as a stopgap, and raise a '
        "problem ticket for the permanent fix."
    )


def _timing(incidents: Sequence[Incident]) -> Optional[str]:
    # Scheduled jobs always fail at their scheduled hour, and date-only exports all read 00:00.
    times = [i.opened_at for i in incidents if i.source != JOB_RUN_SOURCE]
    if len(times) < MIN_FOR_TIMING or all(t.hour == t.minute == 0 for t in times):
        return None
    hour, count = Counter(t.hour for t in times).most_common(1)[0]
    if count < len(times) * TIMING_SHARE:
        return None
    return (
        f"{count} of {len(times)} started between {hour:02d}:00 and {hour:02d}:59 UTC. "
        "Check which batch jobs, backups or traffic peaks run then."
    )


def _noise(incidents: Sequence[Incident]) -> Optional[str]:
    minutes = [m for m in (duration_minutes(i) for i in incidents) if m is not None]
    low_severity = all(i.severity >= 3 for i in incidents)
    if len(minutes) < MIN_FOR_NOISE or not low_severity or median(minutes) > NOISE_MINUTES:
        return None
    return (
        f"Half of these cleared within {median(minutes):.0f} minutes at low severity. If nobody "
        "had to act, raise the alert threshold or make it wait longer before firing."
    )


def duration_minutes(incident: Incident) -> Optional[float]:
    """Minutes from open to resolved; ``None`` if unresolved or the times are inconsistent."""
    if incident.resolved_at is None or incident.resolved_at < incident.opened_at:
        return None
    return (incident.resolved_at - incident.opened_at).total_seconds() / 60
