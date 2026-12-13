# Offline archive drain

Linux, Python 3.11+, local SQLite and /proc. Run from the checkout.
The CLI accepts a new, private disposable directory in the current directory.
Use the generated basename wherever NAME appears. Keep the fixture on one
host and Python build. Its seal pins filesystem identity and its bytes use the
checked-out News serializer. The commands do not start a collector.

```sh
python -m scripts.archive_drain --init-fixture
python -m scripts.archive_drain NAME
python -m scripts.archive_drain NAME --copy-fixture
python -m scripts.archive_drain NAME --copy-fixture
python -m scripts.archive_drain NAME --restore
python -m scripts.archive_drain NAME --replay-index
python -m scripts.archive_drain --banana
python -m unittest discover -s tests -p test_archive_drain.py -v
```

Inspection is read-only. One JSON report describes the single named run, so
byte totals are for that run. Exit 2 retains the source. Unknown byte counts
are null. Eligibility is advisory and applies only to the three sealed spool
files. There is no reclaim, lifecycle, webhook, public writer, service, live
store or credential option. Keep generated directories out of commits.

## Boundaries and recovery

* [News](../../market_data/news/archive.py) already writes the two gzip
  objects, manifest and availability receipt. Its commit helper clears the
  spool. This fixture uses its spool writer, LocalObjectStore conditional
  create and existing [archive reader](../../market_data/news/reader.py)
  without calling that helper. The same store interface supports private R2.
  There is no second namespace for the same bytes.
* The one approved input here is a generated synthetic observation and
  classification. The owner seal must exactly release it. Inspect
  `news-spool/<run_id>/{observations.jsonl.gz,classifications.jsonl.gz,manifest.draft.json}`.
  The private destination under `private/news/v1/runs/2026-11-16/<run_id>/`
  keeps both names, renames the draft to `manifest.json` and commits
  `commit.json` last. Event and observation fields, schema, revision, source
  window and object hashes survive. The fixed simulation clock dates the receipt.
  No raw News, user data, restricted evidence, open databases, logs, snapshots
  or public pages are inputs. No broad scans or stale lease breaking.
* Hold the fixture directory lock, check writer markers and pin descriptors.
  Reject unknown owner, holds, pending state, unverified inputs, path changes,
  wrong device or identity, excess size or schema drift. Only the exact synthetic
  payload passes. The profile bounds each object at 64 KiB. Read and compare
  bytes and SHA-256 independently of ETags. Recheck the seal, file identities,
  writer and returned versions before advancing. The lock assumes cooperative
  clients in a private workspace. It cannot fence real producers.
* Retry one read timeout after 50 ms. A failed or ambiguous PUT stops the pass.
  Replay with the same NAME after investigating. A matching partial set resumes
  in order. Conflicts or holes under an existing manifest stay protected. Keep
  the spool and quarantine conflicts for review. Never overwrite a damaged key.
  A successful reload and archive-mode query must return the expected revision.
* The receipt on private storage is authoritative. [Projection SQL](projection.py)
  stores only profile, run ID, receipt key, manifest SHA-256 and committed time
  in `fixture-d1.sqlite`. Copy replay repairs a missing or stale row after
  verification. With the spool withheld, restore stays read-only and replay-index
  repairs from the four objects alone using the fixture marker and budget.
  Check the projection field independently. Unavailable leaves the archive valid
  and the index outstanding. No D1 migration, KV, pointer-based archive trust
  or dependency on a notification.
* Meter inputs are synthetic snapshots, never modified. Count retained bytes,
  other keys, reservations and uncertain storage separately from historical
  PUT bytes and monthly requests. Reserve all missing bytes plus a recovery
  floor, request overhead and one cleanup operation before writing. The local
  lock releases on close without a quota call. Retry costs, billed usage and
  cross-process reservations require a real provider-specific ledger in a pilot.
  Space uses fstatvfs on the opened run and destination. The illustrative
  229,376-byte floor sums peak chunk, bounded backlog and recovery, with at
  least 16 free inodes. Banana models /data shrinking from 500,000 to 100,000
  free bytes while /tmp stays at 10,000,000. No Railway volume was opened.

## Measured example and gates

On Python 3.12 the inspect pass reported 2,479 local bytes and 2,692 planned
private bytes. First copy used four creates, eight versioned reads and one
projection row in about 0.24 s including interpreter startup (about 11 kB/s
for this single tiny local fixture). Repeat took about 0.17 s with four reads,
zero creates and zero row changes. These are fixture costs. Determine production
throughput and request classes separately, including the cost of readback.

Before any trial, require independent review of an exact adapter and release
diff, named ownership and exclusive writer coordination, explicit data access,
retention and reuse rights, real writer mount and inode headroom, growth/peak
and backlog measurements, current pending reservations, allowed private keys,
D1 schema/access and operation budgets. Verify current provider triggers and
no public exposure. First rehearse one existing authorized synthetic receipt
read-only, four exact reads, no PUT. Then separately approve a one-run private
canary with one bounded derived row, no deletion and independent restore. Keep
the old index and producer pinned. Stop on disagreement, timeout, pressure,
unknown ownership or changed protection. Disable the canary, ignore the
projection and retain all evidence. Verify supervised and natural receipts
under the approved cadence before any activation decision.
