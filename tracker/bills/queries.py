"""Bill permalink and audit-trail queries."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from beacon_contract.v1 import (
    UNOBSERVED,
    ComplianceLabel,
    ProvisionalReason,
    RequirementId,
    RequirementStatus,
    StepRole,
)
from tracker.db import Connection
from tracker.display import (
    CHIP_CLASS,
    CHIP_TEXT,
    DUE_ROLES,
    REASON_TEXT,
    REQUIREMENT_TEXT,
    ROLE_TEXT,
    clause_long,
    clause_short,
)

ClauseKey = tuple[str, str, int | None, str]
_REQUIREMENT_ORDER = {r: i for i, r in enumerate(RequirementId)}
_SEGMENT_ID = re.compile(
    rf"(\d{{3}})/[HS]\d+:[HSJ]\d+:(?:\d{{4}}-\d{{2}}-\d{{2}}|{UNOBSERVED})", re.ASCII
)


@dataclass(frozen=True)
class BillRef:
    session: int
    bill_id: str
    as_of: datetime


@dataclass(frozen=True)
class SegmentRef:
    """A live bill segment and the finding currently published for it."""

    tenure_id: str
    session: int
    bill_id: str
    committee_id: str
    committee_name: str
    label: ComplianceLabel
    as_of: datetime


@dataclass(frozen=True)
class BillTitle:
    bill_id: str
    title: str | None


@dataclass(frozen=True)
class Cite:
    short: str
    long: str
    text: str
    superseded: bool


@dataclass(frozen=True)
class Step:
    value: date | None
    description: str
    role: str | None
    is_due: bool
    cite: Cite | None


@dataclass(frozen=True)
class EvidenceView:
    source: str
    occurred_on: date | None
    text: str
    url: str | None
    observation_id: str
    row_index: int | None


@dataclass(frozen=True)
class RequirementView:
    requirement: RequirementId
    name: str
    chip_text: str
    chip_css: str
    reason: str | None
    detail: str
    due: date | None
    resolves_on: date | None
    completed_on: date | None
    steps: list[Step]
    evidence: list[EvidenceView]
    superseded_rule: bool


@dataclass(frozen=True)
class HistoryEntry:
    changed_at: datetime
    from_label: str | None
    to_label: str | None
    requirements: list[str]


@dataclass(frozen=True)
class Provenance:
    tenure_id: str
    push_id: str
    evaluation_run_id: str
    ruleset: str
    as_of: datetime
    input_fingerprint: str
    observations: list[str]


@dataclass(frozen=True)
class Audit:
    requirements: list[RequirementView]
    history: list[HistoryEntry]
    provenance: Provenance


def live_bills(conn: Connection) -> list[BillRef]:
    """Every bill that has a page: one with live segments or referrals that owed nothing.

    as_of is the newest data date among the committees the bill's page draws on.
    """
    rows = conn.execute(
        "SELECT session, bill_id, max(as_of) AS as_of FROM ("
        "  SELECT t.session, t.bill_id, cc.as_of FROM current_tenures t"
        "  JOIN committee_current cc USING (session, committee_id)"
        "  UNION ALL SELECT cc.session, n.bill_id, cc.as_of FROM committee_current cc"
        "  JOIN no_requirement_tenures n"
        "    ON n.run_id = cc.run_id AND n.committee_id = cc.committee_id"
        ") b GROUP BY session, bill_id ORDER BY session, bill_id"
    ).fetchall()
    return [BillRef(r["session"], r["bill_id"], r["as_of"]) for r in rows]


RANGE_SIZE = 500

# One row per live segment or owed-nothing referral of a session's bills; each bill has a page.
_SESSION_BILLS = """
SELECT bill_id, bill_num, title FROM current_tenures WHERE session = %(session)s
UNION ALL
SELECT n.bill_id, substring(n.bill_id FROM 2)::int, b.title
FROM committee_current cc
JOIN no_requirement_tenures n ON n.run_id = cc.run_id AND n.committee_id = cc.committee_id
JOIN run_bills b ON b.run_id = n.run_id AND b.committee_id = n.committee_id
                AND b.bill_id = n.bill_id
