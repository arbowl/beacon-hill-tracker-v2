"""News coverage of the Tracker, listed on the press page."""

import tomllib
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import cast

from flask import Flask, current_app
from pydantic import BaseModel, ConfigDict, HttpUrl

from tracker.updates.posts import Text

COVERAGE_FILE = Path(__file__).resolve().parent / "data" / "coverage.toml"
_CONFIG_KEY = "TRACKER_COVERAGE"


class CoverageKind(StrEnum):
    CITES_DATA = "cites_data"
    REPORTS_ON = "reports_on"
    MENTIONS = "mentions"


KIND_TEXT = {
    CoverageKind.CITES_DATA: "Cites the Tracker's data",
    CoverageKind.REPORTS_ON: "Reports on the Tracker",
    CoverageKind.MENTIONS: "Mentions the Tracker",
}


class Coverage(BaseModel):
    """One article; kind says how it uses the Tracker."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    outlet: Text
    headline: Text
    published: date
    url: HttpUrl
    kind: CoverageKind


class _CoverageFile(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    coverage: tuple[Coverage, ...]


def load(path: Path) -> tuple[Coverage, ...]:
    """Every entry in the TOML file, newest first."""
    with path.open("rb") as f:
        entries = _CoverageFile.model_validate(tomllib.load(f)).coverage
    return tuple(sorted(entries, key=lambda c: (c.published, c.outlet), reverse=True))


def install(app: Flask, entries: tuple[Coverage, ...]) -> None:
    app.config[_CONFIG_KEY] = entries


def listed() -> tuple[Coverage, ...]:
    return cast(tuple[Coverage, ...], current_app.config[_CONFIG_KEY])
