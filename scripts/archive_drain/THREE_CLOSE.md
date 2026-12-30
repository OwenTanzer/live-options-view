# Three closed Tradier sessions • review only

This is a supervised copy-only library. No job, credential, source fetch,
production configuration, or automatic cleanup is installed. All six slots
are disabled by KEY_PIN=None. Do not edit a reviewed checkout to activate it.

## Decision and scope

After independent review, request separate owner approval for the six slots,
a private empty sibling /srv/optionsview-tradier-pilot-20261230 (root-owned
0755 ancestors, owner 1000:1000 mode 0700, no extra/default ACL), a new
Personal vault key and receipt storage, plus any source acquisition and
its measured request cost. Never use the #529 directory as a destination.
Keep its host pin read-only. No sudo in this code. Do not merge or schedule
as part of review. No access to Kalshi, News, scanner, active spools or
live collector. No entitlement to delete or change retention follows.

Proposed manual start 15:05 Pacific (23:05 UTC) on Dec 30 and 31, 2026
and Jan 4, 2027. Admit QQQ then IBIT serially only 23:00–23:59 UTC
on that exact date, after the producer's successful close and release of
its lease. Skip a missed slot, do not backfill. Stop the pilot on any
ambiguity. No substitutions. Explicit new review for any date change.

Dec 29 MSI protected snapshot sizes were 150,478,708 and 9,853,332 bytes.
Three similar sessions imply 480,996,120 bytes before differences in
packaging. This is a one-day estimate, not a high-water mark. No new paid
storage. Each day allows up to 194 MiB QQQ and 120 MiB IBIT including
encryption, additionally subject to #527 per-file and aggregate bounds.
Six permanent slots total at most 942 MiB. Charge partial stages,
receipts and allocated blocks, count the final hard link only once.
32 MiB guard inside 1 GiB covers metadata and tiny MSI receipts. No
additional persistent local payload copies. This does not budget new
source staging. On Linux use f_bavail on the actual destination, not
/home or privileged free space. Require 8 GiB plus 32 MiB and pending
allocation, and at least 128 available inodes. Serialize via flock,
preallocate and check around every chunk and metadata publication.
External filesystem users can still consume space independently. A low
reading stops further writes and requires inspection, never eviction.
This is not a filesystem quota or protection against an administrator.

## Commissioning contract (still gated)

1. Retain exact reviewed code and trusted MSI host file. Independently
   check host identity, path, permissions, device, available space, MSI
   PrivateEvidence ACL and working memory before each supervised session.
   Keep the MSI and Linux receipts separately and pin the verified receipt
   SHA-256 in the private engineering log outside both systems.
2. Generate a fresh 32-byte random secret in Owen's verified Personal
   account under TITLE, store as base64 concealed password and independently
   read back. Commissioning requires a separately reviewed private binding
   for KEY_PIN (item ID, key SHA-256). Do not commit vault IDs or secrets.
   Only the owner's approved CLI session can decrypt. No unattended vault
   unlock, shared session token or fallback to another recovery key.
3. Supply publish(slot, manifest_pin, read) only with a trusted close
   receipt and an already frozen, independently pinned local snapshot.
   Example slot 2026-12-30-QQQ. The operator adapter read(index, limit)
   returns exact bytes in memory, capped at limit, with index 0 the original
   manifest and 1..N in listed order. No adapter to recurring live sources
   is authorized or included. If not already staged, stop and get separate
   review of the acquisition path, consistency proof and cost. Never read
   a changing spool. The library checks manifest twice, all hashes, start,
   run identity, completion, event counts and exact pack boundaries.
4. AES-GCM with fresh nonce per slot, authenticated host, slot, manifest
   and destination. Plaintext is 4-byte big-endian manifest size, original
   manifest and artifacts in order. Only ciphertext crosses SSH. Each
   create-only .stage inode gets one .bin link, never an overwrite.
   One verification download and one independent replay per slot. Use
   restore(slot, receipt_pin) in a fresh process with the separately
   recorded verified receipt digest and Personal vault access, without
   the source adapter. Compare hashes, counts and reclaim=false. Only then
   proceed to the next slot. No further automated reads. A repeated
   successful publish returns a prior receipt only, not fresh verification.
5. Preserve all sources, both links, keys, marker files and receipts even
   on failure. Stop on any mismatch, timeout, partial attempt, collision,
   host or vault change, unavailable capacity, or producer uncertainty.
   Do not remove markers, retry an ambiguous transfer or start retention.
   Rollback is to stop invoking the library. Any incident read needs new
   authorization and a separate procedure. These are backups, not a
   replacement primary archive.

## Offline review

Run python -B -m unittest discover -s tests -p test_three_close.py using
Python 3.11+ with cryptography. Linux exercises the filesystem tests using
temporary fixtures with simulated capacity. No production transport or
vault access is used. Review #527 and #529 dependencies at their exact
heads. Preserve the original canary and its runbook.
