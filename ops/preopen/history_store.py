"""One history slot. Repeat only the same conditional write, never the sample."""
import logging
import random
import time

from market_data import overview_history as history

TRANSIENT = {"InternalError", "InternalServerError", "ServiceUnavailable",
             "RequestTimeout", "RequestTimeoutException", "500", "502", "503", "504"}


def retryable(error):
    response = getattr(error, "response", None)
    if response is not None:
        code = response.get("Error", {}).get("Code")
        status = response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        # Explicit deny/quota/throttling codes win even with a server status.
        return (status is None or status in (500, 502, 503, 504)) and (
            code in TRANSIENT or (not code and status is not None))
    from botocore.exceptions import (ConnectTimeoutError, ConnectionClosedError,
                                     ReadTimeoutError)
    return isinstance(error, (ConnectTimeoutError, ConnectionClosedError, ReadTimeoutError))


class HistoryStore:
    def __init__(self, client):
        self.client = client

    def get_object(self, **request):
        return self.client.get_object(**request)

    def put_object(self, **request):
        body = request["Body"]
        if (request["Key"] != history.HISTORY_KEY or not isinstance(body, bytes)
                or len(body) > history.MAX_BYTES
                or not (request.get("IfMatch") or request.get("IfNoneMatch") == "*")):
            raise ValueError("expected bounded conditional history write")
        for attempt in range(1, 4):
            try:
                return self.client.put_object(**request)
            except Exception as error:
                code = (getattr(error, "response", None) or {}).get("Error", {}).get("Code")
                if attempt > 1 and code in ("PreconditionFailed", "412"):
                    # A lost response can hide a committed PUT. Never refresh
                    # the precondition or overwrite a different writer's bytes.
                    current = self.get_object(Bucket=request["Bucket"], Key=request["Key"])
                    stream = current["Body"]
                    # A nonempty sized read can defer botocore length and
                    # checksum validation until the following EOF read.
                    if (current.get("ContentLength", len(body)) == len(body)
                            and stream.read(len(body) + 1) == body
                            and stream.read(1) == b""):
                        logging.info("history verified after ambiguous PUT attempt=%d", attempt)
                        return
                if attempt == 3 or not retryable(error):
                    raise
                logging.warning("history transient PUT failure attempt=%d retrying", attempt)
                time.sleep(random.uniform(1, 2) * 2 ** (attempt - 1))
