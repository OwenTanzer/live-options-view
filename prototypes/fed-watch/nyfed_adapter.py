"""Public New York Fed Markets EFFR latest observation."""
from datetime import date
import json
import math
from urllib.request import urlopen

from rate_receipts import now, record

URL = "https://markets.newyorkfed.org/api/rates/unsecured/effr/last/1.json"
TERMS = "https://www.newyorkfed.org/privacy/termsofuse.html"
NOTICE = ("The Effective Federal Funds Rate data is subject to the Terms of Use posted at "
          "newyorkfed.org. The New York Fed is not responsible for publication of the EFFR data "
          "by live-options-view, does not sanction or endorse any particular republication, "
          "and has no liability for your use.")
AFFILIATION = ("live-options-view is not affiliated with the New York Fed. The New York Fed "
               "does not sanction, endorse, or recommend any products or services offered by live-options-view.")


def number(row, field):
    value = row[field]
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("invalid EFFR field: " + field)
    return value


def parse(raw):
    rows = json.loads(raw)["refRates"]
    if not isinstance(rows, list) or len(rows) != 1 or rows[0]["type"] != "EFFR":
        raise ValueError("expected exactly one EFFR record")
    row = rows[0]
    day = date.fromisoformat(row["effectiveDate"])
    if day.isoformat() != row["effectiveDate"] or day.weekday() > 4:
        raise ValueError("invalid EFFR business date")
    low = number(row, "targetRateFrom")
    high = number(row, "targetRateTo")
    if low > high:
        raise ValueError("inverted target bounds")
    volume = None if row.get("volumeInBillions") is None else number(row, "volumeInBillions")
    if volume is not None and volume < 0:
        raise ValueError("negative volume")
    revision = row.get("revisionIndicator")
    if revision is not None and not isinstance(revision, str):
        raise ValueError("invalid revision indicator")
    return dict(effective_date=day.isoformat(), published_at=None, rate_percent=number(row,"percentRate"),
                target_lower_percent=low, target_upper_percent=high, volume_usd_billions=volume,
                revision_indicator=revision, source_url=URL)


def download(url):
    with urlopen(url, timeout=15) as response:
        return response.read()


def latest(db, read=download, clock=now):
    raw = read(URL)
    received = clock()
    observation = record(db, "NYFED:EFFR", parse(raw), received)
    return dict(observation, terms_url=TERMS, notice=NOTICE, affiliation_disclaimer=AFFILIATION)
