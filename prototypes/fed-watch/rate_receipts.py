"""First actual receipt of an identified, dated observation version."""
from datetime import datetime, timezone
import json


def record(db, source, observation, received):
    if received.utcoffset() is None:
        raise ValueError("receipt requires a timezone")
    stamp = received.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
    version = json.dumps(observation, sort_keys=True, allow_nan=False, separators=(",", ":"))
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS rate_receipts (
            source TEXT, version TEXT, first_received TEXT NOT NULL, PRIMARY KEY(source, version))""")
        db.execute("INSERT OR IGNORE INTO rate_receipts VALUES (?,?,?)", (source, version, stamp))
        first, = db.execute("SELECT first_received FROM rate_receipts WHERE source=? AND version=?",
                            (source, version)).fetchone()
    return dict(observation, first_received_at=first)


def now():
    return datetime.now(timezone.utc)
