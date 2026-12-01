"""Write the weekly-coverage report: structural plan always, archive inventory from an export.

    python research/weekly_coverage/run.py --start 2026-09-21 --end 2026-12-31 \
        [--export DIR] --out research/weekly_coverage/out

`--fifteen-min-from DAY` is the first session collected entirely at 15-minute slots;
earlier sessions are read at the archive's original hourly slots.

`--underlying SYM` (default QQQ) reads another weekly-archive underlying:
raw/weekly-<sym>/ keys and its manifests/weekly/<SYM>.json index (pass that file
as DIR/manifest.json). Those archives began with the 15-minute collector, so
every session is read at 15 minutes unless --fifteen-min-from says otherwise.

`--export DIR` is a read-only copy of the archive:
  DIR/listing.jsonl   one {"key","size","etag","last_modified"} per object under the archive prefix
  DIR/manifest.json   (optional) the bucket's manifest.json, for the weekly_expirations index
  DIR/<key>           the exported CSV bodies at their original keys
This script never connects to R2 and needs no credentials.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import coverage as wc  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", required=True, type=date.fromisoformat)
    ap.add_argument("--end", required=True, type=date.fromisoformat)
    ap.add_argument("--export", type=Path)
    ap.add_argument("--min-sessions-left", type=int, default=2)
    ap.add_argument("--max-sessions", type=int, default=3)
    ap.add_argument("--fifteen-min-from", type=date.fromisoformat,
                    help="first session collected entirely by the expanded 15-minute collector (after the deploy)")
    ap.add_argument("--underlying", default="QQQ", type=str.upper,
                    help="weekly-archive underlying (QQQ reads raw/weekly/, others raw/weekly-<sym>/)")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    if a.underlying != "QQQ" and a.fifteen_min_from is None:
        a.fifteen_min_from = a.start  # no hourly history outside QQQ

    # Pad the calendar so the last week's expiry and any hold can be resolved.
    sessions = wc.nyse_sessions(a.start, a.end + timedelta(days=21))
    in_range = [s for s in sessions if a.start <= s.day <= a.end]
    plan = [r for r in wc.holding_plan(sessions, a.min_sessions_left, a.max_sessions)
            if a.start.isoformat() <= r["entry_session"] <= a.end.isoformat()]
    expanded = [r for r in wc.expanded_plan(sessions, a.max_sessions)
                if a.start.isoformat() <= r["entry_session"] <= a.end.isoformat()]
    report = {
        "underlying": a.underlying,
        "rules": {"min_sessions_left": a.min_sessions_left, "max_sessions": a.max_sessions,
                  "entry_session_counts_as_session_1": True,
                  "exit_by_session_before_expiry": True},
        "range": [a.start.isoformat(), a.end.isoformat()],
        "sessions_in_range": len(in_range),
        "cadence": {"before_cutover_seconds": wc.HOURLY, "after_cutover_seconds": wc.FIFTEEN_MIN,
                    "fifteen_min_from": a.fifteen_min_from.isoformat() if a.fifteen_min_from else None},
        "plan_summary": wc.plan_summary(plan),
        "plan": plan,
        "expanded_plan_summary": wc.expanded_summary(expanded, a.max_sessions),
        "expanded_plan": expanded,
    }
    if a.export:
        listing = [json.loads(line) for line in (a.export / "listing.jsonl").read_text().splitlines() if line]
        mpath = a.export / "manifest.json"
        manifest = json.loads(mpath.read_text()) if mpath.exists() else None

        def read_body(key):
            p = a.export / key
            return p.read_bytes() if p.exists() else None

        report["archive"] = wc.inventory(listing, sessions, read_body, manifest,
                                         a.min_sessions_left, a.max_sessions,
                                         wc.Cadence(a.fifteen_min_from), a.underlying)
        report["archive_source"] = {"export": str(a.export), "objects": len(listing),
                                    "manifest": manifest is not None}
    else:
        report["archive"] = None
        report["archive_source"] = "not run: no archive export or access configured for this run"

    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "weekly_coverage.json").write_text(json.dumps(report, indent=1, sort_keys=True) + "\n")
    s = report["plan_summary"]
    print("expanded:", json.dumps(report["expanded_plan_summary"]))
    print(f"entry sessions {s['entry_sessions']}: eligible {s['eligible']} "
          f"(full window {s['full_window']}, shortened {s['shortened_by_expiry']}), "
          f"ineligible {dict(s['ineligible'])}; holiday-week expiries {s['holiday_week_expiries']}")
    if report["archive"]:
        print("archive holds:", json.dumps(report["archive"]["hold_summary"]["missing_reasons"]),
              report["archive"]["hold_summary"]["priced_every_later_session"], "/",
              report["archive"]["hold_summary"]["entry_candidates"], "entry contracts priced every later session")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
