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
  writer and current object identities before advancing. The lock assumes cooperative
  clients in a private workspace. It cannot fence real producers.
* Retry one read timeout after 50 ms. A failed or ambiguous PUT stops the pass.
  Replay with the same NAME after investigating. A matching partial set resumes
  in order. Conflicts or holes under an existing manifest stay protected. Keep
  the spool and quarantine conflicts for review. Never overwrite a damaged key.
  A successful reload and archive-mode query must return the expected revision.
* The receipt on private storage is authoritative. [Projection SQL](projection.py)
  stores only profile, run ID, receipt key, manifest SHA-256 and committed time
  in `fixture-d1.sqlite`. Replay repairs missing rows and stale commit times after
  verification. Conflicting receipt keys or manifest hashes block the run
  and preserve the old row. With the spool withheld, restore stays read-only and replay-index
  repairs from the four objects alone using the fixture marker and budget.
  Check the projection field independently. Unavailable leaves the archive valid
  and the index outstanding. No D1 migration, KV, pointer-based archive trust
  or dependency on a notification.
* Meter inputs are synthetic snapshots, never modified. Count retained bytes,
  other keys, reservations and uncertain storage separately from historical
  PUT bytes and monthly requests. Reserve all missing bytes plus a recovery
  floor, request overhead and one cleanup operation before writing. The local
  lock releases on close without a quota call. The fixture ledger serializes cooperating
  copy processes under that lock. It appends and fsyncs request reservations
  and per-key send intent before I/O. It conservatively keeps unused request
  credits charged. A torn log or absent previously sent object holds the run.
  Inspect, restore and replay-index use only local reads for archive access.
  One disposable budget epoch is supported, with no cross-host coordination,
  provider billing integration or tamper-resistant ledger.
  Space uses fstatvfs on the opened run and destination. The illustrative
  229,376-byte floor sums peak chunk, bounded backlog and recovery, with at
  least 16 free inodes. Banana models /data shrinking from 500,000 to 100,000
  free bytes while /tmp stays at 10,000,000. No Railway volume was opened.

## Measured example and gates

On Python 3.12 the inspect pass reported 2,479 local bytes and 2,692 planned
private bytes. First copy used four creates, eight current-object reads and one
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

## December 29 handoff and staged adoption

The existing News writer already sends the archive to private R2. Its
[budget hook](../../market_data/news/budget.py) charges attempted PUT bytes
before transmission. Failed attempts, retries and repeated writes to one key
can increase that total without increasing retained bytes. The reported
19,999,999,934 out of 20,000,000,000 leaves 66 bytes against a 71-byte
fence release. Another export cannot restore that allowance. The separate
#479 fix prepays cleanup before taking ownership. Its presence on master
does not establish installation or release of a stranded fence. Banana's
suspended full 5 GB volume instead needs a verified writer mount and local
retention decision. Neither incident authorizes deleting evidence.

