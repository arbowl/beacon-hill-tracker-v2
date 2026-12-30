"""Static pages and the contact form."""

import calendar
import csv
import json
import logging
import re
from collections import Counter
from datetime import date, timedelta
from email.message import EmailMessage
from functools import cache, partial
from pathlib import Path
from statistics import median
from typing import Annotated, Any, Literal, NamedTuple, cast

from flask import (
    Blueprint,
    Response,
    current_app,
    redirect,
    render_template,
    request,
    send_from_directory,
    url_for,
)
from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    HttpUrl,
    StringConstraints,
    ValidationError,
    field_validator,
)

from tracker import csrf
from tracker.bills.queries import SegmentRef, bill_ids_with_pages, live_segment
from tracker.config import Settings
from tracker.db import pool
from tracker.display import LABEL_TEXT, clause_long, moment
from tracker.mail import MailNotConfigured, send
from tracker.pages import coverage
from tracker.web import site_url

bp = Blueprint("pages", __name__)
log = logging.getLogger(__name__)


@bp.get("/methodology")
def methodology() -> str:
    with pool().connection() as conn:
        # Only refs the current runs cite: a renumbered rule leaves its old ref in clauses.
        rows = conn.execute(
            "SELECT DISTINCT ON (c.source, c.rule, c.paragraph)"
            "   c.source, c.rule, c.paragraph, c.text"
            " FROM clauses c"
            " WHERE (c.text_hash, c.source, c.rule, coalesce(c.paragraph, 0)) IN"
            "   (SELECT cite->>'text_hash', cite->'ref'->>'source', cite->'ref'->>'rule',"
            "     coalesce((cite->'ref'->>'paragraph')::int, 0)"
            "   FROM committee_current cc"
            "   JOIN tenures t ON t.run_id = cc.run_id AND t.committee_id = cc.committee_id"
            "   JOIN requirement_audit a ON a.run_id = t.run_id AND a.tenure_id = t.tenure_id,"
            "   jsonb_array_elements(a.clauses) cite)"
            " ORDER BY c.source, c.rule, c.paragraph, c.first_seen_at DESC"
        ).fetchall()
    rule_order = {"JOINT": 0, "SENATE": 1, "HOUSE": 2}
    clauses = [
        r | {"label": clause_long(r["source"], r["rule"], r["paragraph"])}
        for r in sorted(
            rows, key=lambda r: (rule_order[r["source"]], _rule_key(r["rule"]), r["paragraph"] or 0)
        )
    ]
    return render_template("pages/methodology.html", clauses=clauses)


def _rule_key(rule: str) -> tuple[int, str]:
    digits = "".join(c for c in rule if c.isdigit())
    return int(digits or 0), rule


@bp.get("/about")
def about() -> str:
    return render_template("pages/about.html")


@bp.get("/press")
def press() -> str:
    return render_template(
        "pages/press.html", coverage=coverage.listed(), kind_text=coverage.KIND_TEXT
    )


@bp.get("/privacy")
def privacy() -> str:
    return render_template("pages/privacy.html")


@bp.get("/terms")
def terms() -> str:
    return render_template("pages/terms.html")


DOCUMENTS_DIR = Path(__file__).resolve().parent.parent / "static" / "documents"


@bp.get("/documents/<path:filename>")
def document(filename: str) -> Response:
    return send_from_directory(DOCUMENTS_DIR, filename, max_age=86400)


TIMELINE_DATA = Path(__file__).resolve().parent / "data" / "timeline-194.json"


@cache
def _timeline_data() -> dict[str, Any]:
    """Weekly re-judged compliance counts for the 194th session, from the compliance checker."""
    return cast(dict[str, Any], json.loads(TIMELINE_DATA.read_text(encoding="utf-8")))


@bp.get("/reports/timeline")
def timeline() -> str:
    return render_template("pages/reports/timeline.html", data=_timeline_data())


@bp.get("/documents/timeline.html")
def timeline_document() -> Response:
    return redirect(url_for("pages.timeline"), 301)


NOTICE_DATA = Path(__file__).resolve().parent / "data" / "notice-weekday-194.json"
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


@cache
def _notice_data() -> dict[str, Any]:
    """Every hearing notice judged in the 194th, one per announcement, from the checker."""
    return cast(dict[str, Any], json.loads(NOTICE_DATA.read_text(encoding="utf-8")))


def _notice_tally(notices: list[dict[str, Any]], days: range) -> dict[str, int]:
    rows = [n for n in notices if date.fromisoformat(n["posted"]).weekday() in days]
    short = [n for n in rows if not n["met"]]
    return {
        "notices": len(rows),
        "short": len(short),
        "bills": len({b for n in rows for b in n["bills"]}),
        "short_bills": len({b for n in short for b in n["bills"]}),
    }


@bp.get("/reports/hearing-notice")
def hearing_notice() -> str:
    data = _notice_data()
    notices = data["notices"]
    weekdays = [
        {"name": name} | _notice_tally(notices, range(i, i + 1)) for i, name in enumerate(WEEKDAYS)
    ]
    # Committees that posted both early and late in the week, and which way their record leans.
    both = []
    for committee in sorted({n["c"] for n in notices}):
        own = [n for n in notices if n["c"] == committee]
        mid, end = _notice_tally(own, range(0, 3)), _notice_tally(own, range(3, 5))
        if mid["notices"] and end["notices"]:
            both.append(mid["short"] / mid["notices"] - end["short"] / end["notices"])
    return render_template(
        "pages/reports/hearing_notice.html",
        both=len(both),
        worse_early=sum(d > 0 for d in both),
        worse_late=sum(d < 0 for d in both),
        missing_bills=sum(len(m["bills"]) for m in data["missing"]),
        data=data,
        weekdays=[w for w in weekdays if w["notices"]],
        all=_notice_tally(notices, range(7)),
        early=_notice_tally(notices, range(0, 3)),
        late=_notice_tally(notices, range(3, 5)),
        generated=date.fromisoformat(data["generated"]),
        first=min(date.fromisoformat(n["posted"]) for n in notices),
        last=max(date.fromisoformat(n["posted"]) for n in notices),
    )


