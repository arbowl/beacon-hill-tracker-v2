"""Pull the site's traffic lines from Render, drop bots, and report on the rest.

Runs on your own machine with only the standard library:

    python tools/traffic.py pull                  # fetch new lines (run at least every few days)
    python tools/traffic.py report --days 30      # referrers, pages, dwell time, downloads
    python tools/traffic.py report --goaccess human.log   # also write a log for GoAccess
    python tools/traffic.py prune --keep-days 90  # delete pulled lines older than that

`pull` needs RENDER_API_KEY and RENDER_SERVICE_ID (srv-...); RENDER_OWNER_ID is looked up
when there is only one workspace. Lines are kept in TRAFFIC_DIR (default ./traffic-data), one
file per day. Render keeps logs 7 days on Hobby and 14 on Pro, so pull at least that often.

The lines come from tracker/traffic.py and hold no addresses: a visitor is a hash that lasts
one UTC day. Bots are dropped per visitor: by user agent, by behaviour (robots.txt, probing
for files that do not exist, non-GET/POST methods, too many pages too fast), and by lacking
any sign of a browser (no request for the site's CSS, JS or fonts, and no Sec-Fetch-Dest).
"""

import argparse
import itertools
import json
import os
import re
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

API = "https://api.render.com/v1"
MARKER = "tracker.traffic traffic "
FIRST_PULL_DAYS = 30

VISIT_GAP = timedelta(minutes=30)
MAX_DWELL = timedelta(minutes=30)
MAX_PAGES_PER_MINUTE = 20
MAX_PAGES_PER_DAY = 300

BOT_UA = re.compile(
    r"bot|crawl|spider|slurp|scrap|fetch|scan|archiver|curl|wget|python|httpx|aiohttp"
    r"|go-http|java/|okhttp|axios|node|undici|libwww|perl|ruby|php|headless|phantom"
    r"|selenium|puppeteer|playwright|lighthouse|pagespeed|preview|monitor|uptime|check"
    r"|facebookexternalhit|embedly|whatsapp|telegram|discord|slack|skype|feed|rss",
    re.IGNORECASE,
)
PROBE = re.compile(
    r"\.(php|asp|aspx|jsp|cgi|env|git|sql|bak|zip|tar|gz|ini|yml|yaml|config)$|/wp-|/\.|"
    r"/cgi-bin|/admin|/phpmyadmin|/xmlrpc|/vendor/",
    re.IGNORECASE,
)
DOWNLOAD = re.compile(r"^/watchlist/downloads/|^/documents/.+\.(csv|json|gz|pdf|xlsx?)$")
NOT_PAGE = re.compile(
    r"^/(static|api|cards|ingest)/|^/(robots\.txt|sitemap.*\.xml|favicon\.\w+|healthz)$"
    r"|\.(png|jpe?g|svg|ico|xml|txt|json|gz|csv|pdf)$"
)


# Pulling


def _get(path: str, params: list[tuple[str, str]], key: str) -> object:
    url = f"{API}{path}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(
        url, headers={"Authorization": f"Bearer {key}", "Accept": "application/json"}
    )
    for _ in range(5):
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as exc:
            if exc.code != 429:
                body = exc.read().decode(errors="replace")[:500]
                raise SystemExit(f"Render API {exc.code} for {path}: {body}") from exc
            time.sleep(int(exc.headers.get("Retry-After") or 10))
    raise SystemExit("Render API kept rate-limiting; try again later.")


def _owner_id(key: str) -> str:
    owner = os.environ.get("RENDER_OWNER_ID")
    if owner:
        return owner
    found = _get("/owners", [("limit", "100")], key)
    assert isinstance(found, list)
    if len(found) != 1:
        names = ", ".join(f"{o['owner']['name']} ({o['owner']['id']})" for o in found)
        raise SystemExit(f"Set RENDER_OWNER_ID to one of: {names}")
    return str(found[0]["owner"]["id"])


def parse_message(message: str) -> dict[str, object] | None:
    """The traffic record in one app log message, or None if it is not one."""
    at = message.find(MARKER)
    if at < 0:
        return None
    try:
        record = json.loads(message[at + len(MARKER) :])
    except json.JSONDecodeError:
        return None
    return record if isinstance(record, dict) and "t" in record and "v" in record else None


