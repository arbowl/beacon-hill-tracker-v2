"""Build the data for /reports/missing-votes from the client's exports and database.

Runs on your own machine. It needs the client's code, which works out which action in a bill's
history was the committee's report, so run it in the client's environment:

    cd ../beacon-hill-compliance-tracker-v2
    uv run python ../beacon-hill-tracker-v2/tools/missing_votes.py \\
        data/reports/194/s194/2026-12-28 data/beacon.db

The exports are one day's <committee>.json files, and the database is opened read-only. It writes
two files, both about joint committee bill segments with a "votes posted" result that isn't exempt:

- tracker/static/documents/missing-votes_<date>.csv: one row per segment where no vote record was
  found. "date" and "text" are the committee's action as the bill's history words it, "action"
  groups those texts, "same_title" lists bills from the other chamber with the same title whose
  vote in the same committee was found, and "searched" is the day of the last search.
- tracker/pages/data/missing-votes-194.json: segments per committee by whether a vote record was
  found, and the records that were posted late. "study_after_deadline" counts the CSV's study
  orders reported after the deadline the Tracker calculated.

Titles of sick leave bank bills name a state employee; the name is replaced with "[name omitted]".
After a run, set MISSING_VOTES_COMPILED in tracker/pages/routes.py to --generated's date (default:
today).
"""

import argparse
import csv
import json
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import Any, NamedTuple
from urllib.parse import unquote

try:
    from beacon.domain.ids import BillKey
    from beacon.domain.observations import Observation
    from beacon.evaluator.facts import Report, project
except ImportError:
    sys.exit("Run this in the client's environment; see the top of this file.")

SESSION = 194
ROOT = Path(__file__).resolve().parent.parent
JSON_OUT = ROOT / "tracker/pages/data/missing-votes-194.json"
CSV_DIR = ROOT / "tracker/static/documents"
COLUMNS = [
    "bill",
    "title",
    "committee",
    "date",
    "action",
    "text",
    "same_title",
    "searched",
    "link",
]
# First match wins. Joint Rule 10A words a favorable report as "ought to pass".
ACTIONS = (
    ("Reported favorably", re.compile(r"reported favorably|ought to pass", re.I)),
    ("Accompanied a study order", re.compile(r"accompanied a study order", re.I)),
    ("Accompanied a new draft", re.compile(r"accompanied a new draft", re.I)),
    ("Accompanied another bill", re.compile(r"accompanied (?:by )?[HS]\d", re.I)),
    ("Placed on file", re.compile(r"placed on file", re.I)),
)
NOT_FOUND = re.compile(r"^No vote record found as of (\d{4}-\d\d-\d\d)$")
# "posted" and "created" give the record's own date. "absent" gives the last day a search didn't
# find a record that was found later.
POSTED_LATE = re.compile(
    r"^The vote record was (posted|created|absent) on (\d{4}-\d\d-\d\d), more than 3 days"
)
BILL_TAB = re.compile(r"/Bills/\d+/([HS]\d+)/\w+$")
SICK_LEAVE = re.compile(r"(sick leave bank for )[^,]+", re.I)

NEWEST = """
SELECT payload_json FROM observations
WHERE session = ? AND bill_id = ? AND kind = ? AND extractor_id = ?
ORDER BY extractor_version DESC, observed_at DESC LIMIT 1
"""


class Segment(NamedTuple):
    bill: str
    title: str
    committee: str
    tenure_id: str
    detail: str
    acted: date
    report_late: bool
    unmet: bool


def _bill_order(bill: str) -> tuple[str, int]:
    return bill[0], int(bill[1:])


def _segments(folder: Path) -> tuple[list[Segment], dict[str, str]]:
    segments, names = [], {}
    for path in sorted(folder.glob("J*.json")):
        export = json.loads(path.read_text(encoding="utf-8"))
        if export["session"] != SESSION:
            sys.exit(f"{path} is for session {export['session']}")
        for bill in export["bills"]:
            for tenure in bill["tenures"]:
                results = {r["requirement_id"]: r for r in tenure["requirements"]}
                votes = results.get("votes_posted")
                if votes is None or "exempt" in votes["detail"]:
                    continue
                acted = votes["derivation"][0]["value"]
                deadline = results.get("report_out_deadline", {}).get("due")
                segments.append(
                    Segment(
                        bill["bill_id"],
                        bill["title"] or "",
                        export["committee_id"],
                        tenure["tenure_id"],
                        votes["detail"],
                        date.fromisoformat(acted),
                        deadline is not None and acted > deadline,
                        votes["status"] == "Unmet",
                    )
                )
                names[export["committee_id"]] = export["committee_name"]
    return segments, dict(sorted(names.items()))


def _newest(db: sqlite3.Connection, bill: str, kind: str, extractor: str) -> str:
    row = db.execute(NEWEST, (SESSION, bill, kind, extractor)).fetchone()
    if row is None:
        sys.exit(f"{bill}: no {extractor} observation")
    return row[0]


def _report(db: sqlite3.Connection, segment: Segment) -> Report:
    text = _newest(db, segment.bill, "bill_history", "bill_history")
    facts = project(
        BillKey(session=SESSION, bill_id=segment.bill), [Observation.model_validate_json(text)]
    )
    report = next((t.report for t in facts.tenures if t.tenure_id == segment.tenure_id), None)
    if report is None or report.reported_on != segment.acted:
        sys.exit(f"{segment.tenure_id}: the history no longer matches the export; evaluate again")
    return report


