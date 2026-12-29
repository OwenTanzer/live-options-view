"""Take one read-only backup snapshot per underlying and write it locally.

    TRADIER_TOKEN=... python -m market_data.tradier_backup --out DIR [--symbols QQQ SPY]

Only market-data requests are made. There is no storage client here, so this
command cannot write to R2 or affect the live collector. Every symbol leaves a
metadata file, whatever happened to it; the exit code is 0 only when all are ok.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

import requests

from market_data.live_market.config import CHAIN_UNDERLYINGS
from market_data.options_scanner.tradier import BudgetExhausted, RateLimited, Tradier, _as_list, load_token

from .snapshot import COLUMNS, build_snapshot, empty_result, parse_listing, select_expiration

# Three requests per underlying, 15 for the default five. Tradier allows 120 a
# minute per access token. If the scanner (100/min, reserve 10) shares the
# token, this larger reserve means the backup is the one that waits.
MAX_RPM, RESERVE = 60, 20
RUN_SECONDS = 45           # no request starts after this; a cycle fits in a minute
TIMEOUT = (5.0, 10.0)      # so one already sent can add at most this much
ATTEMPTS = 2
NAMESPACE = "tradier-backup"


class SymbolFailed(Exception):
    """This symbol is lost; the next one may still work."""


class StopRun(Exception):
    """A limit or login shared by every symbol: asking again cannot help."""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _http_failure(exc: requests.HTTPError) -> Exception:
    response = exc.response
    status = response.status_code if response is not None else None
    # Tradier documents an exceeded limit as HTTP 400 with this text, not 429.
    if status == 400 and "quota violation" in (response.text or "").lower():
        return StopRun("shared_rate_limit_exhausted")
    if status in (401, 403):
        return StopRun("credentials_rejected")
    return SymbolFailed(f"http_{status}")


def _fetch(client: Tradier, clock: Callable[[], datetime], method: str, path: str, **payload) -> tuple[dict, datetime]:
    """One response and the moment it arrived; a transient fault gets one retry."""
    reason = "request_failed"
    for _ in range(ATTEMPTS):
        try:
            data = client.request(method, path, attempts=1, **payload)
            received_at = clock()
            if isinstance(data, dict):
                return data, received_at
            reason = "malformed_response"
        except RateLimited:
            raise StopRun("shared_rate_limit_exhausted") from None
        except BudgetExhausted:
            low = client.available is not None and client.available <= client.reserve
            raise StopRun("shared_request_reserve_reached" if low else "run_deadline_reached") from None
        except requests.HTTPError as exc:
            raise _http_failure(exc) from None
        except ValueError:
            reason = "malformed_response"
        except requests.RequestException:
            reason = "transport_error"
        except RuntimeError:
            reason = "server_error"
    raise SymbolFailed(reason)


def _items(data: dict, section: str, item: str) -> list[Any]:
    inner = data.get(section)
    return _as_list(inner.get(item)) if isinstance(inner, dict) else []


def capture_symbol(client: Tradier, symbol: str, today: date, clock: Callable[[], datetime]) -> dict[str, Any]:
    data, listing_at = _fetch(client, clock, "GET", "/markets/options/expirations", params={
        "symbol": symbol, "includeAllRoots": "true", "strikes": "true", "contractSize": "true"})
    listing, _ = parse_listing(_items(data, "expirations", "expiration"))
    expiration = select_expiration(symbol, listing, today)
    if expiration["selected"] is None:
        out = empty_result(symbol, today, clock(), "unusable", expiration["reason"], expiration)
        out["times"]["listing_received_at"] = listing_at.isoformat()
        return out
    data, chain_at = _fetch(client, clock, "GET", "/markets/options/chains", params={
        "symbol": symbol, "expiration": expiration["selected"], "greeks": "true"})
    chain = _items(data, "options", "option")
    # The spot is asked for last so it sits next to the chain it describes.
    data, quote_at = _fetch(client, clock, "POST", "/markets/quotes", data={"symbols": symbol, "greeks": "false"})
    quote = next((q for q in _items(data, "quotes", "quote") if isinstance(q, dict) and q.get("symbol") == symbol), {})
    return build_snapshot(symbol, trade_date=today, expiration=expiration,
                          listed=listing[date.fromisoformat(expiration["selected"])], chain=chain, quote=quote,
                          listing_received_at=listing_at, chain_received_at=chain_at,
                          quote_received_at=quote_at, decided_at=clock())


def capture(client: Tradier, symbols: list[str], save: Callable[[dict], None], *,
            clock: Callable[[], datetime] = _utc_now, run_seconds: float = RUN_SECONDS) -> list[dict[str, Any]]:
    """Snapshot each symbol, saving every outcome before starting the next."""
    client.budget_deadline = client.clock() + run_seconds
    today = clock().astimezone(ZoneInfo("America/New_York")).date()
    results, stopped = [], None
    for symbol in symbols:
        if stopped:
            result = empty_result(symbol, today, clock(), "skipped", stopped)
        else:
            try:
                result = capture_symbol(client, symbol, today, clock)
            except StopRun as exc:
                stopped = str(exc)
                result = empty_result(symbol, today, clock(), "failed", stopped)
            except SymbolFailed as exc:
                result = empty_result(symbol, today, clock(), "failed", str(exc))
            except Exception as exc:  # a mapping fault must not cost the other symbols
                result = empty_result(symbol, today, clock(), "failed", f"internal_error:{type(exc).__name__}")
        save(result)
        results.append(result)
    return results


def _replace(path: Path, body: bytes) -> None:
    partial = path.with_name(path.name + ".partial")
    partial.write_bytes(body)
    os.replace(partial, path)


def save_local(root: Path, result: dict[str, Any]) -> dict[str, Any]:
    """Write rows, then the metadata that names and hashes them.

    The folder, file name, Source column and metadata all say Tradier, so a
    file separated from its folder still cannot pass for a DXLink snapshot.
    """
    folder = root / NAMESPACE / result["symbol"] / result["trade_date"]
    folder.mkdir(parents=True, exist_ok=True)
    rows = None
    if result["rows"]:
        text = io.StringIO(newline="")
        writer = csv.DictWriter(text, COLUMNS)
        writer.writeheader()
        writer.writerows(result["rows"])
        body = text.getvalue().encode("utf-8")
        rows = {"file": f"{result['snapshot_id']}.csv", "sha256": hashlib.sha256(body).hexdigest(),
                "rows": len(result["rows"]), "columns": COLUMNS}
        _replace(folder / rows["file"], body)
    summary = {**{k: v for k, v in result.items() if k != "rows"}, "rows_file": rows}
    _replace(folder / f"{result['snapshot_id']}.json", json.dumps(summary, indent=2).encode("utf-8"))
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--symbols", nargs="+", default=list(CHAIN_UNDERLYINGS))
    args = parser.parse_args(argv)
    client = Tradier(load_token(), max_rpm=MAX_RPM, reserve=RESERVE, timeout=TIMEOUT)
    results = capture(client, list(dict.fromkeys(args.symbols)),
                      lambda result: print(json.dumps(save_local(args.out, result))))
    return 0 if all(r["status"] == "ok" for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
