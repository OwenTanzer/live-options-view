"""One scheduled publication. No installation or default activation."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path

from market_data import overview_history
from ops.preopen.history_store import HistoryStore
from market_data.nasdaq_collector import candles, etf_volume
from market_data.theme_watchlist import fetcher

FLAGS = {"history": "OVERVIEW_HISTORY_PUBLISH", "theme": "THEME_WATCHLIST_PUBLISH",
         "etf": "ETF_VOLUME_PUBLISH"}
KEYS = {"theme": fetcher.ARTIFACT_KEY, "etf": etf_volume.ARTIFACT_KEY}


def utc():
    return datetime.now(timezone.utc)


def slot(lane, now, calendar):
    day = now.astimezone(candles.ET).date().isoformat()
    if not calendar["start"] <= day <= calendar["end"]:
        raise ValueError("refresh session calendar")
    if day not in calendar["sessions"]:
        return None
    start, end = map(datetime.fromisoformat, calendar["sessions"][day])
    offset, period = (2, 15) if lane == "theme" else (5, 60)
    minute = int((now - start).total_seconds() // 60)
    if start <= now < end and minute % period == offset:
        return now.replace(second=0, microsecond=0)
    return None


def build(lane):
    import requests
    with requests.Session() as session:
        def daily(symbol):
            return candles.fetch_daily_bars(symbol, session)

        def minute(symbol):
            return candles.fetch_1m_bars(symbol, session)

        if lane == "etf":
            if len(etf_volume.SYMBOLS) != 9:
                raise ValueError("review ETF budget")
            return etf_volume.build(daily, minute, pause=0.5)
        watch = fetcher.load_watchlist()
        if watch["revision"] != 1 or sum(len(t["symbols"]) for t in watch["themes"]) != 9:
            raise ValueError("review theme budget")
        return fetcher.build(minute, daily, watchlist=watch, pause=0.5)


def publish(s3, bucket, lane, calendar, clock=utc, builder=build):
    if lane == "history":
        return overview_history.publish_once(HistoryStore(s3), bucket, cadence_seconds=120)
    at = slot(lane, clock(), calendar)
    if at is None:
        return "idle"
    key = KEYS[lane]
    try:
        previous = s3.get_object(Bucket=bucket, Key=key)
    except s3.exceptions.NoSuchKey:
        condition = {"IfNoneMatch": "*"}
    else:
        prior = json.loads(previous["Body"].read(262144))
        if datetime.fromisoformat(prior["generated_at"]) >= at:
            return "already published"
        condition = {"IfMatch": previous["ETag"]}
    payload = builder(lane)
    if not payload:
        return "idle"
    rows = payload["rows"] if lane == "theme" else payload["symbols"].values()
    if len(rows) != 9 or not any(r.get("observed_at") for r in rows):
        raise ValueError("no usable observation or incomplete inventory")
    body = json.dumps(payload, allow_nan=False).encode()
    if len(body) > 250000 or datetime.fromisoformat(payload["generated_at"]) < at:
        raise ValueError("invalid artifact")
    s3.put_object(Bucket=bucket, Key=key, Body=body, ContentType="application/json",
                  CacheControl="no-cache", **condition)
    return "published"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("lane", choices=FLAGS)
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    if not args.publish or os.environ.get(FLAGS[args.lane]) != "1":
        parser.error("publication disabled")
    calendar = None if args.lane == "history" else json.loads(Path("sessions.json").read_text())
    import boto3
    from botocore.config import Config
    timeouts = {"connect_timeout": 3, "read_timeout": 10} if args.lane == "history" else {}
    store = boto3.client("s3", endpoint_url=os.environ["R2_ENDPOINT_URL"],
                         aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
                         aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"], region_name="auto",
                         config=Config(retries={"total_max_attempts": 1}, **timeouts))
    print(publish(store, os.environ["NASDAQ_R2_BUCKET"], args.lane, calendar))


if __name__ == "__main__":
    main()
