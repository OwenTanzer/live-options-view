"""Local inflation adapter. One discovered official release URL per ingest call."""
import argparse
from datetime import datetime, timezone
import hashlib
import html
import json
from pathlib import Path
import re
import sqlite3
from urllib.request import urlopen
from zoneinfo import ZoneInfo


def utc(value):
    if value.utcoffset() is None:
        raise ValueError("timezone required")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def plain(value):
    return " ".join(html.unescape(re.sub("<[^>]+>", " ", value)).split())


def match(pattern, value):
    found = re.search(pattern, value, re.I | re.S)
    if not found:
        raise ValueError("unrecognized release field: " + pattern)
    return found


def identity(url):
    if re.fullmatch(r"https://www\.bls\.gov/news\.release/archives/cpi_\d{8}\.htm", url):
        return "CPI-U", url
    if re.fullmatch(r"https://www\.bea\.gov/news/\d{4}/personal-income-and-outlays-[a-z]+-\d{4}", url.lower()):
        return "PCE price index", url.lower()
    raise ValueError("expected a dated official inflation release URL")


def cpi_values(document, period, body):
    table = match(r'<table\b[^>]*\bid="cpi_pressa"[^>]*>(.*?)</table>', document)[1]
    headers = plain(table.split("</thead>")[0])
    short = period.strftime("%b") + ". " + str(period.year)
    if ("Seasonally adjusted changes from preceding month" not in headers
            or "12-mos. ended " + short not in headers or not headers.endswith(short)):
        raise ValueError("unexpected CPI period or adjustment headers")
    values = {}
    for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", table, re.S):
        cells = [plain(cell) for cell in re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", row, re.S)]
        if cells[:1] not in (["All items"], ["All items less food and energy"]):
            continue
        name = "headline" if cells[0] == "All items" else "core"
        if len(cells) != 9 or name in values:
            raise ValueError("unexpected CPI row")
        annual = cells[-1]
        if annual == "-":
            if period.strftime("%Y-%m") != "2026-10" or "BLS cannot publish 12-month percent changes for October 2026" not in body:
                raise ValueError("unexplained missing annual CPI")
            annual = None
        values[name] = (float(cells[-2]), None if annual is None else float(annual))
    if set(values) != {"headline", "core"}:
        raise ValueError("incomplete CPI release")
    return values


def pce_values(body, period):
    by_series = {"headline": [], "core": []}
    for prefix in ["From the preceding month", "From the same month one year ago"]:
        phrase = (prefix + ", the PCE price index for " + period.strftime("%B") +
                  r" (increased|decreased) (\d+(?:\.\d+)?) percent\s*\. Excluding food and energy, "
                  r"the PCE price index (?:also )?(increased|decreased) (\d+(?:\.\d+)?) percent")
        rows = re.findall(phrase, body)
        if len(rows) != 1:
            raise ValueError("unexpected PCE price paragraph")
        hd, hv, cd, cv = rows[0]
        for series, direction, val in [("headline", hd, hv), ("core", cd, cv)]:
            by_series[series].append(float(val) * (-1 if direction == "decreased" else 1))
    return by_series


def parse(url, raw):
    family, url = identity(url)
    document = raw.decode("utf-8")
    body = plain(document)
    if family == "CPI-U":
        title = match(r"CONSUMER PRICE INDEX - ([A-Z]+ \d{4})", body)[1]
        stamp = match(r"embargoed until (\d+:\d+ [ap])\.m\. \(ET\) \w+, (\w+ \d+, \d{4})", body)
    else:
        title = match(r"<h1[^>]*>\s*Personal Income and Outlays, ([A-Za-z]+ \d{4})\s*</h1>", document)[1]
        stamp = match(r"embargoed until release at (\d+:\d+ [ap])\.m\. E[SD]T, \w+, (\w+ \d+, \d{4})", body)
    period = datetime.strptime(title.title(), "%B %Y")
    released = datetime.strptime(stamp[2] + " " + stamp[1].upper() + "M", "%B %d, %Y %I:%M %p")
    released = released.replace(tzinfo=ZoneInfo("America/New_York"))
    if family == "CPI-U":
        if not url.endswith(released.strftime("cpi_%m%d%Y.htm")):
            raise ValueError("release date and archive URL disagree")
        values = cpi_values(document, period, body)
    else:
        if not url.endswith(period.strftime("%B-%Y").lower()):
            raise ValueError("reference period and release URL disagree")
        values = pce_values(body, period)
    metrics = {}
    for series, rates in values.items():
        metrics[series] = {}
        for horizon, value in zip(("month_over_month", "year_over_year"), rates):
            metrics[series][horizon] = {"value": value, "status": "not_published" if value is None else "published"}
    return dict(family=family, source_url=url, reference_period=period.strftime("%Y-%m"),
                official_published_at=utc(released), publication_precision="minute", unit="percent", metrics=metrics)


def open_store(path):
    db = sqlite3.connect(path, timeout=15)
    db.execute("""CREATE TABLE IF NOT EXISTS inflation_versions (
        source_url TEXT, sha256 TEXT, first_received_at TEXT NOT NULL, raw BLOB NOT NULL,
        result TEXT, PRIMARY KEY(source_url,sha256))""")
    return db


def receive(db, url, raw, received):
    _, url = identity(url)
    digest = hashlib.sha256(raw).hexdigest()
    # Retain successful byte receipt even if a future release needs a parser update.
    with db:
        db.execute("INSERT OR IGNORE INTO inflation_versions VALUES (?,?,?,?,NULL)",
                   (url, digest, utc(received), raw))
    result = parse(url, raw)
    with db:
        db.execute("UPDATE inflation_versions SET result=? WHERE source_url=? AND sha256=? AND result IS NULL",
                   (json.dumps(result), url, digest))
    return digest


def download(url):
    with urlopen(url, timeout=20) as response:
        if response.status != 200 or identity(response.url) != identity(url):
            raise ValueError("unexpected release response")
        return response.read()


def ingest(db, url, fetch=download, clock=lambda: datetime.now(timezone.utc)):
    identity(url)
    raw = fetch(url)
    return receive(db, url, raw, clock())


def latest(db):
    rows = db.execute("""SELECT result, first_received_at, sha256 FROM inflation_versions
        WHERE result IS NOT NULL ORDER BY json_extract(result,'$.reference_period') DESC,
        json_extract(result,'$.official_published_at') DESC, first_received_at DESC, sha256 DESC""")
    current = {}
    for result, receipt, digest in rows:
        item = json.loads(result)
        current.setdefault(item["family"], dict(item, first_received_at=receipt, source_sha256=digest))
    return current


def import_receipts(db, manifests):
    captures = []
    for path in manifests:
        for row in json.loads(path.read_text()):
            if row["name"] == "cpi-notice":
                continue
            captures.append((row["seen_at"], path.parent, row))
    for timestamp, folder, row in sorted(captures, key=lambda x: x[0]):
        raw = (folder / (row["name"] + ".html")).read_bytes()
        if row["status"] != 200 or hashlib.sha256(raw).hexdigest() != row["sha256"]:
            raise ValueError("capture receipt mismatch")
        receive(db, row["url"], raw, datetime.fromisoformat(timestamp))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("database")
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--import-receipts", type=Path, nargs="+")
    mode.add_argument("--release-url", help="one dated URL from BLS CPI archive or BEA releases RSS")
    args = cli.parse_args()
    db = open_store(args.database)
    try:
        if args.import_receipts:
            import_receipts(db, args.import_receipts)
        elif args.release_url:
            ingest(db, args.release_url)
        print(json.dumps(latest(db), indent=2))
    finally:
        db.close()
