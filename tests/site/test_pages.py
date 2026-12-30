"""Dashboard, bill pages, and static pages render from published data."""

import csv
import json
import re
from collections import Counter
from datetime import date
from email.message import EmailMessage
from html import unescape
from pathlib import Path
from urllib.parse import unquote

import pytest
from flask.testing import FlaskClient

from tests.conftest import Pusher, bundle_dict
from tracker.db import Connection
from tracker.pages.routes import HR27_VOTES
from tracker.publish import dumps


@pytest.fixture
def published(pusher: Pusher) -> None:
    pusher.push({"J19": bundle_dict("J19"), "J45": bundle_dict("J45")})


def _text(client: FlaskClient, url: str, status: int = 200, **kw) -> str:
    response = client.get(url, **kw)
    assert response.status_code == status, (url, response.status_code)
    return response.get_data(as_text=True)


def _segment_ids(html: str) -> list[str]:
    return re.findall(r"tenure=([^\"&]+)", unescape(html))


def test_empty_site_says_so(client: FlaskClient):
    assert "No data has been published yet" in _text(client, "/")


def test_dashboard_full_page(client: FlaskClient, published: None):
    html = _text(client, "/")
    assert "Is Beacon Hill Following Its Own Rules?" in html
    assert "858 bill segments across 2 committees" in html
    assert "data-charts='" in html and 'class="strip"' in html
    assert "Showing 50 of 858" in html
    assert "Violation detected" in html and ">Non-Compliant<" not in html
    assert "<b>Unmet</b>" not in html and "<b>Not shown</b>" in html
    assert re.search(r"style=\"", html) is None, "inline styles break the CSP"


def test_keyset_pages_cover_every_segment_once(client: FlaskClient, published: None):
    for sort in ("severity", "bill", "due"):
        seen: list[str] = []
        url = f"/?committee=J19&sort={sort}"
        while url:
            html = _text(client, url, headers={"HX-Request": "true"})
            seen += _segment_ids(html.split('id="status-radios"')[0])
            match = re.search(r'href="\?([^"]*after=[^"]+)"[^>]*>Next', html)
            url = "/?" + unescape(match[1]) if match else ""
        assert len(seen) == len(set(seen)) == 791, sort


def test_filters(client: FlaskClient, published: None, db: Connection):
    html = _text(client, "/?status=compliant&committee=J45")
    assert "Showing 34 of 34" in html
    html = _text(client, "/?q=h.4319")
    assert "194/H4319:J45:unobserved" in html
    assert "referral not found in the bill history" in html
    word = (
        db.execute(
            "SELECT title FROM current_tenures WHERE committee_id = 'J45' ORDER BY bill_num LIMIT 1"
        )
        .fetchone()["title"]
        .split()[-1]
    )
    assert "No bill segments match" not in _text(client, f"/?q={word}")


@pytest.mark.parametrize(
    "value, column",
    [
        ("hearing-notice", "hearing_notice"),
        ("summary", "summary_posted"),
        ("vote", "votes_posted"),
        ("reporting-deadline", "report_out"),
    ],
)
def test_rule_filter_lists_only_segments_without_it(
    client: FlaskClient, published: None, db: Connection, value: str, column: str
):
    unmet = {
        r["tenure_id"]
        for r in db.execute(f"SELECT tenure_id FROM current_tenures WHERE {column} = 'Unmet'")
    }
    assert unmet
    html = _text(client, f"/?not_shown={value}&sort=bill")
    assert f"Showing {min(50, len(unmet))} of {len(unmet)}" in html
    assert set(_segment_ids(html)) <= unmet
    # The counts come from stored totals without a search, and from a query with one.
    searched = _text(client, f"/?not_shown={value}&q=act")
    n = db.execute(
        f"SELECT count(*) AS n FROM current_tenures WHERE {column} = 'Unmet'"
        " AND search @@ websearch_to_tsquery('english', 'act')"
    ).fetchone()["n"]
    assert f" of {n}\n" in searched if n else "No bill segments match" in searched
    assert "No bill segments match" in _text(client, f"/?not_shown={value}&status=compliant")


def test_chamber_filter(client: FlaskClient, published: None):
    html = _text(client, "/")
    assert '<option value="J">All Joint committees</option>' in html
    assert '<option value="H">' not in html, "chambers without data are not offered"
    joint = _text(client, "/?committee=J")
    assert "Showing 50 of 858" in joint
    assert "in Joint committees" in joint and "Compliance rate, Joint" in joint
    assert '<option value="J" selected>' in joint
    assert "No published data for this selection" in _text(client, "/?committee=H")
    assert "No bill segments match" in _text(client, "/?committee=S")


def test_bill_chamber_search(client: FlaskClient, published: None, db: Connection):
    for letter in ("H", "S"):
        n = db.execute(
            "SELECT count(*) AS n FROM current_tenures WHERE committee_id LIKE 'J%%'"
            " AND bill_id LIKE %s",
            (letter + "%",),
        ).fetchone()["n"]
        for q in (letter, letter.lower()):
            html = _text(client, f"/?committee=J&q={q}")
            assert f"of {n:,}" in html if n else "No bill segments match" in html


@pytest.mark.parametrize(
    "query",
    [
        "status=bogus",
        "not_shown=bogus",
        "committee=J0",
        "committee=X",
        "committee=HJ",
        "sort=up",
        "after=zzz",
        "q=" + "x" * 101,
    ],
)
def test_invalid_filters_are_400(client: FlaskClient, published: None, query: str):
    _text(client, f"/?{query}", status=400)


@pytest.mark.parametrize(
    "query, location",
    [
        ("emci=e02dd3b9-9ef9&emdi=340aeafd-a5f9&ceid=36025672", "/"),
        ("utm_source=x&committee=J19&q=a%26b", "/?committee=J19&q=a%26b"),
        ("status=bogus&nonsense=1", "/?status=bogus"),
    ],
)
def test_unknown_parameters_are_dropped(
    client: FlaskClient, published: None, query: str, location: str
):
    response = client.get(f"/?{query}")
    assert response.status_code == 302 and response.location == location


