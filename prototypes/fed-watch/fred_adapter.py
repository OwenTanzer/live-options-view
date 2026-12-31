"""Single-date FRED context feed. Pass an existing authorized API key at runtime."""
from datetime import date
import json
import math
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import urlopen

from rate_receipts import now, record

SERIES = ("DFEDTARL", "DFEDTARU", "IORB")
ENDPOINT = "https://api.stlouisfed.org/fred/series/observations"


def download(url):
    try:
        with urlopen(url, timeout=15) as response:
            return response.read()
    except (URLError, TimeoutError, OSError):
        # The URL contains a credential. Never return it in an exception or receipt.
        raise RuntimeError("FRED observation request failed") from None


def observe(db, series, day, key, read=download, clock=now):
    if series not in SERIES or not key:
        raise ValueError("expected a supported series and an authorized FRED API key")
    if date.fromisoformat(day).isoformat() != day:
        raise ValueError("expected ISO observation date")
    query = urlencode(dict(series_id=series, observation_start=day, observation_end=day,
                           file_type="json", units="lin", api_key=key))
    raw = read(ENDPOINT + "?" + query)
    received = clock()
    data = json.loads(raw)
    rows = data["observations"]
    if data.get("units") != "lin" or not isinstance(rows, list) or len(rows) > 1:
        raise ValueError("unexpected FRED units or single-date response")
    value = None
    if rows:
        row = rows[0]
        if row["date"] != day or not isinstance(row["value"], str):
            raise ValueError("unexpected FRED observation date or value")
        if row["value"] != ".":
            value = float(row["value"])
            if not math.isfinite(value):
                raise ValueError("non-finite FRED value")
    return record(db, series, dict(series_id=series, effective_date=day, percent=value,
                  status="missing" if value is None else "observed", published_at=None,
                  source_url="https://fred.stlouisfed.org/series/" + series), received)


def context(db, day, key, read=download, clock=now):
    rows = {s: observe(db, s, day, key, read, clock) for s in SERIES}
    low, high = (rows[s]["percent"] for s in SERIES[:2])
    if low is not None and high is not None and low > high:
        raise ValueError("inverted FRED target range")
    return rows
