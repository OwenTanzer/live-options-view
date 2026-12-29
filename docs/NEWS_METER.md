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

## Boundary for a future supervised adapter

There is no live apply command, provider adapter, alert delivery or schedule.
The demo generates its own pin. Independent authority remains a release gate.

* Exclude every admission path and prove the scheduler stopped, workers
  drained and leases absent through commit. The fixture flock and simulated
  status cannot prove exclusion on the host.
* Under exclusion obtain two complete, matching current-key inventories for
  both dedicated buckets. Include every unfinished multipart upload and all
  its parts. Reject pagination gaps, duplicate identities, errors or drift
  before normalizing into maps. Bind idle fence and publication head readbacks
  to the listed objects. Independently pin the sample time, charged balance,
  inventories and reserve policy, including all ambiguous writes and both
  quarantines. Preserve their full reservation even on an empty page listing.
* Charge inventory requests through existing accounting **before** opening
  the SQLite write transaction. Supply frozen captures under continued
  exclusion and recheck balances. Never call a charging client while holding
  the ledger write lock. Preserve every monthly row and the existing cleanup
  prepayment. Require a verified backup and independently retained evidence.
* Review and authorize host integration separately. Verify the next ordinary
  publish, idle fence, archive and public readback before unattended use.
  No object retirement, feed expansion or scanner action belongs here.
