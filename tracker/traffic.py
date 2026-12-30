"""One log line per request, for counting traffic without keeping anyone's address.

Each line is `traffic {json}` from the `tracker.traffic` logger. It holds the path (never the
query string), status, size, the referring site's host, the user agent, whether it was an
HTMX partial, the browser's Sec-Fetch-Dest header, whether it was signed in, and a visitor
hash. The hash is of the client address and user agent under a random salt that lasts one
UTC day and is then deleted, so it groups a day's requests from one browser and cannot be
turned back into an address. The address itself is never logged.
tools/traffic.py pulls these lines from Render and reports on them.
"""

import hashlib
import hmac
import json
import logging
import os
import threading
from datetime import UTC, date, datetime
from urllib.parse import urlsplit

from flask import Flask, Response, request

from tracker.auth.current import current_user
from tracker.db import pool

log = logging.getLogger(__name__)

# Health checks, and the suggestions fetched as someone types in the header's search box.
_SKIP_PATHS = frozenset({"/healthz", "/suggest"})
_MAX_UA = 300
_lock = threading.Lock()
_salt: tuple[date, bytes] | None = None


def _today_salt(today: date) -> bytes:
    """Today's salt, shared by every worker through the database; earlier days' are deleted."""
    global _salt
    with _lock:
        if _salt is not None and _salt[0] == today:
            return _salt[1]
        with pool().connection() as conn:
            conn.execute(
                "INSERT INTO traffic_salts (day, salt) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                (today, os.urandom(32)),
            )
            conn.execute("DELETE FROM traffic_salts WHERE day < %s", (today,))
            row = conn.execute("SELECT salt FROM traffic_salts WHERE day = %s", (today,)).fetchone()
        assert row is not None
        _salt = (today, bytes(row["salt"]))
        return _salt[1]


def _referrer_host() -> str | None:
    if not request.referrer:
        return None
    host = urlsplit(request.referrer).hostname
    return host.removeprefix("www.") if host else None


def _record(response: Response) -> Response:
    if request.path in _SKIP_PATHS:
        return response
    try:
        now = datetime.now(UTC)
        user_agent = request.headers.get("User-Agent", "")[:_MAX_UA]
        # Render's proxy puts the client address first in X-Forwarded-For.
        address = (request.access_route or [request.remote_addr or ""])[0]
        visitor = hmac.new(
            _today_salt(now.date()), f"{address}|{user_agent}".encode(), hashlib.sha256
        ).hexdigest()[:16]
        line = {
            "t": now.isoformat(timespec="seconds"),
            "m": request.method,
            "p": request.path,
            "s": response.status_code,
            "b": response.content_length,
            "r": _referrer_host(),
            "ua": user_agent,
            "hx": "HX-Request" in request.headers,
            "sf": request.headers.get("Sec-Fetch-Dest", "")[:20] or None,
            "auth": current_user() is not None,
            "v": visitor,
        }
        log.info("traffic %s", json.dumps(line, separators=(",", ":")))
    except Exception:
        log.exception("traffic line not written")
    return response


def register(app: Flask) -> None:
    app.after_request(_record)
