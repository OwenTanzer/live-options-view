"""Compare the main collector's QQQ snapshots with the Tradier tape at the same instants.

    python research/backup_coverage/tape_vs_collector.py --origin <public R2 origin> \
        --tape <folder with one day's *.ndjson.gz> --first 205 --last 395 --step 15

Snapshots come from the public publication log. For each one, the last Tradier
quote received at or before the snapshot instant is used, never a later one,
and only while it is no older than the collector's own 120 s limit. Every row
that is not compared is counted by reason, and the inputs are hashed.
"""

from __future__ import annotations

import argparse
import bisect
import csv
import glob
import gzip
import hashlib
import io
import json
import os
import urllib.request
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import datetime

MAX_AGE = 120.0


def fetch(origin: str, key: str) -> bytes:
    request = urllib.request.Request(f"{origin}/{key}", headers={"User-Agent": "Mozilla/5.0"})
    return urllib.request.urlopen(request, timeout=30).read()


def snapshot(origin: str, sequence: int):
    entry = json.loads(fetch(origin, f"publications/v1/collector-chain/QQQ/entries/{sequence:012d}.json"))
    blob = next(e for e in entry["evidence"] if e["contentType"] == "text/csv")
    record = entry["records"][0]
    at = datetime.fromisoformat(record["eventAt"].replace("Z", "+00:00")).timestamp()
    body = fetch(origin, blob["key"])
    return at, record["id"], list(csv.DictReader(io.StringIO(body.decode()))), hashlib.sha256(body).hexdigest()


def last_quotes(job):
    """Last quote per symbol inside each interval that ends at a snapshot."""
    path, instants = job
    out = [dict() for _ in instants]
    with open(path, "rb") as handle:
        digest = hashlib.sha256(handle.read()).hexdigest()
    with gzip.open(path, "rt") as handle:
        for line in handle:
            row = json.loads(line)
            if row.get("type") != "quote":
                continue
            received = datetime.fromisoformat(row["collector_receipt_timestamp"]).timestamp()
            i = bisect.bisect_left(instants, received)
            if i < len(instants) and received >= out[i].get(row["symbol"], (0,))[0]:
                stamps = [float(row[k]) / 1000 for k in ("biddate", "askdate") if row.get(k)]
                out[i][row["symbol"]] = (received, row["bid"], row["ask"], min(stamps) if len(stamps) == 2 else None)
    return os.path.basename(path), digest, out


def number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def spread(values):
    values = sorted(values)
    at = lambda share: round(values[int(share * (len(values) - 1))], 4)
    return {"median": at(0.5), "p90": at(0.9), "p99": at(0.99), "max": at(1)} if values else None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--origin", required=True)
    parser.add_argument("--tape", required=True)
    parser.add_argument("--first", type=int, default=205)
    parser.add_argument("--last", type=int, default=395)
    parser.add_argument("--step", type=int, default=15)
    parser.add_argument("--manifest", help="write every input name and SHA-256 here")
    args = parser.parse_args()
    with ThreadPoolExecutor(6) as pool:
        snaps = sorted(pool.map(lambda n: snapshot(args.origin.rstrip("/"), n),
                                range(args.first, args.last + 1, args.step)), key=lambda s: s[0])
    instants = [s[0] for s in snaps]
    with ProcessPoolExecutor(6) as pool:
        parts = sorted(pool.map(last_quotes, [(p, instants) for p in glob.glob(f"{args.tape}/*.gz")]))
    current, outcome, diffs, receipt_ages, side_ages, same = {}, Counter(), [], [], [], 0
    for i, (at, _, rows, _) in enumerate(snaps):
        for _, _, part in parts:
            for symbol, quote in part[i].items():
                if quote[0] >= current.get(symbol, (0,))[0]:
                    current[symbol] = quote
        for row in rows:
            bid, ask = number(row["Bid"]), number(row["Ask"])
            quote = current.get(row["OptionSymbol"])
            if quote is not None:
                receipt_ages.append(at - quote[0])
            if bid is None or ask is None:
                outcome["collector_side_blank"] += 1
            elif quote is None:
                outcome["not_in_tradier"] += 1
            elif at - quote[0] > MAX_AGE:
                outcome["tradier_quote_stale"] += 1
            elif number(quote[1]) is None or number(quote[2]) is None or quote[2] < quote[1]:
                outcome["tradier_pair_unusable"] += 1
            else:
                outcome["compared"] += 1
                same += (quote[1], quote[2]) == (bid, ask)
                diffs.append(abs((quote[1] + quote[2]) / 2 - (bid + ask) / 2))
                if quote[3]:
                    side_ages.append(at - quote[3])
    share = lambda limit: round(sum(d <= limit + 1e-9 for d in diffs) / len(diffs), 4)
    inputs = {"snapshots": {s[1]: s[3] for s in snaps}, "tape": {name: digest for name, digest, _ in parts}}
    if args.manifest:
        with open(args.manifest, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(inputs, handle, indent=1)
    print(json.dumps({
        "snapshots": len(snaps), "first": snaps[0][1], "last": snaps[-1][1],
        "collector_rows": sum(len(s[2]) for s in snaps), "outcome": dict(outcome),
        "of_compared": {"bid_and_ask_identical": round(same / len(diffs), 4), "mid_within_1c": share(0.01),
                        "mid_within_5c": share(0.05), "mid_difference_usd": spread(diffs)},
        "seconds_since_last_tradier_receipt": spread(receipt_ages),
        "seconds_since_older_side_changed": spread(side_ages),
        "older_side_over_120s_among_compared": sum(a > MAX_AGE for a in side_ages),
        "inputs": {"tape_parts": len(parts), "sha256_of_manifest": hashlib.sha256(
            json.dumps(inputs, sort_keys=True).encode()).hexdigest()}}, indent=2))


if __name__ == "__main__":
    main()
