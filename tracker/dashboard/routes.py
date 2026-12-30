"""Dashboard and committee table."""

import codecs
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import urlencode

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
from werkzeug.wrappers import Response as BaseResponse

from beacon_contract.v1 import ComplianceLabel
from tracker.auth.current import require_user
from tracker.bills import queries as bill_queries
from tracker.changes import queries as changes
from tracker.changes.queries import ShownRelease
from tracker.committees import queries as committee_queries
from tracker.dashboard import figures, queries
from tracker.dashboard.filters import CHAMBERS, PAGE_SIZE, SORT_TEXT, DashboardFilters
from tracker.db import pool
from tracker.display import LABEL_FILTER, LEGISLATURE_TZ, NOT_SHOWN_TEXT
from tracker.enums import WatchKind
from tracker.publish import dumps
from tracker.updates import posts
from tracker.watch.button import watch_button
from tracker.web import page_etag, respond_cacheable, site_status, site_url

bp = Blueprint("dashboard", __name__)

_SUGGESTIONS = 8
_SUGGESTED_COMMITTEES = 3

STATUS_OPTIONS = [
    (LABEL_FILTER[label], label)
    for label in (
        ComplianceLabel.COMPLIANT,
        ComplianceLabel.PROVISIONAL,
        ComplianceLabel.NON_COMPLIANT,
    )
]


@dataclass(frozen=True)
class HeroNotice:
    label: str
    day: date
    text: str
    href: str


def _hero_notices(
    release: ShownRelease | None,
    update: posts.Update | None,
    featured: posts.Update | None = None,
) -> list[HeroNotice]:
    """The pinned post, then the recent methods release and site update, oldest first."""
    found = []
    if release is not None:
        href = url_for("changes.index", _anchor=f"v{release.version}")
        text = f"What changed in version {release.version}"
        found.append(HeroNotice("Methods update", release.released_on, text, href))
    if update is not None:
        href = url_for("updates.show", slug=update.slug)
        found.append(HeroNotice("Site update", update.meta.published, update.meta.title, href))
    found.sort(key=lambda n: n.day)
    if featured is not None:
        href = url_for("updates.show", slug=featured.slug)
        found.insert(0, HeroNotice("Pinned", featured.meta.published, featured.meta.title, href))
    return found


def _selection(
    committee_rows: list[dict[str, Any]], filters: DashboardFilters
) -> dict[str, Any] | None:
    """The selected committee row, or a stand-in row for a selected chamber."""
    if chamber := filters.chamber:
        rows = [c for c in committee_rows if c["committee_id"][0] == chamber]
        if not rows:
            return None
        name = CHAMBERS[chamber]
        return {
            "committee_id": name,
            "name": f"{name} committees",
            "as_of": max(c["as_of"] for c in rows),
        }
    return next((c for c in committee_rows if c["committee_id"] == filters.committee), None)


@bp.get("/")
def index() -> Response:
    # Mailing tools and social sites tag links with their own parameters (emci, utm_source).
    args = list(request.args.items(multi=True))
    known = [(k, v) for k, v in args if k in DashboardFilters.model_fields]
    if len(known) != len(args):
        query = urlencode(known)
        return redirect(url_for("dashboard.index") + (f"?{query}" if query else ""), 302)
    try:
        filters = DashboardFilters.from_args(request.args.to_dict())
    except ValidationError as exc:
        abort(400, description=_describe(exc))
    status = site_status()
    if status is None:
        return make_response(render_template("empty.html"))
    today = datetime.now(LEGISLATURE_TZ).date()
    with pool().connection() as conn:
        notice = changes.notice(conn, today)
    featured = posts.pinned(today)
    update = posts.recent(today)
    notice_key = "|".join(
        (
            notice.content_hash if notice else "",
            featured.slug if featured else "",
            update.slug if update else "",
        )
    )
    etag, fresh = page_etag(
        status.as_of, f"{filters.query_string(after=filters.after)}|{notice_key}"
    )
    if fresh:
        return Response(status=304, headers={"ETag": f'"{etag}"'})
    session = status.session
    with pool().connection() as conn:
        committee_rows = queries.committees(conn, session)
        selected = _selection(committee_rows, filters)
        stats = queries.stats(conn, session, filters.committee)
        page = queries.segment_page(conn, session, filters)
        context = dict(
            filters=filters,
            page=page,
            status=status,
            session=session,
            stats=stats,
            committees=committee_rows,
            coverage_start=None if filters.committee else queries.first_referral(conn, session),
            selected_committee=selected,
            deltas=figures.deltas(
                conn,
                session,
                filters.committee or queries.SESSION_ROW,
                stats["compliance_rate"] if stats else None,
                datetime.now(UTC),
            ),
            chart_data=figures.chart_data(stats) if stats else None,
            funnel_labels=figures.FUNNEL_STAGES,
            strip=figures.strip(conn, session, filters.committee),
            insights=conn.execute(
                "SELECT * FROM insights WHERE session = %s ORDER BY position", (session,)
            ).fetchall(),
            notices=_hero_notices(notice, update, featured),
            owed_nothing=bill_queries.committee_owed_nothing(conn, session, filters.committee_id)
            if filters.committee_id
            else {},
            committee_watch=watch_button(WatchKind.COMMITTEE, session, filters.committee_id)
            if filters.committee_id
            else None,
            chambers=[
                (letter, name)
                for letter, name in CHAMBERS.items()
                if any(c["committee_id"][0] == letter for c in committee_rows)
            ],
            status_options=STATUS_OPTIONS,
            not_shown_options=list(NOT_SHOWN_TEXT.items()),
            sort_options=list(SORT_TEXT.items()),
            page_size=PAGE_SIZE,
            named_bills=bill_queries.with_pages(conn, session, filters.named_bills)
            if filters.named_bills
            else [],
            list_url=url_for("dashboard.index"),
            download_url=download_url(session, filters),
            share_url=request.url_root.rstrip("/") + "/?" + filters.query_string()
            if filters.query_string()
            else request.url_root,
        )
    if not request.headers.get("HX-Request"):
        return respond_cacheable(render_template("dashboard.html", **context), etag)
    response = respond_cacheable(render_template("partials/_fragment.html", **context), etag)
    query = filters.query_string(after=filters.after)
    response.headers["HX-Push-Url"] = f"/?{query}" if query else "/"
    return response


