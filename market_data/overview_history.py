"""Compact intraday history of the 100-instrument price strip (#492). Staged, not running.

``intraday/prices.json`` holds only the newest price of each instrument, so a
reader cannot tell how a move developed. This module samples that file and keeps
a bounded history in its own object, ``intraday/overview_history_v1.json``. It
reads the strip and never writes it.

Nothing imports this module and no service starts it. It sits outside the main
collector's deploy scope on purpose. ``publish_once`` is the only function that
touches storage, and the command line reaches it only with ``--publish`` and
``OVERVIEW_HISTORY_PUBLISH=1``.

The history is a function of its input files alone: times come from the strip,
never from this machine's clock, so replaying the same files gives the same bytes.

Format (all arrays of one series have equal length)::

    cycles          sampled strip timestamps, UTC epoch milliseconds
    series[label]
      c             index into ``cycles``: the first sample that showed the observation
      p             price exactly as published
      a             milliseconds from the observation to that sample
      f             flags, see FLAG_*
    dated[label]    the latest date-only value (daily bars, official series)

A date-only value has no time of day, so it is never given a place in a series.
"""

from __future__ import annotations

import argparse
import json
import math
import os
from datetime import datetime
from pathlib import Path

from market_data.overview import INSTRUMENTS, UNIVERSE_VERSION

SOURCE_KEY = "intraday/prices.json"
HISTORY_KEY = "intraday/overview_history_v1.json"
SCHEMA_VERSION = 1

CADENCE_SECONDS = 120
MIN_CADENCE_SECONDS, MAX_CADENCE_SECONDS = 60, 300
# The strip is rewritten about every ten seconds, so a sample can land slightly early.
CADENCE_TOLERANCE_MS = 5_000
# Ten hours: at the 16:00 ET close this still reaches back before the 09:30 open.
RETENTION_MINUTES = 600
MAX_BYTES = 3_000_000
LIVE_SECONDS = 120

FLAG_LIVE = 1            # recent provider event in an open session at the sample
FLAG_PROVIDER_TIME = 2   # ``a`` measures provider time; otherwise collector receipt
FLAG_MIDPOINT = 4        # bid/ask midpoint; otherwise a last trade
FLAG_EXTENDED = 8        # the provider marked the trade extended-hours

OPEN_SESSIONS = frozenset({"premarket", "regular", "afterhours", "overnight", "continuous"})
LABELS = {row["label"]: row for row in INSTRUMENTS}


class HistoryError(ValueError):
    """The input or the stored history does not match its contract."""


def _ms(value):
    """UTC epoch milliseconds of an ISO instant; None when absent, malformed or zone-less."""
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return round(parsed.timestamp() * 1000) if parsed.tzinfo is not None else None


