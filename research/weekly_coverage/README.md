# Weekly archive: expanded 15-minute collection and cadence-aware coverage

This is the collector work for the proposed multi-day OI skew bot (inactive, paper only), all in PR #464, now for QQQ and 14 more underlyings. Replay defaults, replay testing, Crassus wiring and visualization are out of scope until the collector is deployed.

## What the collector now collects (`market_data/live_market/`)

| | Before | After |
|---|---|---|
| Underlyings | QQQ only | **QQQ + IBIT, SPY, SLV, DRAM, USO, NVDA, GOOGL, IWM, AAPL, MSFT, AMZN, META, TSLA, GLD** (`WEEKLY_UNDERLYINGS`), each with everything below |
| Cadence | Hourly slots from the open | **15-minute** slots from the open (26 per regular session, 14 on a 13:00 early close) |
| Expiries per session | Nearest weekly only | Nearest weekly (as before) **+ every listed expiry 1–5 exchange sessions out + next week's weekly on Wednesday–Friday**, each once (`chain.collection_expirations`) |
| Rows | Only contracts with a fresh two-sided quote | **Every contract in the strike window** (QQQ ±$33 of spot as before; others ±5.5% of their own spot); a stale, unavailable or crossed side is blank |
| Quote times | None | **`BidReceivedAt`, `AskReceivedAt`** (collector receipt, the freshness basis) and **`BidObservedAt`, `AskObservedAt`** (provider quote time, blank when the feed sends none), per row and per side |
| Key | `raw/weekly/<EXPIRY>/qqq_chain_<TRADE>_<HHMMSSffffff>.csv` | QQQ unchanged; new expiries get their own `<EXPIRY>` folder. Others: `raw/weekly-<sym>/<EXPIRY>/<sym>_chain_<TRADE>_<HHMMSSffffff>.csv` |
| CSV | 18 pipeline columns | the same 18, same order, **then** the 4 time columns |
| Manifest | key appended to `weekly_expirations[<expiry>]` (compare-and-swap) | QQQ unchanged, per expiry. Others: the same shape in their own `manifests/weekly/<SYM>.json` |
| Restart | the slot's existing key is reused | unchanged, per underlying, expiry and 15-minute slot |

**Sessions out** counts exchange trading sessions after today up to and including the expiry (tomorrow = 1), so weekends and holidays don't count. Every role requires the provider chain to list the date, so nothing is collected for an unlisted expiry. If the calendar is unavailable, only the nearest weekly is collected, so a calendar failure can't widen collection. If loading the expanded set fails, the session falls back to the nearest weekly, and the 0DTE stream is untouched.

**Subscriptions:** the nearest weekly keeps its startup subscription of every strike, as before. Each other expiry subscribes only ±(33 + 7) strikes around a fresh spot, added by the weekly loop through the existing `add_option_subscriptions` (idempotent, kept on reconnect). A strike newly entering the window is subscribed before its first slot, or appears as a blank row until quotes arrive. Each expiry keeps its own last-written slot, so one expiry's missing quotes or storage error never blocks or duplicates another.

**Success and retry:** a snapshot needs a fresh underlying and at least one fresh, non-crossed two-sided quote for that expiry; otherwise the slot stays retryable, as before. OI, volume, last and Greeks keep the feed's existing semantics.

