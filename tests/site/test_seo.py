"""robots.txt, the sitemap, canonical links, and structured data."""

import json
import re
from datetime import date
from urllib.robotparser import RobotFileParser
from xml.etree import ElementTree

from flask import Flask
from flask.testing import FlaskClient

from tests.conftest import Pusher, bundle_dict
from tracker.updates import posts

_NS = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
_BILL_PAGE = re.compile(r"/bills/\d+/[HS]\d+$")


def _sitemap(client: FlaskClient) -> dict[str, str | None]:
    """lastmod by URL; fails on a repeated URL."""
    response = client.get("/sitemap.xml")
    assert response.status_code == 200 and response.mimetype == "application/xml"
    urls = ElementTree.fromstring(response.data).findall("s:url", _NS)
    found = {u.findtext("s:loc", namespaces=_NS): u.findtext("s:lastmod", None, _NS) for u in urls}
    assert len(found) == len(urls)
    return found


def test_robots_limits_crawlers_and_names_the_sitemap(client: FlaskClient):
    response = client.get("/robots.txt")
    assert response.status_code == 200 and response.mimetype == "text/plain"
    robots = RobotFileParser()
    robots.parse(response.text.splitlines())
    assert robots.site_maps() == ["http://localhost/sitemap.xml"]
    bill, card = "/bills/194/H10", "/cards/bill/194/H10.png"
    for agent in ("Googlebot", "Twitterbot", "facebookexternalhit"):
        assert all(robots.can_fetch(agent, p) for p in ("/", bill, card, "/static/css/site.css"))
    for agent in ("meta-webindexer", "Amazonbot"):
        assert robots.can_fetch(agent, bill) and not robots.can_fetch(agent, card)
    for agent in ("Googlebot", "meta-webindexer", "Amazonbot"):
        assert not robots.can_fetch(agent, "/embed?kind=bill&bill=H10")
        assert not robots.can_fetch(agent, f"/signin?next={bill}")
        assert not robots.can_fetch(agent, "/contact?segment=194/H10:J45:2025-02-27")
        assert robots.can_fetch(agent, "/contact")
    for agent in ("AwarioBot", "ElevenlabsCrawler", "MJ12bot", "ShapBot"):
        assert not robots.can_fetch(agent, bill)


def test_sitemap_urls_use_the_site_url(client: FlaskClient, app: Flask):
    app.config["TRACKER_SETTINGS"] = app.config["TRACKER_SETTINGS"].model_copy(
        update={"site_url": "https://tracker.example.org"}
    )
    assert all(url.startswith("https://tracker.example.org/") for url in _sitemap(client))
    assert "Sitemap: https://tracker.example.org/sitemap.xml" in client.get("/robots.txt").text


def test_sitemap_pages_resolve_and_are_their_own_canonical(client: FlaskClient, pusher: Pusher):
    pusher.push({"J45": bundle_dict("J45")})
    pages = [u for u in _sitemap(client) if "/bills/" not in u]
    assert "http://localhost/" in pages
    for url in pages:
        response = client.get(url.removeprefix("http://localhost"))
        assert response.status_code == 200, url
        assert f'<link rel="canonical" href="{url}">' in response.text, url
        assert 'name="robots"' not in response.text, url


def test_sitemap_lists_each_report_with_its_compile_date(client: FlaskClient):
    found = _sitemap(client)
    reports = {u: m for u, m in found.items() if "/reports/" in u}
    assert reports == {
        "http://localhost/reports/timeline": "2026-11-29",
        "http://localhost/reports/hr27": "2026-12-16",
        "http://localhost/reports/hearing-notice": "2026-12-07",
        "http://localhost/reports/notice-before-after": "2026-12-08",
        "http://localhost/reports/conference": "2026-12-09",
        "http://localhost/reports/rules-demo": "2026-12-11",
        "http://localhost/reports/vote-format": "2026-12-15",
        "http://localhost/reports/extensions": "2026-12-18",
        "http://localhost/reports/committee-votes": "2026-12-21",
        "http://localhost/reports/missed-requirements": "2026-12-21",
        "http://localhost/reports/missing-votes": "2026-12-29",
        "http://localhost/reports/after-committee": "2026-12-30",
    }