def _price(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return value


def empty(cadence_seconds=CADENCE_SECONDS):
    if not MIN_CADENCE_SECONDS <= cadence_seconds <= MAX_CADENCE_SECONDS:
        raise HistoryError("cadence must be 60 to 300 seconds")
    return {"schema_version": SCHEMA_VERSION, "dataset": "overview_history",
            "universe_version": UNIVERSE_VERSION, "source": SOURCE_KEY,
            "cadence_seconds": cadence_seconds, "retention_minutes": RETENTION_MINUTES,
            "cycles": [], "series": {}, "dated": {}}


def _observation(row, cycle, feed_stale):
    """One strip row as ('point', price, age, flags), ('dated', value) or None.

    A carried-forward price is an old observation shown again, not a new one.
    """
    price = _price(row.get("price"))
    if price is None or row.get("source") in (None, "last-known"):
        return None
    if row.get("observation_granularity") == "day":
        if not isinstance(row.get("observation_date"), str):
            return None
        return "dated", {key: row.get(key) for key in (
            "price", "observation_date", "observation_timezone", "source", "price_basis")}
    observed, received = _ms(row.get("observed_at")), _ms(row.get("collector_received_at"))
    at = observed if observed is not None else received
    if at is None or at > cycle:
        return None
    live = (observed is not None and cycle - observed <= LIVE_SECONDS * 1000
            and row["source"] == "dxlink" and not row.get("stale") and not feed_stale
            and not row.get("refresh_error") and row.get("price_basis") in ("last_trade", "bid_ask_midpoint")
            and row.get("session") in ("regular", "extended")
            and row.get("market_session") in OPEN_SESSIONS)
    flags = ((FLAG_LIVE if live else 0) | (FLAG_PROVIDER_TIME if observed is not None else 0)
             | (FLAG_MIDPOINT if row.get("price_basis") == "bid_ask_midpoint" else 0)
             | (FLAG_EXTENDED if row.get("session") == "extended" else 0))
    return "point", price, cycle - at, flags


def _drop_oldest(history, count):
    """Forget the first ``count`` samples and every observation first seen in them."""
    history["cycles"] = history["cycles"][count:]
    for label in list(history["series"]):
        series = history["series"][label]
        keep = next((i for i, c in enumerate(series["c"]) if c >= count), len(series["c"]))
        if keep == len(series["c"]):
            del history["series"][label]
            continue
        history["series"][label] = {"c": [c - count for c in series["c"][keep:]],
                                    **{k: series[k][keep:] for k in ("p", "a", "f")}}


def _copy(history):
    return {**history, "cycles": history["cycles"][:], "dated": dict(history["dated"]),
            "series": {label: {k: s[k][:] for k in "cpaf"} for label, s in history["series"].items()}}


def encode(history):
    return json.dumps(history, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()


def append(history, strip):
    """Return ``(history, changed)`` after sampling one ``prices.json`` payload.

    A payload that is not newer than the last sample, or that arrives before the
    next sample is due, changes nothing, so a repeated or late read is harmless.
    ``history`` itself is never modified.
    """
    if not isinstance(strip, dict) or strip.get("schema_version") != 2 or not isinstance(strip.get("prices"), dict):
        raise HistoryError("unsupported price strip")
    if strip.get("universe_version") != UNIVERSE_VERSION:
        raise HistoryError("price strip belongs to another universe version")
    cycle = _ms(strip.get("timestamp"))
    if cycle is None:
        raise HistoryError("price strip has no usable timestamp")
    history = _copy(validate(history)) if history else empty()
    cycles = history["cycles"]
    if cycles and cycle - cycles[-1] < history["cadence_seconds"] * 1000 - CADENCE_TOLERANCE_MS:
        return history, False
    cycles.append(cycle)
    index, feed_stale = len(cycles) - 1, strip.get("feed_stale") is not False
    for label in LABELS:
        row = strip["prices"].get(label)
        found = _observation(row, cycle, feed_stale) if isinstance(row, dict) else None
        if found is None:
            continue
        if found[0] == "dated":
            history["dated"][label] = found[1]
            continue
        _, price, age, flags = found
        series = history["series"].setdefault(label, {"c": [], "p": [], "a": [], "f": []})
        if series["c"] and series["p"][-1] == price and \
                cycles[series["c"][-1]] - series["a"][-1] == cycle - age:
            continue  # the same observation, still on display
        for key, value in zip("cpaf", (index, price, age, flags)):
            series[key].append(value)
    oldest = cycle - RETENTION_MINUTES * 60_000
    _drop_oldest(history, next(i for i, c in enumerate(cycles) if c >= oldest))
    # An observation never needs more than 64 bytes, so most samples skip the exact measurement.
    if sum(len(s["c"]) for s in history["series"].values()) * 64 < MAX_BYTES // 2:
        return history, True
    while len(encode(history)) > MAX_BYTES and len(history["cycles"]) > 1:
        _drop_oldest(history, max(1, len(history["cycles"]) // 10))
    return history, True


def validate(history):
    """Refuse a stored history this version cannot extend safely."""
    def need(ok, message):
        if not ok:
            raise HistoryError(message)
    need(isinstance(history, dict) and history.get("schema_version") == SCHEMA_VERSION
         and history.get("dataset") == "overview_history"
         and history.get("universe_version") == UNIVERSE_VERSION, "unsupported history")
    cadence, cycles = history.get("cadence_seconds"), history.get("cycles")
    need(isinstance(cadence, int) and MIN_CADENCE_SECONDS <= cadence <= MAX_CADENCE_SECONDS, "unsupported cadence")
    need(isinstance(cycles, list) and all(isinstance(c, int) for c in cycles)
         and all(a < b for a, b in zip(cycles, cycles[1:])), "sample times are not increasing")
    need(isinstance(history.get("series"), dict) and isinstance(history.get("dated"), dict), "unsupported history")
    for label, series in history["series"].items():
        need(label in LABELS and isinstance(series, dict) and set(series) == set("cpaf")
             and len({len(series[k]) for k in "cpaf"}) == 1, f"unsupported series {label}")
        need(all(isinstance(c, int) and 0 <= c < len(cycles) for c in series["c"])
             and all(a < b for a, b in zip(series["c"], series["c"][1:])), f"unordered series {label}")
    return history


def publish_once(s3, bucket, cadence_seconds=CADENCE_SECONDS):
    """Sample the published strip once. Returns 'published' or 'not_due'.

    The conditional write makes a second writer fail instead of silently
    replacing the first one's samples. A history that cannot be read or does not
    validate stops the run: starting over would erase the day so far.
    """
    strip = json.loads(s3.get_object(Bucket=bucket, Key=SOURCE_KEY)["Body"].read())
    condition = {"IfNoneMatch": "*"}
    history = empty(cadence_seconds)
    try:
        stored = s3.get_object(Bucket=bucket, Key=HISTORY_KEY)
    except Exception as error:
        code = str(getattr(error, "response", {}).get("Error", {}).get("Code", ""))
        if code not in ("NoSuchKey", "404"):
            raise
    else:
        history = validate(json.loads(stored["Body"].read()))
        condition = {"IfMatch": stored["ETag"]}
    history, changed = append(history, strip)
    if not changed:
        return "not_due"
    s3.put_object(Bucket=bucket, Key=HISTORY_KEY, Body=encode(history),
                  ContentType="application/json", CacheControl="no-cache, max-age=0", **condition)
    return "published"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("strips", nargs="*", type=Path, help="saved prices.json files, oldest first")
    parser.add_argument("--out", type=Path, help="write the resulting history here")
    parser.add_argument("--cadence", type=int, default=CADENCE_SECONDS)
    parser.add_argument("--publish", action="store_true", help="sample the published strip once")
    args = parser.parse_args(argv)
    if args.publish:
        if os.environ.get("OVERVIEW_HISTORY_PUBLISH") != "1":
            parser.error("publication is switched off; it needs OVERVIEW_HISTORY_PUBLISH=1")
        import boto3
        s3 = boto3.client("s3", endpoint_url=os.environ["R2_ENDPOINT_URL"],
                          aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
                          aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"], region_name="auto")
        print(publish_once(s3, os.environ["OVERVIEW_HISTORY_BUCKET"], args.cadence))
        return 0
    if not args.strips or not args.out:
        parser.error("give saved strips and --out, or --publish")
    history = empty(args.cadence)
    for path in args.strips:
        history, _ = append(history, json.loads(path.read_text(encoding="utf-8")))
    args.out.write_bytes(encode(history))
    print(json.dumps({"samples": len(history["cycles"]), "bytes": len(encode(history))}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
