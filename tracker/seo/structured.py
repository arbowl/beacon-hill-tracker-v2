"""schema.org nodes for the site's JSON-LD, exposed to templates as `ld`."""

from datetime import date
from typing import Any

from flask import url_for
from jinja2.utils import htmlsafe_json_dumps
from markupsafe import Markup

from tracker.dashboard.queries import SiteStatus
from tracker.display import LEGISLATURE_TZ
from tracker.updates.posts import Update
from tracker.web import _ordinal, site_url

Node = dict[str, Any]

SITE_NAME = "Beacon Hill Compliance Tracker"
AUTHOR_NAME = "Drew Bowler"
SOURCE_CODE_URL = "https://github.com/arbowl/beacon-hill-compliance-tracker-v2"
SOURCE_RECORD_URL = "https://malegislature.gov"
_MASSACHUSETTS = {"@type": "Place", "name": "Massachusetts"}


def script(node: Node) -> Markup:
    """A node as a JSON-LD script element."""
    body = htmlsafe_json_dumps({"@context": "https://schema.org", **node})
    return Markup(f'<script type="application/ld+json">{body}</script>')


def _home() -> str:
    return site_url(url_for("dashboard.index"))


def organization_ref() -> Node:
    return {"@id": f"{_home()}#organization"}


def organization() -> Node:
    return {
        "@type": "Organization",
        **organization_ref(),
        "name": SITE_NAME,
        "url": _home(),
        "logo": site_url(url_for("static", filename="logo.png")),
        "sameAs": [SOURCE_CODE_URL],
    }


def website() -> Node:
    return {"@type": "WebSite", "name": SITE_NAME, "url": _home(), "publisher": organization_ref()}


def author() -> Node:
    return {"@type": "Person", "name": AUTHOR_NAME, "url": site_url(url_for("pages.about"))}


def breadcrumbs(*crumbs: tuple[str, str]) -> Node:
    """BreadcrumbList from (name, path) pairs, root first, ending with the page itself."""
    return {
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": n, "name": name, "item": site_url(path)}
            for n, (name, path) in enumerate(crumbs, 1)
        ],
    }


def _dataset_terms() -> Node:
    return {
        "isAccessibleForFree": True,
        "creator": organization_ref(),
        "license": site_url(url_for("pages.terms")),
        "isBasedOn": SOURCE_RECORD_URL,
        "spatialCoverage": _MASSACHUSETTS,
    }


def compliance_dataset(status: SiteStatus, coverage_start: date | None) -> Node:
    """The session's compliance record, covering the earliest referral through the data date."""
    node = {
        "@type": "Dataset",
        "name": "Massachusetts Legislature joint rules compliance, "
        f"{_ordinal(status.session)} General Court",
        "description": "Bill-by-bill record of whether Massachusetts legislative committees met"
        " the joint rules on hearing notice, hearing summaries, posted votes, and reporting"
        " deadlines, checked daily against the public record on malegislature.gov.",
        "url": _home(),
        "keywords": [
            "Massachusetts Legislature",
            "joint rules",
            "legislative transparency",
            "committee compliance",
            "Beacon Hill",
        ],
        **_dataset_terms(),
        "dateModified": status.as_of.isoformat(),
    }
    if coverage_start is not None:
        end = status.as_of.astimezone(LEGISLATURE_TZ).date()
        node["temporalCoverage"] = f"{coverage_start.isoformat()}/{end.isoformat()}"
    return node


def hr27_dataset(count: int, first: date, last: date, compiled: date, csv_path: str) -> Node:
    """The House Rule 27 study order list, compiled once from bill histories."""
    return {
        "@type": "Dataset",
        "name": "Bills sent to study under House Rule 27, 194th General Court",
        "description": f"{count:,} Massachusetts House bills whose history on malegislature.gov"
        " shows them accompanying a study order under House Rule 27 in the 194th General"
        " Court, with the committee, the study order and the date of the action.",
        "url": site_url(url_for("pages.hr27")),
        "keywords": ["House Rule 27", "study order", "Massachusetts House", "committee votes"],
        **_dataset_terms(),
        "temporalCoverage": f"{first.isoformat()}/{last.isoformat()}",
        "dateModified": compiled.isoformat(),
        "distribution": [
            {
                "@type": "DataDownload",
                "encodingFormat": "text/csv",
                "contentUrl": site_url(csv_path),
            }
        ],
    }


def missing_votes_dataset(
    count: int, first: date, last: date, compiled: date, csv_path: str
) -> Node:
    """The joint committee actions with no vote record found, compiled once from the Tracker."""
    return {
        "@type": "Dataset",
        "name": "Joint committee actions with no vote record found, 194th General Court",
        "description": f"{count:,} Massachusetts bills a joint committee acted on in the 194th"
        " General Court with no committee vote record found on malegislature.gov, with the"
        " committee, the action and its date.",
        "url": site_url(url_for("pages.missing_votes")),
        "keywords": [
            "committee votes",
            "Massachusetts Legislature",
            "Joint Rule 1D",
        ],
        **_dataset_terms(),
        "temporalCoverage": f"{first.isoformat()}/{last.isoformat()}",
        "dateModified": compiled.isoformat(),
        "distribution": [
            {
                "@type": "DataDownload",
                "encodingFormat": "text/csv",
                "contentUrl": site_url(csv_path),
            }
        ],
    }


def after_committee_dataset(
    count: int, first: date, last: date, compiled: date, csv_path: str
) -> Node:
    """The bills sent to Ways and Means and what happened next, compiled once from the Tracker."""
    return {
        "@type": "Dataset",
        "name": "Bills sent to Ways and Means and their outcomes, 194th General Court",
        "description": f"{count:,} Massachusetts bills sent to House or Senate Ways and Means in"
        " the 194th General Court before either chamber passed them, with how the joint committee"
        " did on four rules and what the bill's history shows since.",
        "url": site_url(url_for("pages.after_committee")),
        "keywords": [
            "Ways and Means",
            "Massachusetts Legislature",
            "House Rule 27",
        ],
        **_dataset_terms(),
        "temporalCoverage": f"{first.isoformat()}/{last.isoformat()}",
        "dateModified": compiled.isoformat(),
        "distribution": [
            {
                "@type": "DataDownload",
                "encodingFormat": "text/csv",
                "contentUrl": site_url(csv_path),
            }
        ],
    }


def article(update: Update, url: str, image: str) -> Node:
    return {
        "@type": "Article",
        "headline": update.meta.title,
        "description": update.meta.summary,
        "url": url,
        "image": image,
        "datePublished": update.meta.published.isoformat(),
        "dateModified": (update.meta.updated or update.meta.published).isoformat(),
        "author": author(),
        "publisher": organization_ref(),
    }