@bp.get("/search")
def search() -> BaseResponse:
    """The header's search box: a bill's page if the text names one bill, else the bill list."""
    try:
        filters = DashboardFilters.from_args({"q": request.args.get("q", "")})
    except ValidationError as exc:
        abort(400, description=_describe(exc))
    status = site_status()
    if status is not None and filters.named_bills:
        with pool().connection() as conn:
            found = bill_queries.with_pages(conn, status.session, filters.named_bills)
        if len(found) == 1:
            return redirect(url_for("bills.bill", session=status.session, bill_id=found[0]), 302)
    home, query = url_for("dashboard.index"), filters.query_string()
    return redirect(f"{home}?{query}#results" if query else home, 302)


@bp.get("/suggest")
def suggest() -> Response:
    """Committees and bills matching what is typed so far in the header's search box."""
    try:
        filters = DashboardFilters.from_args({"q": request.args.get("q", "")})
    except ValidationError as exc:
        abort(400, description=_describe(exc))
    status = site_status()
    committees, bills = [], []
    if status is not None and filters.word_prefixes:
        session, words = status.session, filters.word_prefixes
        with pool().connection() as conn:
            committees = committee_queries.suggestions(conn, session, words, _SUGGESTED_COMMITTEES)
            room = _SUGGESTIONS - len(committees)
            bills = bill_queries.suggestions(conn, session, filters.named_bills, words, room)
    response = make_response(
        render_template(
            "partials/_suggestions.html",
            session=status.session if status else None,
            committees=committees,
            bills=bills,
        )
    )
    response.headers["Cache-Control"] = "public, max-age=300"
    return response


def download_url(session: int, filters: DashboardFilters) -> str:
    """Where a signed-in reader downloads every row matching the filters."""
    path, query = url_for("dashboard.download", session=session), filters.query_string()
    return f"{path}?{query}" if query else path


def _filename(live: dumps.LiveData, filters: DashboardFilters) -> str:
    """Names the filters and the data's date, so files from different views can be told apart."""
    chosen = (
        filters.committee and CHAMBERS.get(filters.committee, filters.committee),
        filters.status,
        filters.not_shown and f"no-{filters.not_shown}",
        re.sub(r"[^a-z0-9]+", "-", filters.q.lower()).strip("-"),
    )
    day = live.as_of.astimezone(LEGISLATURE_TZ).date().isoformat()
    parts = ("beacon-hill-tracker", str(live.session), *filter(None, chosen), day)
    return "-".join(parts) + ".csv"


@bp.get("/download/<int:session>.csv")
def download(session: int) -> Response:
    """Every row of one view of the bill list, for signed-in readers."""
    require_user()
    try:
        filters = DashboardFilters.from_args(request.args.to_dict())
    except ValidationError as exc:
        abort(400, description=_describe(exc))
    with pool().connection() as conn:
        live = dumps.live_data(conn, session)
        if live is None:
            abort(404)
        bill_pages = site_url(url_for("bills.index", session=session))
        data = queries.view_csv(conn, session, filters, bill_pages)
    # Without a byte order mark, Excel misreads the curly quotes in bill titles.
    response = Response(codecs.BOM_UTF8 + data, mimetype="text/csv")
    response.headers["Content-Disposition"] = f'attachment; filename="{_filename(live, filters)}"'
    response.headers["Cache-Control"] = "private, no-store"
    return response


def _describe(exc: ValidationError) -> str:
    fields = sorted({str(e["loc"][0]) for e in exc.errors() if e["loc"]})
    return "Invalid filter value: " + ", ".join(fields) if fields else "Invalid filters"
