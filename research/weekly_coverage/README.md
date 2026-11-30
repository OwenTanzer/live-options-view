# Weekly-expiry archive coverage for multi-session holds (preliminary)

This is the first deliverable for the proposed multi-day OI skew bot. The bot is inactive and paper only. The question here is narrower than the bot itself: **which session and expiry pairs in the collector's nearest-weekly archive can price the same contract across sessions, and where usable quotes or timestamps go missing?**

Everything here is offline and read-only. Nothing connects to R2, uses credentials, or changes the collector. The release-effect check (`tests/changed_paths.effects`) shows no producer watch scope and no promoting lane; only `web_ci` sees the test file.

| File | What it does |
|---|---|
| `coverage.py` | The structural holding plan (calendar plus the collector's expiry rule) and an archive inventory over an exported listing |
| `run.py` | Writes `out/weekly_coverage.json`. Without `--export` it writes the structural plan only |
| `out/weekly_coverage.json` | The structural plan for 2026-06-01 to 2026-12-31 (no archive data) |
| `tests/test_weekly_coverage.py` | Parity with `nearest_weekly_expiration`, holiday weeks, and a synthetic export (duplicates, off-session keys, manifest gaps, zero bids, strike window) |

The inventory adapts the extension-lab coverage method (index-expectation-lab `collector_coverage.py`) to `raw/weekly/`: a slot grid per session, duplicate captures, non-session keys, LastModified as the earliest provable availability, and fail-closed prices. That script reads only `intraday/` and only through R2 credentials, so it was not run against the weekly archive.

## What the collector archives (code audit, `market_data/live_market/`, master a094345)

- **Expiry.** It is chosen once per collector session, at start, by `nearest_weekly_expiration`: the week's Friday, or the last trading day before it in a holiday week. On the expiry day, the weekly is that day's 0DTE chain. Only one weekly expiry is archived per session.
- **Cadence.** One object per hourly regular-session slot from the open (09:30, 10:30, ... 15:30; fewer on early closes). The first successful capture in a slot wins, and a restart re-indexes the existing object. Keys are `raw/weekly/<EXPIRY>/qqq_chain_<TRADE>_<HHMMSSffffff>.csv`, and the manifest indexes them under `weekly_expirations[<expiry>]`.
- **Rows.** Contracts within ±$33 of the rounded spot (`STRIKE_WINDOW`) are written, and only those with a non-crossed two-sided quote fresher than 120 s at capture. Stale or unquoted contracts are **omitted, not blanked**, so an absent row can't be told apart from an unquoted contract.
- **Timestamps.** Bid and ask times are **not archived** (the 18-column pipeline schema has no `bid_ts`/`ask_ts`). The only times are the capture time in the key and R2's LastModified. Quote freshness at capture is a code contract, not archived evidence. This is the weekly counterpart of the extension lab's D1 defect.

## Structural result: where the nearest weekly falls short (no archive data needed)

Rules (provisional, for Owen to approve): the entry session counts as session 1; `sessions_left` = sessions after entry up to and including expiry, and must be at least 2; the hold is at most 3 sessions; exit by the session before expiry, even when that shortens the 3-session maximum.

2026-06-01 to 2026-12-31, 149 entry sessions:

| Entry day | Result |
|---|---|
| Monday, Tuesday | Eligible, full 3-session hold (56), except in holiday-shortened weeks |
| Wednesday | Eligible but cut to 2 sessions by the exit-before-expiry rule (26). Ineligible in holiday weeks (5) |
| Thursday | Ineligible: only the expiry session remains (30) |
| Friday | Ineligible: entry on the expiry day (27) |

In total: 87 eligible (56 full window, 31 shortened) and 62 ineligible (31 `nearest_weekly_too_close`, 31 `expiry_day_entry`).

Holiday-shortened weeks move the archived expiry to Thursday: 2026-06-18 (Juneteenth), 07-02, 12-24 (an early close) and 12-31. In those weeks Monday gets 3 sessions, Tuesday 2, and Wednesday none. Thanksgiving week keeps Friday 11-27 (an early close) as the expiry, but 11-26 is closed, so Tuesday 11-24 gets 2 sessions and Wednesday 11-25 none. No eligible hold includes an early-close session, because early closes here are always expiry days.

**So about 42% of entry sessions, and every Thursday and Friday signal, cannot be held over several sessions with the archived contract.** The bot can either be restricted to Monday–Wednesday entries, or the collector can add archiving. See the proposals below.

## Archive inventory (waiting on access)

With a bounded read-only export, `run.py --export DIR` reports:

- **Per (session, expiry):** expected vs observed hourly slots, missing slots, duplicate objects per slot, first and last capture, minutes between the last capture and the close, and row quote states (`ok`, `missing_side`, `crossed`, `zero_bid`).
- **Per entered contract** (a usable ask at an entry slot, on an eligible session): for each later hold session, the first and last capture with a usable bid for **the same OCC symbol**, the count of usable slots, or why it's missing. The reasons are no snapshot body for the session; only unusable quotes; outside the strike window; or absent from the snapshots (stale or unquoted at capture; indistinguishable, see above).
- **Defects:** unparsed keys, keys outside a session or outside regular hours, expiries that don't follow the collector rule, bodies not exported, manifest entries with no object, and objects missing from the manifest.
- **Upload lag:** LastModified minus capture time (median, max, negatives).

Export layout: `DIR/listing.jsonl` (one `{key, size, etag, last_modified}` per object under `raw/weekly/`), `DIR/manifest.json`, and the CSV bodies at their original keys. LastModified and the original keys must be preserved, because they are the only availability and capture times.

## What hourly marks cannot resolve (for the cadence decision)

- **Next open:** the first mark is the first capture in the 09:30 slot. Its distance from 09:30 is measured per session in the inventory, not assumed.
- **Next close:** the last mark is the 15:30-slot capture on regular days (12:30 on early closes). The inventory reports how many minutes before the close it was.
- **Stop or target crossings:** only observed at hourly marks. A replay records the first observed bid beyond a threshold and its capture time. It never infers an intra-hour crossing or a fill at the threshold price. Overnight gaps are logged at the first eligible observed bid of the next session, or as unpriced when the archive has none.

Whether a faster cadence is worth asking for should be decided from the inventory's counts, not before it.

## What the collector may need (proposals only; Owen's call)

1. **A second weekly expiry, Wednesday through Friday** (the following week's Friday), so Thursday and Friday signals have a contract with at least 2 sessions left. Without it, multi-session entries are Monday–Wednesday only.
2. **Bid and ask timestamps per row** (`BidTime`/`AskTime`) in a sidecar or an extended schema. The 18-column file is kept byte-compatible with qqq-data-pipeline, so a sidecar may be the safer route.
3. **A row for every contract in the window, with blank quote fields when it's unquoted or stale**, so "absent" stops being ambiguous. This is a schema question for the pipeline consumers.

Interface and visualization work is a separate track and isn't part of this PR.