CUTOFF_DATA = Path(__file__).resolve().parent / "data" / "notice-cutoff-194.json"


@cache
def _cutoff_data() -> dict[str, Any]:
    """Every joint committee hearing notice in the 194th, before and after the joint rules."""
    return cast(dict[str, Any], json.loads(CUTOFF_DATA.read_text(encoding="utf-8")))


def _whole(value: float) -> float | int:
    return int(value) if value.is_integer() else value


def _cutoff_tally(notices: list[dict[str, Any]]) -> dict[str, Any]:
    met = [n for n in notices if n["met"]]
    days = sorted(n["days"] for n in notices)
    mid = len(days) // 2
    return {
        "notices": len(notices),
        "met": len(met),
        "bills": len({b for n in notices for b in n["bills"]}),
        "committees": len({n["c"] for n in notices}),
        "median": days[mid] if len(days) % 2 else _whole((days[mid - 1] + days[mid]) / 2),
        "first": min(date.fromisoformat(n["posted"]) for n in notices),
        "last": max(date.fromisoformat(n["posted"]) for n in notices),
    }


def _months(notices: list[dict[str, Any]], cutoff: date) -> list[dict[str, Any]]:
    """Each calendar month from the first announcement to the last, empty months included.

    The month the rules took effect is split in two, so no column mixes the periods.
    """
    columns = Counter((n["posted"][:7], n["exempt"]) for n in notices)
    met = Counter((n["posted"][:7], n["exempt"]) for n in notices if n["met"])
    first, last = min(k for k, _ in columns), max(k for k, _ in columns)
    split = cutoff.strftime("%Y-%m")
    year, month = int(first[:4]), int(first[5:])
    months = []
    while (key := f"{year:04d}-{month:02d}") <= last:
        if key == split:
            days = calendar.monthrange(year, month)[1]
            halves = ((True, f"1\u2013{cutoff.day - 1}"), (False, f"{cutoff.day}\u2013{days}"))
        else:
            halves = ((key < split, ""),)
        for exempt, part in halves:
            months.append(
                {
                    "key": key,
                    "exempt": exempt,
                    "part": part,
                    "notices": columns[key, exempt],
                    "met": met[key, exempt],
                }
            )
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return months


@bp.get("/reports/notice-before-after")
def notice_cutoff() -> str:
    data = _cutoff_data()
    notices = data["notices"]
    before = [n for n in notices if n["exempt"]]
    after = [n for n in notices if not n["exempt"]]
    # Committees that announced hearings in both periods, and which way their record moved.
    moved, sizes = [], []
    for committee in sorted({n["c"] for n in before} & {n["c"] for n in after}):
        b = _cutoff_tally([n for n in before if n["c"] == committee])
        a = _cutoff_tally([n for n in after if n["c"] == committee])
        moved.append(a["met"] / a["notices"] - b["met"] / b["notices"])
        sizes.append(b["notices"])
    return render_template(
        "pages/reports/notice_cutoff.html",
        data=data,
        cutoff=date.fromisoformat(data["cutoff"]),
        before=_cutoff_tally(before),
        after=_cutoff_tally(after),
        months=_months(notices, date.fromisoformat(data["cutoff"])),
        both=len(moved),
        rose=sum(d > 0 for d in moved),
        fell=sum(d < 0 for d in moved),
        fewest=min(sizes),
        most=max(sizes),
        reports={
            period: r | {"due_median": date.fromisoformat(r["due_median"])}
            for period, r in data["reports"].items()
        },
        generated=date.fromisoformat(data["generated"]),
    )


HR27_SESSION = 194
HR27_COMPILED = date(2026, 12, 16)
HR27_CSV = f"hr27-list_{HR27_COMPILED.isoformat()}.csv"


class Hr27Votes(NamedTuple):
    """HR27 bills whose committee has a posted vote on sending them to study."""

    committee: str
    bills: tuple[str, ...]
    where: str


HR27_VOTES_CHECKED = date(2026, 12, 29)
HR27_VOTES = (
    Hr27Votes(
        "Joint Committee on Housing",
        ("H1477", "H1478", "H1526", "H1572", "H2328", "H4163", "H4410", "H4411"),
        "Each bill had its own vote. The ones for H1572 and H4163 are on the study orders' pages,"
        " H5678 and H5647.",
    ),
    Hr27Votes(
        "Joint Committee on Public Health",
        ("H2378", "H2462", "H4226"),
        "The votes are on the study orders' pages: H5330 for H2378 and H2462, and H5354 for H4226.",
    ),
)
"""From the client's saved bill and study order pages. Votes to report a bill favorably are left
out: they didn't send it to study."""
STUDY_ORDER_TEXT = re.compile(r"^Accompanied a study order, see (H\d+) \(under House Rule 27\)$")


class Hr27Row(BaseModel):
    """One bill sent to study under House Rule 27, as published in the HR27 dataset."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    bill: Annotated[str, StringConstraints(pattern=r"^H\d+$")]
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    committee: Annotated[str, StringConstraints(pattern=r"^Joint Committee on ")]
    day: date = Field(alias="date")
    count: int
    text: Annotated[str, StringConstraints(pattern=STUDY_ORDER_TEXT.pattern)]
    link: HttpUrl

    @property
    def study_order(self) -> str:
        """The study order bill the action text names."""
        return cast(re.Match[str], STUDY_ORDER_TEXT.match(self.text)).group(1)

    @property
    def committee_short(self) -> str:
        """The committee's subject, e.g. "Judiciary"."""
        return self.committee.removeprefix("Joint Committee on ").removeprefix("the ")


