"""Each request logs one traffic line that groups a browser's requests without its address."""

import json
from datetime import date
from typing import Any

import pytest
from flask.testing import FlaskClient

from tracker import traffic
from tracker.db import Connection

UA = "Mozilla/5.0 (X11; Linux x86_64) Firefox/140.0"


@pytest.fixture(autouse=True)
def fresh_salt() -> None:
    traffic._salt = None


def lines(caplog: pytest.LogCaptureFixture) -> list[dict[str, Any]]:
    return [
        json.loads(r.getMessage().removeprefix("traffic "))
        for r in caplog.records
        if r.name == "tracker.traffic" and r.getMessage().startswith("traffic ")
    ]


def get(client: FlaskClient, path: str, address: str, **headers: str) -> None:
    client.get(
        path,
        headers={"User-Agent": UA, "X-Forwarded-For": f"{address}, 10.0.0.1", **headers},
    )


def test_line_has_path_referrer_host_and_no_address_or_query(
    client: FlaskClient, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO", logger="tracker.traffic")
    get(
        client,
        "/about?email=someone@example.org",
        "203.0.113.7",
        Referer="https://www.example.com/some/page?q=secret",
        **{"Sec-Fetch-Dest": "document"},
    )
    [line] = lines(caplog)
    assert line["p"] == "/about"
    assert line["r"] == "example.com"
    assert line["ua"] == UA
    assert line["sf"] == "document"
    assert line["hx"] is False
    assert line["auth"] is False
    assert len(line["v"]) == 16
    raw = caplog.text
    assert "203.0.113.7" not in raw
    assert "someone@example.org" not in raw
    assert "secret" not in raw


def test_visitor_hash_groups_a_browser_and_separates_others(
    client: FlaskClient, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO", logger="tracker.traffic")
    get(client, "/about", "203.0.113.7")
    get(client, "/privacy", "203.0.113.7")
    get(client, "/about", "198.51.100.9")
    first, second, other = (line["v"] for line in lines(caplog))
    assert first == second
    assert first != other


def test_health_checks_are_not_logged(
    client: FlaskClient, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO", logger="tracker.traffic")
    client.get("/healthz")
    assert lines(caplog) == []


def test_earlier_salts_are_deleted(client: FlaskClient, db: Connection) -> None:
    db.execute(
        "INSERT INTO traffic_salts (day, salt) VALUES (%s, %s)", (date(2020, 1, 1), b"x" * 32)
    )
    client.get("/about")
    days = [r["day"] for r in db.execute("SELECT day FROM traffic_salts")]
    assert len(days) == 1
    assert days[0] > date(2020, 1, 1)


def test_static_files_are_revalidated_on_every_view(client: FlaskClient) -> None:
    first = client.get("/static/css/site.css")
    assert first.status_code == 200
    assert first.headers["Cache-Control"] == "public, no-cache"
    assert first.headers.get("ETag")
    again = client.get("/static/css/site.css", headers={"If-None-Match": first.headers["ETag"]})
    assert again.status_code == 304
