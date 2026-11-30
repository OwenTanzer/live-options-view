# Weekly-expiry archive: 15-minute collection and coverage for multi-session holds

This supports the proposed multi-day OI skew bot (inactive, paper only). It has two parts:

1. **Collector change** (`market_data/live_market/`). Weekly snapshots are written every **15 minutes** during regular trading sessions instead of hourly. Slots start at the session open and follow exchange early closes. The key layout, the 18-column CSV, manifest compatibility and the one-write-per-slot behavior across restarts are all unchanged.
2. **Coverage reporting** (`research/weekly_coverage/`, offline). It reads archived hourly sessions at hourly slots and 15-minute sessions at 15-minute slots. It reports which session and expiry pairs can price the same contract across sessions, and where usable quotes or timestamps go missing.

Replay defaults, replay testing and Crassus wiring are out of scope until the collector is deployed. So are interface and visualization work.

## The collector change

| | Before | After |
|---|---|---|
| `WEEKLY_SNAPSHOT_SECS` | 3600 | 900 |
| Slots per regular session | 7 (09:30 ... 15:30) | 26 (09:30 ... 15:45) |
| Slots on a 13:00 early close | 4 (... 12:30) | 14 (... 12:45) |
| Key | `raw/weekly/<EXPIRY>/qqq_chain_<TRADE>_<HHMMSSffffff>.csv` | unchanged |
| CSV | 18-column pipeline schema (`PIPELINE_CHAIN_COLUMNS`) | unchanged |
| Manifest | key appended to `weekly_expirations[<expiry>]` (compare-and-swap) | unchanged; about 4x as many keys |
| Restart | the slot's existing key is reused (found by prefix listing; the key's HH:MM maps to its slot) | unchanged; now per 15-minute slot |

The loop already polls every `SNAPSHOT_SECS` (60 s), and slot boundaries come from the same NYSE schedule, so only the slot length changes. A failed or stale observation still leaves the slot retryable within the slot.

**Checks:** `tests/verify_weekly_collection.py` now asserts 26 regular-session slots, slot boundaries (09:44 → 09:30, 09:45 → 09:45, 15:59 → 15:45), the 12:45 last slot on an early close, a restart at 10:44:59 reusing the 10:30 key, a new key in the same layout at 10:45, both keys indexed under the expiry in order, and a restart at 10:59:30 reusing the 10:45 key. The other collector CI steps touching `live_market` pass unchanged: stage 2, SPY, restore paging, manifest concurrency, auth safety, multi-underlying, provisional collector, feed reauth, snapshot provenance, price lane and market overview.

**Release effect:** the change is inside `main-collector`'s watch scope (`tests/changed_paths.effects`: `collector_ci`, `web_ci`; `main-collector` watch and runtime). **Merging restarts the collector**, so merge after the regular session closes. The deploy session will mix hourly and 15-minute keys; the coverage report flags that (below).

**Load:** about 26 CSV writes and 26 manifest compare-and-swap updates per session, up from 7. `manifest.json` gains about 1.6 KB per session (about 400 KB a year, up from about 100 KB). The Historical tab reads the manifest, so its growth is worth watching, but no consumer reads `weekly_expirations` at a fixed cadence.

## Coverage reporting at the right cadence

The key layout records no cadence, so the cutover is an explicit input: `run.py --fifteen-min-from <first full 15-minute session>`. Sessions before it are read on the hourly grid, sessions from it on the 15-minute grid. Each (session, expiry) row reports `cadence_seconds`. `finer_than_cadence` marks a session read as hourly that has 15-minute captures, such as the deploy session or a cutover date set too late. They are never silently regridded.

Per (session, expiry): expected vs observed slots, missing slots, duplicate objects per slot, first and last capture, minutes between the last capture and the close, and row quote states (`ok`, `missing_side`, `crossed`, `zero_bid`).

Per entered contract (a usable ask at an entry slot on an eligible session): for each later hold session, the first and last capture with a usable bid for **the same OCC symbol**, the number of usable slots, or why it's missing. The reasons are no snapshot body; only unusable quotes; outside the strike window; or absent (stale or unquoted at capture).

Defects: unparsed keys, keys outside a session or regular hours, expiries that don't follow the collector rule, missing bodies, manifest entries with no object and objects missing from the manifest. Upload lag is LastModified minus capture time.

Input: `--export DIR` with `listing.jsonl` (`key, size, etag, last_modified`), `manifest.json` and the CSV bodies at their original keys. The script never connects to R2. **Not run yet:** Owen approved full access, and the run waits only on that access being set up for this account.

## Findings for the PR notes

### What the archive records (code audit)

- **One weekly expiry per session.** It is chosen at collector start by `nearest_weekly_expiration`: the week's Friday, or the last trading day before it. On the expiry day it is the 0DTE chain.
- **Omitted rows.** Contracts outside ±$33 of the rounded spot, or without a non-crossed two-sided quote fresher than 120 s at capture, are left out rather than blanked. A missing row can't be told apart from an unquoted contract.
- **No quote timestamps.** Bid and ask times are not archived. The only times are the key's capture time and R2 LastModified. Freshness at capture is a code contract (120 s), not archived evidence.

### Structural plan, 2026-06-01 to 12-31 (calendar only, no archive data)

These are the provisional hold rules used for the count only: entry counts as session 1, at least 2 sessions left, 3-session maximum, exit by the session before expiry. They are not a replay decision.

- 87 of 149 entry sessions are eligible. 56 get the full window (Monday, Tuesday); 31 are cut to 2 sessions (mostly Wednesday).
- **Every Thursday and Friday entry is ineligible** with the archived contract.
- Holiday weeks move the expiry to Thursday (06-18, 07-02, 12-24, 12-31) and remove Wednesday entries too. Thanksgiving keeps Friday 11-27, so Wednesday 11-25 is ineligible.

### Which of these the collector PR brings in, and why

| Finding | In this PR? | Dependency |
|---|---|---|
| 15-minute cadence | **Yes** | Needed for usable marks: at most 15 minutes from any slot start, and the last mark in the 15:45 slot instead of 15:30 |
| Next-week expiry, Wednesday to Friday | No, proposed as a follow-up | The collector is usable without it, but multi-session holds then cover only Monday–Wednesday entries. It fits the existing layout (a second `<EXPIRY>` folder, same CSV, manifest under its own expiry) but adds about 134 feed subscriptions and a second chain parse. It's a separate decision for Owen |
| Per-row bid/ask timestamps | No | Changes the CSV, which this PR must keep pipeline-compatible. A sidecar is the compatible route if wanted. Until then, freshness stays the 120 s contract |
| A row for every contract, blank when stale | No | Also changes CSV semantics for the pipeline consumers. Until then, "absent" stays ambiguous and the report labels it so |

## Files

| File | Purpose |
|---|---|
| `coverage.py` | Structural holding plan, the `Cadence` schedule and the archive inventory |
| `run.py` | Writes `out/weekly_coverage.json` (`--fifteen-min-from`, `--export`) |
| `out/weekly_coverage.json` | Structural plan for 2026-06-01 to 12-31 |
| `tests/test_weekly_coverage.py` | Parity with `nearest_weekly_expiration`, holiday weeks, a synthetic export, cadence handling (7 tests) |
