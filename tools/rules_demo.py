"""Build the data for /reports/rules-demo from the client's ruleset comparison.

Runs on your own machine with only the standard library. First compare the rulesets in the
client's repository, which judges the same records under both at the same moment:

    uv run beacon --committee all diff s194 demo

then, here:

    python tools/rules_demo.py ../beacon-hill-compliance-tracker-v2/data

It reads the newest diff.json and the committee names (the database is opened read-only) and
writes tracker/pages/data/rules-demo-194.json. Only joint committees are kept: they are the
committees both rulesets judge on all four requirements.

Segments that fared alike share one entry in "outcomes", and each sentence appears once in
"texts", which keeps the page small. An outcome is [2025 statuses, fake statuses, 2025 texts,
fake texts], each in the order of "requirements". A status is M (met), U (unmet), P
(provisional) or - (not owed, with text null).
"""

import argparse
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

SESSION = 194
BASE, FAKE = "s194", "demo"
REQUIREMENTS = ("report_out_deadline", "hearing_notice", "summary_posted", "votes_posted")
LABELS = {"Compliant": "M", "Non-Compliant": "U", "Provisional": "P", "Owes nothing": "-"}
OUT = Path(__file__).resolve().parent.parent / "tracker/pages/data/rules-demo-194.json"


def roll_up(statuses: str) -> str:
    """The segment's rating, as the client derives it: any unmet, else all met, else waiting."""
    owed = statuses.replace("-", "")
    if not owed:
        return "-"
    if "U" in owed:
        return "U"
    return "M" if set(owed) == {"M"} else "P"


def _bill_key(bill: str) -> tuple[str, int]:
    return bill[0], int(bill[1:])


def _names(database: Path) -> dict[str, str]:
    db = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    try:
        rows = db.execute("SELECT payload_json FROM committees WHERE session = ?", (SESSION,))
        found = [json.loads(payload) for (payload,) in rows]
    finally:
        db.close()
    return {c["committee_id"]: c["name"] for c in found}


def build(diff: dict[str, Any], names: dict[str, str]) -> dict[str, Any]:
    if (diff["session"], diff["base"]["id"], diff["candidate"]["id"]) != (SESSION, BASE, FAKE):
        sys.exit(f"Expected a comparison of {BASE} and {FAKE} in session {SESSION}")
    texts: dict[str, int] = {}
    outcomes: dict[tuple[Any, ...], int] = {}
    segments = []
    for tenure in diff["tenures"]:
        if not tenure["committee_id"].startswith("J"):
            continue
        if tenure["base"] == tenure["candidate"] == "Owes nothing":
            continue
        by_id = {r["requirement_id"]: r for r in tenure["requirements"]}
        if unknown := by_id.keys() - set(REQUIREMENTS):
            sys.exit(f"{tenure['tenure_id']}: unexpected requirements {sorted(unknown)}")
        sides = []
        for side in ("base", "candidate"):
            results = [by_id[r][side] if r in by_id else None for r in REQUIREMENTS]
            statuses = "".join(r["status"][0] if r else "-" for r in results)
            if roll_up(statuses) != LABELS[tenure[side]]:
                sys.exit(f"{tenure['tenure_id']}: {statuses} is not {tenure[side]}")
            said = tuple(texts.setdefault(r["detail"], len(texts)) if r else None for r in results)
            sides.append((statuses, said))
        (base, base_said), (fake, fake_said) = sides
        outcome = outcomes.setdefault((base, fake, base_said, fake_said), len(outcomes))
        segments.append([tenure["bill_id"], tenure["committee_id"], outcome])
    segments.sort(key=lambda s: (_bill_key(s[0]), s[1]))
    as_of = datetime.fromisoformat(diff["as_of"]).astimezone(ZoneInfo("America/New_York"))
    return {
        "session": SESSION,
        "generated": as_of.date().isoformat(),
        "ruleset": f"{BASE} v{diff['base']['version']}",
        "fake_ruleset": f"{FAKE} v{diff['candidate']['version']}",
        "requirements": list(REQUIREMENTS),
        "committees": {c: names[c] for c in sorted({s[1] for s in segments})},
        "texts": list(texts),
        "outcomes": list(outcomes),
        "segments": segments,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("data", type=Path, help="the client's data directory")
    args = parser.parse_args()
    found = sorted(args.data.glob(f"reports/{SESSION}/diffs/{BASE}..{FAKE}/*/diff.json"))
    if not found:
        sys.exit(f"No {BASE}..{FAKE} comparison under {args.data}; run beacon diff first")
    diff = json.loads(found[-1].read_text(encoding="utf-8"))
    data = build(diff, _names(args.data / "beacon.db"))
    OUT.write_text(json.dumps(data, separators=(",", ":")) + "\n", encoding="utf-8")
    print(
        f"{OUT}: {len(data['segments'])} segments, {len(data['outcomes'])} distinct outcomes, "
        f"{OUT.stat().st_size // 1024} KB, as of {data['generated']}"
    )


if __name__ == "__main__":
    main()
