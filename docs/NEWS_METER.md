# News storage meter rehearsal

This is an offline companion to `market_data/news/budget.py`. The incumbent
writer still charges attempted PUTs before send, including retries. Its
20,000,000,000-byte cap and monthly request limits stay unchanged. Copying
archives again or deleting objects cannot credit this meter.

## Check two saved readings

Use UTC epoch seconds and bytes. The first reading must be the post-adjustment
balance for the previous sample. The second is today's pre-adjustment balance.
No database, credentials or storage access is needed.

```sh
echo '[86400,12000000000,172800,14000000000]' | python3 -B -m scripts.news_meter --check
```

The example exits 1 with 72 hours left. Exit 0 means above seven days at the
last observed rate or flat with room. Exit 1 signals seven days or less,
including the three-day intervention threshold, or unreliable cadence.
Exit 2 rejects bad inputs, including unexplained decreases. Run at daily
intervals. Under 24 hours keeps the prior baseline. Over 48 hours requires a
fresh baseline. A one-interval forecast cannot bound a sudden burst.

## Exercise reconciliation

```sh
python3 -B -m scripts.news_meter
python3 -B -m unittest discover -s tests -p test_news_meter.py
```

The POSIX demo uses a disposable ledger and synthetic evidence. On day four
the 14 GB charge becomes 205,938,563 bytes. That counts 203,091,555 current
private and public bytes, 5,000 incomplete multipart bytes, 7,000 pending
bytes, two full quarantines (seven 262,144-byte pages) and 1,000,000 bytes
of recovery margin. These fixture numbers cannot authorize a live balance.

At or below three projected days a missing proof raises `Hold`. Escalate
the alert and keep all charges. Only a stable, pinned, strictly lower positive
total can replace the bytes row. The SQLite transaction records pre/post
balances, observed attempted-byte growth across adjustments, request counters,
reserve components and the evidence digest. The first balance is a baseline,
not a reconstruction of earlier PUTs. History is append-only under normal
SQLite DML. This cannot protect against a database administrator dropping
triggers or replacing the file. Replay at the same time and balance returns
the receipt. The test launcher meters the parent fence against this ledger
and runs a real local fixture child with no provider billing.

## Supervised host command (separate from the offline demo)

The preceding rehearsal remains offline. The dependent `scripts.news_meter_host`
command is a **first trial only**. Do not wire it into a timer. The command
has no provider mutation methods. It does pause the user timer, temporarily
block its service with a runtime condition, meter reads and change a local ledger if explicitly invoked.

### Before commissioning

Use the separately reviewed checkout beside the unchanged #479 installation.
Use the incumbent Linux user and Python environment with boto3, its existing
`NEWS_BUDGET_DB` and `NEWS_{PRIVATE,PUBLIC}_R2_*` settings. Do not copy
credentials into the plan. Confirm the host is the only writer, the same user
owns all launch paths and manual launches are excluded for this window.
Verify the exact service command, user timer, idle gap of at least ten minutes,
and cgroup v2 visibility. The local service outranks a runtime mask.
Instead, a trial-only runtime drop-in sets `ConditionPathExists=!/`.
The guard checks the loaded fragment, sole drop-in and exact negated
condition through systemd and D-Bus. Its two user manager reloads affect
the entire user manager. Exclude pending unrelated unit edits beforehand.

Both mediaflow-build-proof.timer and its service must be inactive with
no pending job before admission and at each check. They charge the same
ledger. Wait for separate retirement or separately authorized suspension
of this temporary lane. Never rely on exhaustion of its copy slots.
The adapter does not stop or disable that writer. The operator must exclude
manual starts and reactivation throughout the window. These checks alone
cannot serialize an out-of-band writer.

An operator and independent reviewer must pin one private JSON plan. Use
the following exact fields and retain the approved SHA-256 of the file bytes.

* `worker` maps mediaflow-news.service, mediaflow-news.timer, python,
  pilot.json, launch.py, __main__.py, budget.py, publish.py and archive.py
  to independently checked SHA-256 hashes of the installed files. Include
  integer ledger_inode and spool_inode. Recheck against the approved release.
* `unit` is exactly `mediaflow-news`. `ledger`
  and `spool` are resolved absolute paths to the mode 0600 SQLite ledger and
  empty spool. `device` is their integer st_dev. Confirm both against the
  recovery mount. `account` is the existing R2 account ID. `buckets` is
  the exact ordered array [private bucket, public bucket].
