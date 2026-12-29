# Tradier backup snapshots (not deployed)

Turns Tradier option chains into rows with the collector's own column names, for
use when the tastytrade/DXLink session is unavailable. It has no storage client,
no schedule and no consumer. Choosing a key prefix, a consumer and a trigger is
a separate reviewed decision.

```sh
TRADIER_TOKEN=... python -m market_data.tradier_backup --out <local folder>
python -m unittest discover -s tests -p test_tradier_backup.py -v
```

Rules:

- Every output says `source: tradier`. It must not be published as DXLink data.
- Tradier refreshes Greeks and IV about hourly. Values older than the collector's
  120 s limit are blank; `GreeksObservedAt` and `coverage.greeks_age_seconds` say why.
- Missing open interest is blank, not 0. Tradier gives no as-of time for it.
- A snapshot is `ok` only with a fresh underlying price and a fresh newest option
  quote, both judged by Tradier's stamps. A new HTTP response is not evidence.
- A quiet contract keeps its price and its own observed time, and is counted.
- Session VWAP, RVOL and the macro price columns are not supplied here.

Coverage measurements: [research/backup_coverage](../../research/backup_coverage/README.md).
