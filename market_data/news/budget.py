"""Conservative R2 request and storage reservation for the single News scheduler host."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import os
import sqlite3
import threading
from urllib.parse import urlsplit


REQUEST_ALLOWANCE = 4_400_000_000  # monthly, integer nanodollars
STORAGE_ALLOWANCE = 20_000_000_000  # accumulated PUT bytes since baseline
PUT_COST = 4500


class BudgetExhausted(RuntimeError):
    pass


def install(client, path, clock=lambda: datetime.now(timezone.utc)):
    """Charge before transmission, including SDK retries and failed PUTs.

    The storage counter is a conservative reservation, not retained occupancy.
    Keep monthly request history separate. Reconcile storage only with the
    producer stopped and measured bytes plus unresolved reservations accounted for.
    """
    db = sqlite3.connect(path, timeout=5, isolation_level=None, check_same_thread=False)
    os.chmod(path, 0o600)
    db.execute("CREATE TABLE IF NOT EXISTS usage (period TEXT PRIMARY KEY, amount INTEGER NOT NULL)")
    lock = threading.RLock()
    active = None

    def charge(periods, cost, size):
        with lock:
            db.execute("BEGIN IMMEDIATE")
            try:
                for key, delta, limit in ([(month, cost, REQUEST_ALLOWANCE) for month in sorted(periods)]
                                          + [("bytes", size, STORAGE_ALLOWANCE)]):
                    db.execute("INSERT INTO usage VALUES (?, ?) ON CONFLICT(period) "
                               "DO UPDATE SET amount=amount+excluded.amount", (key, delta))
                    if db.execute("SELECT amount FROM usage WHERE period=?", (key,)).fetchone()[0] > limit:
                        raise BudgetExhausted("News budget exhausted: scheduler must pause")
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise

    def reserve(request, event_name, **kwargs):
        nonlocal active
        op = event_name.rsplit(".", 1)[-1]
        cost = {"GetObject": 360, "HeadObject": 360, "DeleteObject": 0}.get(op, PUT_COST)
        size = 0
        if op == "PutObject":
            # Checksummed PUTs may use aws-chunked framing.
            length = request.headers.get("x-amz-decoded-content-length")
            if length is None:
                length = request.headers["Content-Length"]
            size = int(length)
        month = clock().strftime("%Y-%m")
        with lock:
            if active is not None and active["thread"] == threading.get_ident():
                ticket = active
                if (ticket["spent"] or op != "PutObject" or size != ticket["size"]
                        or not urlsplit(request.url).path.endswith("/" + ticket["key"])):
                    raise BudgetExhausted("prepaid fence cleanup permits exactly one matching PUT")
                ticket["spent"] = True
                # The preflight already paid both bytes and request, including
                # a likely month rollover. Beyond that window the new month
                # must also pay; storage was already fully reserved.
                if month not in ticket["periods"]:
                    charge({month}, cost, 0)
                return
            charge({month}, cost, size)

    client.meta.events.register("before-send.s3", reserve)

    def prepay_cleanup(key: str, size: int):
        """Reserve one conditional cleanup PUT; never prepay arbitrary writes."""
        nonlocal active
        if key != "news/v1/_launcher/fence.json" or not 0 < size <= 200:
            raise ValueError("prepayment is restricted to one launcher fence cleanup")
        now = clock()
        periods = {now.strftime("%Y-%m"), (now + timedelta(hours=1)).strftime("%Y-%m")}
        # Conservative: if the fence claim or cleanup is never sent, retain the
        # debit rather than risk refunding an operation with uncertain outcome.
        charge(periods, PUT_COST, size)
        ticket = {"key": key, "size": size, "periods": periods, "spent": False,
                  "thread": threading.get_ident()}

        @contextmanager
        def use_once():
            nonlocal active
            with lock:
                if ticket["spent"] or active is not None or ticket["thread"] != threading.get_ident():
                    raise RuntimeError("launcher cleanup reservation cannot be reused")
                active = ticket
            try:
                yield
            finally:
                with lock:
                    ticket["spent"] = True
                    if active is ticket:
                        active = None

        return use_once()

    return prepay_cleanup