* `at` is the new UTC sample in integer epoch seconds, `expires` at most
  600 seconds later. Start within 300 seconds, away from UTC month rollover.
  `usage` maps every period to its integer amount including `bytes`.
  `charged` repeats that bytes balance. `prior` contains `at`, `after`
  and `requests` (the previous post-adjustment reading and monthly rows
  excluding bytes). Use a verified 24–48 hour interval. Above three days
  remaining, continue the advisory check only.
* `policy` contains `pending` (unresolved reservation ID to bytes),
  `quarantines` (the two protected incarnation IDs to [page count, sorted
  unanswered upload IDs]) and positive `recovery_bytes`. Reconcile every
  reservation against the #479 evidence, including ambiguous requests.
  Unknown amounts or a changed quarantine require another decision.
  These offline obligations cannot be inferred from current R2 listings.
* `anchor` maps each of the four exact Nov 27 run keys to [stored length,
  lowercase SHA-256]. Transcribe from the verified private #480 handoff
  (file SHA-256 `3b2b5c094f0de4f8ecf26a57e68bcb1afc9f95abdb1f3bdc5fd149c705ac2c19`).
  This trial requires separate authorization for four fresh conditional
  GETs within the read ceiling. No D1 access.

### One supervised run after approval

```sh
python -B -m scripts.news_meter_host --apply-once "$PLAN" --plan-sha256 "$APPROVED_SHA" --evidence "$NEW_PRIVATE_DIRECTORY"
```

The directory must be new. The command holds a nonblocking ledger flock,
stops only a waiting timer and verifies the effective condition, idle service,
workers, spool and leases. It makes an integrity-checked SQLite backup.
Each scan reads current keys, multipart uploads and parts for both buckets
and conditionally reads fence, head, public index and private commit. The
first scan also verifies the pinned archive via the #480 replay reader.
Live page membership is checked against the commit. This does not hash all
public page bodies. Both inventories must agree, including ETags and sizes.

Before the second scan, independently compare the private inventory.json
to the approved scopes, recovery records and obligations. Its first and
second bucket aliases correspond to the plan's private and public buckets.
Supply its externally verified SHA-256 at the terminal. Do not blindly echo
a local hash. Refuse on uncertainty. The guard allows five minutes including
review. Hard ceilings across both scans are 256 Class A and 32 Class B sends
including retries ($0.00116352 at incumbent rates). Normal GET count is 12.
All attempts remain charged, including failed trials. No additional allowance.

Opening history, storage adjustment and receipt commit together. Independent
reopen must reproduce all counters and an unchanged receipt on repeat.
Review before.sqlite, proof.json, receipt.json, exclusion.json and released.json.
Verify the next **ordinary** timer run, four incumbent sources, private
commit, matching public index and pages, idle fence and unchanged holds.
No manual publish, feed change, D1 projection or deletion by this command.

Reconciliation grants no deletion eligibility. Preserve unique history.
Reclaim a source only under separate authority after verifying an exact
durable duplicate and its restoration. Replay of the Nov 27 run proves
only that run. Generated public caches may expire under their own retention
rules only with retained or reconstructable evidence.

### Stop and rollback

Leave the producer checkout untouched and withdraw the trial command.
The guard exclusively creates the runtime override under
`$XDG_RUNTIME_DIR/systemd/user/mediaflow-news.service.d/90-meter-hold.conf`.
On ordinary failure it checks inode and bytes before removing the file and
its dedicated directory, reloads the user manager and verifies original
identity before restoring the waiting timer. On interruption, partial
creation or replacement, inspect both units and the override immediately.
Never remove an unknown file. Recover only proven trial-owned changes,
reload and verify original identity, no extra conditions and idle workers
before returning the timer to waiting. Never start the service directly.
A successful release requires an active, waiting timer targeting only the
expected service with no pending job. If timer recovery is required, recover
the timer separately. Never repeat the adjustment to restart scheduling.
A failure after COMMIT can leave a valid adjustment. Inspect the reopened
ledger and evidence before acting. Never restore the whole backup over later
charges. A corrective adjustment needs separate approval under exclusion,
preserving all monthly charges, subsequent PUT deltas and history. This
command refuses a second installation. No unattended release is implied.

Offline regression command is `python3 -B -m unittest discover -s tests -p test_news_meter_host.py`.
