"""robots.txt, the XML sitemap, and the IndexNow key for search engines."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime
from xml.etree import ElementTree

from flask import Blueprint, Response, url_for

from tracker.bills import queries as bills
from tracker.bills.routes import range_path
from tracker.committees import queries as committee_queries
from tracker.committees.routes import committee_path
from tracker.dashboard import queries as dashboard
from tracker.dashboard.filters import CHAMBERS
from tracker.db import pool
from tracker.display import LEGISLATURE_TZ
from tracker.pages.routes import report_pages
from tracker.rules import pages as rule_pages
from tracker.seo import indexnow
from tracker.updates import posts
from tracker.web import site_url

bp = Blueprint("seo", __name__)

_NAMESPACE = "http://www.sitemaps.org/schemas/sitemap/0.9"
_PAGES = (
    "dashboard.index",
    "pages.methodology",
    "pages.about",
    "pages.contact",
    "pages.press",
    "pages.privacy",
    "pages.terms",
    "changes.index",
    "updates.index",
)

# Every bill page links to its own copy of these, and none belong in a search index. The bare
# contact page is in the sitemap, so only its per-segment links are listed.
_NOT_CRAWLED = ("/embed", "/signin", "/contact?segment=")
# Crawlers that fetch every bill's share image, at about 50 KB each. Others still may:
# link previews need the images.
_NO_BILL_CARDS = ("meta-webindexer", "Amazonbot")
# Heavy crawlers that send the site no readers.
_BLOCKED = ("AwarioBot", "ElevenlabsCrawler", "MJ12bot", "ShapBot")


@dataclass(frozen=True)
class SitemapEntry:
    path: str
    last_modified: date | None = None


def _day(moment: datetime) -> date:
    return moment.astimezone(LEGISLATURE_TZ).date()


def sitemap_entries() -> Iterator[SitemapEntry]:
    for endpoint in _PAGES:
        yield SitemapEntry(url_for(endpoint))
    for endpoint, compiled in report_pages():
        yield SitemapEntry(url_for(endpoint), compiled)
    for update in posts.published():
        yield SitemapEntry(
            url_for("updates.show", slug=update.slug),
            update.meta.updated or update.meta.published,
        )
    for session, rules in rule_pages.sessions().items():
        yield SitemapEntry(url_for("rules.index", session=session))
        for page in rules.pages:
            yield SitemapEntry(url_for("rules.show", session=session, slug=page.slug))
    with pool().connection() as conn:
        status = dashboard.site_status(conn)
        committees = dashboard.committees(conn, status.session) if status else []
        refs = bills.live_bills(conn)
        committee_index = [
            (s, rows)
            for s in sorted({ref.session for ref in refs})
            if (rows := committee_queries.session_table(conn, s))
        ]
        bill_index = [
            (s, bills.bill_ranges(conn, s)) for s in sorted({ref.session for ref in refs})
        ]
    # The dashboard's view of each chamber and committee, at the URL it gives as canonical.
    for letter in CHAMBERS:
        in_chamber = [c["as_of"] for c in committees if c["committee_id"][0] == letter]
        if in_chamber:
            yield SitemapEntry(url_for("dashboard.index", committee=letter), _day(max(in_chamber)))
    for session, rows in committee_index:
        yield SitemapEntry(
            url_for("committees.index", session=session), _day(max(r["as_of"] for r in rows))
        )
        for r in rows:
            yield SitemapEntry(committee_path(r["committee_id"], session), _day(r["as_of"]))
    for ref in refs:
        yield SitemapEntry(
            url_for("bills.bill", session=ref.session, bill_id=ref.bill_id), _day(ref.as_of)
        )
    for session, ranges in bill_index:
        yield SitemapEntry(url_for("bills.index", session=session))
        for r in ranges:
            yield SitemapEntry(range_path(session, r))


def _public(response: Response) -> Response:
    response.headers["Cache-Control"] = "public, max-age=3600"
    return response


@bp.get("/robots.txt")
def robots() -> Response:
    # A crawler obeys only the most specific group naming it, so each group is complete.
    groups = (
        (("*",), _NOT_CRAWLED),
        (_NO_BILL_CARDS, (*_NOT_CRAWLED, "/cards/bill/")),
        (_BLOCKED, ("/",)),
    )
    blocks = [
        "\n".join([*(f"User-agent: {a}" for a in agents), *(f"Disallow: {p}" for p in paths)])
        for agents, paths in groups
    ]
    blocks.append(f"Sitemap: {site_url(url_for('seo.sitemap'))}")
    return _public(Response("\n\n".join(blocks) + "\n", mimetype="text/plain"))


@bp.get(f"/{indexnow.KEY}.txt")
def indexnow_key() -> Response:
    return _public(Response(indexnow.KEY, mimetype="text/plain"))


@bp.get("/sitemap.xml")
def sitemap() -> Response:
    root = ElementTree.Element("urlset", xmlns=_NAMESPACE)
    for entry in sitemap_entries():
        url = ElementTree.SubElement(root, "url")
        ElementTree.SubElement(url, "loc").text = site_url(entry.path)
        if entry.last_modified is not None:
            ElementTree.SubElement(url, "lastmod").text = entry.last_modified.isoformat()
    body = ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)
    return _public(Response(body, mimetype="application/xml"))
