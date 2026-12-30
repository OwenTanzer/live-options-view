# Closed source handoff for the three-session pilot

Preparation only. The parent pilot remains disabled by default. No live source,
signer, binding, item, credential or provisioning is supplied. No merge required
to run an independently approved, clean, exact stacked checkout. Run both
test_closed_source.py and test_three_close.py via unittest discovery in tests.
Use trusted Python 3.14 with cryptography and botocore (offline MSI signer
test used 1.43.79). Run the Linux descriptor suite on Linux too.

## Trust ceremony after approval only

1. Follow THREE_CLOSE.md for the dedicated Linux sibling, signed-off source
   rights, MSI ACL, known host and independent recovery operator. Do not edit
   KEY_PIN or the previous trial. Use a distinct Personal Password item named
   by three_close.TITLE. Read back the fresh 32 random bytes from the concealed
   base64 field independently. Keep keys out of arguments, history and logs.
2. An independent reviewer verifies the existing read identity's account,
   bucket and Standard storage class via management, and attests the full
   incremental invoice including rounding and tax is within the owner's cap
   across all covered billing periods. No new credentials, broader access, listings
   or public URLs. Require the exact existing account pin and bucket in
   closed_source.py. Stop on any discrepancy, missing rights or new charge.
3. Create once, privately, in the MSI PrivateEvidence directory, the file
   optionsview-tradier-pilot-20261230.binding. JSON keys are root (pilot.ROOT),
   account (lowercase R2 account ID), access_hash (SHA256 of access ID bytes),
   reviewer (independently controlled Ed25519 public key hex), item (new Personal
   item ID), key_hash (SHA256 of decoded random bytes). No secrets in this file.
   Include billing_bounds as the verified UTC invoice start dates followed
   by the exclusive final end date, e.g. ["2026-12-01","2027-01-01","2027-02-01"]
   for two calendar periods. Require coverage of every slot with one or two
   contiguous monthly periods. Stop if the boundaries are uncertain or change.
   Independently record SHA256 of the exact file bytes outside its directory.
   Operator supplies this trusted pin from that record, never by hashing the
   local file at execution. No trust-on-first-use or self-approval.

## Each independently signed closure

Obtain the official production Railway collector_complete log from the
pinned deployment and revision only. Confirm normal close, terminal success,
no retry or replacement writer, both lanes complete with no partial reasons,
date and owner matching the run. The independent reviewer signs the exact
UTF-8 JSON bytes with Ed25519. See authorize() and the synthetic example
in tests/test_closed_source.py for every required field. binding is SHA256
of kalshi.encode(parsed binding). completed_at and issued are UTC integer
epoch seconds. manifest, length and manifest_key come from the lane's
Railway receipt, not an R2 listing. Require ledger_confirmed=true only after
checking the shared ledger and all incremental charges. Signed total_cents
must equal 36 per covered period plus tax_and_fees_cents (whole cents,
rounded up for the entire pilot). Stop before signing on unknown fees,
unbounded shared charges or totals above 100 cents.
Require approval before signing. Signed authority lasts under 30 minutes
within 23:00-23:59 UTC on the exact date. Do not sign stale evidence.

In one fresh process per slot call closed_source.acquire(slot, binding_pin,
statement_bytes, signature_bytes, access_id, secret) using only in-memory
credentials from the approved existing route. No CLI credential parameters.
Use QQQ then IBIT, only after the previous independent restore passes.
The read-only Linux capacity check precedes R2. The last renewal must match
the run owner and day and have expired at or after the close before approval.
The producer samples acquired_at and the 300-second expiry base separately.
Allow 0 through 100 microseconds between samples, with no grace on expiry.
An active lease, lease expired before close, unexpected TTL, stale approval
or changed ETag/body stops acquisition. This is a consistency check, not a
lock on the producer. Signed hashes bind every input through the manifest.
The receiver repeats capacity checks under lock on actual publication.

The exclusive source ledger fsyncs one request reservation before each
direct SigV4 HTTPS GET. No redirect or retry. Count reservations as spent
even on network ambiguity. Two lease reads, two manifest reads, 1 per
artifact. 137 typical, at most 516 per slot and 3096 total across the six
fixed names. Standard Class B at $0.36/million gives $0.00111456 maximum
unrounded and at most one extra $0.36 billing unit before tax within one
billing period. Two periods can cost $0.72 before tax, leaving $0.28
for fees and tax. No Class A. Authenticated response bytes bounded per slot
by the #530 payload ceiling plus 1 MiB repeated manifest and 8192 lease
bytes for accepted data. No persistent source staging. Allow ample MSI RAM
for raw, encrypted and replay buffers. Run serially without debug logging.

Keep approval, signature, source, frozen and all parent receipts. Independently
pin the returned receipt hash. A fresh process calls closed_source.restore(
slot, binding_pin, receipt_pin) without any R2 credentials or source access.
Keep the Linux hard links and markers. Stop on any error, preserve every
attempt and all originals, never reset counters, retry or reclaim. No
scheduler, source-write path or automatic cleanup is provided.
