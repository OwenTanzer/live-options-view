"""Local BLS Employment Situation adapter, limited to the tested release layouts.

refresh(read) reads one archive index and one dated release. Supply the host's
bounded HTTP reader that raises on errors. Snapshot imports call record with a
verified receipt for those exact bytes, or the current observation timestamp
if no earlier receipt exists. The first successful insert survives retries.

Display reporting_period as a month, official_published_at as a labeled time
to minute precision, and first_received_at as the process observation in UTC.
SQLite transactions persist each observation; there is no served-time field.
The SHA-256 identifies exact response bytes, so markup-only changes can produce
a distinct snapshot. Unexpected grammar raises and leaves the last result intact.
"""
import calendar
import hashlib
import html
import json
import re
import sqlite3
from datetime import datetime, timezone
from html.parser import HTMLParser
from zoneinfo import ZoneInfo

BASE = "https://www.bls.gov"
ARCHIVE = BASE + "/bls/news-release/empsit.htm"
LINK = r"/news\.release/archives/empsit_([0-9]{8})\.htm"
NUMBER = r"[+-]?\d+(?:,\d{3})*"


def utc(value):
    if value.utcoffset() is None:
        raise ValueError("Receipt requires an explicit time zone")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


class ArchiveLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.dated = set()

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            path = dict(attrs).get("href") or ""
            match = re.fullmatch(LINK, path)
            if match:
                self.dated.add((datetime.strptime(match[1], "%m%d%Y"), BASE + path))


def parse(raw, url):
    match = re.fullmatch(re.escape(BASE) + LINK, url)
    if not match:
        raise ValueError("Expected a dated BLS Employment Situation archive URL")
    sections = re.findall(r"<pre\b[^>]*>(.*?)</pre>", raw.decode("utf-8"), re.I | re.S)
    body, = [part for part in sections if "THE EMPLOYMENT SITUATION" in part and "embargoed until" in part]
    narrative = " ".join(html.unescape(re.sub("<[^>]+>", " ", body)).split())
    stamp = re.search(r"(\d{1,2}:\d{2}) ([ap])\.m\. \(ET\) \w+, (\w+ \d+, \d{4})", narrative)
    report = re.search(r"THE EMPLOYMENT SITUATION [-–] ([A-Z]+) (\d{4}) (.*?)the U\.S\. Bureau", narrative)
    if not stamp or not report:
        raise ValueError("Missing dated release header")
    local = datetime.strptime(f"{stamp[3]} {stamp[1]} {stamp[2]}m", "%B %d, %Y %I:%M %p").replace(tzinfo=ZoneInfo("America/New_York"))
    if local.strftime("%m%d%Y") != match[1]:
        raise ValueError("Archive date and release date disagree")
    month = list(calendar.month_name).index(report[1].title())
    year = int(report[2])
    period = f"{year:04}-{month:02}"
    lead = report[3]
    signed = re.search(r"nonfarm payroll employment[^.;]*?\(([+-]\d[\d,]*)\)", lead, re.I)
    verb = re.search(r"nonfarm payroll employment (rose|increased|fell|declined|decreased) by (\d[\d,]*)", lead, re.I)
    rate = re.search(r"unemployment rate[^;]*?\(?([\d]+\.\d+) percent", lead, re.I)
    if not (signed or verb) or not rate:
        raise ValueError("Unrecognized employment headline")
    payroll = int(signed[1].replace(",", "")) if signed else int(verb[2].replace(",", ""))
    if not signed and verb[1].lower() in {"fell", "declined", "decreased"}:
        payroll = -payroll
    revisions = []
    pattern = rf"for (\w+) was revised (up|down) by ({NUMBER}), from ({NUMBER}) to ({NUMBER})"
    for name, direction, magnitude, old, new in re.findall(pattern, narrative):
        previous, revised, delta = (int(n.replace(",", "")) for n in (old, new, magnitude))
        target = list(calendar.month_name).index(name)
        if revised - previous != delta * (1 if direction == "up" else -1):
            raise ValueError("Revision arithmetic failed")
        revisions.append(dict(period=f"{year - (target > month):04}-{target:02}", previous_jobs=previous, revised_jobs=revised))
    if len(revisions) != 2 or len({r["period"] for r in revisions}) != 2:
        raise ValueError("Unsupported revision wording or count")
    return dict(reporting_period=period, official_published_at=utc(local), publication_precision="minute",
                source_url=url, establishment=dict(survey="CES", payroll_change_jobs=payroll, revisions=revisions),
                household=dict(survey="CPS", unemployment_rate_percent=float(rate[1])))


class JobsStore:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute("""CREATE TABLE IF NOT EXISTS jobs_versions (
            source TEXT, sha256 TEXT, period TEXT, published TEXT, first_received TEXT,
            payload TEXT, PRIMARY KEY(source,sha256))""")

    def record(self, raw, url, received):
        row = parse(raw, url)
        digest = hashlib.sha256(raw).hexdigest()
        receipt = utc(received)
        if receipt < row["official_published_at"]:
            raise ValueError("Receipt predates public release")
        with self.db:
            self.db.execute("""INSERT INTO jobs_versions VALUES (?,?,?,?,?,?)
                ON CONFLICT(source,sha256) DO NOTHING""",
                (url, digest, row["reporting_period"], row["official_published_at"], receipt, json.dumps(row)))
        return self.latest()

    def latest(self):
        row = self.db.execute("""SELECT payload,sha256,first_received FROM jobs_versions
            ORDER BY period DESC,published DESC,first_received DESC,rowid DESC LIMIT 1""").fetchone()
        if row:
            return dict(json.loads(row[0]), version_sha256=row[1], first_received_at=row[2])

    def refresh(self, read, now=lambda: datetime.now(timezone.utc)):
        """read(url) returns complete bytes or raises; no retry or fallback."""
        links = ArchiveLinks()
        links.feed(read(ARCHIVE).decode("utf-8"))
        if not links.dated:
            raise ValueError("No dated Employment Situation links")
        url = max(links.dated)[1]
        raw = read(url)
        return self.record(raw, url, now())
