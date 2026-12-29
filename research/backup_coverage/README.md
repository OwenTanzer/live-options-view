# Backup market data coverage: Tradier

If tastytrade/DXLink is down, what can Tradier supply for the collector's snapshots
and One Clock? Checked 2026-12-28/29 with read-only requests. Nothing here is deployed,
and **this is not yet qualified for failover**; see the gates below.

## Coverage

| Field | From Tradier |
| --- | --- |
| Bid, ask, mid | Recoverable, with a provider time per side in whole seconds |
| Last, volume | Recoverable. Last has a trade time; volume has none |
| Open interest | Recoverable value, **unknown as-of time**. Agreement with DXLink untested |
| Underlying price | Recoverable |
| Reference OI skew | Recoverable when every contract in the 2% band is known and the strike listing and chain agree there |
| Greeks and IV | **Not usable live.** Refreshed about hourly: 61 and 38 minutes old in two checks during trading |
| VolDelta, session VWAP, RVOL | Not built. They need consecutive snapshots or one-minute bars |
| 100 overview prices | 74 answered one after-hours quote request. Missing: 7 futures, 6 FX, 3 crypto, 4 yields, 4 foreign indexes, OVX, GVZ. Live freshness untested |
| 15-name weekly schedule | Expirations are listed for all 15. Multi-expiry collection is not built or tested |

## Evidence

**Contract coverage, 2026-12-29 01:25 ET, market closed.** Every expected contract was
returned: QQQ 134, SPY 134, IBIT 116, SLV 112, DRAM 114. Open interest was present on all of
them. All five snapshots were correctly `unusable`, because every quote was hours old. The
15 requests took 15 seconds.

**One snapshot during trading, 2026-12-29 10:36 ET.** All five symbols were `ok`, with every
expected contract and its open interest present, and the strike listing and chain in agreement.
Contracts with a fresh two-sided quote: QQQ 133 of 134, SPY 117 of 134, IBIT 66 of 116, SLV 96
of 112, DRAM 75 of 114. The rest had a side unchanged for over 120 s. The latest provider time
was 1.5 s past its response's arrival, inside the 5 s tolerance. This is one moment, not a session.

**Quote agreement, QQQ only, 2026-11-23, 12:25-15:26 ET.** 13 collector snapshots against the
Tradier streaming tape. This is not REST and not a full session.

| Measure | Result |
| --- | --- |
| Collector rows | 1,742 |
| Skipped: collector side blank / not in Tradier / Tradier quote over 120 s since receipt | 0 / 0 / 0 |
| Bid and ask identical | 64.5% |
| Midpoint within 1 cent / 5 cents | 79.6% / 97.6% |
| Midpoint difference, median / 99th percentile / largest | $0.00 / $0.075 / $0.12 |
| Seconds since last Tradier receipt, median / 99th percentile / largest | 0.3 / 9.2 / 39.3 |
| Rows whose older side had not changed for over 120 s | 39 (2.2%) |

The adapter would treat those 39 rows as quiet and give them no midpoint. Inputs and hashes:
`inputs_2026-11-23.json`; method: `tape_vs_collector.py`.

**REST quotes during trading, 2026-12-28 12:00 ET.** From the scanner archive: the newest
quote was 0.6-7.1 s old for eight of twelve chains. The other four were thinly traded, 16 s to
22 min. None of the five backup symbols was among them.

**Shared request limit, simulated.** Tradier allows 120 market-data requests a minute per
access token. With the real clients sharing one token, a scanner at its 100/min default and the
backup once a minute never exceeded the limit, for starts every 5 s across the minute. A cycle
took 14-22 s. The scanner lost up to about 4% of its requests. `test_tradier_backup_pacing.py`
reruns this. Whether the services share a token in production is not established here.

**An exceeded limit is HTTP 400**, "Quota Violation", in
[Tradier's documentation](https://docs.tradier.com/brokerage-api/overview/rate-limits), not 429.
The adapter stops on either. The shared scanner client retries only 429; it is unchanged here.

## What the existing Tradier stream already has

The order-flow collector (`market_data/tradier`) streams QQQ same-day and IBIT trades and
bid/ask, and completed Dec 23, 24 and 28. Those bid/ask histories can likely be rebuilt from its
archive; that is not done here. It has no open interest or Greeks, and no SPY, SLV or DRAM.
Tradier's own history is trades only, and options that expired Dec 23 and 24 are already gone.

## Gates before failover

| Gate | State |
| --- | --- |
| Adapter reports gaps truthfully | Implemented and tested offline |
| Full-session REST run for the five symbols | Not run |
| Open interest and clock behaviour in market hours | One snapshot only. Agreement also needs DXLink back |
| Shared limit on the live token | Simulated only |
| Permitted use | Settled: this is for our own personal use, which is what [Tradier's FAQ](https://docs.tradier.com/brokerage-api/overview/faq) allows |
| Separate storage, credentials and runtime | Not designed |
| Source selection, no mixing, outage, recovery and failback | Not built or tested |