@cache
def _hr27_rows() -> tuple[Hr27Row, ...]:
    with (DOCUMENTS_DIR / HR27_CSV).open(encoding="utf-8", newline="") as f:
        rows = [Hr27Row.model_validate(r) for r in csv.DictReader(f)]
    return tuple(sorted(rows, key=lambda r: int(r.bill[1:])))


@bp.get("/reports/hr27")
def hr27() -> str:
    rows = _hr27_rows()
    with pool().connection() as conn:
        tracked = bill_ids_with_pages(conn, HR27_SESSION)
    return render_template(
        "pages/reports/hr27.html",
        rows=rows,
        session=HR27_SESSION,
        tracked=tracked,
        csv_name=HR27_CSV,
        compiled=HR27_COMPILED,
        votes=HR27_VOTES,
        votes_checked=HR27_VOTES_CHECKED,
        first_day=min(r.day for r in rows),
        last_day=max(r.day for r in rows),
        orders=Counter(r.study_order for r in rows),
        committees=Counter((r.committee_short, r.committee) for r in rows),
        dates=Counter(r.day for r in rows),
    )


CONFERENCE_DATA = Path(__file__).resolve().parent / "data" / "conference-lineage-194.json"


@cache
def _conference_data() -> dict[str, Any]:
    """Each matter before a committee of conference, its stages and its lineage."""
    return cast(dict[str, Any], json.loads(CONFERENCE_DATA.read_text(encoding="utf-8")))


def _conference_summary(data: dict[str, Any]) -> dict[str, Any]:
    """Headline figures for the page head and scorecard, for SEO and no-JS readers."""
    today = date.fromisoformat(data["generated"])
    pending = [c for c in data["conferences"] if not c["reported"]]
    joint = [c for c in pending if c["joint_out"]]
    in_joint = [
        (date.fromisoformat(c["joint_out"]) - date.fromisoformat(c["start"])).days for c in joint
    ]
    since = [(today - date.fromisoformat(c["joint_out"])).days for c in joint]
    longest = max(pending, key=lambda c: (today - date.fromisoformat(c["formed"])).days)
    longer = sum(1 for a, b in zip(in_joint, since, strict=True) if b > a)
    return {
        "all_longer": longer == len(joint),
        "longer_n": longer,
        "pending": len(pending),
        "reported": len(data["conferences"]) - len(pending),
        "joint_n": len(joint),
        "joint_median": round(median(in_joint)),
        "since_median": round(median(since)),
        "longest_days": (today - date.fromisoformat(longest["formed"])).days,
        "longest_subject": longest["subject"],
    }


@bp.get("/reports/conference")
def conference() -> str:
    data = _conference_data()
    return render_template(
        "pages/reports/conference.html",
        data=data,
        s=_conference_summary(data),
        generated=date.fromisoformat(data["generated"]),
    )


RULES_DEMO_DATA = Path(__file__).resolve().parent / "data" / "rules-demo-194.json"


@cache
def _rules_demo_data() -> dict[str, Any]:
    """Every joint committee segment judged under the 2025 rules and under a made-up set."""
    return cast(dict[str, Any], json.loads(RULES_DEMO_DATA.read_text(encoding="utf-8")))


def _rating(statuses: str) -> str:
    """A segment's rating from its requirements' statuses, as the checker rolls them up."""
    if "U" in statuses:
        return "U"
    return "P" if "P" in statuses else "M"


@cache
def _rules_demo_summary() -> dict[str, Any]:
    """Headline figures with every rule swapped, for SEO and no-JS readers."""
    data = _rules_demo_data()
    counts = Counter(outcome for _, _, outcome in data["segments"])
    ratings: Counter[tuple[str, str]] = Counter()
    unmet = {"base": [0] * 4, "fake": [0] * 4}
    for i, (base, fake, _, _) in enumerate(data["outcomes"]):
        ratings[_rating(base), _rating(fake)] += counts[i]
        for side, statuses in (("base", base), ("fake", fake)):
            for r, status in enumerate(statuses):
                unmet[side][r] += counts[i] * (status == "U")
    return {
        "segments": len(data["segments"]),
        "base_clear": sum(n for (b, _), n in ratings.items() if b != "U"),
        "fake_clear": sum(n for (_, f), n in ratings.items() if f != "U"),
        "changed": sum(n for (b, f), n in ratings.items() if b != f),
        "cleared": sum(n for (b, f), n in ratings.items() if b == "U" and f != "U"),
        "newly_unmet": sum(n for (b, f), n in ratings.items() if b != "U" and f == "U"),
        "unmet": unmet,
    }


@bp.get("/reports/rules-demo")
def rules_demo() -> str:
    data = _rules_demo_data()
    return render_template(
        "pages/reports/rules_demo.html",
        data=data,
        s=_rules_demo_summary(),
        generated=date.fromisoformat(data["generated"]),
    )


VOTE_FORMAT_DATA = Path(__file__).resolve().parent / "data" / "vote-format-194.json"
VOTE_PERIODS = ("2025 Q2", "2025 Q3", "2025 Q4", "2026")
"""Columns of the committee grid: the few hearings in 2025 Q1 and in 2026 are grouped."""


@cache
def _vote_format_data() -> dict[str, Any]:
    """Every bill heard by a joint committee in the 194th, and how its vote was posted.

    A record is [bill, committee, heard, format, dated, places]; tools/vote_format.py builds it.
    """
    return cast(dict[str, Any], json.loads(VOTE_FORMAT_DATA.read_text(encoding="utf-8")))


def _format_tally(records: list[list[Any]]) -> dict[str, int]:
    """Records by format: page only, document only, both, none, and all with a vote."""
    n = Counter(r[3] for r in records)
    return {"page": n["h"], "document": n["d"], "both": n["b"], "none": n["n"]} | {
        "posted": n["h"] + n["d"] + n["b"]
    }


def _quarter(day: str) -> str:
    return f"{day[:4]} Q{(int(day[5:7]) + 2) // 3}"


def _vote_period(day: str) -> str:
    return "2026" if day >= "2026" else max(_quarter(day), VOTE_PERIODS[0])


