"""Permanent redirects from the first version of the site, whose URLs are still linked elsewhere."""

from flask import Blueprint, redirect, request, url_for
from pydantic import ValidationError
from werkzeug.wrappers import Response

from tracker.dashboard.filters import CHAMBERS, DashboardFilters

bp = Blueprint("legacy", __name__)

_PAGES = {
    "/faq": "pages.methodology",
    "/tos": "pages.terms",
    "/login": "auth.signin",
    "/register": "auth.signup",
}
_CHAMBER_LETTER = {name: letter for letter, name in CHAMBERS.items()}


def _single(value: str | None) -> str | None:
    """The only item of a comma-separated v1 list; None when it holds none or several."""
    items = [v.strip() for v in (value or "").split(",") if v.strip()]
    return items[0] if len(items) == 1 else None


@bp.get("/dashboard")
def dashboard() -> Response:
    """The dashboard, keeping the v1 filters that mean the same thing here.

    v1's states filter is dropped: its labels counted differently from today's.
    """
    committee = _single(request.args.get("committees"))
    chamber = _CHAMBER_LETTER.get(_single(request.args.get("chambers")) or "")
    args = {
        "committee": committee.upper() if committee else chamber,
        "q": request.args.get("search"),
    }
    try:
        filters = DashboardFilters.from_args({k: v for k, v in args.items() if v})
    except ValidationError:
        filters = DashboardFilters()
    home, query = url_for("dashboard.index"), filters.query_string()
    return redirect(f"{home}?{query}" if query else home, 301)


def _page(endpoint: str) -> Response:
    return redirect(url_for(endpoint), 301)


for path, endpoint in _PAGES.items():
    bp.add_url_rule(path, f"v1{path.replace('/', '_')}", lambda endpoint=endpoint: _page(endpoint))