def test_htmx_fragment_swaps_out_of_band(client: FlaskClient, published: None):
    response = client.get(
        "/?q=&status=&committee=J45&sort=severity", headers={"HX-Request": "true"}
    )
    assert response.headers["HX-Push-Url"] == "/?committee=J45"
    html = response.get_data(as_text=True)
    assert html.lstrip().startswith('<div id="results">')
    assert html.count('hx-swap-oob="true"') == 4
    assert "<html" not in html


def test_etag_and_cache_headers(client: FlaskClient, app, published: None):
    first = client.get("/?committee=J19")
    assert first.headers["Cache-Control"] == "public, max-age=60"
    assert "frame-ancestors 'none'" in first.headers["Content-Security-Policy"]
    again = client.get("/?committee=J19", headers={"If-None-Match": first.headers["ETag"]})
    assert again.status_code == 304
    other = client.get(
        "/?committee=J19", headers={"If-None-Match": first.headers["ETag"], "HX-Request": "true"}
    )
    assert other.status_code == 200
    app.config["TRACKER_BUILD"] = "redeployed"
    redeployed = client.get("/?committee=J19", headers={"If-None-Match": first.headers["ETag"]})
    assert redeployed.status_code == 200, "a new build must not revalidate pages from the old one"


def test_bill_page_revalidates_until_the_next_publish(client: FlaskClient, pusher: Pusher):
    pusher.push({"J19": bundle_dict("J19")})
    first = client.get("/bills/194/H10")
    assert first.headers["Cache-Control"] == "public, max-age=60"
    held = {"If-None-Match": first.headers["ETag"]}
    again = client.get("/bills/194/H10", headers=held)
    assert again.status_code == 304 and not again.data
    assert client.get("/bills/194/H10?x=1", headers=held).status_code == 200
    pusher.push({"J45": bundle_dict("J45")})
    assert client.get("/bills/194/H10", headers=held).status_code == 200


def test_bill_page_and_audit(client: FlaskClient, published: None):
    _text(client, "/bills/194/h.10", status=301)
    html = _text(client, "/bills/194/H10")
    assert (
        "This bill has one segment: it was referred to the Joint Committee on the Judiciary" in html
    )
    assert "How this was decided" in html and "Provenance" in html
    assert "first published" in html
    fragment = _text(client, "/bills/194/H10/audit?tenure=194/H10:J19:2025-02-27")
    assert fragment.lstrip().startswith('<div class="audit-body">')
    assert "Joint Rule 10" in fragment or "House Rule 27" in fragment
    _text(client, "/bills/194/H10/audit?tenure=194/H11:J19:2025-02-27", status=404)
    _text(client, "/bills/194/H999999", status=404)


@pytest.mark.parametrize(
    "path",
    [
        "/methodology",
        "/about",
        "/press",
        "/privacy",
        "/terms",
        "/contact",
        "/committees/194",
        "/committees/194/J19",
        "/changes",
    ],
)
def test_static_pages(client: FlaskClient, published: None, path: str):
    _text(client, path)


def _meta(html: str, attr: str, key: str) -> str | None:
    match = re.search(rf'<meta {attr}="{re.escape(key)}" content="([^"]*)"', html)
    return unescape(match[1]) if match else None


@pytest.mark.parametrize(
    ("path", "title", "image"),
    [
        ("/", "Is the Massachusetts Legislature", "/cards/site.png?v="),
        ("/methodology", "Methodology", "/static/og/default.png"),
        ("/press", "Press", "/static/og/default.png"),
        ("/committees/194", "Committees", "/static/og/default.png"),
        ("/committees/194/J19", "Joint Committee on ", "/cards/committee/194/J19.png?v="),
        ("/bills/194/H10", "H10: ", "/cards/bill/194/H10.png?v="),
    ],
)
def test_link_preview_tags(client: FlaskClient, published: None, path: str, title: str, image: str):
    html = _text(client, path)
    assert (_meta(html, "property", "og:title") or "").startswith(title)
    assert "| Beacon Hill" not in (_meta(html, "property", "og:title") or "")
    assert _meta(html, "property", "og:description") == _meta(html, "name", "description")
    assert _meta(html, "property", "og:url") == f"http://localhost{path}"
    src = _meta(html, "property", "og:image") or ""
    assert src.startswith(f"http://localhost{image}")
    response = client.get(src.removeprefix("http://localhost"))
    assert response.status_code == 200 and response.mimetype == "image/png"
    assert _meta(html, "name", "twitter:card") == "summary_large_image"
    assert _meta(html, "name", "robots") is None


def test_committee_view_previews_its_committee(client: FlaskClient, published: None):
    html = _text(client, "/?committee=J19&sort=bill")
    assert _meta(html, "property", "og:url") == "http://localhost/committees/194/J19"
    assert (_meta(html, "property", "og:image") or "").startswith(
        "http://localhost/cards/committee/J19.png?v="
    )
    description = _meta(html, "name", "description") or ""
    assert re.match(r"\d+\.\d% of [\d,]+ bill segments in the Joint Committee on ", description)
    chamber = _text(client, "/?committee=J")
    assert "bill segments in Joint committees" in (_meta(chamber, "name", "description") or "")
    assert "/cards/committee/J.png?v=" in (_meta(chamber, "property", "og:image") or "")


def test_cards(client: FlaskClient, published: None):
    src = _meta(_text(client, "/"), "property", "og:image") or ""
    current = client.get(src.removeprefix("http://localhost"))
    assert current.data[:8] == b"\x89PNG\r\n\x1a\n"
    assert "immutable" in current.headers["Cache-Control"]
    assert client.get("/cards/site.png").headers["Cache-Control"] == "public, max-age=300"
    again = client.get("/cards/site.png", headers={"If-None-Match": current.headers["ETag"]})
    assert again.status_code == 304
    for path in ("/cards/committee/J19.png", "/cards/committee/J.png", "/cards/bill/194/H10.png"):
        assert client.get(path).mimetype == "image/png", path
    for path in (
        "/cards/committee/J999.png",
        "/cards/committee/xyz.png",
        "/cards/bill/194/H999999.png",
        "/cards/bill/194/h.10.png",
    ):
        assert client.get(path).status_code == 404, path


