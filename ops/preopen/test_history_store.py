"""Offline R2 outcomes. No client, credentials or timer required."""
from io import BytesIO
import json
from unittest.mock import Mock

import pytest

from ops.preopen import history_store as h
from ops.preopen.publish import publish


def failure(code, status):
    error = RuntimeError(code)
    error.response = {"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": status}}
    return error


@pytest.fixture
def delays(monkeypatch):
    waits = []
    monkeypatch.setattr(h.time, "sleep", waits.append)
    return waits


def write(client, **condition):
    h.HistoryStore(client).put_object(Bucket="test", Key=h.history.HISTORY_KEY,
                                      Body=b"fixed", **condition)


def test_recover_same_sample(delays):
    store = Mock()
    strip = {"schema_version": 2, "universe_version": h.history.UNIVERSE_VERSION,
             "timestamp": "2026-12-31T15:00:00+00:00", "prices": {}, "feed_stale": False}
    store.get_object.side_effect = [{"Body": BytesIO(json.dumps(strip).encode())},
                                    failure("NoSuchKey", 404)]
    store.put_object.side_effect = [failure("InternalError", 500),
                                    failure("ServiceUnavailable", 503), {}]
    assert publish(store, "test", "history", None) == "published"
    assert store.get_object.call_count == 2
    calls = store.put_object.call_args_list
    assert len(calls) == 3 and calls[0] == calls[1] == calls[2]
    assert calls[0].kwargs["IfNoneMatch"] == "*"
    assert len(json.loads(calls[0].kwargs["Body"])["cycles"]) == 1
    assert len(delays) == 2 and 1 <= delays[0] <= 2 and 2 <= delays[1] <= 4


@pytest.mark.parametrize("stored", [b"fixed", b"fixed-other", b"different"])
def test_lost_ack_or_competing_change(stored, delays):
    client = Mock()
    client.put_object.side_effect = [failure("InternalError", 500), failure("PreconditionFailed", 412)]
    client.get_object.return_value = {"Body": BytesIO(stored)}
    if stored == b"fixed":
        write(client, IfMatch="prior")
    else:
        with pytest.raises(RuntimeError, match="PreconditionFailed"):
            write(client, IfMatch="prior")
    assert client.get_object.call_count == 1
    assert [c.kwargs["IfMatch"] for c in client.put_object.call_args_list] == ["prior"] * 2


@pytest.mark.parametrize("code,status,n", [
    ("AccessDenied", 403, 1), ("BillingDisabled", 402, 1), ("QuotaExceeded", 503, 1),
    ("SlowDown", 503, 1), ("Throttle", 429, 1), ("InvalidRequest", 400, 1),
    ("PreconditionFailed", 412, 1), ("InternalError", 500, 3)])
def test_terminal_propagates_to_stop_guard(code, status, n, delays):
    client = Mock()
    client.put_object.side_effect = failure(code, status)
    with pytest.raises(RuntimeError, match=code):
        write(client, IfMatch="prior")
    assert client.put_object.call_count == n and len(delays) == n - 1
    client.get_object.assert_not_called()


def test_transport_timeout(delays):
    errors = pytest.importorskip("botocore.exceptions")
    client = Mock()
    client.put_object.side_effect = [errors.ReadTimeoutError(endpoint_url="offline"), {}]
    write(client, IfMatch="prior")
    assert len(delays) == 1


def test_refuse_unconditional():
    with pytest.raises(ValueError):
        write(Mock())
