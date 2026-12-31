"""No network, credentials or deployed timers."""
from datetime import datetime, timedelta
from io import BytesIO
from types import SimpleNamespace
import sys

import pytest

from ops.preopen import publish as p

START = datetime.fromisoformat("2026-12-30T14:30:00+00:00")
DAY = START.date().isoformat()


def calendar(minutes=390):
    return {"start": DAY, "end": DAY, "sessions": {
        DAY: [START.isoformat(), (START + timedelta(minutes=minutes)).isoformat()]}}


@pytest.mark.parametrize("lane,normal,short", [("theme", 26, 14), ("etf", 7, 4)])
def test_schedule(lane, normal, short):
    for duration, count in [(390, normal), (210, short)]:
        assert sum(p.slot(lane, START + timedelta(minutes=i), calendar(duration)) is not None
                   for i in range(-60, 480)) == count
    assert p.publish(None, None, lane, dict(calendar(), sessions={}), lambda: START) == "idle"
    with pytest.raises(ValueError):
        p.slot(lane, START + timedelta(days=1), calendar())


@pytest.mark.parametrize("lane", p.FLAGS)
def test_off(monkeypatch, lane):
    monkeypatch.setattr(sys, "argv", ["test", lane, "--publish"])
    monkeypatch.delenv(p.FLAGS[lane], raising=False)
    with pytest.raises(SystemExit):
        p.main()


class Store:
    exceptions = SimpleNamespace(NoSuchKey=KeyError)

    def __init__(self):
        self.files = {}

    def get_object(self, Bucket, Key):
        return {"ETag": "prior", "Body": BytesIO(self.files[Key]["Body"])}

    def put_object(self, Bucket, Key, **kwargs):
        self.files[Key] = kwargs


@pytest.mark.parametrize("lane,offset", [("theme", 2), ("etf", 5)])
def test_publish(lane, offset):
    store = Store()
    at = START + timedelta(minutes=offset)

    def build(name):
        rows = {str(i): {"observed_at": at.isoformat()} for i in range(9)}
        return {"generated_at": at.isoformat(), "rows": list(rows.values()), "symbols": rows}

    def run(builder):
        return p.publish(store, "fixture", lane, calendar(), lambda: at, builder)

    assert run(build) == "published"
    assert store.files[p.KEYS[lane]]["IfNoneMatch"] == "*"
    assert run(None) == "already published"
    at += timedelta(hours=1)
    with pytest.raises(ValueError):
        run(lambda _: {"rows": [{}] * 9, "symbols": {i: {} for i in range(9)}})
    assert run(build) == "published"
    assert store.files[p.KEYS[lane]]["IfMatch"] == "prior"


def test_history(monkeypatch):
    monkeypatch.setattr(p.overview_history, "publish_once", lambda s, b, cadence_seconds: (s.client, b, cadence_seconds))
    assert p.publish(None, "fixture", "history", None) == (None, "fixture", 120)