def test_card_url_changes_with_each_publication(
    client: FlaskClient, pusher: Pusher, published: None
):
    before = _meta(_text(client, "/"), "property", "og:image")
    pusher.push({"J19": bundle_dict("J19")})
    after = _meta(_text(client, "/"), "property", "og:image")
    assert before and after and before != after


def test_cards_before_any_data(client: FlaskClient):
    assert client.get("/cards/site.png").status_code == 404
    image = _meta(_text(client, "/"), "property", "og:image") or ""
    assert image.startswith("http://localhost/static/og/default.png")


def test_public_pages_have_their_own_description(client: FlaskClient, published: None):
    default = _meta(_text(client, "/"), "name", "description")
    for path in (
        "/methodology",
        "/about",
        "/press",
        "/committees/194",
        "/committees/194/J19",
        "/contact",
        "/bills/194/H10",
    ):
        assert _meta(_text(client, path), "name", "description") != default, path


@pytest.mark.parametrize("path", ["/signin", "/signup", "/nonexistent"])
def test_private_pages_are_noindex(client: FlaskClient, published: None, path: str):
    response = client.get(path)
    assert _meta(response.get_data(as_text=True), "name", "robots") == "noindex"


def test_methodology_quotes_cited_rules(client: FlaskClient, published: None):
    assert "Joint Rule 10" in _text(client, "/methodology")


def test_methodology_drops_refs_no_longer_cited(
    client: FlaskClient, published: None, db: Connection
):
    # A renumbered rule leaves its old ref in clauses with the same text; only current cites show.
    db.execute(
        "INSERT INTO clauses (text_hash, source, rule, paragraph, text, first_run_id)"
        " SELECT text_hash, 'JOINT', '1Z', 9, text, first_run_id FROM clauses LIMIT 1"
    )
    assert "Joint Rule 1Z" not in _text(client, "/methodology")


def test_contact_form(client: FlaskClient, app, published: None):
    html = _text(client, "/contact")
    assert "not available" in html
    token = None
    app.config["TRACKER_SETTINGS"] = app.config["TRACKER_SETTINGS"].model_copy(
        update={"smtp_host": "localhost", "mail_from": "a@b.org", "webmaster_email": "c@d.org"}
    )
    html = _text(client, "/contact")
    token = re.search(r'name="csrf_token" value="([^"]+)"', html)[1]
    assert (
        client.post("/contact", data={"email": "x@y.org", "message": "hello there"}).status_code
        == 400
    )
    bad = client.post("/contact", data={"csrf_token": token, "email": "nope", "message": "short"})
    assert bad.status_code == 422
    bot = client.post(
        "/contact",
        data={
            "csrf_token": token,
            "website": "spam",
            "email": "x@y.org",
            "message": "buy things now",
        },
    )
    assert bot.status_code == 200


def test_audit_trail_link_names_its_segment_in_the_email(
    client: FlaskClient, app, published: None, monkeypatch: pytest.MonkeyPatch
):
    sent: list[EmailMessage] = []
    monkeypatch.setattr(
        "tracker.pages.routes.send", lambda _settings, message: sent.append(message)
    )
    app.config["TRACKER_SETTINGS"] = app.config["TRACKER_SETTINGS"].model_copy(
        update={"smtp_host": "localhost", "mail_from": "a@b.org", "webmaster_email": "c@d.org"}
    )

    def write_from(url: str) -> EmailMessage:
        fields = dict(re.findall(r'type="hidden" name="(\w+)" value="([^"]+)"', _text(client, url)))
        data = fields | {"email": "x@y.org", "message": "The hearing was moved."}
        assert client.post("/contact", data=data).status_code == 200
        return sent[-1]

    segment_id = "194/H4319:J45:unobserved"
    links = re.findall(r'href="(/contact\?[^"]+)"', _text(client, "/bills/194/H4319"))
    link = next(unescape(u) for u in links if unquote(u).endswith(segment_id))
    email = write_from(link)
    assert "H4319" in email["Subject"] and "J45" in email["Subject"]
    assert segment_id in email.get_content()
    assert "/bills/194/H4319#seg-j45" in email.get_content()

    for stale in ("194/H9999:J45:2025-02-27", "nonsense"):
        assert "Segment:" not in write_from(f"/contact?segment={stale}").get_content()


def test_documents_served_under_site_csp(client: FlaskClient):
    pdf = client.get("/documents/missing_votes.pdf")
    assert pdf.status_code == 200 and pdf.mimetype == "application/pdf"
    for name in (
        "chair_independence_analysis",
        "compliance_cost_report",
        "hr27_timeout_analysis",
        "study_order_analysis",
    ):
        report = client.get(f"/documents/{name}.html")
        assert report.status_code == 200 and report.mimetype == "text/html"
        assert "'unsafe-inline'" not in report.headers["Content-Security-Policy"]
        html = report.get_data(as_text=True)
        assert re.search(r"<style|style=\"|<script|https://fonts", html) is None, name
        for sheet in re.findall(r'href="(/static/css/[^"]+)"', html):
            assert client.get(sheet).status_code == 200, sheet
    assert "max-age=86400" in pdf.headers["Cache-Control"]
    assert client.get("/documents/../config.py").status_code == 404
    assert client.get("/documents/nope.pdf").status_code == 404


def test_timeline_uses_site_layout(client: FlaskClient):
    page = client.get("/reports/timeline")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert 'class="site-header"' in html and 'href="/methodology"' in html
    assert '<script type="application/json" id="data">{' in html
    for asset in re.findall(r'(?:href|src)="(/static/(?:css|js)/reports/timeline\.[a-z]+)\?', html):
        assert client.get(asset).status_code == 200, asset
    old = client.get("/documents/timeline.html")
    assert old.status_code == 301 and old.headers["Location"].endswith("/reports/timeline")


