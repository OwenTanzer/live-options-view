# Market snapshot collector

The collector acquires tastytrade/DXLink market data and publishes the QQQ/SPY
snapshots consumed by the website and Market MCP (Model Context Protocol).
Run `python -m market_data.live_market` from the repository root;
[__main__.py](__main__.py) delegates to [runner.py](runner.py).
Railway service `live-options-view` uses that command, the
[shared Python image](../../deployment/python/README.md), no cron and restart policy
`NEVER`. Build/start/watch settings are service-managed.
Crassus is a separate deployable with its own dependencies and strategy state.

## Follow the implementation

| Responsibility | Source |
|---|---|
| Session startup, threads and shutdown | [runner.py](runner.py), [sessions.py](sessions.py) |
| Read-only OAuth and token refresh | [oauth.py](oauth.py) |
| Streaming subscription and event ingestion | [feed.py](feed.py), [chain.py](chain.py) |
| Snapshot construction and underlying-market readings | [market.py](market.py) |
| Pure VWAP, RVOL and momentum calculations | [market_signals.py](market_signals.py) |
| Price publication and yfinance fallback | [prices.py](prices.py) |
| Process-local live-quote service | [quotes.py](quotes.py) |
| Restart state, health and weekly archives | [state.py](state.py), [health.py](health.py), [weekly.py](weekly.py) |
| Optional EIA forecast and vintage comparison | [steo.py](steo.py), [crude_calibration.py](crude_calibration.py) |

## What the outputs mean

- `intraday/latest.json` and `intraday/spy/latest.json` hold separate underlying
  snapshots. A missing SPY reading must not substitute QQQ. See the
  [SPY contract](../../docs/specs/SPY_COLLECTION.md).
- Snapshot open interest is prior-day settled information. Volume and volume
  changes provide intraday activity; they do not measure newly opened positions.
- DXLink option symbols preserve decimal strikes (e.g. `.IBIT261229C26.5`).
  Validate the supplied streamer symbol against the contract before subscribing.
  A missing Summary OI or Trade day volume stays null in JSON and blank in CSV.
  Explicit zero is a count. Volume delta requires consecutive nondecreasing
  observations. Incomplete OI suppresses reference PCR and max pain, and
  suppresses reference skew when the missing leg is inside its band.
  Treat pre-fix fractional rows with zero counts and no prices as suspect.
  Preserve the archive and flag affected analyses before interpreting them.
- VWAP (volume-weighted average price) uses sampled underlying prices weighted by
  cumulative-volume changes. It is an approximation, not a trade-by-trade tape.
  RVOL (relative volume) compares cumulative session volume with historical
  readings in the same time bucket; insufficient history is an explicit state.
- Snapshot time, provider observation time and retrieval time are distinct.
  Partial-session and stale-data metadata affect how a reading should be used.
- Every archived `snapshot_*.csv` gets a durable sidecar
  `snapshot_*.provenance.json` (`snapshot_provenance.v1`) recording
  `constructed_at`, `archive_uploaded_at`, `latest_published_at`,
  `publication.status` (`published`, or `archived_unpublished` with a reason),
  the CSV object key/row/column counts, and the selected underlier's
  `price_basis`, `collector_received_at`, `provider_observed_at` (null when
  unknown), `freshness`, and contributing bid/ask/last times — including why a
  midpoint was rejected. The CSV keeps its existing columns; readers that only
  know the named values are unchanged, and a missing sidecar means unknown
  provenance. A midpoint is stamped with the *older* contributing side's
  receipt and only when both sides carry one, so a fresh ask cannot rejuvenate
  an older bid or an old last trade. Historical CSVs written before the
  sidecar have no recoverable per-price provenance and are not backfilled.
- `intraday/latest.json` and each provenance sidecar carry `market_readings`:
  six `market_reading.v1` **reference** readings (VWAP, RVOL, reference
  momentum, put/call open-interest ratio, max pain, and the fixed 2%
  near-money OI skew) computed from the same board and underlying-market
  values the strategies see. They carry units, effective calculation
  parameters, the exact snapshot identity, freshness and explicit
  missing/zero semantics, and exist without any bot. A
  `market_readings_digest` (canonical SHA-256) lets a Crassus decision record
  join the exact observation by key and digest instead of a mutable
  `latest.json`; replay is `research/market_readings_series.py` over the
  sidecars. Reference readings never feed a strategy decision; account
  thresholds, baselines, bands, trading momentum and the buy-only
  Black-Scholes annotation stay bot-local.
- Live bid/ask requests use the in-memory quote server through the Worker's
  `/api/live-quotes` route. That transport does not write an R2 object. Stored
  snapshots support other readings and recovery; they are not the live quote feed.
  The ticker's quote_ts and collector_received_at follow its selected input.
  Last trades keep their own receipt. A midpoint requires both receipts and
  uses the older one. observed_at stays null without the provider time for
  that input. Check each contributing receipt and provider clock independently.
  Any known old or future input marks the selected DXLink row stale, including
  a midpoint whose other provider clock is missing. In-memory fallbacks retain
  the individual clocks for age checks without changing the published fields.
  Read-time checks only affect response copies. Absence of the flag does not
  certify freshness. Ticker fallback and the option session
  remain independent. Price health counts the rows in the last published
  payload, including missing prices. Only provider-timed DXLink crypto
  observations can seed new rolling reference samples.
