"""The IndexNow key file and the command that submits changed pages."""

import json
from datetime import date, datetime, timedelta
from email.message import Message
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request
from uuid import uuid4

import pytest
from click.testing import Result
from flask import Flask
from flask.testing import FlaskClient

from tests.conftest import Pusher, bundle_dict
from tracker.config import Settings
from tracker.db import Connection
from tracker.display import LEGISLATURE_TZ
from tracker.seo import indexnow
from tracker.updates import posts

SITE = "https://tracker.example.org"


@pytest.fixture
def settings(settings: Settings) -> Settings:
    return settings.model_copy(update={"site_url": SITE})


class _Reply:
    status = 202

    def __enter__(self) -> "_Reply":
        return self

    def __exit__(self, *_: object) -> None:
        pass


@pytest.fixture(autouse=True)
def sent(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Request bodies that would have gone to IndexNow; nothing leaves the machine."""
    bodies: list[dict[str, Any]] = []

    def fake(request: Request, timeout: float) -> _Reply:
        assert request.full_url == indexnow.ENDPOINT and request.get_method() == "POST"
        bodies.append(json.loads(request.data))
        return _Reply()

    monkeypatch.setattr(indexnow, "urlopen", fake)
    return bodies


def _invoke(app: Flask, *args: str) -> Result:
    return app.test_cli_runner().invoke(args=["seo", "indexnow", *args])


def _urls(app: Flask, *args: str) -> list[str]:
    result = _invoke(app, "--dry-run", *args)
    assert result.exit_code == 0, result.output
    return result.stdout.split()


def _age_changes(db: Connection) -> None:
    db.execute("UPDATE label_changes SET changed_at = changed_at - interval '3 days'")


def test_key_file_is_served_at_the_root(client: FlaskClient):
    response = client.get(f"/{indexnow.KEY}.txt")
    assert response.status_code == 200 and response.mimetype == "text/plain"
    assert response.text == indexnow.KEY


def test_submits_only_bills_whose_status_changed(
    app: Flask, pusher: Pusher, db: Connection, sent: list[dict[str, Any]]
):
    pusher.push({"J19": bundle_dict("J19"), "J45": bundle_dict("J45")})
    _age_changes(db)
    # Republished with one tenure gone: every J45 bill gets a new data date, one really changed.
    bundle = bundle_dict("J45") | {"evaluation_run_id": str(uuid4())}
    dropped = bundle["tenures"].pop()
    bundle["bills"] = [b for b in bundle["bills"] if b["bill_id"] != dropped["bill_id"]]
    pusher.push({"J45": bundle})
    result = _invoke(app)
    assert result.exit_code == 0, result.output
    assert "(HTTP 202)" in result.output
    (body,) = sent
    assert body["host"] == "tracker.example.org" and body["key"] == indexnow.KEY
    bills_and_committees = [u for u in body["urlList"] if "/reports/" not in u]
    assert bills_and_committees == [
        f"{SITE}/",
        f"{SITE}/committees/194/J45",
        f"{SITE}/bills/194/{dropped['bill_id']}",
    ]


def test_days_widens_the_window_without_repeating_urls(app: Flask, pusher: Pusher, db: Connection):
    pusher.push({"J45": bundle_dict("J45")})
    _age_changes(db)
    assert not [u for u in _urls(app) if "/bills/" in u]
    urls = _urls(app, "--days", "4")
    assert len(urls) == len(set(urls))
    assert {u for u in urls if "/bills/" in u} == {
        f"{SITE}/bills/194/{t['bill_id']}" for t in bundle_dict("J45")["tenures"]
    }


def test_includes_recent_posts_only(app: Flask):
    def post(slug: str, day: date) -> posts.Update:
        return posts.parse(
            slug,
            f'+++\ntitle = "A post"\npublished = {day}\ncategory = "announcement"\n'
            'summary = "Summary"\n+++\nBody\n',
        )

    today = datetime.now(LEGISLATURE_TZ).date()
    posts.install(app, (post("new", today), post("old", today - timedelta(days=30))))
    assert [u for u in _urls(app) if "/updates/" in u] == [f"{SITE}/updates/new"]


def test_all_submits_the_sitemap_in_batches(
    app: Flask, pusher: Pusher, sent: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
):
    pusher.push({"J45": bundle_dict("J45")})
    expected = _urls(app, "--all")
    assert f"{SITE}/methodology" in expected and not sent
    monkeypatch.setattr(indexnow, "MAX_URLS", 50)
    assert _invoke(app, "--all").exit_code == 0
    assert len(sent) > 1 and all(len(b["urlList"]) <= 50 for b in sent)
    assert [u for b in sent for u in b["urlList"]] == expected


def test_refusal_fails_the_command(app: Flask, monkeypatch: pytest.MonkeyPatch):
    def refuse(request: Request, timeout: float) -> None:
        raise HTTPError(request.full_url, 403, "Forbidden", Message(), None)

    monkeypatch.setattr(indexnow, "urlopen", refuse)
    result = _invoke(app, "--all")
    assert result.exit_code == 1 and "HTTP 403" in result.output


def test_needs_the_site_url(app: Flask, sent: list[dict[str, Any]]):
    app.config["TRACKER_SETTINGS"] = app.config["TRACKER_SETTINGS"].model_copy(
        update={"site_url": None}
    )
    result = _invoke(app, "--all")
    assert result.exit_code == 1 and "SITE_URL" in result.output and not sent