def test_sitemap_lists_each_bill_page_once(client: FlaskClient, pusher: Pusher):
    bundle = bundle_dict("J45")
    bundle["bills"].append(
        {
            "bill_id": "H9999",
            "title": "An Act owing nothing",
            "url": "https://malegislature.gov/Bills/194/H9999",
        }
    )
    bundle["no_requirements"] = [
        {
            "tenure_id": "194/H9999:J45:2025-03-01",
            "bill_id": "H9999",
            "committee_id": "J45",
            "referred_on": "2025-03-01",
            "reason": "none_yet",
            "awaiting": ["votes_posted"],
        }
    ]
    pusher.push({"J19": bundle_dict("J19"), "J45": bundle})
    expected = {
        f"http://localhost/bills/194/{t['bill_id']}"
        for b in (bundle_dict("J19"), bundle)
        for t in [*b["tenures"], *b.get("no_requirements", [])]
    }
    assert "http://localhost/bills/194/H9999" in expected
    assert {u for u in _sitemap(client) if _BILL_PAGE.search(u)} == expected


def test_sitemap_dates_updates(client: FlaskClient, app: Flask):
    text = (
        '+++\ntitle = "A post"\npublished = 2026-01-02\nupdated = 2026-02-03\n'
        'category = "announcement"\nsummary = "Summary"\n+++\nBody\n'
    )
    posts.install(app, (posts.parse("a-post", text),))
    found = _sitemap(client)
    assert found["http://localhost/updates/a-post"] == date(2026, 2, 3).isoformat()
    assert found["http://localhost/"] is None


def test_sitemap_lists_committee_pages_and_chamber_views_with_dates(
    client: FlaskClient, pusher: Pusher
):
    pusher.push({"J19": bundle_dict("J19"), "J45": bundle_dict("J45")})
    found = _sitemap(client)
    assert {u for u in found if "?committee=" in u} == {"http://localhost/?committee=J"}
    assert {u for u in found if "/committees/" in u} == {
        "http://localhost/committees/194",
        "http://localhost/committees/194/J19",
        "http://localhost/committees/194/J45",
    }
    dated = {u: d for u, d in found.items() if _BILL_PAGE.search(u) or "committee" in u.lower()}
    assert dated and all(d and date.fromisoformat(d) for d in dated.values())


def _structured_data(html: str) -> list[dict]:
    blocks = re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
    return [json.loads(b) for b in blocks]


def _by_type(html: str) -> dict[str, dict]:
    """Nodes by @type; fails on a repeated type."""
    nodes = _structured_data(html)
    found = {n["@type"]: n for n in nodes}
    assert len(found) == len(nodes)
    return found


def _crumbs(html: str) -> list[tuple[str, str]]:
    items = _by_type(html)["BreadcrumbList"]["itemListElement"]
    assert [i["position"] for i in items] == list(range(1, len(items) + 1))
    return [(i["name"], i["item"]) for i in items]


_ORG_ID = "http://localhost/#organization"


def test_every_page_names_the_organization(client: FlaskClient, pusher: Pusher):
    pusher.push({"J19": bundle_dict("J19")})
    for path in ("/", "/methodology", "/updates", "/no-such-page"):
        org = _by_type(client.get(path).get_data(as_text=True))["Organization"]
        assert org["@id"] == _ORG_ID and org["url"] == "http://localhost/", path
        assert org["sameAs"] == ["https://github.com/arbowl/beacon-hill-compliance-tracker-v2"]
    logo = client.get(org["logo"].removeprefix("http://localhost"))
    assert logo.status_code == 200 and logo.mimetype == "image/png"


def test_home_describes_the_site_and_dataset(client: FlaskClient, pusher: Pusher):
    pusher.push({"J19": bundle_dict("J19")})
    html = client.get("/").get_data(as_text=True)
    assert "<title>Is the Massachusetts Legislature Following Its Own Rules? | Beacon Hill" in html
    types = _by_type(html)
    assert set(types) == {"Organization", "WebSite", "Dataset"}
    assert types["WebSite"]["publisher"] == {"@id": _ORG_ID}
    dataset = types["Dataset"]
    assert dataset["url"] == "http://localhost/" and dataset["dateModified"]
    assert dataset["creator"] == {"@id": _ORG_ID}
    assert dataset["license"] == "http://localhost/terms"
    assert dataset["isBasedOn"] == "https://malegislature.gov"
    referred = [date.fromisoformat(t["referred_on"]) for t in bundle_dict("J19")["tenures"]]
    start, end = dataset["temporalCoverage"].split("/")
    assert date.fromisoformat(start) == min(referred) <= date.fromisoformat(end)
    assert "distribution" not in dataset


