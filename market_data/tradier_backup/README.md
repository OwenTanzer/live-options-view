# Tradier backup snapshots (not deployed)

Turns Tradier option chains into rows with the collector's own column names, for
use when the tastytrade/DXLink session is unavailable. It has no storage client,
no schedule and no consumer. Those are separate reviewed decisions.

```sh
TRADIER_TOKEN=... python -m market_data.tradier_backup --out <local folder>
python -m unittest discover -s tests -p "test_tradier_backup*.py" -v
```

| `status` | Meaning |
| --- | --- |
| `ok` | Fresh underlying, at least one fresh non-crossed two-sided quote, every expected contract present |
| `partial` | Usable quotes with a named coverage gap |
| `unusable` | Tradier answered, but the data cannot be used now |
| `failed` / `skipped` | This symbol's request failed / the run had already stopped |

- **Target.** QQQ and SPY need a same-day expiration; IBIT, SLV and DRAM use the
  nearest listed one. A missed same-day target is reported, never replaced.
- **Strikes.** The live collector's windows, centred on the fresh spot. Expected
  contracts come from Tradier's strike listing, not from the chain being checked, so
  missing ones are named. SPY, IBIT, SLV and DRAM are re-centred on each run, while the
  collector fixes them at startup.
- **Quotes.** `Bid`, `Ask` and `Mid` hold only fresh, non-crossed values. A side unchanged
  for over 120 s moves to `QuietBid` or `QuietAsk` with its own time. `BidState` and
  `AskState` say why a side is blank. A zero bid is real; a zero ask is no offer.
- **Open interest.** Missing is blank; a reported zero is 0. The 2% skew is withheld
  unless every contract in its band is known and unique. If the chain has a contract in
  the band that the listing lacks, it is named in `disputed_legs` and the skew is withheld.
- **Greeks and IV.** Blank past 120 s, with `GreeksObservedAt` and `GreeksState`.
- **Times.** Listing, chain and spot each keep their arrival time. A provider time over 5 s
  past its own response's arrival is `future` and its value is blank. Freshness is judged
  after the last response arrives. `LastState` flags a last trade with no time or a `future` one.
- **Failures.** Each symbol is saved before the next starts, in one schema. A shared
  limit or rejected login stops the run. No request starts after 45 s. The exit code is
  0 only when every symbol is `ok`.
- **Identity.** Folder, file name, `Source` column and metadata all say Tradier. The
  metadata holds the CSV's SHA-256.

Measurements and open gates: [research/backup_coverage](../../research/backup_coverage/README.md).
