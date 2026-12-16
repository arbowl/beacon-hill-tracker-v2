"""Build the dataset for /reports/hr27 from the client's database.

Runs on your own machine, with the standard library only:

    python tools/hr27.py ../beacon-hill-compliance-tracker-v2/data/beacon.db

It opens the database read-only and writes tracker/static/documents/hr27-list_<date>.csv, one
row per "Accompanied a study order, see H... (under House Rule 27)" action in a bill's latest
history:

- committee: the committee that reported the study order under House Rule 27, from the order's
  own history. A bill's referrals are not used: one a committee wrote itself has none.
- count: how many such actions the bill has.

--generated sets the compile date in the file name (default: today). After a run, set
HR27_COMPILED in tracker/pages/routes.py to the same date and update the "What changed" note
in tracker/templates/pages/reports/hr27.html.
"""

import argparse
import csv
import json
import re
import sqlite3
import sys
from collections import Counter
from datetime import date
from pathlib import Path

SESSION = 194
OUT_DIR = Path(__file__).resolve().parent.parent / "tracker/static/documents"
COLUMNS = ["bill", "title", "committee", "date", "count", "text", "link"]
ACCOMPANIED = re.compile(r"accompanied a study order, see (H\d+).*house rule 27\)", re.I)
REPORTED = re.compile(r"reported from the committee on .*house rule 27\)", re.I)

# The newest observation of each bill, by the newest version of the extractor.
# SQLite takes the bare columns from the row holding max().
HISTORIES = """
SELECT bill_id, payload_json, max(observed_at) FROM observations
WHERE kind = 'bill_history' AND session = ? AND extractor_version =
  (SELECT max(extractor_version) FROM observations WHERE kind = 'bill_history')
GROUP BY bill_id
"""

Action = tuple[str, str, str | None]  # date, text, committee


def _actions(payload: dict) -> list[Action]:
    """One action per table row: a row with two action types is stored twice."""
    rows: dict[int, Action] = {}
    for r in payload["rows"]:
        _, _, committee = rows.get(r["row_index"], (None, None, None))
        rows[r["row_index"]] = (
            r["action_date"],
            r["raw_text"],
            committee or r["committee_id"],
        )
    return list(rows.values())


def _reporting_committee(order: str, actions: list[Action]) -> str:
    found = {c for _, text, c in actions if c and REPORTED.match(text)}
    if len(found) != 1:
        sys.exit(f"{order}: expected one committee reporting it, found {sorted(found)}")
    return found.pop()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("db", type=Path, help="the client's beacon.db")
    parser.add_argument("--generated", type=date.fromisoformat, default=date.today())
    args = parser.parse_args()

    db = sqlite3.connect(f"file:{args.db.resolve()}?mode=ro", uri=True)
    names = {
        c["committee_id"]: c["name"]
        for (p,) in db.execute("SELECT payload_json FROM committees WHERE session = ?", (SESSION,))
        for c in [json.loads(p)]
    }
    titles, histories = {}, {}
    for bill, text, _ in db.execute(HISTORIES, (SESSION,)):
        payload = json.loads(text)["payload"]
        titles[bill], histories[bill] = payload["title"], _actions(payload)

    rows = []
    for bill in sorted(histories, key=lambda b: (b[0], int(re.sub(r"\D", "", b)))):
        hits = [(d, t, m[1]) for d, t, _ in histories[bill] if (m := ACCOMPANIED.match(t))]
        for day, text, order in hits:
            committee = names[_reporting_committee(order, histories.get(order, []))]
            link = f"https://malegislature.gov/Bills/{SESSION}/{bill}"
            rows.append([bill, titles[bill], committee, day, len(hits), text, link])
    if not rows:
        sys.exit(f"No House Rule 27 study orders in {args.db}")

    out = OUT_DIR / f"hr27-list_{args.generated.isoformat()}.csv"
    with out.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(COLUMNS)
        writer.writerows(rows)
    print(f"Wrote {out}: {len(rows)} rows, {len({r[0] for r in rows})} bills")
    for committee, n in Counter(r[2] for r in rows).most_common():
        print(f"  {n:4} {committee}")


if __name__ == "__main__":
    main()
