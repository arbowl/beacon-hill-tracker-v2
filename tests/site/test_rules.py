"""The rule explainer pages and the links that lead to them."""

from html import escape
from pathlib import Path

import pytest
from flask import Flask
from flask.testing import FlaskClient
from pydantic import ValidationError

from beacon_contract.v1 import RequirementId
from tests.conftest import Pusher, bundle_dict
from tracker.rules import pages
from tracker.rules.routes import rule_path

TEMPLATES = Path(__file__).resolve().parents[2] / "tracker" / "templates" / "rules"
CHECKED = set(RequirementId) - {RequirementId.TENURE_OBSERVED}


def test_each_session_explains_every_checked_requirement():
    for session, rules in pages.load(pages.RULES_DIR).items():
        assert {p.requirement for p in rules.pages} == CHECKED
        for page in rules.pages:
            assert (TEMPLATES / str(session) / f"{page.slug}.html").is_file(), page.slug


def test_rules_link_moves_with_the_latest_session(client: FlaskClient):
    response = client.get("/rules")
    assert response.status_code == 302 and response.location == "/rules/194"


def test_index_lists_each_rule_page(client: FlaskClient):
    html = client.get("/rules/194").text
    assert '<link rel="canonical" href="http://localhost/rules/194">' in html
    for page in pages.load(pages.RULES_DIR)[194].pages:
        assert f'href="/rules/194/{page.slug}"' in html, page.slug


@pytest.mark.parametrize("page", pages.load(pages.RULES_DIR)[194].pages, ids=lambda p: p.slug)
def test_rule_page_quotes_its_rule_text(client: FlaskClient, page: pages.RulePage):
    html = client.get(f"/rules/194/{page.slug}").text
    assert f"<title>{escape(page.title)} | Beacon Hill Compliance Tracker</title>" in html
    assert f"<h1>{escape(page.title)}</h1>" in html
    for clause in page.clauses:
        assert f"<h3>{clause.label}</h3>" in html
        assert f"<blockquote>{escape(clause.text)}</blockquote>" in html
    for _, url in page.official_rules:
        assert f'href="{url}"' in html
    assert '"@type": "BreadcrumbList"' in html
    assert f'href="/rules/194/{page.slug}"' not in html.split('id="other-rules"')[1]


@pytest.mark.parametrize("url", ["/rules/193", "/rules/193/vote", "/rules/194/quorum"])
def test_unknown_sessions_and_rules_are_not_found(client: FlaskClient, url: str):
    assert client.get(url).status_code == 404


def test_rule_path_is_none_for_a_session_without_pages(app: Flask):
    with app.test_request_context():
        assert rule_path(RequirementId.VOTES_POSTED, 194) == "/rules/194/vote"
        assert rule_path(RequirementId.VOTES_POSTED, 195) is None
        assert rule_path(RequirementId.TENURE_OBSERVED, 194) is None


def test_site_pages_link_to_the_rules(client: FlaskClient, pusher: Pusher):
    pusher.push({"J19": bundle_dict("J19")})
    hearing = 'href="/rules/194/hearing-notice"'
    for url in ("/", "/methodology", "/committees/194/J19", "/bills/194/H10"):
        html = client.get(url).text
        assert hearing in html, url
        assert 'href="/rules/194">Rules</a>' in html, url
    sitemap = client.get("/sitemap.xml").text
    assert "<loc>http://localhost/rules/194/reporting-deadline</loc>" in sitemap


def test_audit_fragment_links_to_the_rules(client: FlaskClient, pusher: Pusher):
    pusher.push({"J19": bundle_dict("J19")})
    tenure = bundle_dict("J19")["tenures"][0]["tenure_id"]
    html = client.get("/bills/194/H10/audit", query_string={"tenure": tenure}).text
    assert 'href="/rules/194/' in html


def _write(directory: Path, name: str, body: str) -> None:
    (directory / name).write_text(body, encoding="utf-8")


_PAGE = """
[[page]]
requirement = "{requirement}"
slug = "{slug}"
name = "A name"
title = "A title"
description = "A description"

[[page.clause]]
source = "JOINT"
rule = "1D"
paragraph = 4
text = "Some rule text."
"""


@pytest.mark.parametrize(
    "name, body",
    [
        ("194.toml", "session = 194\n" + _PAGE.format(requirement="votes_posted", slug="vote") * 2),
        (
            "194.toml",
            "session = 194\n"
            + _PAGE.format(requirement="votes_posted", slug="vote")
            + _PAGE.format(requirement="votes_posted", slug="votes"),
        ),
        ("195.toml", "session = 194\n" + _PAGE.format(requirement="votes_posted", slug="vote")),
        ("194.toml", "session = 194\n" + _PAGE.format(requirement="quorum", slug="vote")),
        ("194.toml", "session = 194\n" + _PAGE.format(requirement="votes_posted", slug="Vote!")),
    ],
)
def test_malformed_session_files_are_refused(tmp_path: Path, name: str, body: str):
    _write(tmp_path, name, body)
    with pytest.raises((ValidationError, ValueError)):
        pages.load(tmp_path)
