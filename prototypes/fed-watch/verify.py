"""Run the original eight tests and reproduce both saved outputs offline."""
from datetime import datetime
import hashlib
import json
import lzma
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from jobs_adapter import ARCHIVE, JobsStore

ROOT = Path(__file__).resolve().parent


def load_json(path):
    return json.loads(path.read_text())


def verify(work):
    readout = (ROOT / "readout.html").read_text(encoding="utf-8")
    for expected in (
        'href="https://www.federalreserve.gov/newsevents/pressreleases/monetary20261028a.htm">FOMC statement</a>',
        'href="https://www.federalreserve.gov/newsevents/pressreleases/monetary20261028a1.htm">Implementation note</a>',
        'href="https://www.federalreserve.gov/monetarypolicy/fomcpresconf20261028.htm"',
        'href="https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"',
        'href="https://www.federalreserve.gov/monetarypolicy/files/monetary20261028a1.pdf"',
        'href="https://www.federalreserve.gov/mediacenter/files/FOMCpresconf20261028.pdf"',
        'href="https://www.federalreserve.gov/monetarypolicy/files/fomcminutes20261028.pdf"',
        'href="https://www.federalreserve.gov/monetarypolicy/fomcminutes20261028.htm"',
        "Released November 18, 2026",
        "September 15–16, 2026 projections",
        'href="https://www.federalreserve.gov/monetarypolicy/files/fomcprojtabl20260916.pdf"',
        "<h3>Standing policy</h3>",
        'href="https://www.federalreserve.gov/monetarypolicy/files/fomc_longerrungoals.pdf"',
        "Reaffirmed January 27, 2026",
        "Full text is not automatically fetched.",
    ):
        if expected not in readout:
            raise ValueError("Missing FOMC readout content: " + expected)
    for pattern in ("*.py", "*.json"):
        for path in ROOT.glob(pattern):
            shutil.copyfile(path, work / path.name)
    for filename, expected in load_json(ROOT / "fixture-sha256.json").items():
        # BEA returned identical bytes for the uppercase and lowercase URL aliases.
        source = "oct-pce.html" if filename == "rss-oct-pce.html" else filename
        raw = lzma.decompress((ROOT / "fixtures" / (source + ".xz")).read_bytes())
        if hashlib.sha256(raw).hexdigest() != expected:
            raise ValueError("Fixture digest mismatch: " + filename)
        (work / filename).write_bytes(raw)
    subprocess.run([sys.executable, "-B", "-m", "unittest", "-v",
                    "test_inflation_adapter", "test_jobs_adapter"], cwd=work, check=True)
    inflation = subprocess.check_output(
        [sys.executable, "-B", "inflation_adapter.py", "inflation.sqlite", "--import-receipts",
         "acquisition.json", "rss-acquisition.json", "sep-acquisition.json"], cwd=work)
    if json.loads(inflation) != load_json(ROOT / "latest-inflation.json"):
        raise ValueError("Inflation readout mismatch")
    releases = {row["url"]: row for row in load_json(ROOT / "manifest.json")}
    received = []
    def read(url):
        if url == ARCHIVE:
            return (work / "archive.html").read_bytes()
        row = releases[url]
        raw = (work / row["file"]).read_bytes()
        if hashlib.sha256(raw).hexdigest() != row["sha256"]:
            raise ValueError("Employment release receipt mismatch")
        received.append(datetime.fromisoformat(row["retrieved_at"]))
        return raw

    store = JobsStore(work / "jobs.sqlite")
    try:
        jobs = store.refresh(read, lambda: received[-1])
    finally:
        store.db.close()
    if jobs != load_json(ROOT / "latest-jobs.json"):
        raise ValueError("Employment readout mismatch")
    print("Verified fixture digests and reproduced both saved outputs.")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        verify(Path(directory))
