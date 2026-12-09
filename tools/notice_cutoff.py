"""Build the data for /reports/notice-before-after from the client's evaluations.

Runs on your own machine with only the standard library, against the client's database:

    python tools/notice_cutoff.py ../beacon-hill-compliance-tracker-v2/data/beacon.db

It reads the newest s194 evaluation of each referral (opened read-only) and writes
tracker/pages/data/notice-cutoff-194.json:

- notices: every joint committee hearing announcement the checker judged, one row per
  committee, announcement date and hearing date, with the bills it set. Announcements before
  the joint rules took effect are exempt; the checker still records their days of notice in
  the derivation, and they are measured here against the same 10 days for comparison.
- reports: report-out deadlines whose deadline runs from the hearing date (House bills under
  House Rule 27), summarized by whether the bill was heard before or after the cutoff.

Pass --check with the hearing-notice-by-weekday data to confirm both datasets agree on every
announcement after the cutoff. --generated sets the compile date shown on the page and in
the sitemap (default: today).
"""

import argparse
import json
import re
import sqlite3
import statistics
import sys
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

SESSION = 194
RULESET = "s194"
CUTOFF = date(2025, 6, 26)
"""When the joint rules took effect (RULES_EFFECTIVE in the client's s194 notice rules)."""
REQUIRED = 10
OUT = Path(__file__).resolve().parent.parent / "tracker/pages/data/notice-cutoff-194.json"

NOTICE = re.compile(
    r"^(Hearing notice|New hearing date) posted (\d{4}-\d\d-\d\d) for the (\d{4}-\d\d-\d\d) "
    r"hearing: (-?\d+) days' notice, (\d+) days required"
)
DAYS_LATE = re.compile(r"(\d+) days after")

LATEST = """
SELECT e.payload_json FROM evaluations e
JOIN (SELECT tenure_id, max(as_of) AS m FROM evaluations
      WHERE ruleset_id = ? AND session = ? GROUP BY tenure_id) x
  ON e.tenure_id = x.tenure_id AND e.as_of = x.m
WHERE e.ruleset_id = ?
"""


def _evaluations(db: sqlite3.Connection) -> list[dict[str, Any]]:
    """The newest evaluation of each referral under the ruleset."""
    rows = db.execute(LATEST, (RULESET, SESSION, RULESET))
    return [json.loads(payload) for (payload,) in rows]


def _committees(db: sqlite3.Connection) -> dict[str, dict[str, str]]:
    rows = db.execute("SELECT payload_json FROM committees WHERE session = ?", (SESSION,))
    found = (json.loads(payload) for (payload,) in rows)
    return {c["committee_id"]: {"name": c["name"], "chamber": c["chamber"]} for c in found}


def _bill_key(bill: str) -> tuple[str, int]:
    return bill[0], int(bill[1:])


def _extended(result: dict[str, Any]) -> bool:
    return any(
        "xtension" in step["description"] or "Extended" in step["description"]
        for step in result["derivation"]
    )


