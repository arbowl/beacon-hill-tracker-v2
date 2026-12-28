"""Fill the placeholders in the post-session memo and update from the client's exported reports.

Runs on your own machine, in the project environment, on one day's folder of exports:

    uv run python tools/post_session.py \\
        ../beacon-hill-compliance-tracker-v2/data/reports/194/s194/2027-01-06

It reads the folder's <committee>.json files and the templates in drafts/, and writes filled
copies to drafts/filled/. The templates are left alone, so it can be rerun. figures.json, written
beside the copies, names the exports used and the bill segments behind each count.

Placeholders:

- [[RATE]]: percent of judged segments with no violation detected; pending ones are left out.
- [[NOTICE]], [[SUMMARY]], [[VOTES]], [[LATE]]: segments that missed the rule, and their percent of
  the segments it applied to. A rule doesn't apply where it was exempt or is still pending.
- [[PENDING]]: segments still Provisional.
- [[EXPIRED]]: segments due on the session's last day that were never reported.

The memo's December 1 column was computed under ruleset version 13, so exports from any other
version are refused. So are exports from before January 6, 2027, unless --preview is given;
previews go to drafts/preview/.
"""

import argparse
import json
import re
import sys
import zipfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, ValidationError

SESSION = 194
RULESET = ("s194", "13")
LAST_DAY = date(2027, 1, 5)
RELEASE = date(2027, 1, 6)
DRAFTS = Path(__file__).resolve().parent.parent / "drafts"
TEMPLATES = ("post-session-memo.odt", "post-session-update.md")
PLACEHOLDER = re.compile(r"\[\[([A-Z_]+)\]\]")


class Rule(StrEnum):
    NOTICE = "hearing_notice"
    SUMMARY = "summary_posted"
    VOTES = "votes_posted"
    LATE = "report_out_deadline"


class Status(StrEnum):
    MET = "Met"
    UNMET = "Unmet"
    PROVISIONAL = "Provisional"


class Label(StrEnum):
    COMPLIANT = "Compliant"
    NON_COMPLIANT = "Non-Compliant"
    PROVISIONAL = "Provisional"


class Export(BaseModel):
    model_config = ConfigDict(frozen=True)


class Result(Export):
    requirement_id: str
    status: Status
    detail: str
    due: date | None
    completed_on: date | None


class Segment(Export):
    tenure_id: str
    label: Label
    requirements: tuple[Result, ...]

    def statuses(self, rule: Rule) -> frozenset[Status]:
        """The rule's judged outcomes here; empty when it was exempt, pending, or never arose."""
        return frozenset(
            r.status
            for r in self.requirements
            if r.requirement_id == rule
            and r.status is not Status.PROVISIONAL
            and "exempt" not in r.detail
        )

    @property
    def expired(self) -> bool:
        return any(
            r.requirement_id == Rule.LATE
            and r.status is Status.UNMET
            and r.due == LAST_DAY
            and r.completed_on is None
            for r in self.requirements
        )


class Bill(Export):
    tenures: tuple[Segment, ...]


class Ruleset(Export):
    id: str
    version: str


class Report(Export):
    session: int
    ruleset: Ruleset
    as_of: datetime
    bills: tuple[Bill, ...]


@dataclass(frozen=True)
class Figure:
    """A placeholder's text and the ids of the segments it counts."""

    text: str
    segments: tuple[str, ...]


@dataclass(frozen=True)
class Exports:
    files: tuple[str, ...]
    as_of: date
    segments: tuple[Segment, ...]


def _read(folder: Path) -> Exports:
    zone = ZoneInfo("America/New_York")
    files: list[str] = []
    days: set[date] = set()
    segments: dict[str, Segment] = {}
    for path in sorted(folder.glob("*.json")):
        try:
            report = Report.model_validate_json(path.read_bytes())
        except ValidationError as exc:
            sys.exit(f"{path} is not a committee report: {exc}")
        if report.session != SESSION:
            sys.exit(f"{path} is for session {report.session}, not {SESSION}")
        if (report.ruleset.id, report.ruleset.version) != RULESET:
            sys.exit(
                f"{path} uses ruleset {report.ruleset.id} v{report.ruleset.version}, but the "
                f"memo's December 1 column uses v{RULESET[1]}; recompute that column first"
            )
        files.append(path.name)
        days.add(report.as_of.astimezone(zone).date())
        for bill in report.bills:
            for segment in bill.tenures:
                if segment.tenure_id in segments:
                    sys.exit(f"{path} repeats segment {segment.tenure_id}")
                segments[segment.tenure_id] = segment
    if not segments:
        sys.exit(f"No committee reports in {folder}")
    if len(days) > 1:
        sys.exit(f"{folder} mixes exports from {', '.join(map(str, sorted(days)))}")
    return Exports(tuple(files), days.pop(), tuple(segments.values()))


