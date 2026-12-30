import io
import json
import sqlite3
import unittest

from scripts.archive_drain import kalshi as k

OWNER = "kalshi:personal:1"
START, END = "2026-12-23T01:00:00.000Z", "2026-12-23T02:00:00.000Z"


class Conflict(Exception):
    response = {"ResponseMetadata": {"HTTPStatusCode": 412}}


class Store:
    def __init__(self):
        self.items = {}
        self.fail = None

    def put_object(self, *, Bucket, Key, Body, IfNoneMatch, ContentType):
        assert Bucket == k.BUCKET and IfNoneMatch == "*"
        if Key in self.items:
            raise Conflict()
        self.items[Key] = Body
        if self.fail == "ack":
            raise TimeoutError

    def get_object(self, *, Bucket, Key):
        assert Bucket == k.BUCKET
        data = self.items[Key]
        if self.fail == "corrupt":
            data = b"x" + data[1:]
        return {"Body": io.BytesIO(data)}


class Archive(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        db = self.db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.executescript("""
          CREATE TABLE kalshi_evidence(account_id,id,received_at,market,digest,payload);
          CREATE TABLE users(username,record);
        """)
        self.add("catalog", "Market catalog", "{ }", "2026-12-23T00:59:00.000Z")
        data = '{ "catalog_receipt": "catalog", "field":"ñ" }'
        self.add("sample", "Minute chain", data)
        link = dict(id="sample", digest=k.sha(data.encode()), received_at=START)
        self.trade = dict(execution_id="pin", provenance=dict(archive=link, book={"sequence": 3}))
        db.execute("INSERT INTO users VALUES(?,?)", (OWNER, json.dumps(dict(trades=[self.trade]))))

    def add(self, key, market, payload, received=START, owner=OWNER):
        self.db.execute("INSERT INTO kalshi_evidence VALUES(?,?,?,?,?,?)",
                        (owner, key, received, market, k.sha(payload.encode()), payload))

    def query(self, sql, args):
        self.assertTrue(sql.strip().startswith("SELECT"))
        return [dict(r) for r in self.db.execute(sql, args)]

    def copy(self):
        return k.copy_partition(self.store, self.query, OWNER, START, END)

    def test_repeat_and_restore_without_source(self):
        self.add("foreign", "Market catalog", "{}", owner="kalshi:personal:2")
        self.add("next", "Market catalog", "{}", END)
        receipt = self.copy()
        self.assertEqual(receipt, self.copy())
        self.assertEqual((receipt["rows"], receipt["pins"], receipt["reclaim"]), (2, 1, False))
        self.assertEqual(len(self.store.items), 2)
        self.db.close()
        self.assertEqual(k.restore(self.store, receipt["root"], receipt["size"], OWNER), receipt)

    def test_lost_ack_and_partial_resume(self):
        for i in range(13):
            self.add(str(i), "extra", json.dumps({"x": "a" * 90000}))
        self.store.fail = "ack"
        with self.assertRaises(TimeoutError):
            self.copy()
        self.assertEqual(len(self.store.items), 1)
        self.store.fail = None
        self.assertEqual(self.copy()["rows"], 15)
        self.assertEqual(len(self.store.items), 3)

    def test_readback_failure_prevents_manifest(self):
        self.store.fail = "corrupt"
        with self.assertRaises(ValueError):
            self.copy()
        self.assertFalse(any("/manifests/" in key for key in self.store.items))

    def test_tamper_and_wrong_owner(self):
        r = self.copy()
        with self.assertRaises(ValueError):
            k.restore(self.store, r["root"], r["size"], "kalshi:personal:2")
        key = next(iter(self.store.items))
        self.store.items[key] = bytes(len(self.store.items[key]))
        with self.assertRaises(ValueError):
            self.copy()
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM kalshi_evidence").fetchone()[0], 2)

    def test_missing_dependency(self):
        self.add("dangling", "Minute chain", '{"catalog_receipt":"missing"}')
        with self.assertRaises(ValueError):
            self.copy()
        self.assertFalse(self.store.items)

    def test_account_with_no_fills(self):
        self.db.execute("UPDATE users SET record=?", (json.dumps(dict(trades=[])),))
        self.assertEqual(self.copy()["pins"], 0)

    def test_outside_id_cannot_hide_contradictory_pin(self):
        self.add("outside", "extra", "{}", END)
        arc = self.trade["provenance"]["archive"]
        original = arc["digest"]
        outside = k.sha(b"{}")
        for stamp, digest in ((START, original), (START, outside), (END, original)):
            with self.subTest(stamp=stamp, original=digest == original):
                arc.update(id="outside", received_at=stamp, digest=digest)
                self.db.execute("UPDATE users SET record=?", (json.dumps(dict(trades=[self.trade])),))
                with self.assertRaises(ValueError):
                    self.copy()
                self.assertFalse(self.store.items)

    def test_exact_outside_receipt_stays_in_its_own_partition(self):
        self.add("outside", "extra", "{}", END)
        self.trade["provenance"]["archive"] = dict(id="outside", digest=k.sha(b"{}"), received_at=END)
        self.db.execute("UPDATE users SET record=?", (json.dumps(dict(trades=[self.trade])),))
        self.assertEqual(self.copy()["pins"], 0)
        other = k.copy_partition(self.store, self.query, OWNER, END, "2026-12-23T03:00:00.000Z")
        self.assertEqual(other["pins"], 1)
        self.assertFalse(other["reclaim"])

    def test_orphan_fill_blocks_archive(self):
        self.trade["provenance"]["archive"]["id"] = "absent"
        self.db.execute("UPDATE users SET record=?", (json.dumps(dict(trades=[self.trade])),))
        with self.assertRaises(ValueError):
            self.copy()
        self.assertFalse(self.store.items)

    def test_truncated_read(self):
        self.add("extra", "extra", "{}")
        def partial(sql, args):
            return self.query(sql, args)[:1]
        with self.assertRaises(ValueError):
            k.copy_partition(self.store, partial, OWNER, START, END)
        self.assertFalse(self.store.items)

    def test_corrupt_fill(self):
        self.trade["provenance"]["archive"]["digest"] = "wrong"
        self.db.execute("UPDATE users SET record=?", (json.dumps(dict(trades=[self.trade])),))
        with self.assertRaises(ValueError):
            self.copy()
        self.assertFalse(self.store.items)

    def test_bad_payload(self):
        self.db.execute("UPDATE kalshi_evidence SET digest='bad'")
        with self.assertRaises(ValueError):
            self.copy()

    def test_overflow(self):
        for i in range(128):
            self.add(str(i), "extra", "{}")
        with self.assertRaises(ValueError):
            self.copy()
        self.assertFalse(self.store.items)