def test_hr27_lists_every_row_of_the_dataset(client: FlaskClient):
    html = _text(client, "/reports/hr27")
    assert 'class="site-header"' in html
    rows = re.findall(
        r'<tr data-bill="(H\d+)" data-title="([^"]+)" data-order="(H\d+)" data-day="([\d-]+)"', html
    )
    csv_href = re.search(r'href="(/documents/hr27-list_[\d-]+\.csv)"', html)
    assert csv_href is not None
    data = client.get(csv_href.group(1)).get_data(as_text=True).splitlines()
    assert len(rows) == len(data) - 1 > 1000
    assert rows[0] == (
        "H114",
        "An Act to promote economic opportunities for cottage food entrepreneurs",
        "H5241",
        "2026-03-16",
    )
    assert data[0] == "bill,title,committee,date,count,text,link"
    committees = re.findall(r'data-committee="([^"]+)"', html)
    assert len(committees) == len(rows)
    options = re.findall(r'<option value="(Joint Committee on [^"]+)">[^<]+ \((\d+)\)', html)
    assert {c: int(n) for c, n in options} == Counter(committees)
    # Every bill said to have a vote is in the dataset, under the committee that took it.
    listed = {r["bill"]: r["committee"] for r in csv.DictReader(data)}
    for votes in HR27_VOTES:
        assert {listed.get(b) for b in votes.bills} == {votes.committee}
    for asset in re.findall(r'(?:href|src)="(/static/(?:css|js)/reports/hr27\.[a-z]+)\?', html):
        assert client.get(asset).status_code == 200, asset


def _short_share(notices: list[dict]) -> str:
    return f"{round(100 * sum(not n['met'] for n in notices) / len(notices))}%"


def test_hearing_notice_report_embeds_every_notice(client: FlaskClient):
    page = client.get("/reports/hearing-notice")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert 'class="site-header"' in html and 'href="/methodology"' in html
    embedded = re.search(r'<script type="application/json" id="data">(.*?)</script>', html)
    assert embedded is not None
    notices = json.loads(embedded.group(1))["notices"]
    assert len(notices) > 200
    assert html.count('<tr><td class="mono">') == len(notices)
    # The dek's figures come from the data: short notice early vs late in the week.
    weekday = [date.fromisoformat(n["posted"]).weekday() for n in notices]
    early = [n for n, d in zip(notices, weekday, strict=True) if d < 3]
    late = [n for n, d in zip(notices, weekday, strict=True) if d in (3, 4)]
    dek = re.search(r'<p class="dek">(.*?)</p>', html, re.S)
    assert dek is not None
    assert f"{_short_share(early)} of those posted Monday through Wednesday" in dek.group(1)
    assert f"against {_short_share(late)} of those posted Thursday or Friday" in dek.group(1)
    assert re.search(r'<style|style="', html) is None
    assets = re.findall(
        r'(?:href|src)="(/static/(?:css|js)/reports/hearing_notice\.[a-z]+)\?', html
    )
    assert len(assets) == 2
    for asset in assets:
        assert client.get(asset).status_code == 200, asset


def test_notice_cutoff_report_embeds_every_joint_notice(client: FlaskClient):
    page = client.get("/reports/notice-before-after")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert 'class="site-header"' in html and 'href="/methodology"' in html
    embedded = re.search(r'<script type="application/json" id="data">(.*?)</script>', html)
    assert embedded is not None
    data = json.loads(embedded.group(1))
    notices = data["notices"]
    assert all(n["c"].startswith("J") for n in notices)
    assert html.count('<tr><td class="mono">') == len(notices)
    # Exempt means announced before the cutoff, and nothing else.
    assert all(n["exempt"] == (n["posted"] < data["cutoff"]) for n in notices)
    assert all(n["met"] == (n["days"] >= 10) for n in notices)
    # The dek's figures come from the data.
    before = [n for n in notices if n["exempt"]]
    after = [n for n in notices if not n["exempt"]]
    dek = re.search(r'<p class="dek">(.*?)</p>', html, re.S)
    assert dek is not None
    for group in (before, after):
        met = sum(n["met"] for n in group)
        assert f"{met} of {len(group)} " in dek.group(1)
        assert f"({round(100 * met / len(group))}%)" in dek.group(1)
    # Every announcement lands in exactly one monthly column.
    counts = [int(n) for n in re.findall(r'<span class="bar-n">(\d+)</span>', html)]
    assert sum(counts) == len(notices)
    assert re.search(r'<style|style="', html) is None
    assets = re.findall(r'(?:href|src)="(/static/(?:css|js)/reports/notice_cutoff\.[a-z]+)\?', html)
    assert len(assets) == 2
    for asset in assets:
        assert client.get(asset).status_code == 200, asset


