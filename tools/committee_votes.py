"""Build the data for /reports/committee-votes from the client's database.

Runs on your own machine, in any Python 3.12+ environment:

    uv run python tools/committee_votes.py ../beacon-hill-compliance-tracker-v2/data/beacon.db

It opens the database read-only and writes tracker/pages/data/committee-votes-194.json. It reads
the Committee Vote tabs the client has already parsed, using only the newest version of the
document extractor. "records" has one row per vote:

    [bill, committee, dated, motion, favorable, adverse, reserve, no_action]

- bill: the bill whose Committee Vote tab holds the vote. A vote shown on the tab of a draft or
  order that other bills accompanied is counted once, under that tab's bill.
- dated: the vote date on the tab, or null.
- motion: p (ought to pass), d (ought to pass in a new draft or amended), s (study) or o (any
  other wording, including "Poll" and the committee's name).
- favorable, adverse, reserve, no_action: how many members voted each way.

Members' names are read to check the tallies but are not written out. "left_out" counts panels
where no member voted Favorable, Adverse or Reserve Right (empty polls). Votes posted only as
documents are not read. --generated sets the compile date, which is also shown on the page and in
the sitemap (default: today).
"""

import argparse
import json
import re
import sqlite3
import sys
from collections import Counter
from datetime import date
from pathlib import Path

SESSION = 194
OUT = Path(__file__).resolve().parent.parent / "tracker/pages/data/committee-votes-194.json"
LABELS = ("Favorable", "Adverse", "Reserve Right", "No Action")
TAB = re.compile(r"/Bills/\d+/([HS]\d+)/CommitteeVote$")

VOTES = """
SELECT committee_id, observed_at, payload_json FROM observations
WHERE kind = 'document' AND session = :session
  AND json_extract(payload_json, '$.payload.document_kind') = 'votes'
  AND extractor_version = (SELECT max(extractor_version) FROM observations WHERE kind = 'document')
"""


def motion(text: str | None) -> str:
    t = (text or "").lower()
    if "study" in t or "studied" in t:
        return "s"
    if any(w in t for w in ("new draft", "redraft", "substitut", "amend")):
        return "d"
    if "ought to pass" in t or "favorabl" in t:
        return "p"
    return "o"


def _build(db: sqlite3.Connection) -> tuple[list[list], Counter[str]]:
    # The newest observation of each vote: one Committee Vote tab, one committee's panel.
    newest: dict[tuple[str, str], tuple[str, dict]] = {}
    for committee, seen, raw in db.execute(VOTES, {"session": SESSION}):
        p = json.loads(raw)["payload"]
        tab = TAB.search(p["url"])
        if tab is None or not (p["tallies"] or p["records"]):
            continue
        key = (tab.group(1), committee)
        if key not in newest or seen > newest[key][0]:
            newest[key] = (seen, p)
    records, left_out = [], Counter()
    for (bill, committee), (_, p) in newest.items():
        named = Counter(r["vote"] for r in p["records"])
        tallies = Counter({k: n for k, n in p["tallies"].items() if n})
        if named != tallies or set(tallies) - set(LABELS):
            sys.exit(f"Tallies and names disagree on {p['url']} ({committee})")
        if not (tallies["Favorable"] or tallies["Adverse"] or tallies["Reserve Right"]):
            left_out["empty"] += 1
            continue
        records.append(
            [bill, committee, p["vote_date"], motion(p["motion"]), *(tallies[k] for k in LABELS)]
        )
    records.sort(key=lambda r: (r[1], r[0][0], int(r[0][1:])))
    return records, left_out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("db", type=Path, help="the client's beacon.db")
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--generated", type=date.fromisoformat, default=date.today())
    args = parser.parse_args()

    db = sqlite3.connect(f"file:{args.db.resolve()}?mode=ro", uri=True)
    records, left_out = _build(db)
    if not records:
        sys.exit(f"No committee votes in {args.db}")
    rows = db.execute("SELECT payload_json FROM committees WHERE session = ?", (SESSION,))
    names = {c["committee_id"]: c["name"] for c in (json.loads(p) for (p,) in rows)}
    data = {
        "session": SESSION,
        "generated": args.generated.isoformat(),
        "committees": {c: names[c] for c in sorted({r[1] for r in records})},
        "records": records,
        "left_out": dict(left_out),
    }
    args.out.write_text(
        json.dumps(data, separators=(",", ":"), ensure_ascii=False), encoding="utf-8"
    )
    member = [sum(r[i] for r in records) for i in range(4, 8)]
    print(f"Wrote {args.out}: {len(records)} votes; left out {dict(left_out)}")
    print(
        "  no adverse",
        sum(r[5] == 0 for r in records),
        "member votes",
        dict(zip(LABELS, member, strict=True)),
    )
    print("  motions", dict(Counter(r[3] for r in records)))


if __name__ == "__main__":
    main()