- Weekly archives produced here are separate from Historical's daily archive
  pipeline. Updating weekly manifest metadata does not advance its `dates` list.
- The weekly archive (`raw/weekly/<EXPIRY>/qqq_chain_<TRADE>_<HHMMSSffffff>.csv`)
  writes one snapshot per collected expiry per 15-minute regular-session slot,
  from the open, following early closes (hourly before this change; old keys
  keep their own cadence). The collected expiries are the nearest weekly (as
  before), every listed expiry 1–5 exchange sessions out and, Wednesday to
  Friday, next week's weekly, each once (`chain.collection_expirations`).
  Each expiry samples its own feed state and time together before archive
  I/O. Storage latency can delay the next observation, but the key and quote
  freshness always describe the slot of the observation that was taken.
  Every contract within ±`STRIKE_WINDOW` of spot gets a row. The 18 pipeline
  columns come first and are unchanged; `BidReceivedAt`/`AskReceivedAt`
  (collector receipt, the freshness basis) and `BidObservedAt`/`AskObservedAt`
  (provider quote time, blank when not sent) follow. A stale, unavailable or
  crossed side is blank with its times, so a blank row is a listed contract
  without a usable quote. Expiries other than the nearest weekly subscribe only
  a window of ±(`STRIKE_WINDOW` + `WEEKLY_SUBSCRIBE_MARGIN`) strikes around a
  fresh spot. The One Clock mapping is defined in
  [weekly_one_clock.py](weekly_one_clock.py) and is not activated.
- The same weekly archive runs for every underlying in `WEEKLY_UNDERLYINGS`
  (default: QQQ, IBIT, SPY, SLV, DRAM, USO, NVDA, GOOGL, IWM, AAPL, MSFT,
  AMZN, META, TSLA, GLD). QQQ's keys, manifest and window above are unchanged.
  Each other underlying writes
  `raw/weekly-<sym>/<EXPIRY>/<sym>_chain_<TRADE>_<HHMMSSffffff>.csv`, indexed in
  its own `manifests/weekly/<SYM>.json` (`underlying`, `weekly_expirations`,
  compare-and-swap like `manifest.json`), so `manifest.json` does not grow with
  them. Its strike window is ±`WEEKLY_WINDOW_FRACTION` (5.5%) of its own fresh
  spot, and all its expiries, including the nearest weekly, subscribe only
  that window × 40/33 on the existing connection. Optional chain discovery
  runs in the background after the live feed starts, and each underlying can
  begin archiving as its result arrives. QQQ's legacy nearest weekly can
  archive during discovery when available. An absent or unusable nearest
  weekly does not prevent collecting other valid QQQ expiries. Setting
  `WEEKLY_UNDERLYINGS=QQQ` on
  the collector turns the others off without a code change.

Follow a displayed reading using the [walkthrough](../../docs/WALKTHROUGH.md).
At startup, only OAuth/quote-token gateway errors (502, 503, 504) and
connection/timeouts retry after 5 minutes, then 15, then up to eighteen
30-minute waits within the same exchange session. No captures or writes
are replayed. Challenges and rejected grants never enter this retry loop.
An explicit invalid grant blocks further refreshes on the shared token
manager until replacement. Price health reports `grant_rejected` without
a scheduled retry when the lane cannot start.

A successful upload does not establish price freshness. Compare
`latest_price_observed_at` in price health with the current clock and the
120-second limit. `feed_stale` on the strip describes publication time only.
Fresh aggregate data does not establish freshness for an individual ticker.

The [OAuth operations reference](../../site/tastytrade-oauth.md) covers credential
provisioning; credentials do not belong in documentation or logs. Fixture checks
are inventoried in [Collector CI](../../.github/workflows/collector-ci.yml).
Historical design details remain linked from [documentation history](../../docs/HISTORY.md).

## One Clock immutable publication

`ONE_CLOCK_PUBLICATIONS=enabled` opts the existing snapshot writer into
[`one_clock.py`](one_clock.py) and [`publications.py`](publications.py). It writes
verified immutable evidence, an intent and a sequential commit before updating
the existing latest view. A failed commit leaves latest unchanged and records an
explicit provenance gap. Native publication does not add a feed, timer or thread.
The dedicated S3 transport has bounded requests/time and socket timeouts; latency
and failure counts are logged without payloads. Other collector transports keep
their existing configuration.

The compatible API and reviewed migrations must precede producer enablement.
The continuous price lane makes a watched merge/redeployment a real service
replacement even outside equity hours. Verify provider triggers, build manifest,
replacement timing and capture gap before claiming a completed rollout. See
[publication and handoff contract](../../docs/ONE_CLOCK_PUBLICATIONS.md) for
identity recovery, cross-language validation, source composition and rollback.

## Private Bitcoin monthly quote lane