1. **Reconcile under a separate operational approval.** Wait for the News
   recovery owner to report the writer quiescent and the fence disposition.
   Pin the deployed revision, timer state, recovery copies and old index.
   Take a consistent meter snapshot. For each authorized private and public
   scope, paginate ListObjectsV2 through the final page for current keys.
   Separately paginate ListMultipartUploads and ListParts for each incomplete
   upload. Account for unresolved sends without double counting parts.
   Match current keys, lengths and independent SHA-256 hashes to the pinned
   manifest and its receipt. The [R2 compatibility table](https://developers.cloudflare.com/r2/api/s3/api/)
   marks GetBucketVersioning unsupported. Here get_versioned reads current
   bytes plus ETag. It cannot enumerate or restore earlier versions. Require
   immutable keys or independently verified recovery copies. An ETag alone
   does not prove content identity.
   Missing permission, drift or ambiguous writes remain held. Record a reviewed
   opening occupancy plus outstanding reservations, with the previous ledger
   preserved. Never zero historical request or attempt counters.
2. **Read-only canary.** Obtain explicit data access, retention and reuse
   authority for one sealed run. Independently pin the two object hashes,
   sizes, manifest digest, receipt identity, revision and cutoff. Approve a
   private read-only client with per-request timeouts and SDK retries disabled.
   Allow four exact GETs, no list or writes. Require independent archive-mode
   replay of the expected revision. This CLI exercises the real R2ObjectStore
   interface with a local transport. It lacks a live binding, an independently
   supplied production manifest and a bounded decompressor for external input.
3. **One authorized writer.** Measure peak growth, inode and byte headroom,
   restore speed and operation limits. Use a single transactional authority
   for all writers sharing the allowance. Atomically reserve net new retained
   bytes, request attempts, staging and cleanup before sending. Journal intent
   by immutable key and digest, settle only after authoritative readback,
   retain ambiguous charges and reconcile after crashes. A remote PUT cannot
   participate in a local database transaction. Keep a separate attempt and
   monthly cost history. Trial one approved synthetic run, at most four
   conditional creates, eight reads, zero automatic retries, no public output.
4. **Projection and recovery.** Approve the D1 schema and one-row budget
   separately. Withhold the spool and projection, verify archive restore and
   rebuild the row. Compare the previous index and repeat with zero object
   writes. On conflict stop, preserve both identities and ignore the projection.
5. **Retention gate.** Confirm supervised and natural receipts and throughput
   above growth. Recheck owner release, same file identity, no open writer,
   pending work, quarantine, rollback pin or compliance hold. Independently
   approve a bounded local cleanup trial only then. Disable the canary on
   error and retain both archive and local evidence. No cleanup code here.

## Kalshi personal evidence (offline only)

Run `python -m unittest discover -s tests -p test_kalshi_archive.py`.
The module has no CLI, scheduler, secret loading, production binding or
reclamation code. Never mount it in the public API. Tests use synthetic
records, an in-memory object store and a new in-memory SQLite database.

Supply an authorized private S3-compatible client and a read-only
`query(sql, bindings)` callback backed by **one consistent private snapshot**
of D1 evidence and the owner's linked trade provenance. Do not combine
separately changing live query results. Select an independently reconciled
closed UTC window, at most one hour, with millisecond Z timestamps and an
exclusive end. Subdivide on overflow. Missing hours must remain gaps.
The caller owns window coverage, evidence of the snapshot time, and an
independent protected record of the returned manifest digest, length,
source and partition. An isolated partition cannot prove full history.

`copy_partition(client, query, owner, start, end)` checks the source census
and pins, then conditionally creates content-addressed compressed parts
and a private manifest under the fixed history bucket. The manifest links
IDs, original receipt times, payload hashes, catalog dependencies and
fill execution IDs with their original provenance. No public keys or lists.
The manifest itself contains private data. Keep it and all payloads out of
logs. A failed operation retains the source. Retry the same frozen input
with the same Python/zlib version. Existing objects must verify byte for
byte. A failed final replay leaves an unconfirmed manifest, never a success
receipt. Repeat after later fills with fresh source attribution.

At most 128 primary rows plus 64 dependencies, 1,000 pins, 16 one-MiB
uncompressed parts and one one-MiB manifest per attempt. For N objects,
budget N conditional PUTs and 2N GETs per successful call, including
conflict checks on rerun. Bound SDK retries separately. Verify cost,
private IAM, lifecycle and independent retention before any live run.
`restore(client, root, size, owner)` replays only into empty memory, without
access to the source. The receipt always says `reclaim=False`. Never use
this result to clear D1. Restoring missing production rows and changes
to the preservation hold require separate review.

## Private copy cycles (review only)

No timer, credentials, source writes or cloud provisioning. Use an isolated
environment with Python 3.11+ and cryptography (tested on 51.0.1).
Run from the repository root:

    python -B -m unittest discover -s tests -p test_private_cycle.py

The caller must independently verify private access, including Worker bindings,
account principals, lifecycle, cost and recovery of a dedicated random 32-byte
key from an owner-controlled vault before supplying a client to private_cycle.Vault.
The fixed bucket is inherited from kalshi.BUCKET. No fallback destination.
A prefix alone cannot isolate readers. Never reuse the existing Kalshi rescue
key. Use a single dedicated key per archive namespace. Key rotation and
migration need a new namespace and independent review. Ciphertext sizes and
content digests are visible to storage readers. No raw names go into object paths.

Proposed recurring invocations after approval:

* Tradier once per closed session per underlying. Supply copy_day with the
  independently pinned complete manifest (not a guessed latest object) and
  a version-pinned, bounded source GET callback. This verifies the listed
  artifacts only. A missing session or absent manifest must alert upstream.
* Scanner only after a separately authorized inactive mount. Provide a pinned
  scanner-local-census-v1 document with day and complete artifacts (key,
  bytes, sha256), including journal, local receipt, live windows and in-progress
  files. Independently compare the journal and remote listing first. The
  compare callback must raise on access or transport errors and return None
  only on confirmed absence. Only missing or different bytes are copied.
  Matching files remain dependencies on the original archive. Never schedule
  an automatic mount, scanner launch or pruning.
* For each closed Kalshi window call copy_kalshi with a consistent, read-only
  query snapshot including the fill census. Split overflowing windows. Revisit
  later fills. Empty windows need independent confirmation. No live D1 adapter
  or production restore is included.

One call admits up to 512 files of 8 MiB each, 192 MiB total plus metadata,
or the tighter Kalshi partition limit. With N copied payloads including the
encrypted manifest, allow N conditional PUTs and 2N GETs plus source requests.
Disable SDK retries, use a hard outer time limit and reserve budget before
each run. Pin the returned lane, size and root in a separate private ledger.
Reopen with an independently retrieved key and replay_day or replay_kalshi.
Never advance a checkpoint on errors. Rerun the same pinned input after a
partial write. A 412 is accepted only after authenticated plaintext equality.
This verifies a bounded copy, never authorizes source reclamation.

### Management gate and compatibility

Writes ship disabled. MANAGEMENT_PIN is deliberately unset. No production
signer or provider adapter is installed. Do not replace it with a caller flag.
An independently reviewed deployment must pin the approved account and a
separate management verifier's Ed25519 public key. The verifier must identify
the actual destination client and its one-use Vault challenge over a trusted
channel, then check authenticated Cloudflare management state independently
of S3. It must withhold signatures on incomplete inventories, access errors,
unexpected readers, broad tokens, other administrators, Worker bindings,
public routes or expiry rules. The current shared bucket fails this policy.

Vault.authorize accepts only the signed exact JSON schema in check_target.
Use UTC Unix seconds. A fresh instance has a new random challenge. Every
conditional PUT rechecks the signature, client identity, exact production
endpoint, account, bucket and an age strictly below five minutes. Renew only
after a fresh independent inventory. A client readback cannot mint approval.
This assumes trusted application code and SDK transport, not a sandbox for
untrusted Python. Existing read-only restoration does not require write approval.

For MOO-169 the accepted input is the ordered preflight, event parts and
summary from a complete v2 session. Hold other layouts for separate review.
The summary is read before any write. Identity, event census and counts must
agree. Each compressed part must decode as JSON object records within a
64 MiB expanded limit and 1 MiB per line. Any conflict aborts the run.
A late failure can leave previously verified parts without a confirmed root.
Keep them and the original. Do not retire or advance the checkpoint.
