"""Build the data for /reports/vote-format from the client's database.

Runs on your own machine. Unlike the other tools it needs the client's code, which works out
which committee held a bill and when it was heard, so run it in the client's environment:

    cd ../beacon-hill-compliance-tracker-v2
    uv run python ../beacon-hill-tracker-v2/tools/vote_format.py data/beacon.db

It opens the database read-only and writes tracker/pages/data/vote-format-194.json. "records"
has one row per bill and joint committee that heard it:

    [bill, committee, heard, format, dated, places]

- heard: the first hearing before that committee, from the bill history, else from a hearing
  docket listing the bill.
- format: h (tallies and names on a Committee Vote tab, the bill's own or that of the draft or
  order it accompanied), d (a document only), b (both) or n (no vote record found).
- dated: the vote date on the tab; else the date the site lists the document as posted, or the
  file's creation date; null when there is neither.
- places: where documents were found: c (committee's Documents tab), m (attached to a hearing
  or meeting) or r (linked from the bill's page).

Bills with no hearing before a joint committee by the compile date, and referrals never searched
for votes, are left out and counted under "left_out". --generated sets the compile date, which is
also shown on the page and in the sitemap (default: today).
"""

import argparse
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import Any

try:
    from beacon.domain.ids import BillKey
    from beacon.domain.observations import Observation
    from beacon.evaluator.facts import project
except ImportError:
    sys.exit("Run this in the client's environment; see the top of this file.")

SESSION = 194
OUT = Path(__file__).resolve().parent.parent / "tracker/pages/data/vote-format-194.json"
ON_PAGE = {"bill_tabs", "accompanying_vote_tab"}
PLACES = {"committee_documents_tab": "c", "hearing_documents": "m", "report_vote_pdfs": "r"}

# The newest observation of each subject, by the newest version of its extractor.
# SQLite takes the bare columns from the row holding max().
HISTORIES = """
SELECT bill_id, payload_json, max(observed_at) FROM observations
WHERE kind = 'bill_history' AND session = :session AND extractor_version =
  (SELECT max(extractor_version) FROM observations WHERE kind = 'bill_history')
GROUP BY bill_id
"""
DOCUMENTS = """
SELECT bill_id, committee_id, payload_json, max(observed_at) FROM observations
WHERE kind = :kind AND session = :session AND extractor_id LIKE :kind || ':votes:J%'
  AND extractor_version = (SELECT max(extractor_version) FROM observations WHERE kind = :kind)
GROUP BY bill_id, committee_id
"""
HEARINGS = """
SELECT committee_id, payload_json, max(observed_at) FROM observations
WHERE kind = 'hearing' AND session = :session AND committee_id LIKE 'J%'
GROUP BY committee_id, json_extract(payload_json, '$.payload.hearing_id')
"""
LISTS = """
SELECT payload_json, max(observed_at) FROM observations
WHERE kind = 'committee_documents' AND session = :session GROUP BY committee_id
"""


def _payload(text: str) -> dict[str, Any]:
    return json.loads(text)["payload"]


def _by_referral(db: sqlite3.Connection, kind: str) -> dict[tuple[str, str], dict[str, Any]]:
    rows = db.execute(DOCUMENTS, {"kind": kind, "session": SESSION})
    return {(bill, committee): _payload(p) for bill, committee, p, _ in rows}


def _dockets_and_file_dates(
    db: sqlite3.Connection,
) -> tuple[dict[tuple[str, str], set[date]], dict[str, str]]:
    """Hearing dates by bill and committee, and the best date known for each document."""
    dockets: dict[tuple[str, str], set[date]] = defaultdict(set)
    dates: dict[str, str] = {}
    for text, _ in db.execute(LISTS, {"session": SESSION}):
        for doc in _payload(text)["documents"]:
            if found := doc["posted_on"] or (doc["created_at"] or "")[:10]:
                dates[doc["url"]] = found
    for committee, text, _ in db.execute(HEARINGS, {"session": SESSION}):
        hearing = _payload(text)
        for doc in hearing["documents"]:
            if doc["created_at"]:
                dates.setdefault(doc["url"], doc["created_at"][:10])
        if hearing["hearing_date"]:
            for bill in hearing["docket"]:
                dockets[bill, committee].add(date.fromisoformat(hearing["hearing_date"]))
    return dockets, dates


