"""Committee pages and each session's committee table, at session-scoped URLs."""

import re
from datetime import date, datetime

from flask import (
    Blueprint,
    Response,
    abort,
    make_response,
    redirect,
    render_template,
    request,
    url_for,
)
from pydantic import ValidationError

from beacon_contract.v1 import RequirementStatus
from tracker.bills import queries as bill_queries
from tracker.committees import queries
from tracker.dashboard import queries as dashboard_queries
from tracker.dashboard.filters import CHAMBERS, PAGE_SIZE, SORT_TEXT, DashboardFilters
from tracker.dashboard.routes import STATUS_OPTIONS, download_url
from tracker.db import pool
from tracker.display import (
    CHIP_TEXT,
    LEGISLATURE_TZ,
    NOT_SHOWN_TEXT,
    REQUIREMENT_FILTER,
    REQUIREMENT_TEXT,
)
from tracker.enums import WatchKind
from tracker.watch.button import watch_button
from tracker.web import page_etag, respond_cacheable, site_status

bp = Blueprint("committees", __name__, url_prefix="/committees")

COMMITTEE_ID = re.compile(r"^[HSJ][1-9]\d*$")


def committee_path(committee_id: str, session: int) -> str:
    """Path of a committee's page for one session."""
    return url_for("committees.show", session=session, committee_id=committee_id)


@bp.get("")
def current() -> Response:
    """The current session's committee table, whose URL moves with each session."""
    status = site_status()
    if status is None:
        return make_response(render_template("empty.html"))
    return redirect(url_for("committees.index", session=status.session), 302)


@bp.get("/<committee_id>")
def current_committee(committee_id: str) -> Response:
    """A committee's page for whichever session is current; a link that never goes stale."""
    status = site_status()
    if status is None or not COMMITTEE_ID.fullmatch(committee_id):
        abort(404)
    return redirect(committee_path(committee_id, status.session), 302)


@bp.get("/<int:session>")
def index(session: int) -> Response:
    with pool().connection() as conn:
        rows = queries.session_table(conn, session)
    if not rows:
        abort(404)
    etag, fresh = page_etag(max(r["as_of"] for r in rows), f"committees|{session}")
    if fresh:
        return Response(status=304, headers={"ETag": f'"{etag}"'})
    return respond_cacheable(render_template("committees.html", rows=rows, session=session), etag)


@bp.get("/<int:session>/<committee_id>")
def show(session: int, committee_id: str) -> Response:
    if not COMMITTEE_ID.fullmatch(committee_id):
        abort(404)
    try:
        filters = DashboardFilters.from_args(
            {k: v for k, v in request.args.items() if k != "committee"}
        )
    except ValidationError:
        abort(400, description="Invalid filter value")
    status = site_status()
    current = status is not None and status.session == session
    with pool().connection() as conn:
        record = queries.committee_record(conn, session, committee_id)
        if record is None:
            abort(404)
        etag, fresh = page_etag(
            record.as_of, f"{session}|{committee_id}|{filters.query_string(after=filters.after)}"
        )
        if fresh:
            return Response(status=304, headers={"ETag": f'"{etag}"'})
        in_committee = filters.model_copy(update={"committee": committee_id})
        page = dashboard_queries.segment_page(conn, session, in_committee)
        context = dict(
            session=session,
            record=record,
            current=current,
            filters=filters,
            page=page,
            list_url=committee_path(committee_id, session),
            download_url=download_url(session, in_committee),
            status_options=STATUS_OPTIONS,
            not_shown_options=list(NOT_SHOWN_TEXT.items()),
            sort_options=list(SORT_TEXT.items()),
            page_size=PAGE_SIZE,
            owed_nothing=bill_queries.committee_owed_nothing(conn, session, committee_id),
            requirements=queries.requirement_table(conn, session, committee_id),
            due=queries.due_soon(conn, session, committee_id, _today()) if current else None,
            due_days=queries.DUE_SOON_DAYS,
            sessions=queries.committee_sessions(conn, committee_id),
            chamber=CHAMBERS[committee_id[0]],
            status_text=CHIP_TEXT,
            requirement_text=REQUIREMENT_TEXT,
            status_order=queries.STATUS_ORDER,
            unmet=RequirementStatus.UNMET,
            requirement_filter=REQUIREMENT_FILTER,
            watch=watch_button(WatchKind.COMMITTEE, session, committee_id) if current else None,
        )
    if not request.headers.get("HX-Request"):
        return respond_cacheable(render_template("committee.html", **context), etag)
    response = respond_cacheable(
        render_template("partials/_committee_fragment.html", **context), etag
    )
    query = filters.query_string(after=filters.after)
    response.headers["HX-Push-Url"] = (
        f"{context['list_url']}?{query}" if query else context["list_url"]
    )
    return response


def _today() -> date:
    return datetime.now(LEGISLATURE_TZ).date()