def _action(text: str) -> str:
    found = next((name for name, pattern in ACTIONS if pattern.search(text)), None)
    if found is None:
        sys.exit(f"No action group for {text!r}; add one to ACTIONS")
    return found


def _title_key(title: str) -> str:
    return re.sub(r"\W+", " ", title.lower()).strip()


def _rows(
    db: sqlite3.Connection, segments: list[Segment], names: dict[str, str]
) -> list[dict[str, str]]:
    found = defaultdict(set)
    for s in segments:
        if not NOT_FOUND.match(s.detail):
            found[_title_key(s.title), s.committee].add(s.bill)
    rows = []
    for s in sorted(segments, key=lambda s: (_bill_order(s.bill), s.committee, s.acted)):
        if (searched := NOT_FOUND.match(s.detail)) is None:
            continue
        text = _report(db, s).raw_text
        twins = (b for b in found[_title_key(s.title), s.committee] if b[0] != s.bill[0])
        rows.append(
            {
                "bill": s.bill,
                "title": SICK_LEAVE.sub(r"\1[name omitted]", s.title),
                "committee": names[s.committee],
                "date": s.acted.isoformat(),
                "action": _action(text),
                "text": text,
                "same_title": " ".join(sorted(twins, key=_bill_order)),
                "searched": searched[1],
                "link": f"https://malegislature.gov/Bills/{SESSION}/{s.bill}",
            }
        )
    return rows


def _record_name(url: str) -> str:
    """The file's name, or the bill whose page has the vote."""
    if tab := BILL_TAB.search(url):
        return f"{tab[1]}, Committee tab"
    return unquote(url.rsplit("/", 1)[1])


def _late_records(db: sqlite3.Connection, late: list[Segment]) -> list[dict[str, Any]]:
    """Each vote record that was posted late, what dates it, and the bills it covers."""
    records: dict[str, dict[str, Any]] = {}
    for s in late:
        text = _newest(db, s.bill, "document", f"document:votes:{s.committee}")
        url = json.loads(text)["payload"]["url"]
        dated = POSTED_LATE.match(s.detail)
        assert dated is not None
        acted = s.acted.isoformat()
        record = records.setdefault(
            url,
            {
                "url": url,
                "name": _record_name(url),
                "committee": s.committee,
                "acted": acted,
                "basis": dated[1],
                "day": dated[2],
                "bills": [],
            },
        )
        # The latest action, so the gap shown is never longer than any bill's.
        record["acted"] = max(record["acted"], acted)
        record["bills"].append(s.bill)
    for record in records.values():
        record["bills"].sort(key=_bill_order)
    return sorted(records.values(), key=lambda r: (-len(r["bills"]), r["day"], r["name"]))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", type=Path, help="one day's folder of the client's exports")
    parser.add_argument("db", type=Path, help="the client's beacon.db")
    parser.add_argument("--generated", type=date.fromisoformat, default=date.today())
    args = parser.parse_args()

    segments, names = _segments(args.folder)
    if not segments:
        sys.exit(f"No joint committee reports in {args.folder}")
    pending = [s for s in segments if s.detail.startswith("No ") and not NOT_FOUND.match(s.detail)]
    if pending:
        sys.exit(f"{len(pending)} segments aren't settled yet, e.g. {pending[0].tenure_id}")
    late = [s for s in segments if POSTED_LATE.match(s.detail)]
    missing = [s for s in segments if NOT_FOUND.match(s.detail)]
    unmet = sum(s.unmet for s in segments)
    if unmet != len(late) + len(missing):
        sys.exit(f"{unmet} segments are Unmet, but {len(late) + len(missing)} were recognized")
    db = sqlite3.connect(f"file:{args.db.resolve()}?mode=ro", uri=True)
    rows = _rows(db, segments, names)
    studies = {(r["bill"], r["date"]) for r in rows if r["action"] == "Accompanied a study order"}
    totals = Counter(s.committee for s in segments)
    lates, gaps = Counter(s.committee for s in late), Counter(s.committee for s in missing)
    data = {
        "session": SESSION,
        "generated": args.generated.isoformat(),
        "committees": {
            c: {
                "name": name,
                "segments": totals[c],
                "late": lates[c],
                "missing": gaps[c],
            }
            for c, name in names.items()
        },
        "study_after_deadline": sum(
            s.report_late and (s.bill, s.acted.isoformat()) in studies for s in missing
        ),
        "late_records": _late_records(db, late),
    }
    JSON_OUT.write_text(
        json.dumps(data, separators=(",", ":"), ensure_ascii=False), encoding="utf-8"
    )
    out = CSV_DIR / f"missing-votes_{args.generated.isoformat()}.csv"
    with out.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print(f"Wrote {out}: {len(rows)} of {len(segments)} segments, {len(late)} more posted late")
    print("  by action", Counter(r["action"] for r in rows).most_common())
    print("  same title, vote found:", sum(bool(r["same_title"]) for r in rows))
    print("  study orders after the deadline:", data["study_after_deadline"])


if __name__ == "__main__":
    main()
