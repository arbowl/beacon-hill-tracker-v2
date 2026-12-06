"""The press page's list of news coverage."""

from html import unescape
from pathlib import Path

import pytest
from flask.testing import FlaskClient
from pydantic import ValidationError

from tracker.pages import coverage

_VALID = {
    "outlet": '"An outlet"',
    "headline": '"A headline"',
    "published": "2026-01-01",
    "url": '"https://news.example/story"',
    "kind": '"mentions"',
}


def _write(tmp_path: Path, fields: dict[str, str]) -> Path:
    path = tmp_path / "coverage.toml"
    lines = ["[[coverage]]", *(f"{k} = {v}" for k, v in fields.items())]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_coverage_file_is_valid_and_listed_newest_first():
    entries = coverage.load(coverage.COVERAGE_FILE)
    assert entries
    assert [c.published for c in entries] == sorted((c.published for c in entries), reverse=True)
    assert len({str(c.url) for c in entries}) == len(entries)


def test_press_page_lists_each_article(client: FlaskClient):
    html = unescape(client.get("/press").get_data(as_text=True))
    positions = []
    for c in coverage.load(coverage.COVERAGE_FILE):
        link = f'<a href="{c.url}" rel="external noopener">{c.headline}</a>'
        assert link in html, c.outlet
        positions.append(html.index(link))
    assert positions == sorted(positions)
    assert "Cites the Tracker's data" in html and "Reports on the Tracker" in html


@pytest.mark.parametrize(
    "change",
    [
        {"kind": '"praises"'},
        {"url": '"not a url"'},
        {"headline": '""'},
        {"published": '"last spring"'},
        {"note": '"unexpected"'},
    ],
)
def test_malformed_entries_are_refused(tmp_path: Path, change: dict[str, str]):
    with pytest.raises(ValidationError):
        coverage.load(_write(tmp_path, _VALID | change))


def test_a_valid_entry_loads(tmp_path: Path):
    (item,) = coverage.load(_write(tmp_path, _VALID))
    assert item.kind is coverage.CoverageKind.MENTIONS
