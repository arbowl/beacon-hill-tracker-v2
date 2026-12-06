"""The rule explainer pages, grouped by the session whose rules they quote."""

from flask import Blueprint, Response, abort, redirect, render_template, url_for

from beacon_contract.v1 import RequirementId
from tracker.rules import pages

bp = Blueprint("rules", __name__, url_prefix="/rules")


def rule_path(requirement: RequirementId, session: int) -> str | None:
    """Path of a requirement's explainer for a session; None when that session has none."""
    rules = pages.sessions().get(session)
    page = rules.for_requirement(requirement) if rules else None
    return url_for("rules.show", session=session, slug=page.slug) if page else None


def _session(session: int) -> pages.SessionRules:
    rules = pages.sessions().get(session)
    if rules is None:
        abort(404)
    return rules


@bp.get("")
def current() -> Response:
    """The latest session's rules, at a link that never goes stale."""
    return redirect(url_for("rules.index", session=pages.latest_session()), 302)


@bp.get("/<int:session>")
def index(session: int) -> str:
    return render_template("rules/index.html", rules=_session(session), session=session)


@bp.get("/<int:session>/<slug>")
def show(session: int, slug: str) -> str:
    rules = _session(session)
    page = rules.page(slug) or abort(404)
    return render_template(
        f"rules/{session}/{page.slug}.html", page=page, rules=rules, session=session
    )