def test_vote_format_report_figures_come_from_its_records(client: FlaskClient):
    page = client.get("/reports/vote-format")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert 'class="site-header"' in html and 'href="/methodology"' in html
    embedded = re.search(r'<script type="application/json" id="data">(.*?)</script>', html)
    assert embedded is not None
    data = json.loads(embedded.group(1))
    records = data["records"]
    assert all(c.startswith("J") and c in data["committees"] for _, c, *_ in records)
    assert len({(bill, committee) for bill, committee, *_ in records}) == len(records)
    for _, _, heard, form, dated, places in records:
        assert form in "hdbn" and (form in "db") == bool(places)
        assert dated is None or (form != "n" and dated >= heard)
    # Each chamber's total row, and its quarters, account for every record.
    counts = re.search(r'id="counts">(.*?)</table>', html, re.S)
    assert counts is not None
    rows = [
        [re.sub(r"<.*?>", "", cell) for cell in re.findall(r"<td.*?>(.*?)</td>", row)]
        for row in re.findall(r"<tr.*?>(.*?)</tr>", counts.group(1), re.S)
    ]
    for chamber, name in (("H", "House"), ("S", "Senate")):
        own = [r for r in records if r[0][0] == chamber]
        total = next(r for r in rows if r[:2] == [name, "All"])
        quarters = [r for r in rows if r and r[0] == name and r[1] != "All"]
        for column, forms in ((2, "hdb"), (3, "h"), (4, "b"), (5, "d"), (6, "n")):
            expected = sum(r[3] in forms for r in own)
            assert int(total[column].split()[0].replace(",", "")) == expected
            found = (r[column].split()[0].replace(",", "") for r in quarters)
            assert sum(int(n) for n in found if n.isdigit()) == expected
    # The dek says the Senate stopped posting documents alone; the records must agree.
    last = max(r[4] for r in records if r[0][0] == "S" and r[3] == "d")
    after = [r for r in records if r[0][0] == "S" and r[4] and r[4] > last]
    dek = re.search(r'<p class="dek">(.*?)</p>', html, re.S)
    assert dek is not None
    assert f"Of the {len(after):,} dated after that, none were" in dek.group(1)
    assert re.search(r'<style|style="', html) is None
    assets = re.findall(r'(?:href|src)="(/static/(?:css|js)/reports/vote_format\.[a-z]+)\?', html)
    assert len(assets) == 2
    for asset in assets:
        assert client.get(asset).status_code == 200, asset


def test_extensions_report_figures_come_from_its_records(client: FlaskClient):
    page = client.get("/reports/extensions")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert 'class="site-header"' in html and 'href="/methodology"' in html
    embedded = re.search(r'<script type="application/json" id="data">(.*?)</script>', html)
    assert embedded is not None
    data = json.loads(embedded.group(1))
    records = data["records"]
    assert len({(bill, committee) for bill, committee, *_ in records}) == len(records)
    for bill, committee, heard, base, extended, due, reported, outcome, kind in records:
        assert bill.startswith("H") and committee in data["committees"] and bill in data["titles"]
        assert heard < base < extended and due <= extended
        assert outcome in "olnp" and (outcome in "ol") == bool(reported) == bool(kind)
        assert kind is None or kind in "rasd"
        if reported:
            assert (reported <= due) == (outcome == "o")
    # The dek's on-time count and share are the records'.
    on_time = sum(r[7] == "o" for r in records)
    dek = re.search(r'<p class="dek">(.*?)</p>', html, re.S)
    assert dek is not None
    assert f"reported {on_time:,} ({100 * on_time / len(records):.1f}%)" in dek.group(1)
    # Each committee row counts its own records, and the rows add up to the footer.
    table = re.search(r'id="committees">(.*?)</table>', html, re.S)
    assert table is not None
    rows = re.findall(r'<tr[^>]*>\s*<th scope="row">(.*?)</th>(.*?)</tr>', table.group(1), re.S)
    by_committee = Counter(r[1] for r in records)
    totals = Counter()
    for head, cells in rows:
        figures = [
            int(re.sub(r"<.*?>|,|%", "", c)) for c in re.findall(r"<td.*?>(.*?)</td>", cells)
        ]
        found = re.search(r">(J\d+)</a>", head)
        if found is None:
            assert unescape(re.sub(r"<.*?>", "", head)) == "All"
            assert figures[0] == len(records) == totals["total"]
            assert figures[1] == on_time == totals["on_time"]
            continue
        own = [r for r in records if r[1] == found.group(1)]
        assert figures[0] == by_committee[found.group(1)] == len(own)
        assert figures[1] == sum(r[7] == "o" for r in own)
        assert figures[3] == sum(r[7] == "l" for r in own)
        totals.update(total=figures[0], on_time=figures[1])
    assert re.search(r'<style|style="', html) is None
    assets = re.findall(r'(?:href|src)="(/static/(?:css|js)/reports/extensions\.[a-z]+)\?', html)
    assert len(assets) == 2
    for asset in assets:
        assert client.get(asset).status_code == 200, asset


def test_committee_votes_report_figures_come_from_its_records(client: FlaskClient):
    page = client.get("/reports/committee-votes")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert 'class="site-header"' in html and 'href="/methodology"' in html
    data = json.loads(
        (
            Path(__file__).resolve().parents[2] / "tracker/pages/data/committee-votes-194.json"
        ).read_text()
    )
    records = data["records"]
    assert len({(bill, committee) for bill, committee, *_ in records}) == len(records)
    for bill, committee, _dated, motion, *votes in records:
        assert bill[0] in "HS" and committee in data["committees"]
        assert motion in "pdso" and all(n >= 0 for n in votes) and sum(votes[:3]) > 0
    # No member names reach the page or its data.
    assert "member" not in json.dumps(records)
    # The dek's counts are the records'.
    no_adverse = sum(r[5] == 0 for r in records)
    adverse = sum(r[5] for r in records)
    dek = re.search(r'<p class="dek">(.*?)</p>', html, re.S)
    assert dek is not None
    assert f"{no_adverse:,} ({100 * no_adverse / len(records):.1f}%) had no Adverse" in dek.group(1)
    assert f"{adverse:,} ({100 * adverse / sum(sum(r[4:]) for r in records):.1f}%)" in dek.group(1)
    # One view per motion filter; each committee row counts its own records, and the rows add up.
    views = re.findall(r'<div class="view" data-view="(\w+)"(?: hidden)?>(.*?)</table>', html, re.S)
    assert [key for key, _ in views] == ["all", "p", "d", "s", "o"]
    assert sum(" hidden>" in m.group(0) for m in re.finditer(r'<div class="view"[^>]*>', html)) == 4
    for key, body in views:
        own = records if key == "all" else [r for r in records if r[3] == key]
        rows = re.findall(
            r'<th scope="row" data-v="[^"]*"><span class="mono">(\w+)</span>'
            r'.*?<td class="num" data-v="(\d+)"',
            body,
            re.S,
        )
        assert rows and sum(int(n) for _, n in rows) == len(own)
        for committee, n in rows:
            assert int(n) == sum(r[1] == committee for r in own)
    assert re.search(r'<style|style="', html) is None
    assets = re.findall(
        r'(?:href|src)="(/static/(?:css|js)/reports/committee_votes\.[a-z]+)\?', html
    )
    assert len(assets) == 2
    for asset in assets:
        assert client.get(asset).status_code == 200, asset