**Other underlyings:** the same code runs per underlying, keyed by its symbol: its own chain request, fresh spot (a stale SPY spot is never replaced by QQQ's), strike window, subscriptions, archive prefix and manifest. QQQ's behaviour, keys and `manifest.json` entries are byte-for-byte what they were. "Google" is GOOGL. IBIT, SLV and DRAM keep their existing 0DTE/nearest collectors (#374, `COLLECT_<SYM>`) untouched; this archive runs alongside them. A chain-load failure skips only that underlying for the session; `WEEKLY_UNDERLYINGS=QQQ` on the collector turns the others off without a deploy.

### Load and release effect (Owen's call)

- **Writes:** up to about 7 expiries × 26 slots ≈ 180 CSVs and 180 manifest compare-and-swap updates per session, up from 7. Each CSV is about 134 rows (≈ 30 KB).
- **Manifest growth:** about 11 KB per session, so `manifest.json` grows by roughly 2.7 MB a year (from about 0.1 MB). The Historical tab loads this file, and each compare-and-swap reads it whole. If that is too much, an option is to keep the nearest weekly in the manifest and discover the other expiries by prefix listing. That changes manifest semantics, so it is not done here.
- **Feed:** about 5 extra expiries × ~81 strikes × 2 sides ≈ 800 more option symbols (Quote, Summary, Trade and Greeks events) on the existing DXLink connection. There is no new connection or feed.
- **All 15 underlyings:** up to about 15 × 7 expiries × 26 slots ≈ 2,700 CSVs per session, and the same number of index updates, spread over 15 index objects (QQQ's stay in `manifest.json`; each other underlying has one writer on its own object, so they never contend). A single `manifest.json` holding all of them would have grown about 40 MB a year; with per-underlying indexes `manifest.json` grows only by QQQ's ~2.7 MB.
- **Slot timing:** the weekly loop writes the pairs one after another, so at about 4 R2 calls per pair the last underlying's capture can land up to roughly a minute after the slot opens. Every row keeps its own quote times and the key its capture time, so nothing is misdated; the slot is still written once.
- **Feed, all underlyings:** each expiry subscribes its window × 40/33 (about ±6.7% of spot) on the existing DXLink connection, four event types per option. I couldn't count the live chains from here, so the exact symbol total isn't in this PR; the collector logs it at startup ("subscribing to … option symbols") and on each window addition. SPY, IWM and QQQ have daily expiries, so they carry the most. If the connection shows a subscription limit or lag, `WEEKLY_UNDERLYINGS` narrows the set without a code change.
- **Release:** the change is in `main-collector`'s watch scope (`tests/changed_paths.effects`: `collector_ci`, `web_ci`; `main-collector` watch, runtime and image input). **Merging restarts the collector**, so merge after the regular session closes.

## One Clock compatibility (`weekly_one_clock.py`, defined, not activated)

The new streams map onto the existing immutable publication contract (docs/ONE_CLOCK_PUBLICATIONS.md) with no new clock, timer, feed or archive inventory:

| One Clock field | Weekly snapshot |
|---|---|
| Stream | `collector-weekly-chain/<SYM>`, one per underlying (QQQ, SPY, …); descriptor `WEEKLY_DESCRIPTOR` (public, `new-york` session basis, one `chain` output, all `WEEKLY_UNDERLYINGS` as instruments) |
| `id`, `revision` | The archive key, which names the **expiry**, the trade date and the capture time; revision 1 |
| `session` | Trade date |
| `eventAt` | Snapshot capture time, the same construction-time basis as the intraday chain publication. It is not a provider event time |
| `value` | `underlying`, `expiration`, `roles`, `sessionsOut`, `dte`, `contracts`, `twoSided`, `blankBids`, `blankAsks`, `oldestQuoteReceivedAt`, `newestQuoteReceivedAt` |
| Evidence | The exact archived CSV (`collector.weekly.csv.v2`), content addressed, so every row keeps its own bid and ask times |
| `availableAt` | The commit's R2 upload time, assigned by the consumer as for every registered stream. Nothing is inferred |

`verify_weekly_collection` writes a real snapshot, projects it and commits it through the existing `PublicationLog`. It checks the entry key, the UTC millisecond `eventAt`, the session, the evidence bytes, refusal of a different value under the same identity and revision, and refusal of a key naming another expiry, or a key or rows naming another underlying. Activation is a separate step: register the descriptor on the API side, then publish after the archive write behind `ONE_CLOCK_PUBLICATIONS`.

## Coverage reporting (`research/weekly_coverage/`, offline)

- **Underlyings:** `run.py --underlying SPY` (any weekly-archive underlying) reads `raw/weekly-<sym>/` keys, checks them against that underlying's `manifests/weekly/<SYM>.json` (exported as `manifest.json`) and uses its ±5.5% window for `outside_strike_window`. Those archives start with the 15-minute collector, so every session is read at 15 minutes. QQQ output is unchanged (re-run on the Nov 30 export: identical report).

- **Cadence:** `run.py --fifteen-min-from <first full session of this collector>`. Earlier sessions are read hourly with the nearest-weekly expiry rule; later sessions are read at 15 minutes with the expanded rule. `finer_than_cadence` flags a session read as hourly that has 15-minute captures (the deploy day) instead of regridding it.
- **Rows:** the new `no_quote` state is a listed contract with blank quotes. `missing_side` is one usable side. In expanded sessions a contract absent from the rows means it was outside the window or unlisted, not stale.
- **Marks:** for each entered contract and each later hold session, the first and last usable bid (same OCC symbol), plus the per-row bid receipt time where archived.
- **Plan:** `expanded_plan` shows what the expanded set does for multi-session holds. For 2026-06-01 to 12-31: with the guaranteed weekly roles alone, all 149 entry sessions are eligible and 144 get the full 3-session window. With listed dailies, all 149 do. Under the old nearest-weekly archive it was 87 and 56, with no Thursday or Friday entry possible.
- **Inventory:** not run. Owen approved full access; the remaining block is this account's Claude Code permission for the R2 read.

## Audit findings carried into this PR

| Finding (from the hourly archive) | Now |
|---|---|
| Thursday and Friday entries couldn't be held with the archived contract | Next week's weekly Wednesday–Friday, plus 1–5 session expiries |
| Bid and ask timestamps weren't archived | Per-row, per-side receipt and provider times |
| Stale or unquoted contracts were omitted, so a missing row was ambiguous | Every window contract has a row; stale sides are blank |
| Hourly marks: next-open/close and threshold crossings resolved only to the hour | 15-minute slots; the inventory still never infers a crossing between snapshots |

## Checks

- `python tests/verify_weekly_collection.py`: 18 PASS (9 new: the expiry set incl. holidays and dedupe, one chain request for all expiries, full rows with blank stale/crossed/unquoted sides and per-side times, the multi-expiry loop with per-expiry retry and window subscriptions, the One Clock commit; and for other underlyings: own prefix, manifest, spot and ±5.5% window with QQQ unchanged and `manifest.json` untouched, the per-underlying chain request, the loop keyed by underlying and expiry on each one's own spot, and One Clock refusing a mismatched underlying).
- `node tests/capture_write_boundary.test.js`: the Worker still refuses the new `raw/weekly-<sym>/` and `manifests/weekly/` keys.
- `python -m pytest -q tests/test_weekly_coverage.py`: 11 passed (2 new: a SPY inventory with its own keys, cadence and window; the tool's window and cadence constants equal the collector's). `tests/test_changed_paths.py`: passed.
- Every collector CI step passes locally except `test_one_clock_publisher`'s two errors (Windows locking the SQLite temp file during cleanup). That fails the same way on unmodified master a094345, so it is environment-only.