def _calendar_months(first: str, last: str) -> list[str]:
    year, month = int(first[:4]), int(first[5:7])
    months = []
    while (key := f"{year:04d}-{month:02d}") <= last[:7]:
        months.append(key)
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return months


@cache
def _vote_format_summary() -> dict[str, Any]:
    """Every figure on the page, so that it reads in full without JavaScript."""
    data = _vote_format_data()
    records = data["records"]
    quarters = sorted({_quarter(r[2]) for r in records})
    dated = [r for r in records if r[4]]
    months = _calendar_months(min(r[4] for r in dated), max(r[4] for r in dated))
    chambers = {}
    for key, name in (("H", "House"), ("S", "Senate")):
        own = [r for r in records if r[0][0] == key]
        chambers[key] = {
            "name": name,
            "all": _format_tally(own),
            "undated": sum(r[3] != "n" and not r[4] for r in own),
            "quarters": [
                {"label": q} | _format_tally([r for r in own if _quarter(r[2]) == q])
                for q in quarters
            ],
            "months": [
                {"label": m} | _format_tally([r for r in own if r[4] and r[4][:7] == m])
                for m in months
            ],
        }
    # The Senate's last document-only vote marks its switch.
    last = max(r[4] for r in dated if r[0][0] == "S" and r[3] == "d")
    senate = [r for r in dated if r[0][0] == "S"]
    house = [r for r in dated if r[0][0] == "H"]
    later = Counter(r[1] for r in house if r[3] == "d" and r[4] >= "2025-08")
    holdout, holdout_n = later.most_common(1)[0]
    grid = []
    for committee, name in data["committees"].items():
        own = [r for r in records if r[1] == committee]
        tally = _format_tally(own)
        if not tally["posted"]:
            continue
        cells = [
            _format_tally([r for r in own if r[0][0] == c and _vote_period(r[2]) == p])
            for c in "HS"
            for p in VOTE_PERIODS
        ]
        share = (tally["document"] + tally["both"]) / tally["posted"]
        grid.append({"id": committee, "name": name, "cells": cells, "share": share})
    grid.sort(key=lambda g: (-g["share"], g["id"]))
    return {
        "chambers": chambers,
        "senate_last": date.fromisoformat(last),
        "senate_before": _format_tally([r for r in senate if r[4] <= last]),
        "senate_after": _format_tally([r for r in senate if r[4] > last]),
        "house_before": _format_tally([r for r in house if r[4] < "2025-08"]),
        "house_after": _format_tally([r for r in house if r[4] >= "2025-08"]),
        "holdout": data["committees"][holdout],
        "holdout_n": holdout_n,
        "places": Counter((r[0][0], "r" in r[5]) for r in records if r[3] in ("d", "b")),
        "grid": grid,
        "first": date.fromisoformat(records[0][2]),
        "last": date.fromisoformat(records[-1][2]),
    }


@bp.get("/reports/vote-format")
def vote_format() -> str:
    data = _vote_format_data()
    return render_template(
        "pages/reports/vote_format.html",
        data=data,
        s=_vote_format_summary(),
        periods=VOTE_PERIODS,
        generated=date.fromisoformat(data["generated"]),
    )


EXTENSIONS_DATA = Path(__file__).resolve().parent / "data" / "extensions-194.json"
EXTENSION_CAP = "2026-03-18"
"""The third Wednesday in March of the second annual session: House Rule 27's outer limit."""
EXTENSION_WEEKS = 12
"""The landing chart shows this many weeks either side of the deadline, plus an overflow bin."""


@cache
def _extensions_data() -> dict[str, Any]:
    """Every House bill segment whose reporting deadline the Tracker extended, and its outcome.

    A record is [bill, committee, heard, base_due, extended_to, due, reported, outcome,
    disposition]; tools/extensions.py builds it.
    """
    return cast(dict[str, Any], json.loads(EXTENSIONS_DATA.read_text(encoding="utf-8")))


def _days_between(first: str, second: str) -> int:
    return (date.fromisoformat(second) - date.fromisoformat(first)).days


def _extension_tally(records: list[list[Any]]) -> dict[str, int]:
    """Outcomes of a group of records: on time split by study, late split by days late."""
    late = [_days_between(r[5], r[6]) for r in records if r[7] == "l"]
    on_time = [r for r in records if r[7] == "o"]
    return {
        "total": len(records),
        "on_time": len(on_time),
        "on_time_study": sum(r[8] == "s" for r in on_time),
        "late": len(late),
        "late_week": sum(d <= 7 for d in late),
        "late_month": sum(7 < d <= 30 for d in late),
        "late_more": sum(d > 30 for d in late),
        "none": sum(r[7] == "n" for r in records),
        "pending": sum(r[7] == "p" for r in records),
    }


def _landing_bins(records: list[list[Any]]) -> list[dict[str, Any]]:
    """Reports by week relative to the deadline measured against, with an overflow bin each side.

    Bin 0 holds reports from 6 days early through the deadline itself; bin 1 holds reports 1 to
    7 days late.
    """
    weeks = EXTENSION_WEEKS
    counts: Counter[int] = Counter()
    for r in records:
        if r[6]:
            days = _days_between(r[5], r[6])
            week = (days + 6) // 7 if days > 0 else -((-days) // 7)
            counts[max(-weeks, min(weeks + 1, week))] += 1
    return [{"week": w, "n": counts[w]} for w in range(-weeks, weeks + 2)]