def test_missed_requirements_report_figures_come_from_its_records(client: FlaskClient):
    page = client.get("/reports/missed-requirements")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    data = json.loads(
        (
            Path(__file__).resolve().parents[2] / "tracker/pages/data/missed-requirements-194.json"
        ).read_text()
    )
    records = data["records"]
    assert len({tuple(r[:3]) for r in records}) == len(records)
    for bill, committee, _referred, missed, late, notice in records:
        assert bill[0] in "HS" and committee in data["committees"]
        assert missed == "".join(k for k in "rhvs" if k in missed)
        assert late is None or ("r" in missed and late > 0)
        assert notice is None or ("h" in missed and notice < 10)
    # One column per combination, each with its own records and a dot per requirement missed.
    combos = Counter(r[3] or "none" for r in records)
    columns = re.findall(r'<g class="column" data-combo="(\w+)".*?</g>', html, re.S)
    assert len(columns) == len(set(columns)) and set(columns) == set(combos)
    for m in re.finditer(r'<g class="column" data-combo="(\w+)".*?</g>', html, re.S):
        n = re.search(r'<text class="n"[^>]*>([\d,]+)</text>', m[0])
        assert n is not None and int(n[1].replace(",", "")) == combos[m[1]]
        assert m[0].count('class="on"') == (0 if m[1] == "none" else len(m[1]))
    # The five groups, the committee table's total row and the dek agree with the records.
    sizes = Counter(len(r[3]) for r in records)
    shown = re.findall(r'<text class="g-n"[^>]*>([\d,]+)</text>', html)
    assert [int(n.replace(",", "")) for n in shown] == [sizes[i] for i in range(5)]
    rows = re.findall(r'<td class="num" data-v="(\d+)">', html)
    assert sum(map(int, rows)) == 2 * len(records)
    several = sizes[2] + sizes[3] + sizes[4]
    assert f"{several:,} ({100 * several / len(records):.1f}%) missed two or more" in html
    assert re.search(r'<style|style="', html) is None
    assets = re.findall(
        r'(?:href|src)="(/static/(?:css|js)/reports/missed_requirements\.[a-z]+)\?', html
    )
    assert len(assets) == 2
    for asset in assets:
        assert client.get(asset).status_code == 200, asset


def test_missing_votes_report_lists_its_dataset(client: FlaskClient):
    page = client.get("/reports/missing-votes")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    csv_href = re.search(r'href="(/documents/missing-votes_[\d-]+\.csv)"', html)
    assert csv_href is not None
    rows = list(csv.DictReader(client.get(csv_href[1]).get_data(as_text=True).splitlines()))
    shown = re.findall(r'<tr data-bill="([HS]\d+)"', html)
    assert shown == [r["bill"] for r in rows]
    # The CSV and the JSON come from one run: each committee's rows are its missing count.
    path = Path(__file__).resolve().parents[2] / "tracker/pages/data/missing-votes-194.json"
    data = json.loads(path.read_text())
    missing = {c["name"]: c["missing"] for c in data["committees"].values() if c["missing"]}
    assert missing == Counter(r["committee"] for r in rows)
    late = sum(c["late"] for c in data["committees"].values())
    assert late == sum(len(r["bills"]) for r in data["late_records"])
    # A suggested search shows as many bills as its words or phrases find.
    searches = re.findall(r'data-query="([^"]+)".*?<span class="n">(\d+)</span>', html)
    assert searches
    for query, n in searches:
        terms = [t.strip('"').lower() for t in unescape(query).split(" OR ")]
        found = [r for r in rows if any(t in r["title"].lower() for t in terms)]
        assert int(n) == len(found) > 0, query
    # Sick leave bank bills name an employee, and the names stay out of the page and the CSV.
    for title in (r["title"] for r in rows if "sick leave bank for" in r["title"].lower()):
        assert "sick leave bank for [name omitted]" in title
    assert re.search(r'<style|style="', html) is None
    assets = re.findall(r'(?:href|src)="(/static/(?:css|js)/reports/missing_votes\.[a-z]+)\?', html)
    assert len(assets) == 2
    for asset in assets:
        assert client.get(asset).status_code == 200, asset


def test_after_committee_report_figures_come_from_its_csv(client: FlaskClient):
    page = client.get("/reports/after-committee")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    csv_href = re.search(r'href="(/documents/after-committee_[\d-]+\.csv)"', html)
    assert csv_href is not None
    rows = list(csv.DictReader(client.get(csv_href[1]).get_data(as_text=True).splitlines()))
    assert len({r["bill"] for r in rows}) == len(rows)
    shown = {
        key: tuple(int(n.replace(",", "")) for n in re.findall(r'<td class="num">([\d,]+)', cells))
        for key, cells in re.findall(r'<tr data-result="(\w+)">(.*?)</tr>', html, re.S)
    }
    outcomes = Counter((r["result"], r["outcome"]) for r in rows)
    for result in {r["result"] for r in rows}:
        passed, moved, idle = (outcomes[result, o] for o in ("passed", "moved", "idle"))
        assert shown[result][:4] == (passed + moved + idle, passed, moved, idle)
    # A bill only counts as meeting all four rules if none was missed.
    assert all(bool(r["missed"]) == (r["result"] == "missed") for r in rows)
    # The CSV and the JSON come from one run.
    path = Path(__file__).resolve().parents[2] / "tracker/pages/data/after-committee-194.json"
    data = json.loads(path.read_text())
    idle_bills = {r["bill"] for r in rows if r["outcome"] == "idle"}
    assert set(data["same_title_passed"]) <= idle_bills
    for group in data["groups"].values():
        assert all(sum(t.values()) == group["referrals"] for t in group["rules"].values())
    for title in (r["title"] for r in rows if "sick leave bank for" in r["title"].lower()):
        assert "sick leave bank for [name omitted]" in title
    assert re.search(r'<style|style="', html) is None


