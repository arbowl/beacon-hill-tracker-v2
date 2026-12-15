"""Tells IndexNow search engines (Bing, Yandex, and others) which pages changed."""

import json
from collections.abc import Iterator, Sequence
from datetime import datetime
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from flask import url_for

from tracker.committees.routes import committee_path
from tracker.db import Connection
from tracker.display import LEGISLATURE_TZ
from tracker.pages.routes import report_pages
from tracker.updates import posts

# Public by design: serving it at /<KEY>.txt is what proves we own the site.
KEY = "1a0f40f5ba3c4aab83babaef6440c73b"
ENDPOINT = "https://api.indexnow.org/indexnow"
MAX_URLS = 10_000  # per request, set by the protocol
_TIMEOUT_SECONDS = 30


def changed_paths(conn: Connection, since: datetime) -> list[str]:
    """Pages whose content changed since then, including bills dropped from the data.

    Bills and committees go by recorded status changes, not the sitemap's lastmod: that is the
    committee's data date, which every publish moves for every bill.
    """
    rows = conn.execute(
        "SELECT DISTINCT session, committee_id,"
        " split_part(split_part(tenure_id, ':', 1), '/', 2) AS bill_id"
        " FROM label_changes WHERE changed_at >= %s ORDER BY session, committee_id, bill_id",
        (since,),
    ).fetchall()
    paths: list[str] = [url_for("dashboard.index")] if rows else []
    for r in rows:
        paths.append(committee_path(r["committee_id"], r["session"]))
        paths.append(url_for("bills.bill", session=r["session"], bill_id=r["bill_id"]))
    first_day = since.astimezone(LEGISLATURE_TZ).date()
    for endpoint, compiled in report_pages():
        if compiled >= first_day:
            paths.append(url_for(endpoint))
    for update in posts.published():
        if (update.meta.updated or update.meta.published) >= first_day:
            paths.append(url_for("updates.show", slug=update.slug))
    return list(dict.fromkeys(paths))


def submit(urls: Sequence[str]) -> Iterator[tuple[int, int]]:
    """POST absolute URLs of one host, yielding (HTTP status, URL count) for each request.

    Raises urllib.error.URLError (HTTPError for a 4xx or 5xx reply).
    """
    for start in range(0, len(urls), MAX_URLS):
        batch = list(urls[start : start + MAX_URLS])
        body = {"host": urlsplit(batch[0]).netloc, "key": KEY, "urlList": batch}
        request = Request(
            ENDPOINT,
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json; charset=utf-8"},
        )
        with urlopen(request, timeout=_TIMEOUT_SECONDS) as response:
            yield response.status, len(batch)
