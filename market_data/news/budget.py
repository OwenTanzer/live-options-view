"""Conservative R2 request and storage reservation for the single News scheduler host."""
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
import os
import re
import sqlite3
import threading
from urllib.parse import urlsplit


REQUEST_ALLOWANCE = 4_400_000_000  # monthly, integer nanodollars
STORAGE_ALLOWANCE = 20_000_000_000  # accumulated PUT bytes since baseline
PUT_COST = 4500
FENCE_KEY = "news/v1/_launcher/fence.json"


class BudgetExhausted(RuntimeError):
    pass


def _cleanup_urls(endpoint: str, bucket: str) -> frozenset[str]:
    """Only the exact configured R2 bucket and key, in either SDK address style."""
    parts = urlsplit(endpoint)
    if (parts.scheme != "https" or not parts.hostname or parts.username is not None
            or parts.path not in ("", "/") or parts.query or parts.fragment
            or not re.fullmatch(r"[a-z0-9][a-z0-9.-]*", bucket)):
        raise ValueError("invalid R2 cleanup destination")
    return frozenset({f"https://{parts.netloc}/{bucket}/{FENCE_KEY}",
                      f"https://{bucket}.{parts.netloc}/{FENCE_KEY}"})


def _conditional(headers, etag: str) -> bool:
    match = headers.get("If-Match")
    return (match in (etag, etag.encode("ascii")) and headers.get("If-None-Match") is None
            and headers.get("x-amz-copy-source") is None)


def install(client, path, clock=lambda: datetime.now(timezone.utc), *, fence_bucket=None):
    """Charge before transmission, including SDK retries and failed PUTs.

    The storage counter is a conservative reservation, not retained occupancy.
    Keep monthly request history separate. Reconcile storage only with the
    producer stopped and measured bytes plus unresolved reservations accounted for.
    """
    def connect():
        return sqlite3.connect(path, timeout=5, isolation_level=None)

    with closing(connect()) as db:
        os.chmod(path, 0o600)
        db.execute("CREATE TABLE IF NOT EXISTS usage (period TEXT PRIMARY KEY, amount INTEGER NOT NULL)")
    lock = threading.RLock()
    active = None
    urls = _cleanup_urls(client.meta.endpoint_url, fence_bucket) if fence_bucket is not None else frozenset()

    def charge(periods, cost, size):
        # Close each handle on its owning thread, including on refusal. This
        # also allows Windows callers to remove their verified temporary copy.
        with lock, closing(connect()) as db:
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

    def check_cleanup(params, **kwargs):
        # The serialized S3 API body is available here. Before sending, the
        # SDK may wrap that same body in its normal checksummed stream.
        with lock:
            if active is None or active["thread"] != threading.get_ident():
                return
            body = params["body"]
            actual = body.getvalue() if isinstance(body, BytesIO) else body
            if (active["checked"] or active["spent"] or params["method"] != "PUT"
                    or params["url"] not in urls or not _conditional(params["headers"], active["etag"])
                    or not isinstance(actual, bytes) or actual != active["body"]):
                raise BudgetExhausted("prepaid fence cleanup does not match the owned conditional write")
            active["checked"] = True

    def reserve(request, event_name, **kwargs):
        op = event_name.rsplit(".", 1)[-1]
        cost = {"GetObject": 360, "HeadObject": 360, "DeleteObject": 0}.get(op, PUT_COST)
        size = 0
        if op == "PutObject":
            length = request.headers.get("x-amz-decoded-content-length")
            if length is None:
                length = request.headers["Content-Length"]
            size = int(length)
        month = clock().strftime("%Y-%m")
        with lock:
            if active is not None and active["thread"] == threading.get_ident():
                ticket = active
                if (ticket["spent"] or not ticket["checked"] or op != "PutObject" or request.method != "PUT"
                        or size != len(ticket["body"]) or request.url not in urls
                        or not _conditional(request.headers, ticket["etag"])):
                    raise BudgetExhausted("prepaid fence cleanup permits exactly one matching conditional PUT")
                ticket["spent"] = True
                # The preflight already paid request and bytes, including a
                # likely month rollover. Beyond that window the new month
                # also pays; storage was already fully reserved.
                if month not in ticket["periods"]:
                    charge({month}, cost, 0)
                return
            charge({month}, cost, size)

    if urls:
        client.meta.events.register_last("before-call.s3.PutObject", check_cleanup)
    client.meta.events.register("before-send.s3", reserve)

    def prepay_cleanup(key: str, owner: str, body: bytes):
        """Reserve before claim, then bind one use to the confirmed claim version."""
        if (not urls or key != FENCE_KEY or not re.fullmatch(r"[0-9a-f]{32}", owner)
                or body != json.dumps({"state": "idle", "previous_owner": owner}).encode()):
            raise ValueError("prepayment is restricted to one owned launcher fence cleanup")
        now = clock()
        periods = {now.strftime("%Y-%m"), (now + timedelta(hours=1)).strftime("%Y-%m")}
        # Never refund a prepaid attempt with uncertain outcome.
        charge(periods, PUT_COST, len(body))
        ticket = {"body": body, "periods": periods, "checked": False, "spent": False,
                  "thread": threading.get_ident(), "etag": None}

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

        def bind_confirmed_claim(claim):
            etag = claim.etag
            with lock:
                if (ticket["etag"] is not None or claim.status != "applied" or not isinstance(etag, str)
                        or not re.fullmatch(r'"[!#-~]+"', etag)):
                    raise ValueError("cleanup requires one confirmed, exact claim ETag")
                ticket["etag"] = etag
            return use_once()

        return bind_confirmed_claim

    return prepay_cleanup
