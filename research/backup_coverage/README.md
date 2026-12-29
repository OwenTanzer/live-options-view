# Backup market data coverage: Tradier

Question: if tastytrade/DXLink is down, what can Tradier supply for the
collector's snapshots and One Clock? Checked 2026-12-28/29 with read-only requests.
Nothing here is deployed.

| Need | Tradier |
| --- | --- |
| Kept working in the Dec 23-28 outage | Yes. The QQQ and IBIT archive completed Dec 23, 24 and 28 |
| Chains, five live underlyings | Yes: QQQ, SPY, IBIT, SLV, DRAM |
| Fifteen weekly underlyings | Expirations listed for all 15; chains pulled for the five above |
| Bid, ask, last, volume | Yes, with a provider time per side (whole seconds) |
| Open interest | Yes; no as-of time. Agreement with DXLink not yet compared |
| Greeks and IV | **Gap.** About 61 minutes old during trading |
| Underlying price | Yes |
| Session VWAP and RVOL | Not in the quote. One-minute bars carry volume and VWAP; not built |
| 100 overview prices | 74. Missing: 7 futures, 6 FX, 3 crypto, 4 yields, 4 foreign indexes, OVX, GVZ |
| Request limit | 120/min, shared with the scanner |

## Evidence

- **Agreement.** 13 collector snapshots on 2026-11-23 (12:25-15:26 ET), 1,742 rows:
  every contract was in the Tradier tape. Bid and ask were identical for 64.5%, the
  midpoint was within 5 cents for 97.6%, median difference $0.00, largest $0.12.
  `tape_vs_collector.py` reproduces this.
- **Streaming delay.** 114,263 sampled option quotes from the same day: median 0.9 s,
  99th percentile 2.5 s, 0.28% over 5 s. Tradier's whole-second stamps can overstate
  this by up to a second.
- **REST during trading.** In the public scanner archive for 2026-12-28 12:00 ET, the
  newest quote was 0.6-7.1 s old for eight of twelve chains. The other four were thinly
  traded names, 16 s to 22 min. Greeks were 61 min old wherever present.
- **History.** One-minute underlying bars exist for all three missed sessions. Options
  that expired Dec 23 and 24 already return "symbol not found". Dec 28 expirations were
  still available that night. These are trades only: no past bid/ask or open interest.

## Not established

- Tradier chain freshness for QQQ, SPY, IBIT, SLV and DRAM over a full session. The REST
  sample above is other tickers at one time of day.
- Open interest agreement between Tradier and DXLink on the same day.