@cache
def _extensions_summary() -> dict[str, Any]:
    """Every figure on the page, so that it reads in full without JavaScript."""
    data = _extensions_data()
    records = data["records"]
    late_days = sorted(_days_between(r[5], r[6]) for r in records if r[7] == "l")
    to_cap = [r for r in records if r[4] == EXTENSION_CAP]
    committees = []
    for committee, name in data["committees"].items():
        own = [r for r in records if r[1] == committee]
        committees.append({"id": committee, "name": name} | _extension_tally(own))
    committees.sort(key=lambda c: (-c["total"], c["id"]))
    dispositions = Counter((r[7], r[8]) for r in records)
    return {
        "all": _extension_tally(records),
        "to_cap": _extension_tally(to_cap),
        "other": _extension_tally([r for r in records if r[4] != EXTENSION_CAP]),
        "capped": sum(r[4] > EXTENSION_CAP for r in records),
        "late_median": late_days[len(late_days) // 2] if late_days else 0,
        "dispositions": dispositions,
        "bins": _landing_bins(records),
        "weeks": EXTENSION_WEEKS,
        "committees": committees,
        "heard_first": date.fromisoformat(min(r[2] for r in records)),
        "heard_last": date.fromisoformat(max(r[2] for r in records)),
        "cap": date.fromisoformat(EXTENSION_CAP),
    }


@bp.get("/reports/extensions")
def extensions() -> str:
    data = _extensions_data()
    return render_template(
        "pages/reports/extensions.html",
        data=data,
        s=_extensions_summary(),
        generated=date.fromisoformat(data["generated"]),
    )


COMMITTEE_VOTES_DATA = Path(__file__).resolve().parent / "data" / "committee-votes-194.json"
VOTE_MOTIONS = (
    ("all", "All votes"),
    ("p", "Ought to pass"),
    ("d", "New draft"),
    ("s", "Study"),
    ("o", "Other"),
)
"""The motion filter: a key in each record (all for every record) and its label."""


@cache
def _committee_votes_data() -> dict[str, Any]:
    """Every committee vote posted on a Committee Vote tab in the 194th, as tallies.

    A record is [bill, committee, dated, motion, favorable, adverse, reserve, no_action];
    tools/committee_votes.py builds it.
    """
    return cast(dict[str, Any], json.loads(COMMITTEE_VOTES_DATA.read_text(encoding="utf-8")))


def _vote_tally(records: list[list[Any]]) -> dict[str, int]:
    """Votes, how many had no Adverse member, and the member votes cast each way."""
    favorable, adverse, reserve, no_action = (sum(r[i] for r in records) for i in range(4, 8))
    return {
        "votes": len(records),
        "no_adverse": sum(r[5] == 0 for r in records),
        "favorable": favorable,
        "adverse": adverse,
        "reserve": reserve,
        "no_action": no_action,
        "members": favorable + adverse + reserve + no_action,
    }


@cache
def _committee_votes_summary() -> dict[str, Any]:
    """Every figure on the page, for each motion filter, so it reads in full without JavaScript."""
    data = _committee_votes_data()
    records = data["records"]
    views = []
    for key, label in VOTE_MOTIONS:
        own = records if key == "all" else [r for r in records if r[3] == key]
        committees = []
        for committee, name in data["committees"].items():
            mine = [r for r in own if r[1] == committee]
            if mine:
                committees.append({"id": committee, "name": name} | _vote_tally(mine))
        committees.sort(key=lambda c: (-c["votes"], c["id"]))
        views.append(
            {"key": key, "label": label, "all": _vote_tally(own), "committees": committees}
        )
    dated = sorted(r[2] for r in records if r[2])
    return {
        "views": views,
        "first": date.fromisoformat(dated[0]),
        "last": date.fromisoformat(dated[-1]),
    }


@bp.get("/reports/committee-votes")
def committee_votes() -> str:
    data = _committee_votes_data()
    return render_template(
        "pages/reports/committee_votes.html",
        data=data,
        s=_committee_votes_summary(),
        generated=date.fromisoformat(data["generated"]),
    )


MISSED_DATA = Path(__file__).resolve().parent / "data" / "missed-requirements-194.json"
MISSED_REQUIREMENTS = (
    ("r", "Reporting deadline"),
    ("h", "Hearing notice"),
    ("v", "Votes posted"),
    ("s", "Summary posted"),
)
"""The letters a record's missed requirements are written with, in order, and their names."""
MISSED_GROUPS = ("None", "One", "Two", "Three", "Four")
MISSED_ROWS = 50
"""Bill segments listed before "Show more"."""


@cache
def _missed_data() -> dict[str, Any]:
    """Every joint committee bill segment of the 194th that all four requirements applied to.

    A record is [bill, committee, referred, missed, days_late, notice_days];
    tools/missed_requirements.py builds it.
    """
    return cast(dict[str, Any], json.loads(MISSED_DATA.read_text(encoding="utf-8")))


@cache
def _missed_summary() -> dict[str, Any]:
    """The figures on the page and the chart's geometry, so it reads in full without JavaScript.

    The chart is an UpSet plot: a column per combination of missed requirements, grouped by how
    many were missed, with a dot for each requirement in the combination.
    """
    data = _missed_data()
    records = data["records"]
    combos = Counter(r[3] for r in records)
    counts = [sum(n for c, n in combos.items() if len(c) == size) for size in range(5)]
    left, pitch, gap, base, height = 300, 48, 20, 316, 210
    row_y = {key: 348 + 30 * i for i, (key, _) in enumerate(MISSED_REQUIREMENTS)}
    peak = max(combos.values())
    x = left
    groups = []
    for size, label in enumerate(MISSED_GROUPS):
        own = sorted((c for c in combos if len(c) == size), key=lambda c: (-combos[c], c))
        columns = []
        for i, combo in enumerate(own):
            names = [name for key, name in MISSED_REQUIREMENTS if key in combo]
            dots = [row_y[key] for key, _ in MISSED_REQUIREMENTS if key in combo]
            columns.append(
                {
                    "key": combo or "none",
                    "names": " + ".join(names) or "None missed",
                    "n": combos[combo],
                    "x": x + i * pitch,
                    "h": round(height * combos[combo] / peak, 1),
                    "dots": dots,
                }
            )
        width = pitch * len(own)
        groups.append(
            {
                "size": size,
                "label": label,
                "n": counts[size],
                "x": x,
                "w": width,
                "columns": columns,
            }
        )
        x += width + gap
    totals = [
        {"key": key, "name": name, "y": row_y[key], "n": sum(key in r[3] for r in records)}
        for key, name in MISSED_REQUIREMENTS
    ]
    committees = []
    for committee, name in data["committees"].items():
        sizes = Counter(len(r[3]) for r in records if r[1] == committee)
        n = sizes.total()
        committees.append(
            {
                "id": committee,
                "name": name,
                "n": n,
                "sizes": [sizes[i] for i in range(5)],
                "multiple": n - sizes[0] - sizes[1],
            }
        )
    committees.sort(key=lambda c: (-c["multiple"] / c["n"], c["id"]))
    return {
        "total": len(records),
        "counts": counts,
        "multiple": sum(counts[2:]),
        "groups": groups,
        "totals": totals,
        "peak_total": max(t["n"] for t in totals),
        "width": x - gap,
        "base": base,
        "pitch": pitch,
        "committees": committees,
        "first_rows": sorted(records, key=lambda r: -len(r[3]))[:MISSED_ROWS],
    }


@bp.get("/reports/missed-requirements")
def missed_requirements() -> str:
    data = _missed_data()
    return render_template(
        "pages/reports/missed_requirements.html",
        data=data,
        s=_missed_summary(),
        requirements=MISSED_REQUIREMENTS,
        generated=date.fromisoformat(data["generated"]),
    )


MISSING_VOTES_DATA = Path(__file__).resolve().parent / "data" / "missing-votes-194.json"
MISSING_VOTES_COMPILED = date(2026, 12, 29)
MISSING_VOTES_CSV = f"missing-votes_{MISSING_VOTES_COMPILED.isoformat()}.csv"


class TitleSearch(NamedTuple):
    """A search offered to start from, and the name it goes by."""

    label: str
    query: str


MISSING_VOTES_SEARCHES = (
    TitleSearch("Local & special", '"sick leave" OR municipal OR "town of" OR "city of"'),
    *(
        TitleSearch(word, word)
        for word in (
            "tax",
            "property",
            "senior",
            "vehicle",
            "insurance",
            "child",
            "veteran",
            "MBTA",
            "housing",
            "health",
            "wage",
            "school",
            "communication",
            "transparency",
        )
    ),
)
"""Picked from the words most common in the titles. "Local & special" groups bills about one
city, town or employee with bills about municipalities in general."""


class MissingVote(BaseModel):
    """One bill a joint committee acted on with no vote record found, as in the CSV."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    bill: Annotated[str, StringConstraints(pattern=r"^[HS]\d+$")]
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    committee: Annotated[str, StringConstraints(pattern=r"^Joint Committee on ")]
    day: date = Field(alias="date")
    action: Annotated[str, StringConstraints(min_length=1)]
    text: Annotated[str, StringConstraints(min_length=1)]
    same_title: Annotated[str, StringConstraints(pattern=r"^([HS]\d+( [HS]\d+)*)?$")]
    searched: date
    link: HttpUrl

    @property
    def committee_short(self) -> str:
        """The committee's subject, e.g. "Judiciary"."""
        return self.committee.removeprefix("Joint Committee on ").removeprefix("the ")

    def matches(self, query: str) -> bool:
        """Whether the page's search box would find this bill.

        Every word or "quoted phrase" has to match, in any one of the parts separated by OR.
        """
        searched = f"{self.bill} {self.title}".lower()
        return any(
            all(t.strip('"') in searched for t in re.findall(r'"[^"]+"|\S+', part.lower()))
            for part in re.split(r"\s+OR\s+", query)
        )


@cache
def _missing_votes_data() -> dict[str, Any]:
    """Vote records found and not found by committee, and the records posted late.

    tools/missing_votes.py builds it, along with the CSV.
    """
    return cast(dict[str, Any], json.loads(MISSING_VOTES_DATA.read_text(encoding="utf-8")))


@cache
def _missing_votes_rows() -> tuple[MissingVote, ...]:
    with (DOCUMENTS_DIR / MISSING_VOTES_CSV).open(encoding="utf-8", newline="") as f:
        return tuple(MissingVote.model_validate(r) for r in csv.DictReader(f))


@bp.get("/reports/missing-votes")
def missing_votes() -> str:
    data = _missing_votes_data()
    rows = _missing_votes_rows()
    with pool().connection() as conn:
        tracked = bill_ids_with_pages(conn, data["session"])
    committees = sorted(data["committees"].values(), key=lambda c: (-c["missing"], c["name"]))
    words = [(s, sum(r.matches(s.query) for r in rows)) for s in MISSING_VOTES_SEARCHES]
    return render_template(
        "pages/reports/missing_votes.html",
        data=data,
        rows=rows,
        tracked=tracked,
        csv_name=MISSING_VOTES_CSV,
        compiled=MISSING_VOTES_COMPILED,
        total=sum(c["segments"] for c in committees),
        late=sum(c["late"] for c in committees),
        committees=committees,
        actions=Counter(r.action for r in rows).most_common(),
        words=sorted(words, key=lambda w: -w[1]),
        same_title=sum(bool(r.same_title) for r in rows),
        hr27_bills=len(_hr27_rows()),
        late_records=[
            r | {k: date.fromisoformat(r[k]) for k in ("acted", "day")}
            for r in data["late_records"]
        ],
    )


AFTER_COMMITTEE_DATA = Path(__file__).resolve().parent / "data" / "after-committee-194.json"
AFTER_COMMITTEE_COMPILED = date(2026, 12, 30)
AFTER_COMMITTEE_CSV = f"after-committee_{AFTER_COMMITTEE_COMPILED.isoformat()}.csv"
AFTER_COMMITTEE_RESULTS = (
    ("met_all", "Met all four rules"),
    ("no_misses", "Missed none (some didn't apply)"),
    ("missed", "Missed at least one"),
    ("none", "No joint committee result"),
)
"""How the joint committees did on a bill: the CSV's result, and its label."""


def _wednesday(year: int, month: int, nth: int) -> date:
    """The nth Wednesday of a month, or the last for -1."""
    days = [w[calendar.WEDNESDAY] for w in calendar.monthcalendar(year, month)]
    return date(year, month, [d for d in days if d][nth - 1 if nth > 0 else nth])


class RuleDate(NamedTuple):
    """A date the rules set for every bill, and the bills it's for: "H", "S", or "HS"."""

    day: date
    name: str
    bills: str
    rule: str
    text: str
    session_end: bool = False


AFTER_COMMITTEE_DATES = (
    RuleDate(
        _wednesday(2025, 11, 3),
        "third Wednesday in November",
        "HS",
        "Joint Rule 12A",
        "The last day for formal sessions in 2025, with some exceptions.",
        session_end=True,
    ),
    RuleDate(
        _wednesday(2025, 12, 1),
        "first Wednesday in December",
        "S",
        "Joint Rule 10",
        "Due date for Senate bills sent to a joint committee before October 1 (bills sent from then"
        " on had 60 days). Health Care Financing has its own dates.",
    ),
    RuleDate(
        _wednesday(2025, 12, 3),
        "third Wednesday in December",
        "H",
        "House Rule 27",
        "House bills heard before this day were due 60 days after the hearing, not counting"
        " extensions. Bills heard from then on had 60 days or until the March date if that was"
        " later.",
    ),
    RuleDate(
        _wednesday(2026, 1, -1),
        "last Wednesday in January",
        "S",
        "Joint Rule 10",
        "When Health Care Financing had to report the Senate bills it received by December 24.",
    ),
    RuleDate(
        _wednesday(2026, 3, 3),
        "third Wednesday in March",
        "H",
        "House Rule 27",
        "Last day to report any House bill heard before the December date, extended or not.",
    ),
    RuleDate(
        _wednesday(2026, 5, -1),
        "last Wednesday in May",
        "H",
        "House Rule 27",
        "For House bills that started in another joint committee and went to Health Care Financing"
        " after the March date.",
    ),
    RuleDate(
        date(2026, 7, 31),
        "last day of July",
        "HS",
        "Joint Rule 12A",
        "The same for 2026: formal sessions end, with some exceptions.",
        session_end=True,
    ),
)


class Week(NamedTuple):
    """The bills sent to Ways and Means in one week of the timeline."""

    first: date
    last: date
    n: int


class AfterCommittee(BaseModel):
    """One bill sent to Ways and Means before a chamber passed it, as in the CSV."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    bill: Annotated[str, StringConstraints(pattern=r"^[HS]\d+$")]
    ways_and_means: Literal["House", "Senate"]
    sent: date
    result: Literal["met_all", "no_misses", "missed", "none"]
    outcome: Literal["passed", "moved", "idle"]
    merged: bool

    @field_validator("merged", mode="before")
    @classmethod
    def _yes(cls, value: str) -> bool:
        return value == "yes"


@cache
def _after_committee_data() -> dict[str, Any]:
    """How often each rule was met, by group of joint committee referrals.

    tools/after_committee.py builds it, along with the CSV.
    """
    return cast(dict[str, Any], json.loads(AFTER_COMMITTEE_DATA.read_text(encoding="utf-8")))


@cache
def _after_committee_rows() -> tuple[AfterCommittee, ...]:
    with (DOCUMENTS_DIR / AFTER_COMMITTEE_CSV).open(encoding="utf-8", newline="") as f:
        return tuple(AfterCommittee.model_validate(r) for r in csv.DictReader(f))


def _after_committee_tally(label: str, rows: list[AfterCommittee]) -> dict[str, Any]:
    """Outcomes for a group of bills, and how long the ones with no action have waited."""
    waits = [(AFTER_COMMITTEE_COMPILED - r.sent).days for r in rows if r.outcome == "idle"]
    outcomes = Counter(r.outcome for r in rows)
    return {
        "label": label,
        "total": len(rows),
        "passed": outcomes["passed"],
        "moved": outcomes["moved"],
        "idle": outcomes["idle"],
        "over_year": sum(w > 365 for w in waits),
        "median": round(median(waits)) if waits else None,
    }


def _after_committee_weeks(rows: list[AfterCommittee]) -> dict[str, Any]:
    """Bills by the week they were sent, for a timeline of House bills and one of Senate bills.

    Weeks run Thursday to Wednesday, because the rules set nearly every deadline on a Wednesday: a
    report made on the day counts before the line and a late one after it. x is in weeks from the
    start of the timeline.
    """
    start = min(r.sent for r in rows)
    start -= timedelta((start.weekday() - calendar.THURSDAY) % 7)
    count = (max(r.sent for r in rows) - start).days // 7 + 1
    timelines = []
    peaks = []
    for prefix, label in (("H", "House bills"), ("S", "Senate bills")):
        sent = Counter((r.sent - start).days // 7 for r in rows if r.bill[0] == prefix)
        weeks = [
            Week(start + timedelta(7 * i), start + timedelta(7 * i + 6), sent[i])
            for i in range(count)
        ]
        peak = max(weeks, key=lambda w: w.n)
        peaks.append(peak.n)
        timelines.append(
            {
                "label": label,
                "total": sent.total(),
                "weeks": weeks,
                "peak": peak,
                "dates": [
                    {"x": ((d.day - start).days + 1) / 7, "date": d}
                    for d in AFTER_COMMITTEE_DATES
                    if prefix in d.bills
                ],
            }
        )
    days = (start + timedelta(i) for i in range(7 * count))
    return {
        "count": count,
        "peak": max(peaks),
        "timelines": timelines,
        "months": [{"x": (d - start).days / 7, "day": d} for d in days if d.day == 1],
    }


@cache
def _after_committee_summary() -> dict[str, Any]:
    """Every figure on the page that comes from the CSV."""
    rows = _after_committee_rows()
    return {
        "all": _after_committee_tally("All bills", list(rows)),
        "results": {
            key: _after_committee_tally(label, [r for r in rows if r.result == key])
            for key, label in AFTER_COMMITTEE_RESULTS
        },
        "chambers": [
            _after_committee_tally(
                f"{c} Ways and Means", [r for r in rows if r.ways_and_means == c]
            )
            for c in ("House", "Senate")
        ],
        "merged": _after_committee_tally(
            "Drafts that combined three or more bills", [r for r in rows if r.merged]
        ),
        "sent": _after_committee_weeks([r for r in rows if r.outcome == "idle"]),
        "first": min(r.sent for r in rows),
        "last": max(r.sent for r in rows),
    }


@bp.get("/reports/after-committee")
def after_committee() -> str:
    return render_template(
        "pages/reports/after_committee.html",
        data=_after_committee_data(),
        s=_after_committee_summary(),
        rules=(
            ("report_out_deadline", "Reported by the deadline"),
            ("hearing_notice", "Enough hearing notice"),
            ("summary_posted", "Summary posted"),
            ("votes_posted", "Votes posted"),
        ),
        dates=AFTER_COMMITTEE_DATES,
        csv_name=AFTER_COMMITTEE_CSV,
        compiled=AFTER_COMMITTEE_COMPILED,
    )


def report_pages() -> list[tuple[str, date]]:
    """Each page under /reports/, by endpoint, with the date its data was compiled."""
    return [
        ("pages.timeline", date.fromisoformat(_timeline_data()["generated"])),
        ("pages.hr27", HR27_COMPILED),
        ("pages.hearing_notice", date.fromisoformat(_notice_data()["generated"])),
        ("pages.notice_cutoff", date.fromisoformat(_cutoff_data()["generated"])),
        ("pages.conference", date.fromisoformat(_conference_data()["generated"])),
        ("pages.rules_demo", date.fromisoformat(_rules_demo_data()["generated"])),
        ("pages.vote_format", date.fromisoformat(_vote_format_data()["generated"])),
        ("pages.extensions", date.fromisoformat(_extensions_data()["generated"])),
        ("pages.committee_votes", date.fromisoformat(_committee_votes_data()["generated"])),
        ("pages.missed_requirements", date.fromisoformat(_missed_data()["generated"])),
        ("pages.missing_votes", MISSING_VOTES_COMPILED),
        ("pages.after_committee", AFTER_COMMITTEE_COMPILED),
    ]


class ContactForm(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = ""
    email: EmailStr
    message: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=10, max_length=5000)
    ]


_FIELD_TEXT = {
    "email": "Enter a valid email address.",
    "message": "Write a message of 10 to 5,000 characters.",
    "name": "Keep the name under 200 characters.",
}


def _settings() -> Settings:
    return cast(Settings, current_app.config["TRACKER_SETTINGS"])


def _over_limit(ip: str, limit: int) -> bool:
    """Record this submission and report whether the address exceeded the hourly limit."""
    with pool().connection() as conn:
        conn.execute(
            "DELETE FROM contact_submissions WHERE submitted_at < now() - interval '1 day'"
        )
        conn.execute("INSERT INTO contact_submissions (ip) VALUES (%s)", (ip,))
        row = conn.execute(
            "SELECT count(*) AS n FROM contact_submissions"
            " WHERE ip = %s AND submitted_at > now() - interval '1 hour'",
            (ip,),
        ).fetchone()
    return row is not None and row["n"] > limit


def _segment() -> SegmentRef | None:
    """The bill segment whose audit trail the form was opened from, if any."""
    segment_id = request.values.get("segment")
    if not segment_id:
        return None
    with pool().connection() as conn:
        return live_segment(conn, segment_id)


def _contact_email(
    settings: Settings, form: ContactForm, segment: SegmentRef | None
) -> EmailMessage:
    sender = form.name or form.email
    body = f"From: {form.name or '(no name)'} <{form.email}>\n\n{form.message}\n"
    subject = f"Tracker contact: {sender}"
    if segment is not None:
        subject = f"Tracker finding: {segment.bill_id} ({segment.committee_id}), {sender}"
        path = url_for("bills.bill", session=segment.session, bill_id=segment.bill_id)
        body += (
            f"\n{segment.bill_id} in the {segment.committee_name}\n"
            f"{site_url(path)}#seg-{segment.committee_id.lower()}\n"
            f"Shown as: {LABEL_TEXT[segment.label]}, data as of {moment(segment.as_of)}\n"
            f"Segment: {segment.tenure_id}\n"
        )
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = settings.mail_from
    message["To"] = settings.webmaster_email
    message["Reply-To"] = str(form.email)
    message.set_content(body)
    return message


@bp.route("/contact", methods=["GET", "POST"])
def contact() -> tuple[str, int] | str:
    settings = _settings()
    segment = _segment()
    page = partial(render_template, "pages/contact.html", segment=segment)
    if request.method == "GET":
        return page(available=settings.contact_configured, form={})
    csrf.protect()
    if not settings.contact_configured:
        return page(available=False, form=request.form), 503
    if request.form.get("website"):
        return render_template("pages/contact_sent.html")
    try:
        form = ContactForm.model_validate(request.form.to_dict())
    except ValidationError as exc:
        errors = sorted({_FIELD_TEXT[str(e["loc"][0])] for e in exc.errors() if e["loc"]})
        return page(available=True, errors=errors, form=request.form), 422
    if _over_limit(request.remote_addr or "0.0.0.0", settings.contact_limit_per_hour):
        return page(
            available=True,
            errors=["Too many messages from this network. Please try again in an hour."],
            form=request.form,
        ), 429
    try:
        send(settings, _contact_email(settings, form, segment))
    except MailNotConfigured:
        return page(available=False, form=request.form), 503
    except OSError:
        log.exception("contact form email failed")
        return page(
            available=True,
            errors=["The message could not be sent. Please try again later."],
            form=request.form,
        ), 502
    return render_template("pages/contact_sent.html")