def test_rules_demo_report_says_its_rules_are_fake(client: FlaskClient):
    page = client.get("/reports/rules-demo")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert 'class="site-header"' in html and 'href="/methodology"' in html
    for tag in ("title", "h1"):
        assert re.search(rf"<{tag}>[^<]*fake", html), tag
    assert re.search(r'<meta name="description" content="[^"]*fake', html)
    assert html.index('class="fake-banner"') < html.index('class="dek"')
    # Every option that applies a made-up rule is marked as one.
    options = re.findall(r'<label class="option fake">(.*?)</label>', html, re.S)
    assert len(options) == 4 and all('<span class="fake-tag">Fake</span>' in o for o in options)
    embedded = re.search(r'<script type="application/json" id="data">(.*?)</script>', html)
    assert embedded is not None
    data = json.loads(embedded.group(1))
    assert all(c.startswith("J") for _, c, _ in data["segments"])
    # The dek's figures come from the data.
    dek = re.search(r'<p class="dek">(.*?)</p>', html, re.S)
    assert dek is not None
    for side in (0, 1):
        clear = sum("U" not in data["outcomes"][o][side] for _, _, o in data["segments"])
        assert f"{100 * clear / len(data['segments']):.1f}%" in dek.group(1)
    assert re.search(r'<style|style="', html) is None
    assets = re.findall(r'(?:href|src)="(/static/(?:css|js)/reports/rules_demo\.[a-z]+)\?', html)
    assert len(assets) == 2
    for asset in assets:
        assert client.get(asset).status_code == 200, asset


def _with_owed_nothing(bill_id: str = "H9999") -> dict:
    bundle = bundle_dict("J45")
    bundle["bills"].append(
        {
            "bill_id": bill_id,
            "title": "An Act owing nothing",
            "url": f"https://malegislature.gov/Bills/194/{bill_id}",
        }
    )
    bundle["no_requirements"] = [
        {
            "tenure_id": f"194/{bill_id}:J45:2025-03-01",
            "bill_id": bill_id,
            "committee_id": "J45",
            "referred_on": "2025-03-01",
            "reason": "none_yet",
            "awaiting": ["votes_posted"],
        }
    ]
    return bundle


def test_referral_owing_nothing_shows_without_a_status(
    client: FlaskClient, pusher: Pusher, db: Connection
):
    pusher.push({"J45": bundle_dict("J45")})
    before = db.execute("SELECT * FROM committee_stats WHERE committee_id = 'J45'").fetchone()
    run_id = pusher.push({"J45": _with_owed_nothing()})

    after = db.execute("SELECT * FROM committee_stats WHERE committee_id = 'J45'").fetchone()
    for column in ("total", "compliant", "provisional", "non_compliant", "compliance_rate"):
        assert after[column] == before[column], column
    html = _text(client, "/bills/194/H9999")
    assert "No applicable requirements" in html
    assert "Nothing is owed yet. A vote record will be due once the committee reports." in html
    assert "has no status" in html
    assert "1 more referral to this committee owes nothing" in _text(client, "/?committee=J45")

    rebuilt = dumps.bundle(db, run_id, "J45")
    (item,) = rebuilt.no_requirements
    assert (item.tenure_id, item.reason.value, [a.value for a in item.awaiting]) == (
        "194/H9999:J45:2025-03-01",
        "none_yet",
        ["votes_posted"],
    )


def test_carried_bill_points_to_the_document_checked(
    client: FlaskClient, pusher: Pusher, db: Connection
):
    bundle = _with_owed_nothing()
    (item,) = bundle["no_requirements"]
    carrier = bundle["tenures"][0]["bill_id"]
    item |= {"reason": "accompanied", "awaiting": [], "carried_by": carrier}
    run_id = pusher.push({"J45": bundle})

    html = _text(client, "/bills/194/H9999")
    assert "Came before the committee" in html
    assert f'href="/bills/194/{carrier}"' in html
    assert "which is checked instead" in html
    assert "as part of a study order or new draft checked instead" in _text(
        client, "/?committee=J45"
    )

    (rebuilt,) = dumps.bundle(db, run_id, "J45").no_requirements
    assert (rebuilt.reason.value, rebuilt.carried_by) == ("accompanied", carrier)


def test_record_gap_shows_its_note(client: FlaskClient, pusher: Pusher, db: Connection):
    bundle = _with_owed_nothing()
    (item,) = bundle["no_requirements"]
    note = "The bill history does not record its transfer to the committee."
    item |= {"reason": "record_incomplete", "awaiting": [], "note": note}
    run_id = pusher.push({"J45": bundle})

    html = _text(client, "/bills/194/H9999")
    assert "Came before the committee" in html
    assert "does not show how this bill came before the committee" in html
    assert note in html
    assert "where the legislative record does not show" in _text(client, "/?committee=J45")

    (rebuilt,) = dumps.bundle(db, run_id, "J45").no_requirements
    assert (rebuilt.reason.value, rebuilt.note) == ("record_incomplete", note)


def test_search_opens_the_one_bill_it_names(client: FlaskClient, pusher: Pusher):
    pusher.push({"J45": _with_owed_nothing()})
    # H9999 is in no list of segments, but it has a page.
    for q in ("H9999", "h.9999", "HB 9999", "H.B. 9999", "9999"):
        response = client.get("/search", query_string={"q": q})
        assert response.status_code == 302 and response.location == "/bills/194/H9999", q