def _percent(part: int, whole: int) -> str:
    if not whole:
        sys.exit("Nothing was judged, so there is no percentage to compute")
    return f"{100 * part / whole:.1f}"


def _figures(segments: tuple[Segment, ...]) -> dict[str, Figure]:
    def ids(test: Callable[[Segment], bool]) -> tuple[str, ...]:
        return tuple(s.tenure_id for s in segments if test(s))

    compliant = ids(lambda s: s.label is Label.COMPLIANT)
    pending = ids(lambda s: s.label is Label.PROVISIONAL)
    expired = ids(lambda s: s.expired)
    figures = {
        "RATE": Figure(_percent(len(compliant), len(segments) - len(pending)), compliant),
        "PENDING": Figure(f"{len(pending):,}", pending),
        "EXPIRED": Figure(f"{len(expired):,}", expired),
    }
    for rule in Rule:
        outcomes = {s.tenure_id: s.statuses(rule) for s in segments}
        missed = tuple(k for k, v in outcomes.items() if Status.UNMET in v)
        applied = sum(bool(v) for v in outcomes.values())
        figures[rule.name] = Figure(f"{len(missed):,} ({_percent(len(missed), applied)}%)", missed)
    return figures


def _fill(text: str, figures: Mapping[str, Figure], name: str) -> str:
    unknown = set(PLACEHOLDER.findall(text)) - figures.keys()
    if unknown:
        sys.exit(f"{name} has unknown placeholders: {', '.join(sorted(unknown))}")
    filled = PLACEHOLDER.sub(lambda m: figures[m[1]].text, text)
    # Writer can split a placeholder across formatting tags, which hides it from the pattern.
    if "[[" in filled or "]]" in filled:
        sys.exit(f"{name} has a broken placeholder; retype it in one go without formatting")
    return filled


def _fill_file(source: Path, target: Path, figures: Mapping[str, Figure]) -> None:
    if source.suffix != ".odt":
        text = _fill(source.read_text(encoding="utf-8"), figures, source.name)
        target.write_text(text, encoding="utf-8")
        return
    with zipfile.ZipFile(source) as odt:
        parts = [(info, odt.read(info)) for info in odt.infolist()]
    filled = [
        (info, _fill(data.decode(), figures, source.name).encode())
        if info.filename == "content.xml"
        else (info, data)
        for info, data in parts
    ]
    with zipfile.ZipFile(target, "w") as odt:
        for info, data in filled:
            odt.writestr(info, data)


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("folder", type=Path, help="one day's folder of the client's exports")
    parser.add_argument("--preview", action="store_true", help="accept exports from before release")
    args = parser.parse_args()

    exports = _read(args.folder)
    if exports.as_of < RELEASE and not args.preview:
        sys.exit(f"Exports are from {exports.as_of}, before {RELEASE}; use --preview to try them")
    figures = _figures(exports.segments)

    out = DRAFTS / ("preview" if args.preview else "filled")
    out.mkdir(exist_ok=True)
    for name in TEMPLATES:
        _fill_file(DRAFTS / name, out / name, figures)
    record = {
        "folder": str(args.folder.resolve()),
        "files": exports.files,
        "as_of": exports.as_of.isoformat(),
        "ruleset": " v".join(RULESET),
        "segments": len(exports.segments),
        "figures": {k: {"text": f.text, "segments": f.segments} for k, f in figures.items()},
    }
    (out / "figures.json").write_text(json.dumps(record, indent=1), encoding="utf-8")

    print(f"Wrote {out} from {len(exports.segments):,} segments as of {exports.as_of}")
    for key, figure in figures.items():
        print(f"  {key:<8} {figure.text}")


if __name__ == "__main__":
    main()