def pull(data_dir: Path) -> None:
    key = os.environ.get("RENDER_API_KEY")
    service = os.environ.get("RENDER_SERVICE_ID")
    if not key or not service:
        raise SystemExit("Set RENDER_API_KEY and RENDER_SERVICE_ID (srv-...).")
    owner = _owner_id(key)
    data_dir.mkdir(parents=True, exist_ok=True)
    state_file = data_dir / "state.json"
    state = json.loads(state_file.read_text()) if state_file.exists() else {}
    now = datetime.now(UTC)
    start = state.get("pulled_until") or (now - timedelta(days=FIRST_PULL_DAYS)).isoformat()
    end = now.isoformat()
    seen = set(state.get("ids_at_edge", []))
    written = 0
    last_ts, ids_at_last = start, set(seen)
    while True:
        page = _get(
            "/logs",
            [
                ("ownerId", owner),
                ("resource", service),
                ("type", "app"),
                ("direction", "forward"),
                ("startTime", start),
                ("endTime", end),
                ("limit", "100"),
            ],
            key,
        )
        assert isinstance(page, dict)
        by_day: dict[str, list[str]] = defaultdict(list)
        for entry in page["logs"]:
            if entry["id"] in seen:
                continue
            seen.add(entry["id"])
            if entry["timestamp"] != last_ts:
                last_ts, ids_at_last = entry["timestamp"], set()
            ids_at_last.add(entry["id"])
            record = parse_message(entry["message"])
            if record is None:
                continue
            record["id"] = entry["id"]
            by_day[str(record["t"])[:10]].append(json.dumps(record, separators=(",", ":")))
        for day, rows in by_day.items():
            with (data_dir / f"{day}.jsonl").open("a", encoding="utf-8") as f:
                f.write("".join(r + "\n" for r in rows))
            written += len(rows)
        if not page["hasMore"]:
            break
        start, end = page["nextStartTime"], page["nextEndTime"]
    # Resume from the newest log seen, skipping the ids already stored at that instant.
    state = {"pulled_until": last_ts, "ids_at_edge": sorted(ids_at_last)}
    state_file.write_text(json.dumps(state, indent=2))
    print(f"Pulled {written} traffic lines up to {last_ts}.")


# Reporting


@dataclass
class Visitor:
    """One visitor hash's requests (a hash lasts one UTC day)."""

    requests: list[dict] = field(default_factory=list)
    reason: str | None = None  # why it counts as a bot, or None for a person

    def pages(self) -> list[dict]:
        return [r for r in self.requests if is_page(r)]


def is_page(r: dict) -> bool:
    return r["m"] == "GET" and r["s"] == 200 and not r.get("hx") and not NOT_PAGE.search(r["p"])


def is_download(r: dict) -> bool:
    return r["m"] == "GET" and r["s"] == 200 and bool(DOWNLOAD.search(r["p"]))


def bot_reason(v: Visitor) -> str | None:
    ua = v.requests[0].get("ua") or ""
    if not ua or not ua.startswith("Mozilla/") or BOT_UA.search(ua):
        return "user agent"
    if any(r["p"] == "/robots.txt" for r in v.requests):
        return "robots.txt"
    if any(PROBE.search(r["p"]) and r["s"] >= 400 for r in v.requests):
        return "probing"
    if any(r["m"] not in ("GET", "POST") for r in v.requests):
        return "method"
    pages = v.pages()
    if len(pages) > MAX_PAGES_PER_DAY:
        return "too many pages"
    per_minute = Counter(r["t"][:16] for r in pages)
    if per_minute and max(per_minute.values()) > MAX_PAGES_PER_MINUTE:
        return "too fast"
    browser_like = any(r["p"].startswith("/static/") or r.get("sf") for r in v.requests)
    if not browser_like:
        return "no browser signs"
    return None


def load(data_dir: Path, since: date) -> list[dict]:
    seen: set[str] = set()
    out = []
    for path in sorted(data_dir.glob("*.jsonl")):
        if date.fromisoformat(path.stem) < since:
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            if r["id"] not in seen:
                seen.add(r["id"])
                out.append(r)
    out.sort(key=lambda r: r["t"])
    return out


def site_host(records: Iterable[dict]) -> str | None:
    """The site's own host: the commonest referrer on requests for its static files."""
    hosts = Counter(r["r"] for r in records if r["p"].startswith("/static/") and r.get("r"))
    return hosts.most_common(1)[0][0] if hosts else None


def visits(pages: list[dict]) -> Iterator[list[dict]]:
    """A visitor's page views split wherever they were idle for VISIT_GAP."""
    current: list[dict] = []
    for r in pages:
        t = datetime.fromisoformat(r["t"])
        if current and t - datetime.fromisoformat(current[-1]["t"]) > VISIT_GAP:
            yield current
            current = []
        current.append(r)
    if current:
        yield current


def _fmt_duration(seconds: float) -> str:
    seconds = round(seconds)
    return f"{seconds // 60}m {seconds % 60:02d}s" if seconds >= 60 else f"{seconds}s"


def _table(headers: tuple[str, ...], rows: Iterable[tuple[object, ...]], limit: int) -> None:
    rows = [tuple(str(c) for c in r) for r in list(rows)[:limit]]
    widths = [max(len(h), *(len(r[i]) for r in rows)) for i, h in enumerate(headers)]
    print()
    for r in [headers, *rows]:
        cells = [r[0].ljust(widths[0])] + [
            c.rjust(w) for c, w in zip(r[1:], widths[1:], strict=True)
        ]
        print("  " + "  ".join(cells).rstrip())
    if not rows:
        print("  (none)")


