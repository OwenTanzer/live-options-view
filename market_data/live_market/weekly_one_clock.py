"""One Clock projection for weekly-archive snapshots (defined here, not activated).

Each weekly snapshot -- one expiry, one 15-minute slot -- maps onto the existing
immutable publication contract (docs/ONE_CLOCK_PUBLICATIONS.md) without a new
clock, timer, feed or archive inventory:

* Stream ``collector-weekly-chain/<SYM>``, one per weekly-archive underlying,
  with the public descriptor below; the value and the key both name the
  underlying, and a mismatch is refused.
* One record per snapshot: ``id`` is the archive key, which names the expiry,
  the trade date and the capture time; ``session`` is the trade date
  (``new-york`` basis); ``eventAt`` is the snapshot's capture time (the same
  construction-time basis as the intraday chain publication, not a provider
  event time); ``value`` carries the expiry identity and per-snapshot quote
  coverage, including the oldest and newest per-row quote receipt times.
* Evidence is the exact archived CSV (``collector.weekly.csv.v2``: the 18
  pipeline columns plus per-side receipt and provider quote times), content
  addressed, so every row's own observation times stay attached.
* Availability is the commit's R2 upload time, assigned by the consumer as for
  every registered stream. Nothing here supplies or infers it.

Activating it is a separate step: register the descriptor on the API side,
then call ``PublicationLog.publish`` after the archive write behind
``ONE_CLOCK_PUBLICATIONS``. This module only defines and tests the mapping.
"""
from __future__ import annotations

import csv
import re
import io
from datetime import datetime
from typing import Optional

from .config import WEEKLY_UNDERLYINGS

WEEKLY_STREAM_ID = "collector-weekly-chain"
WEEKLY_EVIDENCE_SCHEMA = "collector.weekly.csv.v2"
WEEKLY_DESCRIPTOR = {
    "id": WEEKLY_STREAM_ID,
    "owner": "market_data.live_market",
    "audience": "public",
    # One stream per underlying: collector-weekly-chain/<SYM>.
    "instruments": list(WEEKLY_UNDERLYINGS),
    "session_basis": "new-york",
    "outputs": {
        "chain": {
            "underlying": "string",
            "expiration": "string",
            "roles": "string",
            "sessionsOut": "number",
            "dte": "number",
            "contracts": "number",
            "twoSided": "number",
            "blankBids": "number",
            "blankAsks": "number",
            "oldestQuoteReceivedAt": "string",
            "newestQuoteReceivedAt": "string",
        },
    },
}


def project_weekly_snapshot(key: str, captured_at: datetime, csv_bytes: bytes,
                            roles: list[str], sessions_out: Optional[int],
                            underlying: str = "QQQ") -> list[dict]:
    """The publication records for one written weekly snapshot."""
    rows = list(csv.DictReader(io.StringIO(csv_bytes.decode("utf-8"))))
    if not rows:
        raise ValueError("weekly snapshot has no rows")
    expirations = {row["Expiration"] for row in rows}
    trade_dates = {row["TradeDate"] for row in rows}
    if len(expirations) != 1 or len(trade_dates) != 1:
        raise ValueError("weekly snapshot mixes expirations or trade dates")
    expiration, trade_date = expirations.pop(), trade_dates.pop()
    if f"/{expiration.replace('-', '')}/" not in key:
        raise ValueError("archive key does not name the snapshot's expiration")
    if f"/{underlying.lower()}_chain_" not in key:
        raise ValueError("archive key does not name the snapshot's underlying")
    symbols = {re.match(r"[A-Z]*", row["OptionSymbol"].replace(" ", "")).group() for row in rows}
    if symbols != {underlying}:
        raise ValueError("snapshot rows are not all options on the named underlying")
    received = sorted(t for row in rows for t in (row["BidReceivedAt"], row["AskReceivedAt"]) if t)
    value = {
        "underlying": underlying,
        "expiration": expiration,
        "roles": "+".join(roles),
        "sessionsOut": sessions_out,
        "dte": int(float(rows[0]["DTE"])),
        "contracts": len(rows),
        "twoSided": sum(1 for row in rows if row["Bid"] and row["Ask"]),
        "blankBids": sum(1 for row in rows if not row["Bid"]),
        "blankAsks": sum(1 for row in rows if not row["Ask"]),
        "oldestQuoteReceivedAt": received[0] if received else None,
        "newestQuoteReceivedAt": received[-1] if received else None,
    }
    return [{"source": "chain", "id": key, "revision": 1, "session": trade_date,
             "eventAt": captured_at.isoformat(), "value": value}]


def weekly_evidence(csv_bytes: bytes) -> list[tuple[bytes, str, str]]:
    return [(csv_bytes, "text/csv", WEEKLY_EVIDENCE_SCHEMA)]


__all__ = [
    "WEEKLY_STREAM_ID",
    "WEEKLY_EVIDENCE_SCHEMA",
    "WEEKLY_DESCRIPTOR",
    "project_weekly_snapshot",
    "weekly_evidence",
]
