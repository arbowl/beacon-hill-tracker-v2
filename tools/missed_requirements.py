"""Build the data for /reports/missed-requirements from the client's exported reports.

Runs on your own machine, in any Python 3.12+ environment, on one day's folder of exports:

    uv run python tools/missed_requirements.py \\
        ../beacon-hill-compliance-tracker-v2/data/reports/194/s194/2026-12-21

It only reads the folder's <committee>.json files and writes
tracker/pages/data/missed-requirements-194.json. "records" has one row per bill segment that all
four requirements applied to:

    [bill, committee, referred, missed, days_late, notice_days]

- missed: the requirements judged Unmet, as letters in the order r (reported by the deadline),
  h (hearing notice), v (votes posted), s (summary posted); empty when none was.
- days_late: days from the deadline to the report when r is missed, or null if never reported.
- notice_days: days of notice given when h is missed, or null if no announcement was found.

A requirement applied when it was judged and not exempt (hearings announced or held, and votes
taken, before the rules took effect are exempt). "left_out" counts the other joint committee
segments, and "pending" the records with a requirement still Provisional. --generated sets the
compile date, which is also shown on the page and in the sitemap (default: today).
"""

import argparse
import json
import re
import sys
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

SESSION = 194
OUT = Path(__file__).resolve().parent.parent / "tracker/pages/data/missed-requirements-194.json"
LETTERS = {
    "report_out_deadline": "r",
    "hearing_notice": "h",
    "votes_posted": "v",
    "summary_posted": "s",
}
NOTICE = re.compile(r"hearing: (-?\d+) days' notice")


def _days_late(result: dict[str, Any]) -> int | None:
    if result["completed_on"] is None:
        return None
    return (date.fromisoformat(result["completed_on"]) - date.fromisoformat(result["due"])).days


def _notice_days(result: dict[str, Any]) -> int | None:
    match = NOTICE.search(result["detail"])
    return int(match[1]) if match else None


def _build(folder: Path) -> dict[str, Any]:
    names: dict[str, str] = {}
    records: list[list[Any]] = []
    left_out = pending = 0
    as_of = set()
    for path in sorted(folder.glob("J*.json")):
        report = json.loads(path.read_text(encoding="utf-8"))
        if report["session"] != SESSION:
            sys.exit(f"{path} is for session {report['session']}")
        for bill in report["bills"]:
            for tenure in bill["tenures"]:
                results = {
                    LETTERS[r["requirement_id"]]: r
                    for r in tenure["requirements"]
                    if r["requirement_id"] in LETTERS and "exempt" not in r["detail"]
                }
                if len(results) < len(LETTERS):
                    left_out += 1
                    continue
                missed = "".join(k for k in LETTERS.values() if results[k]["status"] == "Unmet")
                pending += any(r["status"] == "Provisional" for r in results.values())
                records.append(
                    [
                        bill["bill_id"],
                        report["committee_id"],
                        tenure["tenure_id"].rsplit(":", 1)[1],
                        missed,
                        _days_late(results["r"]) if "r" in missed else None,
                        _notice_days(results["h"]) if "h" in missed else None,
                    ]
                )
                names[report["committee_id"]] = report["committee_name"]
        as_of.add(report["as_of"][:10])
    if not records:
        sys.exit(f"No joint committee reports in {folder}")
    return {
        "session": SESSION,
        "as_of": max(as_of),
        "committees": dict(sorted(names.items())),
        "left_out": left_out,
        "pending": pending,
        "records": sorted(records, key=lambda r: (r[0][0], int(r[0][1:]), r[1], r[2])),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", type=Path, help="one day's folder of the client's exports")
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--generated", type=date.fromisoformat, default=date.today())
    args = parser.parse_args()

    data = {"generated": args.generated.isoformat()} | _build(args.folder)
    args.out.write_text(
        json.dumps(data, separators=(",", ":"), ensure_ascii=False), encoding="utf-8"
    )
    records = data["records"]
    print(f"Wrote {args.out}: {len(records)} segments; left out {data['left_out']}")
    print("  by count missed", sorted(Counter(len(r[3]) for r in records).items()))
    print("  by combination", Counter(r[3] for r in records).most_common())


if __name__ == "__main__":
    main()