def report(data_dir: Path, days: int, own_host: str | None, top: int, goaccess: Path | None):
    since = datetime.now(UTC).date() - timedelta(days=days - 1)
    records = load(data_dir, since)
    if not records:
        raise SystemExit(f"No traffic lines in {data_dir} since {since}; run `pull` first.")
    own_host = own_host or site_host(records)
    visitors: dict[tuple[str, str], Visitor] = defaultdict(Visitor)
    for r in records:
        visitors[(r["t"][:10], r["v"])].requests.append(r)
    for v in visitors.values():
        v.reason = bot_reason(v)
    people = [v for v in visitors.values() if v.reason is None]
    bots = Counter(v.reason for v in visitors.values() if v.reason is not None)

    page_views = [r for v in people for r in v.pages()]
    all_visits = [visit for v in people for visit in visits(v.pages())]
    dwell: dict[str, list[float]] = defaultdict(list)
    for visit in all_visits:
        for a, b in itertools.pairwise(visit):
            gap = datetime.fromisoformat(b["t"]) - datetime.fromisoformat(a["t"])
            if gap <= MAX_DWELL:
                dwell[a["p"]].append(gap.total_seconds())
    entry_refs = Counter(
        visit[0].get("r") or "(direct or hidden)"
        for visit in all_visits
        if visit[0].get("r") != own_host
    )
    downloads = Counter(r["p"] for v in people for r in v.requests if is_download(r))
    pages = Counter(r["p"] for r in page_views)
    per_day: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    for (day, _), v in visitors.items():
        if v.reason is None:
            per_day[day][0] += 1
            per_day[day][1] += len(v.pages())
        else:
            per_day[day][2] += 1

    all_dwell = [s for values in dwell.values() for s in values]
    print(f"Traffic {since} to {datetime.now(UTC).date()} (site host: {own_host or 'unknown'})")
    print(
        f"  People: {len(people)} visitor-days, {len(all_visits)} visits, {len(page_views)} pages"
    )
    if all_dwell:
        print(
            f"  Median time on a page: {_fmt_duration(statistics.median(all_dwell))}"
            " (not measurable for the last page of a visit)"
        )
    print(
        f"  Signed in: {sum(1 for v in people if any(r.get('auth') for r in v.requests))}"
        " visitor-days"
    )
    print(
        f"  Bots dropped: {sum(bots.values())} visitor-days ("
        + ", ".join(f"{n} {why}" for why, n in bots.most_common())
        + ")"
    )
    _table(("Day", "people", "pages", "bots"), ((d, *per_day[d]) for d in sorted(per_day)), 400)
    _table(("Referrer (first page of a visit)", "visits"), entry_refs.most_common(), top)
    _table(
        ("Page", "views", "median time"),
        (
            (p, n, _fmt_duration(statistics.median(dwell[p])) if dwell[p] else "-")
            for p, n in pages.most_common()
        ),
        top,
    )
    _table(("Download", "count"), downloads.most_common(), top)

    if goaccess is not None:
        with goaccess.open("w", encoding="utf-8") as f:
            for v in people:
                for r in v.requests:
                    f.write(_combined(r) + "\n")
        print(
            f"\nWrote {goaccess}. View it with:\n"
            f"  goaccess {goaccess} --log-format=COMBINED --no-ip-validation -o report.html"
        )


def _combined(r: dict) -> str:
    """A combined-format log line, with the visitor hash where the address would be."""
    t = datetime.fromisoformat(r["t"]).strftime("%d/%b/%Y:%H:%M:%S %z")
    ref = f"https://{r['r']}/" if r.get("r") else "-"
    ua = (r.get("ua") or "-").replace('"', "'")
    return (
        f'{r["v"]} - - [{t}] "{r["m"]} {r["p"]} HTTP/1.1" {r["s"]} {r.get("b") or 0} "{ref}" "{ua}"'
    )


def prune(data_dir: Path, keep_days: int) -> None:
    cutoff = datetime.now(UTC).date() - timedelta(days=keep_days)
    gone = [p for p in data_dir.glob("*.jsonl") if date.fromisoformat(p.stem) < cutoff]
    for p in gone:
        p.unlink()
    print(f"Deleted {len(gone)} day files older than {cutoff}.")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--dir", type=Path, default=Path(os.environ.get("TRAFFIC_DIR", "traffic-data"))
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("pull", help="fetch new traffic lines from Render")
    rep = sub.add_parser("report", help="summarize traffic without bots")
    rep.add_argument("--days", type=int, default=30)
    rep.add_argument("--site-host", help="the site's own host; inferred if omitted")
    rep.add_argument("--top", type=int, default=20)
    rep.add_argument("--goaccess", type=Path, help="also write people's requests here for GoAccess")
    pr = sub.add_parser("prune", help="delete pulled lines older than --keep-days")
    pr.add_argument("--keep-days", type=int, required=True)
    args = parser.parse_args(argv)
    if args.command == "pull":
        pull(args.dir)
    elif args.command == "report":
        report(args.dir, args.days, args.site_host, args.top, args.goaccess)
    else:
        prune(args.dir, args.keep_days)


if __name__ == "__main__":
    sys.exit(main())
