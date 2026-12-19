"""Build the data for /reports/extensions from the client's database.

Runs on your own machine, in any Python 3.12+ environment:

    uv run python tools/extensions.py ../beacon-hill-compliance-tracker-v2/data/beacon.db

It opens the database read-only and writes tracker/pages/data/extensions-194.json. It reads the
Tracker's own reporting-deadline results rather than working deadlines out again, so its figures
match the bill pages. Only the newest evaluation of each bill segment under the newest version of
the ruleset is used.

"records" has one row per House bill segment whose deadline the Tracker extended:

    [bill, committee, heard, base_due, extended_to, due, reported, outcome, disposition]

- heard: the hearing date that started the House Rule 27 clock.
- base_due: the deadline before any extension, from that hearing.
- extended_to: the date named by the extension the Tracker applied (the latest it recognized).
- due: the deadline the Tracker measured against: extended_to, or the cap where the rule caps it.
- reported: the date the committee reported the bill, or null.
- outcome: o (reported by the deadline), l (reported after it), n (no report, deadline passed)
  or p (no report, deadline still ahead).
- disposition: what the report was, from the bill history on that date: s (study), a
  (accompanied another bill), d (discharged), r (any other report), or null.

"left_out" counts extensions recorded on House bills that the rule does not recognize (heard on
or after December 17, 2025). "comparison" counts House bill segments heard before that date with
no extension, and how many met their original deadline. --generated sets the compile date, which
is also shown on the page and in the sitemap (default: today).
"""

import argparse
import json
import re
import sqlite3
import sys
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

SESSION = 194
RULESET = "s194"
OUT = Path(__file__).resolve().parent.parent / "tracker/pages/data/extensions-194.json"
REPORTS = {"REPORTED", "ACCOMPANIED", "STUDY_ORDER", "DISCHARGED"}
HEARD_BEFORE = "Heard before the third Wednesday in December"

# The newest evaluation of each House bill segment under the newest ruleset version.
# SQLite takes the bare columns from the row holding max().
EVALUATIONS = """
SELECT bill_id, committee_id, payload_json, max(as_of) FROM evaluations
WHERE session = :session AND ruleset_id = :ruleset AND bill_id LIKE 'H%' AND ruleset_version =
  (SELECT max(CAST(ruleset_version AS INTEGER)) FROM evaluations WHERE ruleset_id = :ruleset)
GROUP BY tenure_id
"""
HISTORIES = """
SELECT bill_id, payload_json, max(observed_at) FROM observations
WHERE kind = 'bill_history' AND session = :session AND bill_id LIKE 'H%' AND extractor_version =
  (SELECT max(extractor_version) FROM observations WHERE kind = 'bill_history')
GROUP BY bill_id
"""


def _role(derivation: list[dict[str, Any]], role: str) -> list[dict[str, Any]]:
    return [d for d in derivation if d["role"] == role]


def _disposition(rows: list[dict[str, Any]], day: str, detail: str) -> str:
    """What the committee's report on this day was, from the bill history."""
    text = " ".join(
        r["raw_text"].lower()
        for r in rows
        if r["action_date"] == day and r["action_type"] in REPORTS
    )
    if "study" in text:
        return "s"
    if "discharg" in text or detail.startswith("Discharged"):
        return "d"
    return "a" if "accompan" in text else "r"


def _outcome(result: dict[str, Any], today: date) -> str:
    if result["completed_on"]:
        return "o" if result["completed_on"] <= result["due"] else "l"
    return "p" if result["due"] >= today.isoformat() else "n"


def _build(db: sqlite3.Connection, today: date) -> dict[str, Any]:
    params = {"session": SESSION, "ruleset": RULESET}
    histories = {b: json.loads(p)["payload"]["rows"] for b, p, _ in db.execute(HISTORIES, params)}
    records: list[list[Any]] = []
    left_out: Counter[str] = Counter()
    comparison: Counter[str] = Counter()
    for bill, committee, text, _ in db.execute(EVALUATIONS, params):
        result = next(
            (
                r
                for r in json.loads(text)["results"]
                if r["requirement_id"] == "report_out_deadline"
            ),
            None,
        )
        if result is None:
            continue
        derivation = result["derivation"]
        extensions = _role(derivation, "extension")
        if _role(derivation, "extension_ignored") and not extensions:
            left_out["unrecognized"] += 1
            continue
        if not extensions:
            if any(
                d["description"].startswith(HEARD_BEFORE) for d in _role(derivation, "base_due")
            ):
                comparison["segments"] += 1
                comparison["met"] += result["status"] == "Met"
            continue
        heard = next(
            d["value"] for d in _role(derivation, "trigger") if d["description"] == "Heard"
        )
        base_due = _role(derivation, "base_due")[0]["value"]
        reported = result["completed_on"]
        records.append(
            [
                bill,
                committee,
                heard,
                base_due,
                extensions[-1]["value"],
                result["due"],
                reported,
                _outcome(result, today),
                _disposition(histories.get(bill, []), reported, result["detail"])
                if reported
                else None,
            ]
        )
    records.sort(key=lambda r: (int(r[0][1:]), r[1]))
    return {"records": records, "left_out": dict(left_out), "comparison": dict(comparison)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("db", type=Path, help="the client's beacon.db")
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--generated", type=date.fromisoformat, default=date.today())
    args = parser.parse_args()

    db = sqlite3.connect(f"file:{args.db.resolve()}?mode=ro", uri=True)
    built = _build(db, args.generated)
    records = built["records"]
    if not records:
        sys.exit(f"No extended House bill segments in {args.db}")
    rows = db.execute("SELECT payload_json FROM committees WHERE session = ?", (SESSION,))
    names = {c["committee_id"]: c["name"] for c in (json.loads(p) for (p,) in rows)}
    rows = db.execute("SELECT bill_id, payload_json FROM bills WHERE session = ?", (SESSION,))
    wanted = {r[0] for r in records}
    titles = {b: json.loads(p)["title"] for b, p in rows if b in wanted}
    data = {
        "session": SESSION,
        "generated": args.generated.isoformat(),
        "committees": {c: names[c] for c in sorted({r[1] for r in records})},
        "titles": {b: re.sub(r"\s+", " ", titles.get(b) or "").strip() for b in sorted(wanted)},
        **built,
    }
    args.out.write_text(
        json.dumps(data, separators=(",", ":"), ensure_ascii=False), encoding="utf-8"
    )
    print(f"Wrote {args.out}: {len(records)} records; left out {built['left_out']}")
    print("  outcomes", dict(Counter(r[7] for r in records)))
    print("  dispositions", dict(Counter((r[7], r[8]) for r in records)))
    print("  comparison", built["comparison"])


if __name__ == "__main__":
    main()