[btc_options.py](btc_options.py) optionally shares the continuous price-lane feed.
It has no archive writer and is disabled unless `BTC_OPTIONS_ENABLED=1`. Read the
[product source and continuity gates](../../docs/BTC_PAPER_OPTIONS.md) before enabling;
fixture coverage does not establish account coverage or audience display rights.

Untimed BTC option sides require a post-baseline price or size change observed on
the existing connection; snapshots, unchanged repeats and reconnect replay do not
start an execution clock. [btc_quote_clock.py](btc_quote_clock.py) keeps this
process-observed clock separate from source and receipt timestamps, invalidates
it across connection epochs, and supplies counts-only raw time-field diagnostics
on the private BTC route. No added connection, subscription budget, public data
route or archive writer is involved. See the product guide for limits and the
collector/API/asset rollout order; old API/UI revisions cannot use this fallback.

## Minute capture and One Clock recovery

All enabled chains share the feed snapshot and capture time taken at the start
of a cycle. The next capture targets the next wall-clock minute. If an overrun
crosses a minute boundary, the next cycle captures the current feed immediately.
Health counts a snapshot after the CSV upload; latest-view uploads retain their
own success counter. An unobserved minute remains missing.

With One Clock enabled, acquisition stages the exact payload, sidecar and CSV
digest in R2 under `collector-pending/v1/<symbol>/`. A single background worker
per symbol recovers the oldest pending item, verifies the archived CSV, and
commits the existing immutable UUID before conditionally advancing latest. The
worker retires the pending copy only after an exact sidecar readback
(one bounded GET outside the immutable commit budget). Recovering a
leftover local input requires an exact queue readback or a matching
final sidecar, validated entry and both digest-verified evidence blobs.
A changed attempt clock is accepted only on reconciliation of an existing
job and must be UTC between capture and verification. Ambiguous failures
retry from exact bytes with exponential delays up to 60 seconds. Each immutable
attempt has a 20-second cooperative budget, at most 40 requests, and bounded
socket timeouts. A permanently invalid item holds that instrument's publication
queue; capture continues. The pending key in logs identifies the instrument.
Only the active producer may own these writes. A rollback stops the new workers
and leaves any outstanding R2 items for later recovery.

Retain the observation timestamp for market chronology. Queued readings have a null
publication stamp. On the first worker attempt the queue durably freezes its
timestamp before preparing immutable bytes. The prepared reading stamp is the
first attempt, including on delayed retries. The research export reports the
confirmed latest publication time for queued readings, or null until confirmed. Use the immutable entry's R2 upload
time for native availability and the successful latest write recorded in the
final sidecar for compatibility-view availability. A pending sidecar establishes
archive capture only.

QQQ snapshots also publish `underlying_market.momentum_windows`. The 5m, 9m,
15m, 30m and 60m windows use regular-session spot receipts available at snapshot
construction. The session return uses the provider's dated opening price.
Each result includes its status, percent return, direction and anchor time.
Short-window anchor overshoot is capped at half the window or the legacy
ten-minute maximum, whichever is smaller. Missing, stale or warming observations
have no return. The preexisting one-hour signal and its log remain compatible.

### Optional QQQ monthly archive

Only `FAR_TENORS=1` starts this worker, from successful weekly QQQ discovery.
It reuses that response and the session feed. No added broker HTTP lookup.
The first regular slot starts at 09:37:30 Eastern, then hourly. Allow up to
200 additional option symbols per feed (800 event pairs), retained on reconnect.
A larger cumulative window stops this worker for the session. Four attempts per
expiration per slot include warmup. Expect at most 14 CSVs in a normal session
plus index updates and retries. Missing captures remain gaps. Check both expiry
prefixes and the weekly manifest after warmup. Deployment and enabling require
collector coordination. Removing the flag at replacement disables future runs.

### DXLink channel 1 option delivery

[Streaming limits](https://developer.tastytrade.com/docs/concepts/streaming/)
are 10,000 changes per minute and 25,000 subscriptions per session. The
option feed counts event/symbol pairs. It permits 8,000 per rolling 61 seconds
and up to 24,000 per connection, including 800 reserved for the two monthly
windows. After the startup burst reaches 6,500 pairs, further batches of
at most 200 wait two seconds apiece. The rolling budget survives reconnects.
A capacity-limited tail stays pending. No existing contract is evicted.

In intraday/health.json, feed.channel_one_delivery reports local sends,
pending work and distinct event/symbol pairs seen since connection. A quiet
pair may be subscribed. An observed pair need not be fresh. Use the quote
receipt and observation timestamps for freshness. Channel 1 subscription
rate errors leave acceptance uncertain until reconnect. After 61 seconds
without another such error, only unsent changes resume. There is no batch
identifier to safely replay ambiguous writes. Check actual expiry coverage
and blank quote sides even when the feed is connected and the queue empty.

Startup windows report their own pending and sent pairs. Unrelated weekly
backlogs do not block a delivered SPY window. On reconnect each window waits
for its own writes again. Optional BTC quote additions and removals share
the channel 1 change budget and backoff. A deferred reset uses the latest
requested set, including replacements made during the wait.
