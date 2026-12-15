"""Pull the site's traffic lines from Render, drop bots, and report on the rest.

Runs on your own machine with only the standard library:

    python tools/traffic.py pull                  # fetch new lines (run at least every few days)
    python tools/traffic.py report --days 30      # referrers, pages, dwell time, downloads
    python tools/traffic.py report --goaccess human.log   # also write a log for GoAccess
    python tools/traffic.py prune --keep-days 90  # delete pulled lines older than that
    python tools/traffic.py view                  # pull, report a day, open a GoAccess page

`pull` needs RENDER_API_KEY and RENDER_SERVICE_ID (srv-...); RENDER_OWNER_ID is looked up
when there is only one workspace. Lines are kept in TRAFFIC_DIR (default ./traffic-data), one
file per day. Render keeps logs 7 days on Hobby and 14 on Pro, so pull at least that often.

The lines come from tracker/traffic.py and hold no addresses: a visitor is a hash that lasts
one UTC day. Bots are dropped per visitor: by user agent, by behaviour (robots.txt, probing
for files that do not exist, non-GET/POST methods, too many pages too fast, arriving with this
site as referrer without having loaded any page of it), and by never requesting the site's
CSS, JS or fonts. Static files are served with no-cache, so a returning browser still asks
for them (and gets a 304); lines from before that change undercount returning visitors.
"""

import argparse
import http.client
import itertools
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

API = "https://api.render.com/v1"
MARKER = "tracker.traffic traffic "
TEXT_FILTER = "*tracker.traffic traffic*"
FIRST_PULL_DAYS = 30
MAX_RATE_LIMIT_WAITS = 20
MAX_FAILURES = 5
PAGE_PAUSE_SECONDS = 1.0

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
    failures = rate_limits = 0
    while rate_limits < MAX_RATE_LIMIT_WAITS:
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as exc:
            if exc.code >= 500 and failures < MAX_FAILURES - 1:
                failures += 1
                _wait_to_retry(f"Render API {exc.code}", failures)
                continue
            if exc.code != 429:
                body = exc.read().decode(errors="replace")[:500]
                raise SystemExit(f"Render API {exc.code} for {path}: {body}") from exc
            wait = exc.headers.get("Retry-After") or exc.headers.get("RateLimit-Reset") or "30"
            seconds = max(1, min(int(float(wait)), 600))
            print(f"Rate-limited by Render; waiting {seconds}s.", file=sys.stderr)
            time.sleep(seconds)
            rate_limits += 1
        except (OSError, http.client.HTTPException) as exc:  # timeouts, dropped connections
            failures += 1
            if failures >= MAX_FAILURES:
                raise SystemExit(
                    f"Could not reach Render after {failures} tries ({exc}). Pages already "
                    "pulled are saved; run `pull` again later to continue."
                ) from exc
            _wait_to_retry(f"Render request failed ({exc})", failures)
    raise SystemExit("Render API kept rate-limiting; run `pull` again later to continue.")


def _wait_to_retry(problem: str, failures: int) -> None:
    seconds = 2**failures
    print(f"{problem}; retrying in {seconds}s.", file=sys.stderr)
    time.sleep(seconds)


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


def _save_state(state_file: Path, pulled_until: str, ids_at_edge: set[str]) -> None:
    state = {"pulled_until": pulled_until, "ids_at_edge": sorted(ids_at_edge)}
    tmp = state_file.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2))
    tmp.replace(state_file)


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
    written = pages = 0
    last_ts, ids_at_last = start, set(seen)
    while True:
        page = _get(
            "/logs",
            [
                ("ownerId", owner),
                ("resource", service),
                ("type", "app"),
                # Only traffic lines; the rest of the app's logs are not needed here.
                ("text", TEXT_FILTER),
                ("direction", "forward"),
                ("startTime", start),
                ("endTime", end),
                ("limit", "100"),
            ],
            key,
        )
        assert isinstance(page, dict)
        pages += 1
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
        # Saved after every page, so an interrupted pull resumes where it stopped.
        _save_state(state_file, last_ts, ids_at_last)
        print(f"  page {pages}: {written} traffic lines so far, up to {last_ts}", file=sys.stderr)
        if not page["hasMore"]:
            break
        start, end = page["nextStartTime"], page["nextEndTime"]
        time.sleep(PAGE_PAUSE_SECONDS)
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


def _just_after_midnight(t: str) -> bool:
    """Within VISIT_GAP of 00:00 UTC, when visitor hashes change mid-visit."""
    moment = datetime.fromisoformat(t)
    return moment - moment.replace(hour=0, minute=0, second=0) <= VISIT_GAP


def bot_reason(v: Visitor, own_host: str | None = None) -> str | None:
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
    first = v.requests[0]
    # Claims to come from a page of this site that this visitor never loaded. Just after
    # midnight a real visit can continue under a new hash, but then it goes on to more
    # requests; these bots make one request per address.
    if (
        own_host
        and first.get("r") == own_host
        and (not _just_after_midnight(first["t"]) or len(v.requests) == 1)
    ):
        return "fake referrer"
    # Every page loads the site's CSS and JS, and the site serves them with no-cache, so a
    # browser asks for them on every page view (a 304 when it has them). Crawlers that render
    # pages from rotating addresses skip them.
    if not any(r["p"].startswith("/static/") for r in v.requests):
        return "no assets"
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
    widths = [max([len(h), *(len(r[i]) for r in rows)]) for i, h in enumerate(headers)]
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
        v.reason = bot_reason(v, own_host)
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


def view(
    data_dir: Path,
    days: int,
    own_host: str | None,
    top: int,
    log: Path,
    html: Path,
    fetch: bool,
    open_it: bool,
) -> None:
    """Pull, report, build the GoAccess page, and open it."""
    goaccess = shutil.which("goaccess")
    if goaccess is None:
        sys.exit("goaccess is not on PATH; install it or use `report --goaccess` instead.")
    if fetch:
        pull(data_dir)
    report(data_dir, days, own_host, top, log)
    subprocess.run(
        [goaccess, str(log), "--log-format=COMBINED", "--no-ip-validation", "-o", str(html)],
        check=True,
    )
    print(f"Wrote {html}.")
    if open_it:
        webbrowser.open(html.resolve().as_uri())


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
    vw = sub.add_parser("view", help="pull, report, and open a GoAccess page of people's traffic")
    vw.add_argument("--days", type=int, default=1)
    vw.add_argument("--site-host", help="the site's own host; inferred if omitted")
    vw.add_argument("--top", type=int, default=20)
    vw.add_argument("--log", type=Path, default=Path("human.log"))
    vw.add_argument("--html", type=Path, default=Path("report.html"))
    vw.add_argument("--no-pull", dest="fetch", action="store_false", help="skip the pull")
    vw.add_argument("--no-open", dest="open_it", action="store_false", help="don't open a browser")
    args = parser.parse_args(argv)
    if args.command == "pull":
        pull(args.dir)
    elif args.command == "report":
        report(args.dir, args.days, args.site_host, args.top, args.goaccess)
    elif args.command == "view":
        view(
            args.dir,
            args.days,
            args.site_host,
            args.top,
            args.log,
            args.html,
            args.fetch,
            args.open_it,
        )
    else:
        prune(args.dir, args.keep_days)


if __name__ == "__main__":
    sys.exit(main())
