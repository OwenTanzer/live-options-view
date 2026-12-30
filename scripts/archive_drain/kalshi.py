"""Offline Kalshi copy and restore. No CLI, credential discovery or source mutation."""
import gzip
import io
import hashlib
import json
import sqlite3
from datetime import datetime, timedelta, timezone

BUCKET = "optionsview-private-history"
PREFIX = "kalshi/private/v1"
FIELDS = ("account_id", "id", "received_at", "market", "digest", "payload")
MAX_ROWS, MAX_PARTS, MAX_BYTES = 128, 16, 1 << 20


def require(ok):
    if not ok:
        raise ValueError("incomplete or inconsistent Kalshi evidence")


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False,
                      separators=(",", ":")).encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def instant(text):
    dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    require(dt.isoformat(timespec="milliseconds").replace("+00:00", "Z") == text
            and dt.utcoffset() == timedelta(0))
    return dt


def extract(query, owner, start, end):
    """query(sql, bindings) returns dictionaries from one consistent read snapshot.

    Use closed UTC windows. Bound overflow requires smaller windows. Catalogs
    outside the range accompany their samples. Fill pins are scoped to this
    partition and can be rechecked by re-exporting after later fills.
    """
    require(timedelta(0) < instant(end) - instant(start) <= timedelta(hours=1))
    require(instant(end) <= datetime.now(timezone.utc))
    require(owner.startswith("kalshi:personal:") and owner[16:].isdigit())
    args = (owner, start, end)
    rows = list(query("""SELECT account_id,id,received_at,market,digest,payload
        FROM kalshi_evidence WHERE account_id=? AND received_at>=? AND received_at<?
        ORDER BY received_at,id LIMIT 129""", args))
    require(0 < len(rows) <= MAX_ROWS)
    census = list(query("""SELECT count(*) AS n FROM kalshi_evidence
        WHERE account_id=? AND received_at>=? AND received_at<?""", args))
    require(census == [{"n": len(rows)}])
    ids = {r["id"] for r in rows}
    deps = sorted({json.loads(r["payload"])["catalog_receipt"] for r in rows
                   if r["market"] == "Minute chain" and json.loads(r["payload"]).get("catalog_receipt")} - ids)
    require(len(deps) <= 64)
    if deps:
        marks = ",".join("?" for _ in deps)
        rows.extend(query(f"""SELECT account_id,id,received_at,market,digest,payload
            FROM kalshi_evidence WHERE account_id=? AND id IN ({marks}) ORDER BY id""",
                          (owner, *deps)))
    pins = list(query("""SELECT json_extract(t.value,'$.execution_id') AS execution_id,
        json_extract(t.value,'$.provenance') AS provenance
        FROM users u, json_each(u.record,'$.trades') t
        WHERE u.username=? AND json_extract(t.value,'$.provenance.archive.id') IS NOT NULL
        ORDER BY t.key LIMIT 1001""", (owner,)))
    # A missing user, truncated result, or dangling pin must not certify a
    # complete graph. Match the full receipt before partition filtering so
    # an unrelated existing ID cannot hide an in-window fill.
    census = list(query("""SELECT count(t.key) AS n, count(e.id) AS linked
        FROM users u LEFT JOIN json_each(u.record,'$.trades') t ON true
        LEFT JOIN kalshi_evidence e ON e.account_id=u.username
            AND e.id=json_extract(t.value,'$.provenance.archive.id')
            AND e.received_at=json_extract(t.value,'$.provenance.archive.received_at')
            AND e.digest=json_extract(t.value,'$.provenance.archive.digest')
        WHERE u.username=? AND json_type(u.record,'$.trades')='array'
        GROUP BY u.username""", (owner,)))
    require(len(pins) <= 1000 and census == [{"n": len(pins), "linked": len(pins)}])
    links = [p for p in pins if json.loads(p["provenance"])["archive"]["id"] in ids]
    return build(owner, start, end, rows, links)


