"""Build the data for /reports/after-committee from the client's exports and database.

Runs on your own machine with only the standard library:

    python tools/after_committee.py \\
        ../beacon-hill-compliance-tracker-v2/data/reports/194/s194/2026-12-30 \\
        ../beacon-hill-compliance-tracker-v2/data/beacon.db

The exports are one day's <committee>.json files, and the database is opened read-only. It writes:

- tracker/static/documents/after-committee_<date>.csv: one row per bill sent to House or Senate
  Ways and Means before either chamber passed it. "result" is how the joint committees did on the
  bill, "outcome" is what its history shows since, and "sources" are the bills it was drafted from
  or that were folded into it.
- tracker/pages/data/after-committee-194.json: how often each rule was met, for every joint
  committee referral and for the referrals behind the bills in the CSV.

The client counts a rule that wasn't in force yet as met. Here those are "exempt" instead, and a
bill is only "met_all" if all four rules were judged and met in every referral behind it.

A bill that is redrafted or folded into another continues under the new number, so its outcome
follows those links. The links come from the wording of the histories. Language that reaches another
bill without an entry isn't followed.

Bills making appropriations are left out: the rules give those their own schedule. After a run, set
AFTER_COMMITTEE_COMPILED in tracker/pages/routes.py to --generated's date (default: today).
"""

import argparse
import csv
import json
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import NamedTuple

SESSION = 194
ROOT = Path(__file__).resolve().parent.parent
JSON_OUT = ROOT / "tracker/pages/data/after-committee-194.json"
CSV_DIR = ROOT / "tracker/static/documents"
RULES = ("report_out_deadline", "hearing_notice", "summary_posted", "votes_posted")
WAYS_AND_MEANS = {"H34": "House", "S30": "Senate"}
MERGED_TITLES = 3
"""A draft with sources under at least this many different titles counts as merged."""
COLUMNS = (
    "bill",
    "title",
    "ways_and_means",
    "sent",
    "committees",
    "result",
    "missed",
    "outcome",
    "last_action_on",
    "last_action",
    "later_bills",
    "sources",
    "merged",
    "checked",
    "link",
)

SENT = re.compile(r"(?:referred|discharged) to the committee on (?:House|Senate) Ways", re.I)
APPROPRIATION = re.compile(r"making (?:certain )?appropriations", re.I)
ORDER = re.compile(r"study order|order\b", re.I)
CONFERENCE = re.compile(r"committee of conference", re.I)
STUDY = re.compile(r"study order", re.I)
SICK_LEAVE = re.compile(r"(sick leave bank for )[^,]+", re.I)

# How a history says a bill continues under another number. TO_OTHER is written on the earlier
# bill, FROM_OTHER on the later one, and SAME_TEXT on either.
FROM_OTHER = re.compile(
    r"(?:pending )?new draft (?:\(.*?\) )?of|also based on|recommended new draft for"
    r"|substituted (?:as a new draft )?for|accompanied by",
    re.I,
)
SAME_TEXT = re.compile(r"text of|published as amended|reprinted", re.I)
TO_OTHER = re.compile(r"accompanied|.*(?:substitut|new draft|consolidated with|new text)", re.I)
CONFERENCE_TO = re.compile(r"reported (?:by )?[HS]\d", re.I)
CONFERENCE_FROM = re.compile(r"reported on [HS]\d", re.I)
# Entries that can follow a referral without the bill having gone anywhere.
CLERICAL = re.compile(r"accompanied by|(?:house|senate) concurred$", re.I)

NEWEST_CAPTURES = """
SELECT capture_id FROM captures WHERE url = ? ORDER BY requested_at DESC LIMIT 8
"""
HISTORY = """
SELECT payload_json FROM observations
WHERE capture_id = ? AND extractor_id = 'bill_history'
ORDER BY extractor_version DESC LIMIT 1
"""


