# NASDAQ-100 snapshot collector

Hourly snapshots of the NASDAQ-100 listings plus the NDX index, from
public sources only — no account, no auth. Publishes `nasdaq/latest.json`
and its `snapshot_provenance.v1` sidecar `nasdaq/latest.provenance.json`
to R2 (opt-in `--publish`).

Run from the repository root:

```sh
python -m market_data.nasdaq_collector universe
python -m market_data.nasdaq_collector collect --out nasdaq-out
python -m market_data.nasdaq_collector collect --publish   # opt-in R2 write
```

## Sources

| Data | Provider | Notes |
|---|---|---|
| Prices, day range | Nasdaq official quote API (`api.nasdaq.com/api/quote/<SYM>/info`), browser-style User-Agent | One request per listing plus NDX; day range from `keyStats.dayrange`, falling back to the latest Yahoo daily bar. Each quote carries a last-trade timestamp (`primaryData.lastTradeTimestamp`); freshness is measured from it when present — date-only stamps (as published for NDX) fall back to collector receipt. Market cap is not in the quote response; it comes from one `list-type/nasdaq100` request per run (same official source as the universe) |
| Candles | Yahoo Finance chart API (`query1.finance.yahoo.com/v8/finance/chart/`) | Real 1-minute bars; the non-standard 3m/9m/2h/4h intervals are aggregated from them on America/New_York time, bucketed from the 09:30 ET open (see `candles.py`) |
| News | Google News RSS per ticker (`news.google.com/rss/search`) | Re-fetched fresh on every run (hourly, and on demand); only headlines published within the last 12 hours are kept — older or undated headlines are excluded |

## Universe

The 101 listings (100 companies) are embedded in `symbols.py`, taken from
Nasdaq's official `list-type/nasdaq100` API on 2026-11-23
(`totalrecords: 101`). Alphabet Inc. appears twice — GOOGL (Class A) and
GOOG (Class C) — which is why there are 101 listings for 100 companies.

Membership is dynamic: on every run the collector re-fetches the live
constituent list from the same official endpoint (the same request also
supplies the market caps), diffs it against the embedded list, and
collects the live members — entrants get full treatment, leavers get no
live row, and the diff is recorded in the snapshot's `index_changes`
section (added/removed with names and the run date) and in the
provenance sidecar. A failed, empty or garbled list fetch falls back to
the embedded universe and records that fallback — a bad fetch never
empties the snapshot. After a recorded change, update the embedded list
in `symbols.py` (and `SOURCE_AS_OF`) so the next run diffs against the
new baseline; `python -m market_data.nasdaq_collector universe --live`
prints the live list and the diff. Re-verify against the same endpoint
after each annual reconstitution (December) or announced change;
`symbols.validate()` fails closed on a wrong count or a duplicate.

## Snapshot shape

`nasdaq/latest.json` (`schema_version: 1`, `dataset: "nasdaq_snapshot"`):

- `index`: NDX level, previous close, change, `percent_change` labelled
  **regular-session move vs previous close**, day range, market status,
  breadth (advancers/decliners/unchanged) and top 5 gainers/losers.
- `stocks[]`: per listing — symbol, name, price, change,
  `percent_change` labelled **Nasdaq latest reported move (after-hours
  move after the close)**, market cap, rank by market cap, 24h high/low
  (day range), volume, 1h/7d change where available, news headlines
  (title, source, link, published_at), `status` and `price_basis`.
- `coverage`: listings / available / source-unavailable / with-news /
  with-candles counts. `session`: the session model (below).
- `index_changes`: additions/removals against the embedded universe on
  this run (`added`/`removed` with symbol and name, run date, `source`,
  `fallback`); a listing that left the index is preserved here, not as
  a live row. `universe.membership_source` is `live` or
  `embedded_fallback`.

The two percentage bases are labelled differently on purpose: a stock's
`percent_change` and the index's `percent_change` are not the same
measurement, and the snapshot never lets a reader confuse them.

## Session model

Snapshot `as_of` and `generated_at` use the assessment time after collection.
Each priced row keeps its own `collector_received_at` and, when known,
`provider_observed_at`. A future freshness anchor has unknown age. The sidecar's
`latest_published_at` records acknowledgement of the snapshot write. The
sidecar is a separate write and can fail independently.

US equity sessions run weekdays 09:30–16:00 America/New_York, with a
13:00 close on November 27 and December 24 in 2026.
`market_status` is `open` only inside those hours on a non-holiday
weekday; otherwise `closed` with a reason (`weekend`, `holiday_2026`,
`outside_hours`). The embedded holiday calendar covers **2026 only**
(NYSE holidays); for other years holidays are not asserted and the status
falls back to the weekday/hours rule, labelled
`outside_hours_holiday_calendar_unverified`. A stock whose source is
unavailable is reported with `status: "source_unavailable"` and null price
fields — a price is never substituted, carried forward, or invented.

## Provenance

Every snapshot gets a `snapshot_provenance.v1` sidecar recording
`constructed_at`, `archive_uploaded_at`, `latest_published_at`,
`publication.status` (`published`, or `not_published` with a reason),
the source label, the as-of time, and per-stock `price_basis`,
`provider_observed_at` (Nasdaq's last-trade timestamp when published),
`freshness` and `status`. A missing sidecar means
unknown provenance. See `docs/specs/NASDAQ_SNAPSHOT.md` for the full
contract, including the CI wiring a maintainer must add.

## R2 publication

Opt-in only (`--publish`). Environment (unconfirmed against live service
config — these names are the collector's expectation, not a verified live
deployment):

- `R2_ENDPOINT_URL`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`
- `NASDAQ_R2_BUCKET` — bucket holding the `nasdaq/` prefix

The snapshot is uploaded first, then the sidecar; a sidecar failure is
raised, not swallowed.

## Tests

```sh
python -m pytest tests/test_nasdaq_collector.py
```

Offline: universe count, snapshot schema, provenance shape, candle
aggregation (including 9m bucketing from 1-minute bars), the two `%`
labels, news parsing / the 12-hour publication window, the session model,
and dynamic membership (live-list parsing, the added/removed diff, the
embedded fallback, and an end-to-end `collect()` with a fake session). No test touches a
provider or R2.


## Offline three-source preview

`source_preview.preview` is a synthetic test of Nasdaq primary, Tastytrade
snapshot second, Yahoo regular-session third. It consumes a #490-shaped
fixture and optional simulated by-type response batches. No credentials,
network adapter, live activation switch, storage, or publishing path are
included. The production collector and minute overlay never import it.

The staging policy accepts a positive last value with a provider update no
more than 60 seconds old during regular hours. The update describes a
snapshot and does not date the last trade. Output deliberately omits Nasdaq
percentage moves, cap, rank and market membership claims from broker data.

The [Open API agreement](https://assets.tastyworks.com/production/documents/open_api_terms_and_conditions.pdf)
§8(2–4, 6, 10–11) restricts use to the permitted purpose, excludes broad
market subscriptions for collection, and limits redistribution including
substitutable derived data. A successful read is insufficient evidence of
either permission. Before adding any live adapter, establish whether a
written grant covers repeated collection and retention of 101 equities
and NDX for owner research. Separately establish whether Tastytrade and
the relevant exchanges or data providers permit anonymous display, archive
access and downstream API/MCP redistribution, including any delay or
attribution requirements. No such grant has been verified.
