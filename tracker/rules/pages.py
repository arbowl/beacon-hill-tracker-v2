"""The rule explainer pages: each session's requirements, explained, with verbatim rule text."""

import tomllib
from pathlib import Path
from typing import Annotated, Self, cast

from flask import Flask, current_app
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from beacon_contract.v1 import RequirementId, RuleSource
from tracker.display import clause_long
from tracker.updates.posts import Text

RULES_DIR = Path(__file__).resolve().parent / "data"
_CONFIG_KEY = "TRACKER_RULES"

OFFICIAL_RULES = {
    RuleSource.JOINT: ("Joint Rules", "https://malegislature.gov/Laws/Rules/Joint"),
    RuleSource.HOUSE: ("House Rules", "https://malegislature.gov/Laws/Rules/House"),
    RuleSource.SENATE: ("Senate Rules", "https://malegislature.gov/Laws/Rules/Senate"),
}

Slug = Annotated[str, StringConstraints(pattern=r"^[a-z]+(-[a-z]+)*$")]


class Clause(BaseModel):
    """One rule paragraph, verbatim as the findings cite it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    source: RuleSource
    rule: Text
    paragraph: int
    text: Text

    @property
    def label(self) -> str:
        return clause_long(self.source, self.rule, self.paragraph)


class RulePage(BaseModel):
    """The explainer for one requirement; its prose is in the template named by session and slug."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    requirement: RequirementId
    slug: Slug
    name: Text
    title: Text
    description: Text
    clauses: tuple[Clause, ...] = Field(alias="clause", min_length=1)

    @property
    def official_rules(self) -> tuple[tuple[str, str], ...]:
        """(name, url) of the official text of each body of rules quoted, in order of first use."""
        return tuple(OFFICIAL_RULES[s] for s in dict.fromkeys(c.source for c in self.clauses))


class SessionRules(BaseModel):
    """One session's rule pages, in the order a bill meets the requirements."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    session: int
    pages: tuple[RulePage, ...] = Field(alias="page", min_length=1)

    @model_validator(mode="after")
    def _distinct(self) -> Self:
        if len({p.slug for p in self.pages}) != len(self.pages):
            raise ValueError("rule page slugs repeat")
        if len({p.requirement for p in self.pages}) != len(self.pages):
            raise ValueError("a requirement has more than one rule page")
        return self

    def page(self, slug: str) -> RulePage | None:
        return next((p for p in self.pages if p.slug == slug), None)

    def for_requirement(self, requirement: RequirementId) -> RulePage | None:
        return next((p for p in self.pages if p.requirement is requirement), None)


def load(directory: Path) -> dict[int, SessionRules]:
    """Every session file in the directory, keyed by session."""
    sessions: dict[int, SessionRules] = {}
    for path in sorted(directory.glob("*.toml")):
        with path.open("rb") as f:
            rules = SessionRules.model_validate(tomllib.load(f))
        if path.stem != str(rules.session) or rules.session in sessions:
            raise ValueError(f"{path.name} does not hold session {path.stem} alone")
        sessions[rules.session] = rules
    if not sessions:
        raise ValueError(f"no rule pages in {directory}")
    return sessions


def install(app: Flask, sessions: dict[int, SessionRules]) -> None:
    app.config[_CONFIG_KEY] = sessions


def sessions() -> dict[int, SessionRules]:
    return cast(dict[int, SessionRules], current_app.config[_CONFIG_KEY])


def latest_session() -> int:
    return max(sessions())
