"""Bill permalinks, lazily loaded audit trails, and the index of a session's bills."""

from typing import Any

from flask import Blueprint, abort, redirect, render_template, request, url_for
from werkzeug.wrappers import Response

from beacon_contract.v1 import ComplianceLabel
from tracker.bills import queries
from tracker.cards.routes import version
from tracker.dashboard.filters import CHAMBERS, normalize_bill_id
from tracker.db import pool
from tracker.enums import WatchKind
from tracker.watch.button import watch_button
from tracker.web import page_etag, respond_cacheable, site_status

bp = Blueprint("bills", __name__, url_prefix="/bills")

BILL_CHAMBERS = ("H", "S")
_PREFIX_BY_SLUG = {CHAMBERS[p].lower(): p for p in BILL_CHAMBERS}

_OUTCOME = {
    ComplianceLabel.COMPLIANT: "no violation was detected",
    ComplianceLabel.PROVISIONAL: "it is provisional",
    ComplianceLabel.NON_COMPLIANT: "a violation was detected",
}
_COUNT_WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five"}


def _summary(segments: list[dict[str, Any]]) -> str:
    """'This bill has two segments: it was referred to X, where ..., and later to Y, where ...'."""
    parts = []
    for n, s in enumerate(segments):
        where = (
            "where its referral was not found in the bill history"
            if not s["referral_observed"]
            else f"where {_OUTCOME[ComplianceLabel(s['label'])]}"
        )
        lead = (
            "it was referred to" if n == 0 else "later to" if n == len(segments) - 1 else "then to"
        )
        parts.append(f"{lead} the {s['committee_name']}, {where}")
    count = len(segments)
    noun = f"{_COUNT_WORDS.get(count, str(count))} segment{'s' if count > 1 else ''}"
    body = ", and ".join([", ".join(parts[:-1]), parts[-1]]) if count > 1 else parts[0]
    return f"This bill has {noun}: {body}."


_OWED_NOTHING_SUMMARY = (
    "This bill has no status. None of its referrals owes anything under the rules tracked here."
)


@bp.get("/<int:session>/<bill_id>")
def bill(session: int, bill_id: str) -> Response:
    canonical = normalize_bill_id(bill_id)
    if canonical is None:
        abort(404)
    if canonical != bill_id:
        return redirect(url_for("bills.bill", session=session, bill_id=canonical), 301)
    status = site_status()
    if status is None:
        abort(404)
    # The version changes on every publish and rollback, even when as_of does not.
    etag, fresh = page_etag(status.as_of, f"bill|{version()}|{request.full_path}")
    if fresh:
        return Response(status=304, headers={"ETag": f'"{etag}"'})
    with pool().connection() as conn:
        segments = queries.bill_segments(conn, session, bill_id)
        owed_nothing = queries.bill_owed_nothing(conn, session, bill_id)
        if not segments and not owed_nothing:
            abort(404)
        audits = {s["tenure_id"]: queries.audit(conn, session, s["tenure_id"]) for s in segments}
    first = segments[0] if segments else owed_nothing[0]
    body = render_template(
        "bill.html",
        session=session,
        bill_id=bill_id,
        title=first["title"],
        bill_url=first["bill_url"],
        summary=_summary(segments) if segments else _OWED_NOTHING_SUMMARY,
        segments=segments,
        owed_nothing=owed_nothing,
        audits=audits,
        watch=watch_button(WatchKind.BILL, session, bill_id),
    )
    return respond_cacheable(body, etag)


@bp.get("/<int:session>/<bill_id>/audit")
def audit(session: int, bill_id: str) -> str:
    tenure_id = request.args.get("tenure", "")
    if not tenure_id.startswith(f"{session}/{bill_id}:"):
        abort(404)
    with pool().connection() as conn:
        result = queries.audit(conn, session, tenure_id)
    if result is None:
        abort(404)
    return render_template("partials/_audit.html", audit=result, session=session)


def range_path(session: int, bill_range: queries.BillRange) -> str:
    return url_for(
        "bills.bill_range",
        session=session,
        chamber=CHAMBERS[bill_range.prefix].lower(),
        start=bill_range.start,
        end=bill_range.end,
    )


@bp.get("/<int:session>")
def index(session: int) -> str:
    with pool().connection() as conn:
        ranges = queries.bill_ranges(conn, session)
    if not ranges:
        abort(404)
    chambers = [(CHAMBERS[p], [r for r in ranges if r.prefix == p]) for p in BILL_CHAMBERS]
    return render_template(
        "bills_index.html",
        session=session,
        chambers=[(name, rs) for name, rs in chambers if rs],
        total=sum(r.count for r in ranges),
        range_size=queries.RANGE_SIZE,
        range_path=range_path,
    )


@bp.get("/<int:session>/<any(house, senate):chamber>/<int:start>-<int:end>")
def bill_range(session: int, chamber: str, start: int, end: int) -> str:
    prefix = _PREFIX_BY_SLUG[chamber]
    if start != queries.range_start(start) or end != start + queries.RANGE_SIZE - 1:
        abort(404)
    with pool().connection() as conn:
        ranges = [r for r in queries.bill_ranges(conn, session) if r.prefix == prefix]
        rows = queries.bills_in_range(conn, session, prefix, start)
    if not rows:
        abort(404)
    n = next(i for i, r in enumerate(ranges) if r.start == start)
    return render_template(
        "bills_range.html",
        session=session,
        chamber=CHAMBERS[prefix],
        current=ranges[n],
        previous=ranges[n - 1] if n > 0 else None,
        following=ranges[n + 1] if n + 1 < len(ranges) else None,
        rows=rows,
        range_path=range_path,
    )
