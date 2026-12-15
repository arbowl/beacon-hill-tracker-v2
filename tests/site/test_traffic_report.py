"""tools/traffic.py reads traffic lines, drops bots, and measures visits."""

import importlib.util
import io
from pathlib import Path
from types import ModuleType

import pytest

TOOL = Path(__file__).resolve().parents[2] / "tools" / "traffic.py"
BROWSER = "Mozilla/5.0 (X11; Linux x86_64) Firefox/140.0"


@pytest.fixture(scope="module")
def tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("traffic_tool", TOOL)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def req(path: str, t: str, ua: str = BROWSER, **extra: object) -> dict:
    base = {"t": f"2026-12-07T{t}+00:00", "m": "GET", "p": path, "s": 200, "ua": ua, "v": "a"}
    return base | extra


def test_parses_only_traffic_lines(tool: ModuleType) -> None:
    line = '2026-12-07 10:00:00,1 INFO tracker.traffic traffic {"t":"x","v":"y","p":"/"}'
    assert tool.parse_message(line) == {"t": "x", "v": "y", "p": "/"}
    assert tool.parse_message("2026-12-07 INFO tracker.db something else") is None
    assert tool.parse_message("INFO tracker.traffic traffic not json") is None


def test_person_with_page_and_assets_is_kept(tool: ModuleType) -> None:
    v = tool.Visitor([req("/", "10:00:00"), req("/static/css/site.css", "10:00:01")])
    assert tool.bot_reason(v) is None


def test_returning_browser_revalidating_assets_is_kept(tool: ModuleType) -> None:
    v = tool.Visitor(
        [req("/about", "10:00:00", sf="document"), req("/static/js/site.js", "10:00:01", s=304)]
    )
    assert tool.bot_reason(v) is None


@pytest.mark.parametrize(
    ("requests", "reason"),
    [
        ([req("/", "10:00:00", ua="Googlebot/2.1")], "user agent"),
        ([req("/", "10:00:00", ua="")], "user agent"),
        ([req("/", "10:00:00", ua="python-requests/2.32")], "user agent"),
        ([req("/robots.txt", "10:00:00"), req("/", "10:00:01", sf="document")], "robots.txt"),
        ([req("/wp-login.php", "10:00:00", s=404, sf="document")], "probing"),
        ([req("/", "10:00:00", m="HEAD", sf="document")], "method"),
        ([req(f"/bills/194/H{i}", "10:00:00", sf="document") for i in range(25)], "too fast"),
        ([req("/", "10:00:00")], "no assets"),
        ([req("/bills/194/H10", "10:00:00", sf="document")], "no assets"),
        (
            [
                req("/embed", "10:00:00", sf="document"),
                req("/embed/bill/194/S1", "10:00:01", sf="iframe"),
            ],
            "no assets",
        ),
    ],
)
def test_bots_are_dropped(tool: ModuleType, requests: list[dict], reason: str) -> None:
    assert tool.bot_reason(tool.Visitor(requests)) == reason


def test_visits_split_after_idle_gap(tool: ModuleType) -> None:
    pages = [req("/", "10:00:00"), req("/about", "10:05:00"), req("/", "11:00:00")]
    assert [len(v) for v in tool.visits(pages)] == [2, 1]


def test_pages_exclude_assets_partials_and_downloads(tool: ModuleType) -> None:
    assert tool.is_page(req("/bills/194/H10", "10:00:00"))
    assert not tool.is_page(req("/static/js/app.js", "10:00:00"))
    assert not tool.is_page(req("/bills/194/H10", "10:00:00", hx=True))
    assert not tool.is_page(req("/documents/hr27-list_2026-12-03.csv", "10:00:00"))
    assert tool.is_download(req("/documents/hr27-list_2026-12-03.csv", "10:00:00"))
    assert tool.is_download(req("/watchlist/downloads/csv.gz", "10:00:00"))


def test_referrer_from_this_site_without_a_page_is_a_bot(tool: ModuleType) -> None:
    host = "tracker.example.org"
    arrival = [req("/signin", "21:00:00", r=host, sf="document")]
    assert tool.bot_reason(tool.Visitor(arrival), host) == "fake referrer"
    lone_after_midnight = [req("/embed", "00:10:00", r=host, sf="document")]
    assert tool.bot_reason(tool.Visitor(lone_after_midnight), host) == "fake referrer"
    after_midnight = [
        req("/bills/194/H10", "00:10:00", r=host, sf="document"),
        req("/static/css/site.css", "00:10:01", r=host, s=304),
        req("/bills/194/H11", "00:11:00", r=host, sf="document"),
    ]
    assert tool.bot_reason(tool.Visitor(after_midnight), host) is None
    browsing = [
        req("/", "21:00:00", sf="document"),
        req("/static/css/site.css", "21:00:01", r=host),
        req("/signin", "21:00:30", r=host, sf="document"),
    ]
    assert tool.bot_reason(tool.Visitor(browsing), host) is None


def test_report_runs_with_empty_sections(tool: ModuleType, tmp_path: Path, capsys) -> None:
    line = '{"id":"%s","t":"%s","m":"GET","p":"%s","s":200,"ua":"%s","v":"a","sf":"document"}'
    today = tool.datetime.now(tool.UTC).isoformat(timespec="seconds")
    page = line % ("1", today, "/", BROWSER)
    sheet = line % ("2", today, "/static/css/site.css", BROWSER)
    (tmp_path / f"{today[:10]}.jsonl").write_text(page + "\n" + sheet + "\n")
    tool.report(tmp_path, 1, None, 20, None)
    out = capsys.readouterr().out
    assert "People: 1 visitor-days" in out
    assert "Download" in out and "(none)" in out


def test_get_retries_timeouts_then_succeeds(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    replies = [TimeoutError("timed out"), ConnectionResetError("reset"), io.BytesIO(b"[1]")]

    def urlopen(req: object, timeout: int) -> io.BytesIO:
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(tool.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(tool.time, "sleep", lambda s: None)
    assert tool._get("/logs", [], "key") == [1]
    assert not replies


def test_get_gives_up_cleanly(tool: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []

    def urlopen(req: object, timeout: int) -> None:
        calls.append(req)
        raise TimeoutError("timed out")

    monkeypatch.setattr(tool.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(tool.time, "sleep", lambda s: None)
    with pytest.raises(SystemExit, match="run `pull` again"):
        tool._get("/logs", [], "key")
    assert len(calls) == tool.MAX_FAILURES
