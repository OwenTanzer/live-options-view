"""Take one read-only backup snapshot per underlying and write it locally.

    TRADIER_TOKEN=... python -m market_data.tradier_backup --out DIR [--symbols QQQ SPY]

Only market-data requests are made. There is no storage client here, so this
command cannot write to R2 or affect the live collector.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from market_data.live_market.config import CHAIN_UNDERLYINGS
from market_data.options_scanner.tradier import Tradier, _as_list, load_token

from .snapshot import COLUMNS, build_snapshot

# Three requests per underlying, 15 for the default five. The account limit is
# 120/min and is shared with the scanner; both clients also slow down on the
# remaining budget Tradier reports in its response headers.
MAX_RPM, RESERVE = 60, 20
WINDOW_FRACTION = 0.055


def capture(client: Tradier, symbols: list[str], *, clock=lambda: datetime.now(timezone.utc)) -> list[dict]:
    out = []
    for symbol in symbols:
        today = clock().astimezone(ZoneInfo("America/New_York")).date()
        listed = [e for e in client.expirations(symbol) if e >= today.isoformat()]
        if not listed:
            out.append({"symbol": symbol, "status": "unusable", "reasons": ["no_listed_expiration"], "rows": []})
            continue
        data = client.request("GET", "/markets/options/chains",
                              params={"symbol": symbol, "expiration": listed[0], "greeks": "true"})
        chain = [c for c in _as_list((data.get("options") or {}).get("option")) if isinstance(c, dict)]
        # Quote again next to the chain so the spot and the options share a time.
        quote = client.quotes([symbol]).get(symbol) or {}
        last = quote.get("last")
        out.append(build_snapshot(symbol, listed[0], chain, quote, received_at=clock(), trade_date=today,
                                  strike_window=last * WINDOW_FRACTION if last else None))
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--symbols", nargs="+", default=list(CHAIN_UNDERLYINGS))
    args = parser.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)
    snapshots = capture(Tradier(load_token(), max_rpm=MAX_RPM, reserve=RESERVE), args.symbols)
    for snap in snapshots:
        stem = f"{snap['symbol'].lower()}_{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}"
        with open(args.out / f"{stem}.csv", "w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, COLUMNS)
            writer.writeheader()
            writer.writerows(snap["rows"])
        summary = {k: v for k, v in snap.items() if k != "rows"}
        (args.out / f"{stem}.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        print(json.dumps(summary))
    return 0 if all(s["status"] == "ok" for s in snapshots) else 1


if __name__ == "__main__":
    sys.exit(main())