@dataclass(frozen=True)
class Entry:
    """One row of a bill's history."""

    day: date
    text: str
    kinds: frozenset[str]
    committees: frozenset[str]
    related: frozenset[str]
    hearing: date | None


@dataclass(frozen=True)
class Bill:
    bill_id: str
    title: str
    link: str
    checked: date
    entries: tuple[Entry, ...]

    @property
    def passed_on(self) -> date | None:
        """The first day a chamber passed the bill."""
        return next((e.day for e in self.entries if "PASSED_TO_BE_ENGROSSED" in e.kinds), None)


class Referral(NamedTuple):
    """One bill's time in one joint committee, with the status of each rule that applied."""

    bill: str
    committee: str
    referred: date
    rules: Mapping[str, str]


class Sent(NamedTuple):
    """A bill's first referral to Ways and Means, and where it is in the history."""

    index: int
    day: date
    chamber: str


def _bill_order(bill: str) -> tuple[str, int]:
    return bill[0], int(bill[1:])


def _entries(rows: list[dict]) -> tuple[Entry, ...]:
    """The history's rows in order. An action with several parts is stored as several rows."""
    parts = defaultdict(list)
    for row in rows:
        parts[row["row_index"]].append(row)
    entries = []
    for _, own in sorted(parts.items()):
        hearing = next((r["hearing_date"] for r in own if r["hearing_date"]), None)
        entries.append(
            Entry(
                date.fromisoformat(own[0]["action_date"]),
                own[0]["raw_text"],
                frozenset(r["action_type"] for r in own),
                frozenset(r["committee_id"] for r in own if r["committee_id"]),
                frozenset(b for r in own for b in r["related_bills"]),
                date.fromisoformat(hearing) if hearing else None,
            )
        )
    return tuple(entries)


def _bills(db: sqlite3.Connection) -> dict[str, Bill]:
    """Each bill as its newest captured page shows it."""
    bills = {}
    for (text,) in db.execute("SELECT payload_json FROM bills WHERE session = ?", (SESSION,)):
        record = json.loads(text)
        found = None
        for (capture,) in db.execute(NEWEST_CAPTURES, (record["url"],)):
            if found := db.execute(HISTORY, (capture,)).fetchone():
                break
        if not found:
            sys.exit(f"{record['bill_id']}: no history in its newest captures; run reextract")
        seen = json.loads(found[0])
        bills[record["bill_id"]] = Bill(
            record["bill_id"],
            seen["payload"]["title"] or record["title"] or "",
            record["url"],
            date.fromisoformat(seen["observed_at"][:10]),
            _entries(seen["payload"]["rows"]),
        )
    return bills


def _links(bills: Mapping[str, Bill]) -> tuple[dict[str, dict[str, date]], dict[str, set[str]]]:
    """The numbers each bill continues under, by the last day an entry says so, and the bills each
    number was made from.

    Text swapped between a bill and an amendment continues the same bill, so it counts as moving
    forward in both directions but not as a source. Study and extension orders list the bills they
    cover in the same words, and aren't links.
    """
    onward, sources = defaultdict(dict), defaultdict(set)
    orders = {b for b, bill in bills.items() if ORDER.match(bill.title)}
    from_conference = {b for b, bill in bills.items() if CONFERENCE.search(bill.entries[0].text)}

    def follow(earlier: str, later: str, day: date) -> None:
        onward[earlier][later] = max(day, onward[earlier].get(later, day))

    def link(earlier: str, later: str, day: date) -> None:
        follow(earlier, later, day)
        sources[later].add(earlier)

    for number, bill in bills.items():
        for entry in bill.entries:
            if number in orders or STUDY.search(entry.text):
                continue
            for other in entry.related - {number} - orders:
                if FROM_OTHER.match(entry.text) or (
                    CONFERENCE_FROM.match(entry.text) and number in from_conference
                ):
                    link(other, number, entry.day)
                elif CONFERENCE_TO.match(entry.text) and other in from_conference:
                    link(number, other, entry.day)
                elif SAME_TEXT.search(entry.text):
                    follow(number, other, entry.day)
                    follow(other, number, entry.day)
                elif TO_OTHER.match(entry.text):
                    link(number, other, entry.day)
    return onward, sources


