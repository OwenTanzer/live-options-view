# Options View market MCP

Start with the [current consumer guide](GUIDE.md). Call `market_tools_guide`
with `{}` on the connected server to check its own inventory. The sections
below give implementation details and historical context.

Start with the [system map](../ARCHITECTURE.md) for producers and consumers.
[ROLLOUT.md](ROLLOUT.md) and [PRODUCTION.md](PRODUCTION.md) preserve dated rollout
evidence, not a current live-service inventory. The current browser helper and calendar
home is `site/`; external documentation URLs retain their own `/docs/` paths.
For the accepted active-publication policy, see [the daily-session specification](../docs/specs/OA203_ACTIVE_LOOKUP.md#activation-policy--november-8-2026); older candidate-state statements below do not supersede it.

Read-only tools expose producer artifacts and public One Clock observations. Node 22+; no package
install, provider token, R2 credentials, scanner invocation or trading imports.
The module remains in this repository because it consumes the existing calendar,
schedule semantics and producer contracts. Its transports and tests are separate
from the Worker, collector and Crassus deployments.

## Run and inspect

From the repository root:

```sh
node --test market_mcp/*.test.js
node market_mcp/smoke.js --out fixture-smoke.json
node market_mcp/smoke.js --public --session 2026-10-02 --out public-smoke.json
```

The first smoke command generates **synthetic** artifacts in a temporary directory,
launches the actual stdio server and writes complete MCP responses. Fixture
timestamps stay unchanged, so readings become stale against the real current clock.
The public smoke is explicit and uses only anonymous reads of the fixed public R2
origin from `worker.js`. It neither configures nor reads credentials.

For a stdio MCP client, use command `node` and arguments
`["<absolute repository path>/market_mcp/server.js", "--public"]`.
Alternatively use `--fixtures <artifact-root>` with files laid out by their public
artifact keys. No fallback from fixtures to network occurs. The client flow is:

1. `initialize` with protocol `2025-11-25`; send `notifications/initialized`.
2. `tools/list`; then `discover_sources({"session":"2026-10-02"})`.
3. `market_context({"type":"call","limit":3})`.
4. `squeeze_results({"limit":3})`; inspect both success and latest attempt/status.
5. `return_rankings({"session":"2026-10-02","view":"clean","limit":3})`.
6. `result_detail({"reference":"<detail_reference from one returned row>","limit":1})`.
7. For a return path, follow `pagination.next_offset` with the **same** reference.

For the active Banana candidate, call `discover_sources` to inspect
`options_active`, then `active_rankings({"session":"current","view":"clean","limit":3})`.
The response names the selected exchange session and provisional cutoff.
Follow a returned `detail_reference` through `result_detail` for its pinned
quote path. Use `view:"all"` or `view:"qualified_ask_bid_v1"` to change the
producer ranking; use `sweep:<number>` to revisit one retained generation.
Each sweep pointer selects a digest-named immutable revision. Rebuilding the
same source and policy after local loss yields identical revision bytes.
`freshness.cutoff` reports the completed sweep age; each displayed row also
reports the age of its ranked quote endpoint. An old endpoint makes the active
view stale or partial even when the cutoff itself is recent. The 600-second
ranked-quote threshold is proposed and awaits Owen's decision. Active source rows
must match their manifest sweep interval and cannot use future or seconds-unit
bid, ask, trade or spot timestamps. Published zero timestamps are accepted only
beside a missing bid, ask or last price, and are returned as null evidence.
When the final daily summary exists, the active tool returns the final
producer product. A missing current-day snapshot never selects yesterday.
This tool is an undeployed review candidate: the producer publication gate,
remote retention policy and live client verification remain outstanding.

For One Clock replay, pass `as_of_ms` (UTC epoch milliseconds) to
`return_rankings` with an explicit session, or to `active_rankings` with a
session and sweep number. The pinned sweep path skips moving latest/attempt
pointers. Each required body must have qualifying evidence for that exact
revision, including later detail pages. For the fixed public archive, the R2
HTTP response must supply one strong ETag and a Last-Modified date; the conservative
availability bound is the following whole second. The producer’s own
`published_at` can precede the upload. The envelope carries per-member
digests, availability bounds and the latest bound of the selected members.
A rebuilt or untimed revision yields a coverage gap. Filesystem modification
times have no publication meaning. Active ranks measure freshness against the
chosen cursor, while final ranks remain retrospective. Omitting `as_of_ms`
preserves the existing tools’ behavior.

The smoke client includes standard `_meta` and verifies text/structured results
agree. Stdout contains only newline-delimited JSON-RPC server messages.

## Local Streamable HTTP

```sh
node market_mcp/http.js --public
```

This listens at `http://127.0.0.1:8765/mcp`. Use POST with
`Content-Type: application/json`, `Accept: application/json, text/event-stream`
and, after initialization, `MCP-Protocol-Version: 2025-11-25`. The stateless
transport returns JSON for requests and HTTP 202 for notifications; GET/DELETE
return 405. No SSE stream or MCP session identifier is required. Evidence
references are retained in the one process and expire after fifteen minutes.
The three HTTP integration tests exercise initialization, discovery, query and
detail over an actual loopback socket.

The local CLI binds to loopback. The hosted entry point in `production.js`
adds authentication and shared request limits. See the dated
[production notes](PRODUCTION.md) and [readiness notes](READINESS.md) for
historical context. Check the connected server for its actual inventory.
The protocol follows the
[MCP stdio and Streamable HTTP transport specification](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports).

## Tools and evidence

| Tool | Existing products and supported scope |
| --- | --- |
| `one_clock_observations` | [One Clock timeline](../docs/ONE_CLOCK_OBSERVATIONS.md). One public, same-contract GET in public mode. The successful `structuredContent` and text JSON match the API page. Use the same scope and limit with `pagination.next` as `cursor`. Restart on `snapshot_changed`. Local artifact mode never contacts the service. |
| `discover_sources` | Dataset capabilities, units, filters, limits and read availability for supported probes. Optional return session. Check `feed_health` for cadence and the selected tool for actual coverage. |
| `market_context` | Optional `underlying` (`QQQ` default, or `SPY`; #121). QQQ reads `intraday/latest.json` (dataset `qqq_snapshot`), SPY reads `intraday/spy/latest.json` (dataset `spy_snapshot`). Returns `requested_underlying` and `actual.underlying`, the underlying block and a chain page filtered by expiry/type/strike/OCC contract. The payload's symbol, `underlying_market.symbol` and every contract root must match the request or it fails as `symbol_mismatch`; an archive locator outside the requested underlying's layout fails as `incompatible_schema`. Unsupported symbols, a contract for the other underlying, or a missing SPY publication return explicit errors; QQQ is never substituted. Detail references keep the originating underlying and snapshot. |
| `monitor_bundle` | `partial_change_reasons` groups symbols with the same caveats. Stale observations retain their price and date or time, with change fields withheld. The bundle includes compact prices for up to 20 overview symbols (18 by default), status and expected activity for all ten feeds, renamed or retired symbols and remaining daily requests. Use `market_overview` for volume and full per-symbol provenance. Use `feed_health` for health alone. The whole reply, text and structured content together, stays under 32 KB; details left out to keep it there are named in `trimmed`, and an answer that still cannot fit is an explicit `excessive_response` error. A distribution is added back to a move only when both prices are known to be unadjusted, otherwise `percent_reason` says why not. Reads the 12 health files once each plus the price strip under the same byte and time limits. The chain_collector row carries its full detail. The price_lane status and feed_counts still reflect the strip, with the separate heartbeat in price_lane.collector_health. Both collector records include detail.last_error when available. Either a strip or heartbeat fault flags price_lane in needs_attention. |
| `squeeze_results` | Scheduled `latest.json`, `latest-attempt.json`, `latest-schedule.json`; uses the existing exported XNYS calendar and `formatSqueezeScheduleStatus`. `runs` compares last success and latest attempt (run ID, status, schedule/acquisition/publication times, eligible/excluded denominators, `attempt_relation`); `rows_basis` names the run the rows came from. `run=latest_attempt` reads that attempt's own manifest and `results.json` (digest-verified), pages every row (eligible by producer rank, then excluded) and reports `reconciliation` against its coverage counts. |
| `crypto_snapshot` | Reads `crypto/latest.json` (dataset `crypto_snapshot`): up to 50 coins by market-cap rank with per-coin source, as-of time and freshness, the read-only trend-pattern section and the market block (total cap, BTC dominance, Fear & Greed). Filters: `symbol`, `source`, `limit`, `offset`. A row whose `price_basis` disagrees with its `source` fails closed; a missing source is `source_unavailable` with a null price, never a substituted one. Does not change `market_context`'s QQQ/SPY-only contract. |
| `return_rankings` | One exact date's `summary.json` and bounded shortlist: legacy `leaderboard.csv` for all/clean, or `qualified_ask_bid_v1.csv` for `view: "qualified_ask_bid_v1"`. Preserves producer ranks, policy, reasons, underlying/type filters, and pagination. Older sessions report the qualified view as unavailable. |
| `active_rankings` | Current or explicit XNYS session's immutable, producer-built cutoff generation. All/clean/qualified views, bounded filters and explicit retained sweep selection. Provisional state, cutoff, cadence and newer attempts stay visible; a final daily result uses the final path. Requires producer publication, currently disabled. |
| `window_rankings` | One explicit #130 window (`oa203/windows/oa203-windows-v1/<kind>/<window_id>/`): `summary.json` plus the per-basis `rankings.csv` shortlist (at most 200 rows per basis, ranks cut after full-universe ranking) and the `paths.csv.gz` full path record. Basis `mid`/`exec`/`qualified` (default `qualified`); tops differ by basis. `final` serves rows, `partial` serves rows with its reasons, `in_progress` returns the summary only (no exit is invented), an unknown policy or state is `unsupported`, a missing window is `missing`. Pinned detail verifies the summary/rankings digests and the matching paths row. Weekly detail streams the complete gzip through a bounded scan, retains the selected contract row, and verifies its compressed digest against the publication pointer when present. |
| `market_overview` | #132 exact-100 registry from `market_data/overview/universe.json`, consuming the existing `intraday/prices.json` artifact (v2 or legacy). All 100 configured members remain visible even without prices; all 100 are enabled; unavailable providers remain explicit missing rows. Source-dependent yen identities and ETF identities are preserved. V2 observations/references retain dates, timezone, precision, sessions, adjustments, acquisition and failed-refresh evidence; arithmetic uses the normalized exact pair. Legacy producer percentages remain partial and receipt-only evidence is never live. Unresolved/rolled futures cannot acquire comparable changes. Filters: `asset_class`, `symbols`, `sort`, `limit`, `offset`. |
| `overview_history` | How up to 20 strip instruments moved over 1 to 600 minutes, from `intraday/overview_history_v1.json`, which `market_data/overview_history.py` builds from the existing strip. Points carry the provider event time, or the collector receipt time with `time_basis: collector_receipt` when the provider gave none. `earlier_half` and `later_half` show whether a move sped up. Daily bars never become points. A session is complete so far only if it was sampled from the open to the newest sample, or to its close (13:00 on an early close). Answers `missing` until the file is published; the producer is staged and nothing starts it. |
| `nasdaq_snapshot` | Latest NASDAQ-100 snapshot (`nasdaq/latest.json`, `schema_version=1`): 101 listings plus the NDX index block, per-stock news and 1h/7d changes. Read `price_provider`, `price_basis` and `provider_observed_at` together. Row and index freshness use provider time at query, unknown if untimed. The envelope checks the page including NDX and file age. `receipt_freshness` ages the file separately. Chart-page titles are excluded and counted. Stock pace uses independent Yahoo minutes. Shortened, duplicate or unverified baseline sessions withhold the whole ratio because separate daily totals are unavailable. The index market status uses the regular-session calendar at query. Original assessments remain in `freshness_at_capture` and `market_status_at_capture`. Breadth is null without measured changes. Details retain the original row assessment. Nasdaq stock moves can include after-hours trades. Nasdaq index changes use the regular session. A labelled Yahoo regular-session fallback has no `percent_change`. Source-unavailable stocks carry null price fields. Filters: `symbols`, `sort` (`strip`/`percent_desc`/`percent_asc`), `limit`, `offset`. |
| `feed_health` | The collector’s `stream_symbols_without_last_or_bid` replaces `symbols_without_data` and covers only that stream. Daily closes can still appear in market_overview. One row per monitored feed (main collector, QQQ and SPY chains, price strip, QQQ trades, return scanner, Nasdaq, crypto, News index, scheduled squeeze scan) with `ok`, `idle` (market closed, latest session present), `pending`, `degraded` (current but the producer reports a fault, or the file holds no usable rows or is missing some), `late`, `missing`, `failed` or `unknown`, plus evidence time, basis, cadence and reason. Takes no arguments and reads at most 12 fixed files. `attention` lists every feed that is not ok, idle or pending. `request_allowance` reports the hosted service's shared daily allowance and is null elsewhere. Early-close days become `unknown` once a feed ages, because the shared calendar has no closing times. News is judged by its build time from the separate News bucket index; its pages are not readable here. |
| `order_flow` | QQQ option trades from `order-flow/qqq/v1/recent.json`: session call and put volume, inferred buy/sell sides, put/call volume ratio, and direction over the last 5, 15, 30 and 60 minutes taken as differences between the producer's own once-a-minute samples. A missing sample makes that window `unavailable`; a collection gap inside it, or a starting sample the producer marked incomplete, makes it `partial` with the reason; nothing is interpolated. Only sides set against a quote at most five seconds old count toward direction. Dollar premium exists only for the newest trades (`latest_trades`), because the producer publishes no session premium. Contracts page by `volume` or `strike`. Raw prints are never returned. |
| `volume_pace` | Share volume against its usual pace. Pass a single ticker in `{"symbols":["SPY"]}` or use the legacy `{"symbol":"SPY"}`. Omit both for QQQ. Both names together, nulls, unsupported tickers and arrays of any other length fail before a read. QQQ and SPY: 15, 30 and 60 minutes and the day so far, from the collector's 5-minute baselines (`baselines/*_rvol_buckets.json`) and its immutable per-minute records (`publications/v1/collector-chain/`), each checked against its published checksum. Uses at most 12 reads. Every row lists its baseline dates and each excluded date with the reason; early closes are always excluded. Freshness is judged from the time of the reading itself; without one it is `unknown`. Nine ETFs come from `etf-volume/v1/latest.json`, which `market_data/nasdaq_collector/etf_volume.py` builds; that is staged, so they answer `missing` for now. |
| `qqq_term_structure` | At-the-money IV, 25-delta put and call IV and 25-delta skew (put minus call) for each published QQQ expiration after today, from the collector's chain files (`manifest.json`, `raw/weekly/`). `expiration` plus `history_days` (1..8) returns the last capture of each recent day. IV is computed from two-sided quote midpoints with the put-call-parity forward, because the feed's IV column assumes a zero interest rate and has no timestamp. Each level names the strikes and oldest quote time behind it; an unbracketed level is null. Both sides of every quote used must be at most two minutes old at the file's capture time; otherwise that level is null with a `_stale` reason. `latest` rows carry their own freshness, the slowest expiration decides the overall one, and history rows are marked `historical`. Captures without quote receipt times (before December 2026) are `unavailable`. Missing tenors are listed under `coverage.missing_tenors`. See the capture clocks below. |
| `qqq_hedge_cost` | Bid, ask, midpoint, spread, receipt times, IV and delta of the at-the-money, about 25-delta and about 10-delta QQQ put and call, for the same-day, next-session and nearest weekly expirations, or one published `expiration`. IV and delta use the `qqq_term_structure` solver, never the feed's columns. Expiry is 16:00 ET, or 13:00 on a verified early close; an expiration outside the published calendar is withheld. A missing, one-sided, crossed, untimed or stale quote is null with a reason. Same-day minute JSON requires the explicit DXLink mapping and two provider observations no later than their respective collector receipts or capture. The older observation must be within 120 seconds of capture. At query the minute result ages after 300 seconds. Stale ATM clocks remain visible. Legacy snapshots only show published ATM sides separately. A weekly expiration with a current-day CSV continues to use its receipt clocks. At most 4 reads. See the capture clocks below. One- and three-month expirations require published captures from the opt-in `market_data/live_market/far_tenors.py` worker. |
| `treasury_curve` | Official U.S. Treasury daily par yields, 1 month to 30 years, for up to 40 published days, with daily changes and 2s10s, 5s30s and 3m10y spreads (`intraday/treasury_curve.json`). The source, series, unit and time zone must match the collector's exactly, and an impossible date, one after its acquisition or after today in New York, or an acquisition in the future is refused. End-of-day dated values, not live yields; `missing` until the collector change that publishes the file is deployed. |
| `theme_watchlist` | `theme-watchlist-v1`, at most 20 symbols: AMAT, ASML, LRCX, KLAC, TSM, CCJ, CEG, MP and CRML to start. Price with source, basis and observation time, change from the previous close, dated 5-day, 20-day and 52-week context, and volume pace. A price needs a known source with its own basis, and times in order: observed, received, then file written. A bad previous close withholds the change and keeps the price. Reads `theme-watchlist/v1/latest.json`, built by `market_data/theme_watchlist/fetcher.py`; that is staged, so the tool answers `missing` for now. `market-overview-100-v1` is unchanged. Adding a name is a reviewed change to `market_data/theme_watchlist/watchlist.json`. |
| `result_detail` | Retained snapshot JSON row; exact squeeze run's manifest/results/normalized inputs; selected return contract from bounded sweep pages with producer calculation cells/flags. Window rows pin the summary/rankings and verify the matching paths row. |

The qualified return view's provisional thresholds and evidence rules are in
[OA203_QUALIFIED_ASK_BID_V1.md](../docs/specs/OA203_QUALIFIED_ASK_BID_V1.md).
The qualified view and SPY market_data/live_market/website are now on `master`; the collector
deployment succeeded. The draft SPY MCP work is based on `master` and has not
been merged or deployed. Fixture coverage here exercises both capabilities
together. A live SPY snapshot and client access to a deployed SPY MCP endpoint
have not been verified.

Overview coverage reports the full configured denominator independently of filters and pagination, with `full_universe` and matching-row `available_prices`, `missing_prices`, `ok_changes`, `partial_changes`, `unavailable_changes`, `numeric_changes` and `live_rows`. Missing selected members produce named gaps; the four unselected US cash benchmarks are separately marked `outside_selected_universe`. Default ordering is registry order; percent ordering operates before paging and uses deterministic label ties with unavailable percentages last. Each page carries the artifact digest: successive requests can observe different latest artifacts, so percentage pages are comparable as one snapshot only when those digests agree. Retained details preserve the exact originating observation/reference pair and freshness, without refetching the moving artifact. The unchanged 64-reference cache can evict early row references while paging all 100; clients repeat the query after explicit eviction.

V2 daily bars retain their provider date/timezone and `daily_bar_close` basis, which may be a forming bar and is not an official session close. No timestamp is synthesized; intraday age is null and observations more than one calendar day old are conservatively stale without asserting an unverified holiday calendar. Event freshness uses provider `observed_at`, not `quote_ts`, and live requires a recent DXLink event in a reviewed US-equity or continuous-crypto window. Other calendars remain unknown. Reference date/precision/zone, session or adjustment uncertainty produces partial numeric comparisons; identity, source, symbol, adjustment conflicts or future dates withhold them. Negative commodity prices require the same explicitly resolved contract symbol, expiry, root and exchange on both sides. This is fixture-validated implementation, not deployment or provider-entitlement evidence.

Every result carries dataset/envelope schema, requested filters, actual identity,
retrieval time, source locators/links and retrieved digests, supplied producer
times (missing ones are null), units, coverage/status/warnings/errors and
pagination. Availability and freshness are separate: a last successful squeeze
is available while its freshness is stale and a newer failed/partial attempt is
visible. Exchange closures and calendar expiry follow the existing display
contract; no inferred weekday scheduler is added.

Detail source entries carry `retained: true` for evidence saved by the originating
query and `retained: false` for evidence fetched for this detail request. Each
source retains its original retrieval_time; envelope retrieval_time is response
assembly time, not a new market observation or network fetch. Repeating detail
does not relabel or mutate originating-query evidence.

Snapshot detail retains the queried row/readings even after `latest.json` advances;
its full-JSON digest does not verify its archived CSV. Squeeze detail validates
the manifest digest against the queried pointer and the two **read** members
against that manifest; it does not claim full-archive verification. First-seen
metadata remains exactly producer supplied, including nulls and false values.

OA-203 ranks, flags and calculation inputs are preserved as producer CSV cells
(strings, with empty cells null). Ranking follows existing ordinal rank values;
there is no recalculation or re-scoring. Summary/leaderboard digests are checked
before/after rankings and compared again for detail. Detail also checks before/
after manifest digests. A detected change returns `source_changed`, not a mixed
path. This is observed-change detection, **not atomic revision/checksum assurance**:
the producer has no immutable session generation or per-sweep checksums in these
products. Session open/close are exchange boundaries, never acquisition times.

Returns remain sampled, midpoint/ask-entry-bid-exit/trade-bar bases remain
distinct, and no measure asserts achievable fills. Quote paths are paged by
manifest sweep rather than exporting all daily contracts. Missing/failed/empty
selected-chain pages and damaged/oversized members are explicit partial detail.
Raw trade-bar drilldown and the full `contracts.csv.gz` universe are deferred.

### QQQ capture clocks

For both QQQ tools, compare each row's `capture_age_seconds` (time since the file capture) with `age_seconds` (time since the oldest input used). A null age means no usable clock. A recent request cannot refresh either clock.

- CSV rows use `collector_receipt`. The expected regular-session capture interval is 900 seconds, or 3600 seconds for expirations more than 14 calendar days from the capture date. At query time the corresponding freshness limits are 2400 and 5400 seconds based on the remaining days. A 53-minute-old hourly row can therefore be fresh even though the provider quote age is unknown.
- The latest term structure excludes same-day. History rows remain historical. Hedge cost can use the current day's weekly CSV on expiry day. Otherwise the same-day minute path uses `provider_event` and requires both observed sides and valid receipts. Without usable inputs the age and time basis are null and derived quotes are unavailable.

## Bounds and failures

| Bound | Value |
| --- | --- |
| Rows per page / offset | 1..50 / 0..10000 |
| Session | One real date, 2020..2100; no multi-date search/fallback |
| Artifact / expanded gzip | 4 MiB / 48 MiB |
| Total query bytes / source requests / deadline | 64 MiB / 12 (monitor_bundle alone adds one fixed price strip read) / 15 seconds |
| Detail quote page | At most 6 sweeps; reduce limit if byte cap is reached |
| Serialized result | 256 KiB, before text/structured duplication |
| Input frame/body | 16 KiB |
| Retained references | 64 / 16 MiB serialized, fifteen-minute expiry, oldest evicted |
| Artifact parsing | Incremental JSONL; physical line/record/cell bounds in [PRODUCTION.md](PRODUCTION.md) |
| Stdio queued / HTTP active requests | 16 / 4 |
| HTTP body acquisition | 5 seconds |

Schemas disallow unknown filters. Validated symbols, dates and opaque references
cannot select account/admin/trade routes, private archives, URLs, bucket keys,
shells or arbitrary origins. Reads use hardcoded artifact families or the exact public observation route on
`https://options.moopertonic.net/api/one-clock/observations/v1`. Redirects are refused. Local artifacts use canonical containment checks to reject symlink
escapes. Retrieved strings are data; nothing evaluates or executes them.

Typed errors include `invalid_filter`, `invalid_reference`, `missing_artifact`,
`incompatible_schema`, `upstream_failure`, `upstream_timeout`, `rate_limited`,
`excessive_request`, `excessive_response`, `excessive_or_malformed_artifact` and
`source_changed`. A detail reference may expire or be evicted: repeat its bounded
originating query. No zero substitution or automatic alternate-session search.

An absent publication is an answer, not a failed call: `status: "missing"`,
`availability: "missing_publication"` (the `discover_sources` vocabulary) and a
`missing_artifact` error record, with MCP `isError: false`. Only `status:
"failed"` sets `isError`. Snapshot `result_detail` returns the same `readings`
shape as `market_context`, including `field_freshness`, aged at the detail's
retrieval time. Return-ranking `coverage.status` covers session-level checks;
`truncated_sweeps` and `final_sweep` report a sweep cut short (normally the
last, at the close), with a warning.

## Producer boundaries

Shared reference OI skew (formerly listed as `shared_reference_OI_skew` in
`unsupported`) is available through `one_clock_observations` as `source: "skew"`
for QQQ, SPY and IBIT when a retained native chain publication contains a
qualified reading. Check the value and source coverage for gaps. The latest
`market_context` snapshot does not expose this reading.

For replay, use `availableAt`. The latest `market_context` snapshot timestamp
records collection. For the last successful run in `squeeze_results`,
`producer_times.publication` and candidate `first_seen_at` reflect pointer
write attempts. Neither establishes replay eligibility. Shortlist changes
qualify only once the successful publication receipt, commit marker, manifest
and results are all available.

#107 owns shared-reading publication. Merged #116 preserves Crassus lineage.
Shared PCR/max-pain, historical VWAP/RVOL, account trading momentum and
buy-only Black-Scholes are explicitly unsupported. Results describe OI lag,
ambiguity between zero and missing values, approximate VWAP, missing Greek
and quote timestamps, and historical or sampled coverage.

Source contracts: [inventory](../site/plans/2026-09-market-reading-inventory.md),
[ownership](../site/plans/2026-09-market-reading-ownership.md),
[squeeze display](../site/plans/2026-09-scheduled-squeeze-display.md),
[squeeze archive](https://github.com/OwenTanzer/short-squeeze-scanner/blob/main/docs/archive-contract.md),
[OA-203 returns](../site/plans/2026-09-options-return-scanner.md).



### Reader release identity

Pass the reviewed 40-character lowercase source commit as both Docker
`--build-arg SOURCE_SHA="$SOURCE_SHA"` and the OCI label
`--label "org.opencontainers.image.revision=$SOURCE_SHA"`.
Run `bash market_mcp/verify-image.sh "$image"` before publication. A labeled
image with a different or missing stamp fails verification. Unversioned local
builds return null. The interface hash covers the registry and guide text
independently. The pinned publisher requires a separately reviewed source,
tree, closure and interface update plus this build argument before release.