def _notices(evaluations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each judged announcement, from every notice in the derivation (a bill heard twice
    has two)."""
    notices: dict[tuple[str, str, str], dict[str, Any]] = {}
    for e in evaluations:
        committee = e["committee_id"]
        if not committee.startswith("J"):
            continue
        for result in e["results"]:
            if result["requirement_id"] != "hearing_notice":
                continue
            for step in result["derivation"]:
                match = NOTICE.search(step["description"]) if step["role"] == "trigger" else None
                if match is None:
                    continue
                label, posted, heard, days, required = match.groups()
                if int(required) != REQUIRED:
                    sys.exit(f"{committee} {heard}: {required} days required, not {REQUIRED}")
                notice = notices.setdefault(
                    (committee, posted, heard),
                    {
                        "c": committee,
                        "heard": heard,
                        "posted": posted,
                        "days": int(days),
                        "met": int(days) >= REQUIRED,
                        "exempt": date.fromisoformat(posted) < CUTOFF,
                        "kind": "new date" if label.startswith("New") else "set",
                        "bills": [],
                    },
                )
                notice["bills"].append(e["bill"]["bill_id"])
    ordered = sorted(notices.values(), key=lambda n: (n["posted"], n["heard"], n["c"]))
    for notice in ordered:
        notice["bills"].sort(key=_bill_key)
    return ordered


def _deadlines(evaluations: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Joint committee report-out deadlines that run from a hearing, split by hearing date."""
    split: dict[str, list[dict[str, Any]]] = {"before": [], "after": []}
    for e in evaluations:
        if not e["committee_id"].startswith("J"):
            continue
        for result in e["results"]:
            if result["requirement_id"] != "report_out_deadline":
                continue
            heard = next(
                (
                    step["value"]
                    for step in result["derivation"]
                    if step["role"] == "trigger"
                    and step["description"] == "Heard"
                    and step["value"]
                ),
                None,
            )
            if heard is None:
                continue
            late = DAYS_LATE.search(result["detail"] or "")
            period = "before" if date.fromisoformat(heard) < CUTOFF else "after"
            split[period].append(
                {
                    "c": e["committee_id"],
                    "heard": heard,
                    "status": result["status"],
                    "due": result["due"],
                    "late": int(late.group(1)) if late else None,
                    "done": result["completed_on"],
                    "extended": _extended(result),
                }
            )
    return split


def _summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    late = [r["late"] for r in rows if r["late"] is not None]
    dues = sorted(r["due"] for r in rows if r["due"])

    def at(share: float) -> str:
        return dues[int(share * (len(dues) - 1))]

    return {
        "bills": len(rows),
        "met": sum(r["status"] == "Met" for r in rows),
        "unmet": sum(r["status"] == "Unmet" for r in rows),
        "open": sum(r["status"] == "Provisional" for r in rows),
        "hearings": len({(r["c"], r["heard"]) for r in rows}),
        "reported": sum(r["done"] is not None for r in rows),
        "report_dates": len({(r["c"], r["done"]) for r in rows if r["done"]}),
        "extended": sum(r["extended"] for r in rows),
        "committees": len({r["c"] for r in rows}),
        "late_reported": len(late),
        "median_late": statistics.median(late),
        "first_heard": min(r["heard"] for r in rows),
        "last_heard": max(r["heard"] for r in rows),
        "due_p10": at(0.1),
        "due_median": at(0.5),
        "due_p90": at(0.9),
    }


def _check(notices: list[dict[str, Any]], weekday: Path) -> bool:
    """Whether the weekday report holds the same joint announcements after the cutoff."""
    other = json.loads(weekday.read_text(encoding="utf-8"))["notices"]

    def keyed(rows: list[dict[str, Any]]) -> dict[tuple[str, str, str], Any]:
        return {
            (n["c"], n["posted"], n["heard"]): (n["met"], n["days"], sorted(n["bills"]))
            for n in rows
            if n["c"].startswith("J") and not n.get("exempt", False)
        }

    ours, theirs = keyed(notices), keyed(other)
    for key in sorted(set(ours) ^ set(theirs)):
        print(f"  only in {'this' if key in ours else 'the weekday'} data: {key}")
    for key in sorted(k for k in set(ours) & set(theirs) if ours[k] != theirs[k]):
        print(f"  differs: {key}")
    return ours == theirs


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("db", type=Path, help="the client's beacon.db")
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--generated", type=date.fromisoformat, default=date.today())
    parser.add_argument("--check", type=Path, help="notice-weekday-194.json to compare against")
    args = parser.parse_args()

    db = sqlite3.connect(f"file:{args.db.resolve()}?mode=ro", uri=True)
    evaluations = _evaluations(db)
    if not evaluations:
        sys.exit(f"No {RULESET} evaluations in {args.db}")
    names = _committees(db)
    notices = _notices(evaluations)
    deadlines = _deadlines(evaluations)
    data = {
        "session": SESSION,
        "ruleset": f"{RULESET} {evaluations[0]['ruleset_version']}",
        "generated": args.generated.isoformat(),
        "cutoff": CUTOFF.isoformat(),
        "required": REQUIRED,
        "committees": {c: names[c] for c in sorted({n["c"] for n in notices})},
        "notices": notices,
        "reports": {period: _summary(rows) for period, rows in deadlines.items()},
    }
    args.out.write_text(
        json.dumps(data, separators=(",", ":"), ensure_ascii=False), encoding="utf-8"
    )

    tally = Counter((n["exempt"], n["met"]) for n in notices)
    print(f"Wrote {args.out}: {len(notices)} announcements")
    for exempt, period in ((True, "before"), (False, "after")):
        met, short = tally[exempt, True], tally[exempt, False]
        print(f"  {period:6}  {met} of {met + short} gave {REQUIRED} days' notice")
    for period, summary in data["reports"].items():
        print(f"  report deadlines, heard {period}: {summary['met']} of {summary['bills']} met")
    if args.check and not _check(notices, args.check):
        sys.exit("The weekday data disagrees on announcements after the cutoff")


if __name__ == "__main__":
    main()