def _reach(start: str, links: Mapping[str, Iterable[str]]) -> set[str]:
    """Every bill reachable from start, without start itself."""
    found, waiting = {start}, [start]
    while waiting:
        for other in links.get(waiting.pop(), ()):
            if other not in found:
                found.add(other)
                waiting.append(other)
    return found - {start}


def _sent(bill: Bill) -> Sent | None:
    """The bill's first referral to Ways and Means, if no chamber had passed it by then."""
    for i, entry in enumerate(bill.entries):
        if "PASSED_TO_BE_ENGROSSED" in entry.kinds:
            return None
        chamber = next((WAYS_AND_MEANS[c] for c in WAYS_AND_MEANS if c in entry.committees), None)
        if chamber and SENT.search(entry.text):
            return Sent(i, entry.day, chamber)
    return None


def _moved(bill: Bill, sent: Sent) -> bool:
    """Whether the history has an action after the referral that isn't clerical.

    Hearings from before the referral were sometimes entered months later.
    """
    for entry in bill.entries[sent.index + 1 :]:
        old_hearing = entry.hearing is not None and entry.hearing <= sent.day
        repeated = entry.day == sent.day and SENT.search(entry.text)
        if not (old_hearing or repeated or CLERICAL.match(entry.text)):
            return True
    return False


def _referrals(folder: Path) -> tuple[list[Referral], dict[str, str]]:
    referrals, names = [], {}
    for path in sorted(folder.glob("J*.json")):
        export = json.loads(path.read_text(encoding="utf-8"))
        if export["session"] != SESSION:
            sys.exit(f"{path} is for session {export['session']}")
        names[export["committee_id"]] = export["committee_name"]
        for bill in export["bills"]:
            for tenure in bill["tenures"]:
                rules = {}
                for r in tenure["requirements"]:
                    exempt = r["status"] == "Met" and "exempt" in r["detail"]
                    rules[r["requirement_id"]] = "exempt" if exempt else r["status"].lower()
                referred = date.fromisoformat(tenure["tenure_id"].rsplit(":", 1)[1])
                referrals.append(Referral(bill["bill_id"], export["committee_id"], referred, rules))
    return referrals, names


def _result(referrals: Iterable[Referral]) -> tuple[str, list[str]]:
    """How the joint committees did across a bill's referrals, and the rules missed in any."""
    referrals = list(referrals)
    statuses = [s for r in referrals for s in r.rules.values()]
    missed = [rule for rule in RULES if any(r.rules.get(rule) == "unmet" for r in referrals)]
    if not referrals:
        return "none", missed
    if missed:
        return "missed", missed
    if "provisional" in statuses:
        return "pending", missed
    if all(r.rules.get(rule) == "met" for r in referrals for rule in RULES):
        return "met_all", missed
    return "no_misses", missed


def _tally(referrals: Iterable[Referral]) -> dict[str, dict[str, int]]:
    referrals = list(referrals)
    return {
        rule: dict(sorted(Counter(r.rules.get(rule, "not_owed") for r in referrals).items()))
        for rule in RULES
    }


def _group(referrals: Iterable[Referral]) -> dict[str, object]:
    referrals = list(referrals)
    return {
        "referrals": len(referrals),
        "rules": _tally(referrals),
        "results": dict(sorted(Counter(_result([r])[0] for r in referrals).items())),
    }