def build(owner, start, end, rows, pins):
    require(0 < len(rows) <= MAX_ROWS + 64 and len(pins) <= 1000)
    require(timedelta(0) < instant(end) - instant(start) <= timedelta(hours=1))
    require(owner.startswith("kalshi:personal:") and owner[16:].isdigit())
    index, refs, primary, parts = {}, {}, set(), []
    chunk = bytearray()
    for row in rows:
        require(set(row) == set(FIELDS) and all(isinstance(v, str) for v in row.values()))
        key = row["id"]
        require(row["account_id"] == owner and key and key not in index)
        require(sha(row["payload"].encode()) == row["digest"])
        payload = json.loads(row["payload"])
        instant(row["received_at"])
        if start <= row["received_at"] < end:
            primary.add(key)
        if row["market"] == "Minute chain":
            require("catalog_receipt" in payload)
            refs[key] = payload["catalog_receipt"]
        index[key] = {k: row[k] for k in ("market", "digest", "received_at")}
        line = encode(row) + b"\n"
        require(len(line) <= MAX_BYTES)
        if len(chunk) + len(line) > MAX_BYTES:
            parts.append(gzip.compress(bytes(chunk), mtime=0))
            chunk.clear()
        chunk.extend(line)
    parts.append(gzip.compress(bytes(chunk), mtime=0))
    require(0 < len(primary) <= MAX_ROWS and len(parts) <= MAX_PARTS)
    require(set(index) - primary == set(refs.values()) - primary - {None})
    for ref in refs.values():
        if ref is not None:
            require(ref in index and index[ref]["market"] == "Market catalog")
    seen = set()
    for pin in pins:
        arc = json.loads(pin["provenance"])["archive"]
        require(pin["execution_id"] and pin["execution_id"] not in seen and arc["id"] in primary)
        seen.add(pin["execution_id"])
        require(all(arc[k] == index[arc["id"]][k] for k in ("digest", "received_at")))
    manifest = encode(dict(schema="kalshi.private.v1", source="live-options/kalshi_evidence",
                           owner=owner, start=start, end=end, index=index, catalogs=refs, pins=pins,
                           parts=[dict(sha256=sha(p), size=len(p)) for p in parts]))
    require(len(manifest) <= MAX_BYTES)
    return manifest, parts


def read(client, key, size, digest):
    require(0 < size <= MAX_BYTES + 4096)
    body = client.get_object(Bucket=BUCKET, Key=key)["Body"]
    try:
        data = body.read(size + 1)
    finally:
        body.close()
    require(len(data) == size and sha(data) == digest)
    return data


def ensure(client, key, data):
    # Conditional PUT makes retries safe even after a lost response. A
    # conflict must resolve to the exact bytes. Other failures stop the run.
    try:
        client.put_object(Bucket=BUCKET, Key=key, Body=data, IfNoneMatch="*",
                          ContentType="application/octet-stream")
    except Exception as exc:
        if getattr(exc, "response", {}).get("ResponseMetadata", {}).get("HTTPStatusCode") != 412:
            raise
    require(read(client, key, len(data), sha(data)) == data)


def restore(client, root, size, owner):
    """Restore from independently retained manifest hash into fresh volatile SQLite."""
    require(len(root) == 64 and all(c in "0123456789abcdef" for c in root))
    raw = read(client, f"{PREFIX}/manifests/{root}", size, root)
    meta = json.loads(raw)
    require(meta["owner"] == owner and 0 < len(meta["parts"]) <= MAX_PARTS)
    rows = []
    for part in meta["parts"]:
        digest = part["sha256"]
        require(len(digest) == 64 and all(c in "0123456789abcdef" for c in digest))
        data = read(client, f"{PREFIX}/parts/{digest}", part["size"], digest)
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
            plain = stream.read(MAX_BYTES + 1)
        require(len(plain) <= MAX_BYTES)
        rows.extend(json.loads(line) for line in plain.splitlines())
    db = sqlite3.connect(":memory:")
    try:
        db.execute("""CREATE TABLE kalshi_evidence(account_id TEXT,id TEXT,received_at TEXT,
            market TEXT,digest TEXT,payload TEXT,PRIMARY KEY(account_id,id))""")
        db.executemany("INSERT INTO kalshi_evidence VALUES(?,?,?,?,?,?)",
                       [tuple(row[k] for k in FIELDS) for row in rows])
        db.execute("CREATE TABLE pins(execution_id TEXT PRIMARY KEY,provenance TEXT)")
        db.executemany("INSERT INTO pins VALUES(:execution_id,:provenance)", meta["pins"])
        db.row_factory = sqlite3.Row
        replay = [dict(r) for r in db.execute("SELECT * FROM kalshi_evidence ORDER BY rowid")]
        pins = [dict(r) for r in db.execute("SELECT * FROM pins ORDER BY rowid")]
        require(replay == rows and pins == meta["pins"])
        # Different zlib versions may encode the same decoded rows differently.
        rebuilt = json.loads(build(owner, meta["start"], meta["end"], replay, pins)[0])
        rebuilt["parts"] = meta["parts"]
        require(encode(rebuilt) == raw)
        return dict(root=root, size=size, rows=len(rows), pins=len(pins),
                    catalogs=len(meta["catalogs"]), reclaim=False)
    finally:
        db.close()


def copy_partition(client, query, owner, start, end):
    raw, parts = extract(query, owner, start, end)
    for part in parts:
        ensure(client, f"{PREFIX}/parts/{sha(part)}", part)
    root = sha(raw)
    ensure(client, f"{PREFIX}/manifests/{root}", raw)
    return restore(client, root, len(raw), owner)