def test_committee_view_has_no_dataset(client: FlaskClient, pusher: Pusher):
    pusher.push({"J19": bundle_dict("J19")})
    html = client.get("/?committee=J19").get_data(as_text=True)
    assert set(_by_type(html)) == {"Organization"}


def test_committee_view_is_its_own_canonical_and_title(client: FlaskClient, pusher: Pusher):
    pusher.push({"J19": bundle_dict("J19")})
    html = client.get("/?committee=J19&status=compliant&sort=bill").get_data(as_text=True)
    assert '<link rel="canonical" href="http://localhost/committees/194/J19">' in html
    assert re.search(r"<title>Joint Committee on [^<|]+: Joint Rules Compliance \|", html)
    assert '<link rel="canonical" href="http://localhost/">' in client.get(
        "/?status=compliant"
    ).get_data(as_text=True)
    assert '<link rel="canonical" href="http://localhost/?committee=J">' in client.get(
        "/?committee=J&sort=bill"
    ).get_data(as_text=True)


def test_bill_page_has_breadcrumbs(client: FlaskClient, pusher: Pusher):
    pusher.push({"J19": bundle_dict("J19")})
    bill_id = bundle_dict("J19")["tenures"][0]["bill_id"]
    html = client.get(f"/bills/194/{bill_id}").get_data(as_text=True)
    assert _crumbs(html) == [
        ("Dashboard", "http://localhost/"),
        ("194th session bills", "http://localhost/bills/194"),
        (bill_id, f"http://localhost/bills/194/{bill_id}"),
    ]


def test_update_post_is_an_article_by_a_person(client: FlaskClient, app: Flask):
    text = (
        '+++\ntitle = "A post"\npublished = 2026-01-02\n'
        'category = "announcement"\nsummary = "Summary"\n+++\nBody\n'
    )
    posts.install(app, (posts.parse("a-post", text),))
    html = client.get("/updates/a-post").get_data(as_text=True)
    article = _by_type(html)["Article"]
    assert article["headline"] == "A post"
    assert article["url"] == "http://localhost/updates/a-post"
    assert article["datePublished"] == article["dateModified"] == "2026-01-02"
    assert article["author"] == {
        "@type": "Person",
        "name": "Drew Bowler",
        "url": "http://localhost/about",
    }
    assert article["publisher"] == {"@id": _ORG_ID}
    assert _crumbs(html) == [
        ("Updates", "http://localhost/updates"),
        ("A post", "http://localhost/updates/a-post"),
    ]


def test_hr27_report_is_a_dataset_with_its_csv(client: FlaskClient):
    html = client.get("/reports/hr27").get_data(as_text=True)
    dataset = _by_type(html)["Dataset"]
    assert dataset["url"] == "http://localhost/reports/hr27"
    assert dataset["dateModified"] == "2026-12-16"
    start, end = (date.fromisoformat(d) for d in dataset["temporalCoverage"].split("/"))
    assert start <= end
    (download,) = dataset["distribution"]
    assert download["encodingFormat"] == "text/csv"
    csv = client.get(download["contentUrl"].removeprefix("http://localhost"))
    assert csv.status_code == 200 and csv.mimetype == "text/csv"
    assert _crumbs(html)[-1] == ("House Rule 27 study orders", "http://localhost/reports/hr27")


def test_sitemap_lists_the_bill_index(client: FlaskClient, pusher: Pusher):
    pusher.push({"J19": bundle_dict("J19")})
    found = _sitemap(client)
    index = [u for u in found if "/bills/" in u and not _BILL_PAGE.search(u)]
    assert "http://localhost/bills/194" in index and len(index) > 1
    for url in index:
        html = client.get(url.removeprefix("http://localhost")).get_data(as_text=True)
        assert f'<link rel="canonical" href="{url}">' in html, url
        assert _crumbs(html)[-1][1] == url
