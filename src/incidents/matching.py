"""Decide whether two incident titles on the same service describe the same problem."""

import re
from typing import FrozenSet, NamedTuple, Optional

from src.incidents.suggestions import find_playbook

DEFAULT_THRESHOLD = 0.6

# Codes that name one specific error: abends, Oracle and DB2 errors.
_ERROR_CODE = re.compile(
    r"\b(ORA-\d+|SQL\d{4}N|S(?:0C[0-9A-F]|[BDE]37|\d[0-9A-F]{2})|U\d{4})\b", re.IGNORECASE
)
# Codes too general to prove a match, but different values mean different problems.
_STATUS_CODE = re.compile(
    r"\b(?:http|status|rc|cc|return code|condition code)[\s:=]*(\d{1,4})\b|\b([45]\d\d) errors?\b",
    re.IGNORECASE,
)
_WORD = re.compile(r"[^\W_]+")
_IGNORED = frozenset(
    "a an and at by for from has in is of on or the to was with "
    "alert critical incident resolved triggered urgent warning".split()
)


class Signature(NamedTuple):
    text: str
    words: FrozenSet[str]
    error_codes: FrozenSet[str]
    status_codes: FrozenSet[int]
    category: Optional[str]


def signature(title: str) -> Signature:
    """Reduce a title to what identifies the problem.

    Words containing digits (hosts, ids, dates, percentages) vary between
    occurrences of one problem, so they are dropped. Error codes are kept apart.
    """
    words = (w.lower() for w in _WORD.findall(title))
    playbook = find_playbook(title)
    return Signature(
        text=title.strip().casefold(),
        words=frozenset(
            w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w
            for w in words
            if w not in _IGNORED and not any(c.isdigit() for c in w)
        ),
        error_codes=frozenset(c.upper() for c in _ERROR_CODE.findall(title)),
        status_codes=frozenset(int(a or b) for a, b in _STATUS_CODE.findall(title)),
        category=playbook.category if playbook else None,
    )


def similarity(a: Signature, b: Signature) -> float:
    """How alike two titles are, from 0 (different problems) to 1 (same problem)."""
    if a.text == b.text:
        return 1.0
    if a.error_codes and b.error_codes:
        return 1.0 if a.error_codes & b.error_codes else 0.0
    if a.status_codes and b.status_codes and not a.status_codes & b.status_codes:
        return 0.0
    if a.category and b.category and a.category != b.category:
        return 0.0
    if not a.words or not b.words:
        return 0.0
    return len(a.words & b.words) / len(a.words | b.words)