@pytest.mark.parametrize(
    "q, location",
    [
        ("cottage food", "/?q=cottage+food#results"),
        ("H99999", "/?q=H99999#results"),
        ("HD9999", "/?q=HD9999#results"),
        ("  ", "/"),
    ],
)
def test_search_lists_bills_when_it_names_none(
    client: FlaskClient, published: None, q: str, location: str
):
    response = client.get("/search", query_string={"q": q})
    assert response.status_code == 302 and response.location == location


def test_search_before_any_data(client: FlaskClient):
    assert client.get("/search?q=H10").location == "/?q=H10#results"


def _suggested(client: FlaskClient, q: str) -> list[str]:
    return re.findall(r'href="([^"]+)"', _text(client, "/suggest", query_string={"q": q}))


def test_suggestions_hold_while_a_word_is_typed(client: FlaskClient, published: None):
    title = "An Act relative to increasing transparency in juvenile court proceedings"
    bill = next(b for b in bundle_dict("J19")["bills"] if b["title"] == title)
    for n in range(6, len("transparency") + 1):
        q = "juvenile " + "transparency"[:n]
        assert f"/bills/194/{bill['bill_id']}" in _suggested(client, q), q
    assert _suggested(client, "judic")[0] == "/committees/194/J19"
    assert not _suggested(client, "zzzz")


def test_suggestions_for_a_number_start_with_the_bill_it_names(client: FlaskClient, pusher: Pusher):
    pusher.push({"J45": _with_owed_nothing()})
    # H9999 is in no list of segments, but it has a page.
    for q in ("H9999", "h.9999", "9999", "H99"):
        assert _suggested(client, q)[0] == "/bills/194/H9999", q


@pytest.mark.parametrize("q", ["", "  ", "'", "a' | b", "&|!():*\\", "<->", "caf\u00e9 \u00b2"])
def test_suggestions_accept_any_text(client: FlaskClient, published: None, q: str):
    assert client.get("/suggest", query_string={"q": q}).status_code == 200


def test_number_shared_by_two_bills_links_to_both(
    client: FlaskClient, pusher: Pusher, db: Connection
):
    pusher.push({"J45": bundle_dict("J45")})
    listed = db.execute(
        "SELECT bill_id, bill_num FROM current_tenures WHERE bill_id LIKE 'H%%' LIMIT 1"
    ).fetchone()
    number = listed["bill_num"]
    pusher.push({"J45": _with_owed_nothing(f"S{number}")})

    assert client.get(f"/search?q={number}").location == f"/?q={number}#results"
    html = _text(client, f"/?q={number}")
    assert f"tenure=194/{listed['bill_id']}:" in unescape(html)
    for bill_id in (f"H{number}", f"S{number}"):
        assert f'<a class="mono" href="/bills/194/{bill_id}">' in html


def test_committee_names_link_to_committee_pages(client: FlaskClient, pusher: Pusher):
    without_page = _with_owed_nothing()
    without_page["tenures"] = []
    without_page["bills"] = [b for b in without_page["bills"] if b["bill_id"] == "H9999"]
    pusher.push({"J19": bundle_dict("J19"), "J45": without_page})
    bill_id = bundle_dict("J19")["tenures"][0]["bill_id"]
    assert '<a href="/committees/194/J19">' in _text(client, f"/bills/194/{bill_id}")
    html = _text(client, "/bills/194/H9999")
    assert "No applicable requirements" in html and "/committees/194/J45" not in html

    pusher.push({"J45": _with_owed_nothing()})
    assert '<a href="/committees/194/J45">' in _text(client, "/bills/194/H9999")


def test_bill_index_lists_every_bill_once(client: FlaskClient, pusher: Pusher):
    owed = _with_owed_nothing()
    pusher.push({"J19": bundle_dict("J19"), "J45": owed})
    expected = {
        t["bill_id"]
        for b in (bundle_dict("J19"), owed)
        for t in [*b["tenures"], *b.get("no_requirements", [])]
    }
    ranges = re.findall(
        r'<a class="mono" href="(/bills/194/(?:house|senate)/(\d+)-(\d+))">',
        _text(client, "/bills/194"),
    )
    assert ranges
    seen: list[str] = []
    for path, start, end in ranges:
        assert int(start) % 500 == 1 and int(end) == int(start) + 499, path
        bills = re.findall(r'<a class="mono" href="/bills/194/([HS]\d+)">', _text(client, path))
        assert bills and all(int(start) <= int(b[1:]) <= int(end) for b in bills), path
        seen += bills
    assert len(seen) == len(set(seen)) and set(seen) == expected
    crumbs = re.search(r'<p class="crumbs">.*?</p>', _text(client, "/bills/194/H9999"))
    assert crumbs is not None and 'href="/bills/194">194th session bills</a>' in crumbs.group(0)


@pytest.mark.parametrize(
    "path",
    [
        "/bills/193",
        "/bills/194/house/2-501",
        "/bills/194/house/1-499",
        "/bills/194/house/99501-100000",
        "/bills/194/joint/1-500",
    ],
)
def test_bill_index_refuses_other_ranges(client: FlaskClient, published: None, path: str):
    _text(client, path, status=404)


def test_hr27_links_tracked_bills_to_their_pages(client: FlaskClient, pusher: Pusher):
    pusher.push({"J45": bundle_dict("J45")})
    tracked = {t["bill_id"] for t in bundle_dict("J45")["tenures"]}
    rows = re.findall(
        r'<tr data-bill="(H\d+)" data-title="[^"]*" data-order="(H\d+)"(.*?)</tr>',
        _text(client, "/reports/hr27"),
        re.S,
    )
    assert "H114" in tracked and any(bill in tracked for bill, _, _ in rows)
    for bill, order, row in rows:
        for bill_id in (bill, order):
            official = f'href="https://malegislature.gov/Bills/194/{bill_id}"'
            assert official in row, bill_id
            assert (f'href="/bills/194/{bill_id}"' in row) == (bill_id in tracked), bill_id
        assert row.count("(source)") == len({bill, order} & tracked), bill
