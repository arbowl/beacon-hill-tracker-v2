"""Read-model queries for committee pages and each session's committee table."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from psycopg import sql

from beacon_contract.v1 import RequirementId, RequirementStatus
from tracker.db import Connection
from tracker.display import CHIP_COLUMN

DUE_SOON_DAYS = 14
DUE_SOON_SHOWN = 5
# Column order of the requirement table; None is a requirement that never applied.
STATUS_ORDER: tuple[RequirementStatus | None, ...] = (
    RequirementStatus.MET,
    RequirementStatus.PROVISIONAL,
    RequirementStatus.UNMET,
    None,
)


@dataclass(frozen=True)
class CommitteeRecord:
    session: int
    committee_id: str
    name: str
    url: str
    as_of: datetime
    bills: int
    segments: int
    compliant: int
    provisional: int
    non_compliant: int
    first_referral: date | None
    last_referral: date | None


@dataclass(frozen=True)
class RequirementRow:
    requirement: RequirementId
    counts: tuple[int, ...]


@dataclass(frozen=True)
class RequirementTable:
    """Per-requirement status counts over segments whose referral appears in the bill history."""

    rows: tuple[RequirementRow, ...]
    checked: int
    unobserved: int


@dataclass(frozen=True)
class DueSoon:
    rows: list[dict[str, Any]]
    total: int


def session_table(conn: Connection, session: int) -> list[dict[str, Any]]:
    return conn.execute(
        "SELECT s.*, c.name FROM committee_stats s"
        " JOIN committees c USING (session, committee_id)"
        " WHERE s.session = %s ORDER BY c.name, s.committee_id",
        (session,),
    ).fetchall()


def suggestions(
    conn: Connection, session: int, word_prefixes: str, limit: int
) -> list[dict[str, Any]]:
    """Committees with a page whose name has the words; word_prefixes is a tsquery."""
    return conn.execute(
        "SELECT c.committee_id, c.name FROM committees c"
        " JOIN committee_stats s USING (session, committee_id)"
        " WHERE c.session = %s AND to_tsvector('simple', c.name) @@ %s::tsquery"
        " ORDER BY c.name, c.committee_id LIMIT %s",
        (session, word_prefixes, limit),
    ).fetchall()


def committee_record(conn: Connection, session: int, committee_id: str) -> CommitteeRecord | None:
    """The committee's identity, counts, and referral span; None without live segments."""
    row = conn.execute(
        "SELECT c.name, c.url, cc.as_of, s.bills_total, s.total, s.compliant, s.provisional,"
        " s.non_compliant, r.first_referral, r.last_referral"
        " FROM committees c"
        " JOIN committee_current cc USING (session, committee_id)"
        " JOIN committee_stats s USING (session, committee_id)"
        " CROSS JOIN LATERAL (SELECT min(t.referred_on) AS first_referral,"
        "   max(t.referred_on) AS last_referral FROM current_tenures t"
        "   WHERE t.session = c.session AND t.committee_id = c.committee_id) r"
        " WHERE c.session = %s AND c.committee_id = %s",
        (session, committee_id),
    ).fetchone()
    if row is None:
        return None
    return CommitteeRecord(
        session=session,
        committee_id=committee_id,
        name=row["name"],
        url=row["url"],
        as_of=row["as_of"],
        bills=row["bills_total"],
        segments=row["total"],
        compliant=row["compliant"],
        provisional=row["provisional"],
        non_compliant=row["non_compliant"],
        first_referral=row["first_referral"],
        last_referral=row["last_referral"],
    )


def committee_sessions(conn: Connection, committee_id: str) -> list[int]:
    rows = conn.execute(
        "SELECT session FROM committee_stats WHERE committee_id = %s ORDER BY session",
        (committee_id,),
    ).fetchall()
    return [r["session"] for r in rows]


def requirement_table(conn: Connection, session: int, committee_id: str) -> RequirementTable:
    columns = [
        sql.SQL("count(*) FILTER (WHERE {} {}) AS {}").format(
            sql.Identifier(column),
            sql.SQL("IS NULL") if status is None else sql.SQL("= {}").format(status.value),
            sql.Identifier(f"{column}_{status or 'none'}"),
        )
        for column in CHIP_COLUMN.values()
        for status in STATUS_ORDER
    ]
    row = conn.execute(
        sql.SQL(
            "SELECT {}, count(*) FILTER (WHERE referral_observed) AS checked,"
            " count(*) FILTER (WHERE NOT referral_observed) AS unobserved"
            " FROM current_tenures WHERE session = %s AND committee_id = %s"
        ).format(sql.SQL(", ").join(columns)),
        (session, committee_id),
    ).fetchone()
    assert row is not None
    return RequirementTable(
        rows=tuple(
            RequirementRow(
                requirement, tuple(row[f"{column}_{status or 'none'}"] for status in STATUS_ORDER)
            )
            for requirement, column in CHIP_COLUMN.items()
        ),
        checked=row["checked"],
        unobserved=row["unobserved"],
    )


def due_soon(conn: Connection, session: int, committee_id: str, today: date) -> DueSoon:
    """Segments with a pending requirement due within DUE_SOON_DAYS of today, soonest first."""
    rows = conn.execute(
        "SELECT bill_id, title, next_due, count(*) OVER () AS total FROM current_tenures"
        " WHERE session = %s AND committee_id = %s AND next_due >= %s AND next_due < %s"
        " ORDER BY next_due, bill_num, bill_id LIMIT %s",
        (session, committee_id, today, today + timedelta(days=DUE_SOON_DAYS), DUE_SOON_SHOWN),
    ).fetchall()
    return DueSoon(rows, rows[0]["total"] if rows else 0)