WHERE cc.session = %(session)s
"""


@dataclass(frozen=True)
class BillRange:
    """A block of RANGE_SIZE bill numbers in one chamber, as listed on one index page."""

    prefix: str
    start: int
    count: int

    @property
    def end(self) -> int:
        return self.start + RANGE_SIZE - 1

    @property
    def label(self) -> str:
        return f"{self.prefix}{self.start}-{self.prefix}{self.end}"


def range_start(bill_num: int) -> int:
    """First number of the range holding bill_num."""
    return (bill_num - 1) // RANGE_SIZE * RANGE_SIZE + 1


def bill_ranges(conn: Connection, session: int) -> list[BillRange]:
    """Ranges holding at least one bill with a page, House first, in number order."""
    rows = conn.execute(
        "SELECT left(bill_id, 1) AS prefix, (bill_num - 1) / %(size)s * %(size)s + 1 AS start,"
        f" count(DISTINCT bill_id) AS n FROM ({_SESSION_BILLS}) b"
        " GROUP BY 1, 2 ORDER BY 1, 2",
        {"session": session, "size": RANGE_SIZE},
    ).fetchall()
    return [BillRange(r["prefix"], r["start"], r["n"]) for r in rows]


def bills_in_range(conn: Connection, session: int, prefix: str, start: int) -> list[dict[str, Any]]:
    """Bills with a page numbered start to start + RANGE_SIZE - 1, by number, with a title."""
    return conn.execute(
        f"SELECT bill_id, max(title) AS title FROM ({_SESSION_BILLS}) b"
        " WHERE left(bill_id, 1) = %(prefix)s AND bill_num BETWEEN %(start)s AND %(end)s"
        " GROUP BY bill_id ORDER BY min(bill_num)",
        {"session": session, "prefix": prefix, "start": start, "end": start + RANGE_SIZE - 1},
    ).fetchall()


def bill_ids_with_pages(conn: Connection, session: int) -> frozenset[str]:
    rows = conn.execute(
        f"SELECT DISTINCT bill_id FROM ({_SESSION_BILLS}) b", {"session": session}
    ).fetchall()
    return frozenset(r["bill_id"] for r in rows)


def with_pages(conn: Connection, session: int, bill_ids: Sequence[str]) -> list[str]:
    """Those of bill_ids that have a page in the session."""
    rows = conn.execute(
        f"SELECT DISTINCT bill_id FROM ({_SESSION_BILLS}) b WHERE bill_id = ANY(%(bill_ids)s)"
        " ORDER BY bill_id",
        {"session": session, "bill_ids": list(bill_ids)},
    ).fetchall()
    return [r["bill_id"] for r in rows]


def suggestions(
    conn: Connection, session: int, named: Sequence[str], word_prefixes: str, limit: int
) -> list[BillTitle]:
    """Bills whose number starts with one of named, then those whose title has the words.

    word_prefixes is a tsquery. As in the bill list's search, only bills with a live segment
    are found by title.
    """
    by_number = by_title = []
    if named:
        by_number = conn.execute(
            f"SELECT bill_id, max(title) AS title FROM ({_SESSION_BILLS}) b"
            " WHERE bill_id LIKE ANY(%(patterns)s)"
            " GROUP BY bill_id ORDER BY min(bill_num), bill_id LIMIT %(limit)s",
            {"session": session, "patterns": [f"{b}%" for b in named], "limit": limit},
        ).fetchall()
    if word_prefixes and len(by_number) < limit:
        by_title = conn.execute(
            "SELECT DISTINCT ON (bill_num, bill_id) bill_id, title FROM current_tenures"
            " WHERE session = %s AND title_words @@ %s::tsquery"
            " ORDER BY bill_num, bill_id LIMIT %s",
            (session, word_prefixes, limit),
        ).fetchall()
    found = {r["bill_id"]: r["title"] for r in (*by_number, *by_title)}
    return [BillTitle(bill_id, title) for bill_id, title in found.items()][:limit]


def bill_segments(conn: Connection, session: int, bill_id: str) -> list[dict[str, Any]]:
    return conn.execute(
        "SELECT * FROM current_tenures WHERE session = %s AND bill_id = %s"
        " ORDER BY referred_on NULLS LAST, committee_id",
        (session, bill_id),
    ).fetchall()


def live_segment(conn: Connection, tenure_id: str) -> SegmentRef | None:
    """The segment with this ID, or None if the ID is malformed or not live."""
    match = _SEGMENT_ID.fullmatch(tenure_id)
    if match is None:
        return None
    row = conn.execute(
        "SELECT t.tenure_id, t.session, t.bill_id, t.committee_id, t.committee_name, t.label,"
        " cc.as_of FROM current_tenures t JOIN committee_current cc USING (session, committee_id)"
        " WHERE t.session = %s AND t.tenure_id = %s",
        (int(match[1]), tenure_id),
    ).fetchone()
    if row is None:
        return None
    return SegmentRef(
        tenure_id=row["tenure_id"],
        session=row["session"],
        bill_id=row["bill_id"],
        committee_id=row["committee_id"],
        committee_name=row["committee_name"],
        label=ComplianceLabel(row["label"]),
        as_of=row["as_of"],
    )


def bill_owed_nothing(conn: Connection, session: int, bill_id: str) -> list[dict[str, Any]]:
    """Live referrals of the bill that owed nothing; they have no label."""
    return conn.execute(
        "SELECT n.tenure_id, n.committee_id, rc.name AS committee_name, n.referred_on,"
        " EXISTS (SELECT 1 FROM current_tenures t WHERE t.session = cc.session"
        "   AND t.committee_id = n.committee_id) AS committee_has_page,"
        " n.reason, n.awaiting, n.carried_by, n.note, b.title, b.url AS bill_url"
        " FROM committee_current cc"
        " JOIN run_committees rc ON rc.run_id = cc.run_id AND rc.committee_id = cc.committee_id"
        " JOIN no_requirement_tenures n"
        "   ON n.run_id = cc.run_id AND n.committee_id = cc.committee_id"
        " JOIN run_bills b ON b.run_id = n.run_id AND b.committee_id = n.committee_id"
        "                 AND b.bill_id = n.bill_id"
        " WHERE cc.session = %s AND n.bill_id = %s ORDER BY n.referred_on, n.committee_id",
        (session, bill_id),
    ).fetchall()


def committee_owed_nothing(conn: Connection, session: int, committee_id: str) -> dict[str, int]:
    """How many live referrals to the committee owed nothing, by reason."""
    rows = conn.execute(
        "SELECT n.reason, count(*) AS n FROM committee_current cc"
        " JOIN no_requirement_tenures n"
        "   ON n.run_id = cc.run_id AND n.committee_id = cc.committee_id"
        " WHERE cc.session = %s AND cc.committee_id = %s GROUP BY n.reason",
        (session, committee_id),
    ).fetchall()
    return {r["reason"]: r["n"] for r in rows}


def _clauses(
    conn: Connection, cited: set[ClauseKey]
) -> tuple[dict[ClauseKey, dict], set[ClauseKey]]:
    """Cited clause rows, and the citations whose text is no longer the latest at their ref."""
    hashes = list({k[3] for k in cited})
    rows = conn.execute("SELECT * FROM clauses WHERE text_hash = ANY(%s)", (hashes,))
    by_key = {(r["source"], r["rule"], r["paragraph"], r["text_hash"]): r for r in rows}
    latest = conn.execute(
        "SELECT DISTINCT ON (source, rule, paragraph) source, rule, paragraph, text_hash"
        " FROM clauses WHERE (source, rule, coalesce(paragraph, 0)) IN"
        "   (SELECT source, rule, coalesce(paragraph, 0) FROM clauses WHERE text_hash = ANY(%s))"
        " ORDER BY source, rule, paragraph, first_seen_at DESC",
        (hashes,),
    ).fetchall()
    current = {(r["source"], r["rule"], r["paragraph"]): r["text_hash"] for r in latest}
    return by_key, {k for k in cited if current[k[:3]] != k[3]}


def _ref_key(ref: dict) -> tuple[str, str, int | None]:
    return (ref["source"], ref["rule"], ref["paragraph"])


def _clause_key(cite: dict) -> ClauseKey:
    return (*_ref_key(cite["ref"]), cite["text_hash"])


def audit(conn: Connection, session: int, tenure_id: str) -> Audit | None:
    """The full audit trail of a live segment, or None if it is not live."""
    seg = conn.execute(
        "SELECT ct.run_id, ct.tenure_id, t.input_fingerprint, rc.evaluation_run_id,"
        " rc.ruleset_id, rc.ruleset_version, rc.as_of"
        " FROM current_tenures ct"
        " JOIN tenures t ON t.run_id = ct.run_id AND t.tenure_id = ct.tenure_id"
        " JOIN run_committees rc ON rc.run_id = ct.run_id AND rc.committee_id = ct.committee_id"
        " WHERE ct.session = %s AND ct.tenure_id = %s",
        (session, tenure_id),
    ).fetchone()
    if seg is None:
        return None
    reqs = conn.execute(
        "SELECT r.*, a.derivation, a.evidence, a.clauses FROM requirements r"
        " JOIN requirement_audit a USING (run_id, tenure_id, requirement)"
        " WHERE r.run_id = %s AND r.tenure_id = %s",
        (seg["run_id"], tenure_id),
    ).fetchall()
    clause_rows, superseded = _clauses(conn, {_clause_key(c) for r in reqs for c in r["clauses"]})
    views = []
    observations: dict[str, set[int]] = {}
    for r in sorted(reqs, key=lambda r: _REQUIREMENT_ORDER[RequirementId(r["requirement"])]):
        cited = {_ref_key(c["ref"]): c["text_hash"] for c in r["clauses"]}
        steps = []
        for s in r["derivation"]:
            cite = None
            if s["clause"] is not None:
                h = cited[_ref_key(s["clause"])]
                ref = s["clause"]
                cite = Cite(
                    short=clause_short(ref["source"], ref["rule"], ref["paragraph"]),
                    long=clause_long(ref["source"], ref["rule"], ref["paragraph"]),
                    text=clause_rows[(*_ref_key(ref), h)]["text"],
                    superseded=(*_ref_key(ref), h) in superseded,
                )
            role = StepRole(s["role"]) if s["role"] else None
            steps.append(
                Step(
                    value=date.fromisoformat(s["value"]) if s["value"] else None,
                    description=s["description"],
                    role=ROLE_TEXT[role] if role else None,
                    is_due=role in DUE_ROLES,
                    cite=cite,
                )
            )
        evidence = []
        for e in r["evidence"]:
            observations.setdefault(e["observation_id"], set())
            if e["row_index"] is not None:
                observations[e["observation_id"]].add(e["row_index"])
            line = e["line"]
            evidence.append(
                EvidenceView(
                    source=line["source"] if line else "Unresolved reference",
                    occurred_on=date.fromisoformat(line["occurred_on"])
                    if line and line["occurred_on"]
                    else None,
                    text=line["text"] if line else "The client could not resolve this record",
                    url=line["url"] if line else None,
                    observation_id=e["observation_id"],
                    row_index=e["row_index"],
                )
            )
        status = RequirementStatus(r["status"])
        views.append(
            RequirementView(
                requirement=RequirementId(r["requirement"]),
                name=REQUIREMENT_TEXT[RequirementId(r["requirement"])],
                chip_text=CHIP_TEXT[status],
                chip_css=CHIP_CLASS[status],
                reason=REASON_TEXT[ProvisionalReason(r["reason"])] if r["reason"] else None,
                detail=r["detail"],
                due=r["due"],
                resolves_on=r["resolves_on"],
                completed_on=r["completed_on"],
                steps=steps,
                evidence=evidence,
                superseded_rule=any(_clause_key(c) in superseded for c in r["clauses"]),
            )
        )
    history = [
        HistoryEntry(
            changed_at=h["changed_at"],
            from_label=h["from_label"],
            to_label=h["to_label"],
            requirements=[
                REQUIREMENT_TEXT[RequirementId(c["requirement"])].lower()
                for c in h["changed_requirements"]
            ],
        )
        for h in conn.execute(
            "SELECT * FROM label_changes WHERE session = %s AND tenure_id = %s ORDER BY changed_at",
            (session, tenure_id),
        )
    ]
    provenance = Provenance(
        tenure_id=tenure_id,
        push_id=str(seg["run_id"]),
        evaluation_run_id=str(seg["evaluation_run_id"]),
        ruleset=f"{seg['ruleset_id']} v{seg['ruleset_version']}",
        as_of=seg["as_of"],
        input_fingerprint=seg["input_fingerprint"],
        observations=[
            f"{o} (rows {', '.join(map(str, sorted(rows)))})" if rows else o
            for o, rows in sorted(observations.items())
        ],
    )
    return Audit(views, history, provenance)
