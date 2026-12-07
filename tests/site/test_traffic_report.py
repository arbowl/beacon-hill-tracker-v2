"""tools/traffic.py reads traffic lines, drops bots, and measures visits."""

import importlib.util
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


def test_returning_browser_with_cached_assets_is_kept(tool: ModuleType) -> None:
    v = tool.Visitor([req("/about", "10:00:00", sf="document")])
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
        ([req("/", "10:00:00")], "no browser signs"),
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
