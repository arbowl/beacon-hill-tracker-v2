"""Committee pages and each session's committee table."""

import json
import re

import pytest
from flask.testing import FlaskClient

from tests.conftest import Pusher, bundle_dict
from tracker.db import Connection


@pytest.fixture
def published(pusher: Pusher) -> None:
    pusher.push({"J19": bundle_dict("J19"), "J45": bundle_dict("J45")})


def _text(client: FlaskClient, url: str, status: int = 200, **kw) -> str:
    response = client.get(url, **kw)
    assert response.status_code == status, (url, response.status_code)
    return response.get_data(as_text=True)


def _head(html: str, pattern: str) -> str:
    found = re.search(pattern, html)
    assert found is not None, pattern
    return found.group(1)


def test_committee_page_describes_one_committee(client: FlaskClient, published: None):
    html = _text(client, "/committees/194/J19")
    name = _head(html, r"<h1>([^<]+)</h1>")
    assert name.startswith("Joint Committee on ")
    assert '<link rel="canonical" href="http://localhost/committees/194/J19">' in html
    title = _head(html, r"<title>([^<]+)</title>")
    assert title == f"{name}, 194th General Court | Beacon Hill Compliance Tracker"
    assert "%" not in title and "%" not in _head(
        html, r'<meta name="description" content="([^"]+)"'
    )
    assert "<canvas" not in html and 'class="strip"' not in html
    assert 'href="https://malegislature.gov/Committees/Detail/J19"' in html
    blocks = re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
    (crumbs,) = [b for b in map(json.loads, blocks) if b["@type"] == "BreadcrumbList"]
    assert [i["item"] for i in crumbs["itemListElement"]] == [
        "http://localhost/",
        "http://localhost/committees/194",
        "http://localhost/committees/194/J19",
    ]


def test_requirement_table_counts_every_checked_segment(
    client: FlaskClient, published: None, db: Connection
):
    html = _text(client, "/committees/194/J19")
    row = db.execute(
        "SELECT count(*) FILTER (WHERE referral_observed) AS checked, count(*) AS total"
        " FROM current_tenures WHERE committee_id = 'J19'"
    ).fetchone()
    assert row is not None
    rows = re.findall(
        r'<tr><th scope="row">([^<]+)</th>((?:<td class="num">[\d,]+</td>){4})</tr>', html
    )
    assert [name for name, _ in rows] == ["Hearing notice", "Summary", "Vote", "Reported out"]
    for name, cells in rows:
        counts = [int(n.replace(",", "")) for n in re.findall(r">([\d,]+)<", cells)]
        assert sum(counts) == row["checked"], name
    assert f"{row['total']:,} bill segment" in html


def test_committee_list_filters_stay_on_the_page(client: FlaskClient, published: None):
    html = _text(client, "/committees/194/J19?status=non-compliant&committee=J45")
    assert 'action="/committees/194/J19"' in html and "J45" not in _head(html, r"<h1>([^<]+)</h1>")
    relative = re.findall(r'href="\?([^"]*)"', html)
    assert relative and not any("committee=" in q for q in relative)
    response = client.get("/committees/194/J19?sort=bill", headers={"HX-Request": "true"})
    assert response.headers["HX-Push-Url"] == "/committees/194/J19?sort=bill"
    assert 'id="results"' in response.text and "<h1>" not in response.text


@pytest.mark.parametrize(
    "path, status",
    [
        ("/committees/194/J99", 404),
        ("/committees/194/J", 404),
        ("/committees/193/J19", 404),
        ("/committees/193", 404),
        ("/committees/194/J19?status=bogus", 400),
    ],
)
def test_committee_pages_refuse_what_they_do_not_have(
    client: FlaskClient, published: None, path: str, status: int
):
    _text(client, path, status=status)


def test_committee_table_lives_under_its_session(client: FlaskClient, published: None):
    response = client.get("/committees")
    assert response.status_code == 302 and response.location == "/committees/194"
    html = _text(client, "/committees/194")
    assert 'href="/committees/194/J19"' in html and 'href="/committees/194/J45"' in html
    assert '<link rel="canonical" href="http://localhost/committees/194">' in html


def test_small_committee_shows_no_empty_sections(client: FlaskClient, pusher: Pusher):
    bundle = bundle_dict("J45")
    bundle["tenures"] = bundle["tenures"][:1]
    kept = bundle["tenures"][0]["bill_id"]
    bundle["bills"] = [b for b in bundle["bills"] if b["bill_id"] == kept]
    pusher.push({"J45": bundle})
    html = _text(client, "/committees/194/J45")
    assert "1 bill referred" in html and "1 bill segment:" in html
    assert "Coming due" not in html and "Also:" not in html
    assert "not checked against the requirements" not in html


def test_coming_due_lists_the_soonest_deadlines(
    client: FlaskClient, published: None, db: Connection
):
    assert "Coming due" not in _text(client, "/committees/194/J19")
    db.execute(
        "UPDATE current_tenures"
        " SET next_due = (now() AT TIME ZONE 'America/New_York')::date + n::int"
        " FROM (SELECT tenure_id, row_number() OVER (ORDER BY tenure_id) AS n"
        "       FROM current_tenures WHERE committee_id = 'J19' LIMIT 7) d"
        " WHERE current_tenures.tenure_id = d.tenure_id"
    )
    html = _text(client, "/committees/194/J19")
    assert "7 bill segments have a pending requirement due in the next 14 days" in html
    due = re.search(r'<ul class="due-list">(.*?)</ul>', html, re.S)
    assert due is not None and due.group(1).count("<li>") == 5
    assert 'href="/committees/194/J19?sort=due"' in html


def test_current_session_links_redirect_each_time(client: FlaskClient, published: None):
    for path, target in [
        ("/committees/J19", "/committees/194/J19"),
        ("/committees?committee=J19", "/committees/194/J19"),
        ("/committees?committee=bogus", "/committees/194"),
    ]:
        response = client.get(path)
        assert response.status_code == 302 and response.location == target, path
    _text(client, "/committees/X1", status=404)


def test_dashboard_offers_committees_as_pages_not_filters(client: FlaskClient, published: None):
    html = _text(client, "/")
    start = html.index('<form id="filter-form"')
    filter_form = html[start : html.index("</form>", start)]
    assert 'value="J19"' not in filter_form and '<option value="J">' in filter_form
    picker = re.search(
        r'<form class="field committee-jump" action="/committees".*?</form>', html, re.S
    )
    assert picker is not None and '<option value="J19">' in picker.group(0)
    assert "data-submit-on-change" in picker.group(0) and "<noscript>" in picker.group(0)


def test_committee_page_previews_its_session_card(client: FlaskClient, published: None):
    html = _text(client, "/committees/194/J19")
    image = _head(html, r'<meta property="og:image" content="([^"]+)"')
    assert image.startswith("http://localhost/cards/committee/194/J19.png?v=")
    card = client.get(image.removeprefix("http://localhost"))
    assert card.status_code == 200 and card.mimetype == "image/png"
    assert client.get("/cards/committee/193/J19.png?v=x").status_code == 404