def _format(candidates: list[dict[str, Any]]) -> str:
    on_page = any(c["finder_id"] in ON_PAGE for c in candidates)
    document = any(c["finder_id"] in PLACES for c in candidates)
    if on_page and document:
        return "b"
    return "h" if on_page else "d" if document else "n"


def _dated(
    candidates: list[dict[str, Any]], document: dict[str, Any], dates: dict[str, str]
) -> str | None:
    if document.get("vote_date"):
        return document["vote_date"]
    known = [dates[c["url"]] for c in candidates if c["url"] in dates]
    return min(known) if known else (document.get("public_from") or "")[:10] or None


def _records(db: sqlite3.Connection, today: date) -> tuple[list[list[Any]], Counter[str]]:
    searches = _by_referral(db, "document_search")
    documents = _by_referral(db, "document")
    dockets, dates = _dockets_and_file_dates(db)
    heard: dict[tuple[str, str], date] = {}
    unheard: set[tuple[str, str]] = set()
    for bill, text, _ in db.execute(HISTORIES, {"session": SESSION}):
        facts = project(
            BillKey(session=SESSION, bill_id=bill), [Observation.model_validate_json(text)]
        )
        for tenure in facts.tenures:
            key = bill, tenure.committee_id
            if not tenure.committee_id.startswith("J"):
                continue
            listed = (d for d in dockets[key] if d >= tenure.referred_on)
            first = min(tenure.hearing_dates(), default=None) or min(listed, default=None)
            if first is None or first > today:  # none, or only scheduled
                unheard.add(key)
            else:
                heard[key] = min(first, heard.get(key, first))
    left_out = Counter(
        {
            "no_hearing": len(unheard - heard.keys()),
            "not_searched": len(heard.keys() - searches.keys()),
        }
    )
    records = []
    for (bill, committee), first in heard.items():
        if (bill, committee) not in searches:
            continue
        found = searches[bill, committee]["candidates"]
        dated = _dated(found, documents.get((bill, committee), {}), dates) if found else None
        places = "".join(sorted({p for c in found if (p := PLACES.get(c["finder_id"]))}))
        records.append([bill, committee, first.isoformat(), _format(found), dated, places])
    return sorted(records, key=lambda r: (r[2], r[1], r[0][0], int(r[0][1:]))), left_out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("db", type=Path, help="the client's beacon.db")
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--generated", type=date.fromisoformat, default=date.today())
    args = parser.parse_args()

    db = sqlite3.connect(f"file:{args.db.resolve()}?mode=ro", uri=True)
    records, left_out = _records(db, args.generated)
    if not records:
        sys.exit(f"No joint committee hearings in {args.db}")
    rows = db.execute("SELECT payload_json FROM committees WHERE session = ?", (SESSION,))
    names = {c["committee_id"]: c["name"] for c in (json.loads(p) for (p,) in rows)}
    data = {
        "session": SESSION,
        "generated": args.generated.isoformat(),
        "committees": {c: names[c] for c in sorted({r[1] for r in records})},
        "left_out": dict(left_out),
        "records": records,
    }
    args.out.write_text(
        json.dumps(data, separators=(",", ":"), ensure_ascii=False), encoding="utf-8"
    )
    print(f"Wrote {args.out}: {len(records)} records; left out {dict(left_out)}")
    for chamber in "HS":
        print(f"  {chamber}", dict(Counter(r[3] for r in records if r[0][0] == chamber)))


if __name__ == "__main__":
    main()