def _title_key(title: str) -> str:
    return re.sub(r"\W+", " ", title.lower()).strip()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", type=Path, help="one day's folder of the client's exports")
    parser.add_argument("db", type=Path, help="the client's beacon.db")
    parser.add_argument("--generated", type=date.fromisoformat, default=date.today())
    args = parser.parse_args()

    referrals, names = _referrals(args.folder)
    if not referrals:
        sys.exit(f"No joint committee reports in {args.folder}")
    by_bill = defaultdict(list)
    for r in referrals:
        by_bill[r.bill].append(r)
    bills = _bills(sqlite3.connect(f"file:{args.db.resolve()}?mode=ro", uri=True))
    onward, sources = _links(bills)

    first_sent = {
        number: sent
        for number, bill in bills.items()
        if not APPROPRIATION.search(bill.title) and (sent := _sent(bill))
    }
    rows, behind, behind_merged = [], set(), set()
    left_out = Counter()
    for number in sorted(first_sent, key=_bill_order):
        bill, sent = bills[number], first_sent[number]
        earlier = _reach(number, sources) & bills.keys()
        # A redraft of a bill already counted, or of one a chamber had already passed.
        if any(b in first_sent and first_sent[b].day < sent.day for b in earlier):
            left_out["redraft of a bill already counted"] += 1
            continue
        if any((p := bills[b].passed_on) and p < sent.day for b in earlier):
            left_out["already passed under another number"] += 1
            continue
        own = [r for b in {number, *earlier} for r in by_bill[b] if r.referred <= sent.day]
        result, missed = _result(own)
        behind.update((r.bill, r.committee, r.referred) for r in own)
        direct = {b for b in sources[number] if b in bills}
        merged = len({_title_key(bills[b].title) for b in direct}) >= MERGED_TITLES
        if merged:
            behind_merged.update((r.bill, r.committee, r.referred) for r in own)
        later = _reach(number, onward) - earlier
        if bill.passed_on or any(b in bills and bills[b].passed_on for b in later):
            outcome = "passed"
        elif _moved(bill, sent) or any(day > sent.day for day in onward[number].values()):
            outcome = "moved"
        else:
            outcome = "idle"
        last = bill.entries[sent.index if outcome == "idle" else -1]
        rows.append(
            {
                "bill": number,
                "title": SICK_LEAVE.sub(r"\1[name omitted]", bill.title),
                "ways_and_means": sent.chamber,
                "sent": sent.day.isoformat(),
                "committees": "; ".join(sorted({names[r.committee] for r in own})),
                "result": result,
                "missed": " ".join(missed),
                "outcome": outcome,
                "last_action_on": last.day.isoformat(),
                "last_action": last.text,
                "later_bills": " ".join(sorted(later, key=_bill_order)),
                "sources": " ".join(sorted(earlier, key=_bill_order)),
                "merged": "yes" if merged else "",
                "checked": bill.checked.isoformat(),
                "link": bill.link,
            }
        )

    passed_titles = {_title_key(b.title) for b in bills.values() if b.passed_on}
    twins = [
        r["bill"]
        for r in rows
        if r["outcome"] == "idle" and _title_key(r["title"]) in passed_titles
    ]
    key = {(r.bill, r.committee, r.referred): r for r in referrals}
    data = {
        "session": SESSION,
        "generated": args.generated.isoformat(),
        "committees": len(names),
        "groups": {
            "all": _group(referrals),
            "sent": _group(key[k] for k in behind),
            "merged": _group(key[k] for k in behind_merged),
        },
        "same_title_passed": twins,
    }
    JSON_OUT.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    out = CSV_DIR / f"after-committee_{args.generated.isoformat()}.csv"
    with out.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print(f"Wrote {out}: {len(rows)} bills; left out: {dict(left_out)}")
    for result, n in Counter(r["result"] for r in rows).most_common():
        print(f"  {result}: {n}", Counter(r["outcome"] for r in rows if r["result"] == result))
    print("  outcomes", Counter(r["outcome"] for r in rows))
    print("  merged", Counter(r["outcome"] for r in rows if r["merged"]))
    print("  idle, same title as a bill that passed:", len(twins))


if __name__ == "__main__":
    main()
