# One Clock observation timeline

Choose **One Clock** in the main navigation or **Observation timeline** in Historical.
The latter opens the preceding five minutes at the committed replay cursor. The daily archive,
existing replay readers and saved rules continue to work independently.

## Follow one minute

The opening example is December 22, 2026 in New York. In the selected historical
fixture, QQQ chain 12479 shows $665.96. At 12:01:03.584 ET the cumulative flow
sample is eligible. It takes another 4.943 seconds for chain 12480 to qualify,
even though its snapshot predates the flow sample. The price and skew share a
publication and have different source identities. At 12:01:21.171 the published
top ten omits QQQ. That says nothing about membership in any other list.

| Available ET | Record | Event or measurement ET |
| --- | --- | --- |
| 12:00:10.575 | 12479 · $665.96 per share | 12:00:00.010 snapshot |
| 12:01:03.584 | 1,330,000 bullish, 1,341,018 bearish, 114,815 unclassified contracts | 12:01:02.745 capture, 12:01:02.604 last print |
| 12:01:08.527 | 12480 · $665.76 per share | 12:01:00.018 snapshot |
| 12:01:08.527 | Reference skew −0.416 rounded, 27 strikes | Same calculation window, provider OI time unknown |
| 12:01:21.171 | Qualified shortlist change | 12:00:23.064 scan finish |

Use the two XRX buttons for December 24. At 12:01:11.941 the attempt is unresolved.
At 12:01:11.942 XRX appears at rank 1. The older latest-pointer write stamp
12:01:11.315102 cannot establish this boundary. The existing shortlist reader
requires the successful receipt and associated artifacts. Its event is the proven
change in shortlist state. Scan finish is a separate field.

These examples come from selected public historical observations. The local
test archive simulates storage keys, IDs, digest inputs, receipt metadata and
intervening coverage. Its counts do not establish the full original replay.
The real page always requests the API and never falls back to demo rows.

## One response

The Worker owns assembly in `backend/one-clock-observations.js`. Both the timeline
and public-mode `one_clock_observations` read the same GET. The successful
structured MCP result is the complete parsed API page. **Record** shows the
exact selected `rows[i]` and **MCP page** includes the entire query, coverage
and pagination. Both can be copied or saved. The MCP tool has no client-selected
origin, redirects, cookies, account lookup or operational inputs.

```text
GET /api/one-clock/observations/v1?session=2026-12-22&instrument=QQQ&from=1797958800000&through=1797958881171
```

```json
{"name":"one_clock_observations","arguments":{"session":"2026-12-22","instrument":"QQQ","from":1797958800000,"through":1797958881171}}
```

* The inclusive endpoints are UTC epoch milliseconds in one New York calendar
  day. Maximum span 600,000 ms. Use 1–20 rows per page (default 20). Only
  recorded public evidence is eligible. Derived measures retain their units,
  computation window and producer. The query never reconstructs, synthesizes
  or carries a value forward to fill a gap.
* **Underlying spot** is the collector's selected price in USD per share. A
  last trade, bid/ask midpoint or remembered spot can yield the same native
  v1 `value.spot`. The projection omits the selection basis, so price rows
  report `priceBasis: "unknown"`. Freshness uses the snapshot timestamp.
  The provider's observation time remains unknown.
* Rows meet both event and source availability cutoffs. Order is availability,
  event time, source-qualified identity, then revision. Identity includes source,
  session, instrument, origin and source ID. Distinct revisions remain visible,
  including nulls. Equal copies collapse. Conflicting copies invalidate the
  affected source. An observer may have learned the record later. D1 receipt
  is retrospective metadata, marked after-cutoff where applicable. Null means
  unknown. This instrument cannot certify what a particular client had received.
* Reuse the same arguments and pass `pagination.next` as `cursor` until null.
  Each read recomputes the ordered window. The SHA-256 pin covers the scope,
  rows, revisions, timestamps, provenance and coverage. Changes or invalid page
  positions produce HTTP 409 / `snapshot_changed`. Restart the whole window.
  The pin detects drift across requests. There is no cross-store transaction.
* Coverage is per source over the full requested window. Missing, unsupported,
  unavailable and unverifiable have separate meanings. A false membership
  requires a qualified publication. Gaps longer than the freshness limit are
  flagged between available marks, including window edges. A known reader
  configuration explains only its own disabled path. Other causes remain
  unknown. Neither a quiet period nor a failed lookup establishes an outage.
  The exchange calendar describes regular hours, including early closes.
* This version always reports `complete:false`. Publication scope is intentionally
  narrow. Other analytics, opening context, private sources, legacy sidecars,
  trading, event definitions and execution are outside this view.

| Reader | Limits and interpretation |
| --- | --- |
| Native price and reference skew · QQQ, SPY, IBIT | Existing D1 publication index, up to 129 index rows including a sentinel, 48 entry bodies (16 KiB each). Ingestion checked stream continuity and nondecreasing availability. Recheck the retained entry digest and public descriptor. Blob bodies are publisher-attested. A disabled reader, lag, absent entries or read ceiling can leave gaps. Age uses snapshot time with the existing 150 s limit. |
| Regime flow · QQQ | At most 11 bounded minute-end or final-cutoff probes of the existing current/previous-minute reader. Late or intermediate samples may escape selection. Each probe's cutoff and state are explicit. Age uses last print with a 150 s limit. |
| Shortlist · supported ticker syntax | Existing successful-publication reader, catalog or bounded direct listing, 20 candidate and 4 MiB artifact budget. Scheduled 09:00 and noon ET on exchange days. The 24 h adapter age limit uses scan finish. Absence of a new run is distinct from a negative membership. |

The route does no storage writes, KV operations, ingestion or polling.
The API, asset gateway and MCP image have separate release procedures. A missing
service is an explicit error. No change here installs a connector or grants access.

## Design and verification

**Mission.** A researcher should scan one replay tape for order and gaps, open a
record to inspect its clocks and evidence, then return to the selected instant.
An ordinary table exposed exact values but required comparing distant clocks.
Parallel source lanes clarified downtime but made close arrivals harder to order.
The tape keeps availability in one column and embeds a common elapsed-time scale
in each row. Track lengths show delay. Row spacing carries no elapsed-time meaning.

**Display rules.** Lime marks eligibility and selection. Amber marks limitations
in words as well as colour. Static, high-contrast labels remain visible without
hover or animation. The tape answers which record arrived next. The inspector
holds that selection still while showing exact raw JSON. Keyboard selection,
return focus, copy, save, pinned navigation and mobile stacking preserve access.
No interpolation or estimated readings. Display rounding is confined to labels.

```sh
node --test tests/one_clock_observations.test.mjs
node tests/one_clock_observations_browser.cjs
```

The browser check accepts `CHROME_BIN` and an optional `CLOCK_PREVIEW` screenshot
directory. It exercises the actual home page link, the Historical cursor link,
the Worker via a local service binding, text and structured MCP outputs, exact
selected JSON, export, keyboard use, width, paging, changed evidence, stale data,
publication boundaries and failure states at 1390 and 390 px. It uses an
intercepted transport and local SQLite. It does not validate hosted deployment,
production network access, a physical handset or a human screen-reader session.
