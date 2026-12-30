# One sealed canary — review and operator boundary

This isolated path depends on private_cycle validators. It does not change
the recurring gate. No production verifier pin, credential discovery,
account changes, deployment, provisioning or scheduling are included.
Run tests with cryptography installed in an isolated Python 3.11+ environment:

    python -B -m unittest discover -s tests -p test_sealed_canary.py

## Before any provider change

1. Obtain independent review of the exact head and its base. Verify the
   operator's pinned Cloudflare account hash against authenticated management.
   The sole allowed partition is the closed 2026-12-29 IBIT manifest identified
   by MANIFEST. Concatenate its original 29,772 bytes and its 133 artifact
   byte strings in manifest order in memory. Verify PACK, every digest,
   summary and the 387,210 events. No raw temp file or logging.
2. Check incremental billing for the entire exercise, including bucket
   creation, management calls, storage, retrieval and rounding. At most
   250,000,000 bytes, 600 writes, 2,000 reads and USD 1 inclusive. Count
   setup against those limits. The code narrows object transfer to one
   9,823,425-byte ciphertext PUT plus one verification GET and one separate
   restore GET. No automatic retries. The 1M Class A breakpoint can add
   USD 4.50. A usage snapshot alone cannot establish a hard ceiling on a
   shared account. If a threshold risk cannot be excluded, stop BEFORE
   provisioning and obtain a specific billing decision. Never add a plan.
3. Only after review and cost clearance, use a new dedicated unbound Standard
   bucket named by BUCKET. Refuse a pre-existing target. Inventory all
   principals, tokens and Worker bindings independently using management
   access. Compare identities and scopes to the reviewed baseline, not just
   counts. Two existing super admins and six existing all-bucket tokens
   can access/delete ciphertext; no additional readers, public routes,
   notifications or expiry. Use a trusted unmodified SDK client for the
   exact account endpoint with scoped authority, no retries, proxies,
   redirects or extra request hooks. Do not grant broad permissions.
4. Use a fresh random 32-byte owner-only recovery key saved and independently
   read back in Owen's Personal vault. No rescue key reuse. Never store the
   decryption key in R2 or in a Worker. The separate management signer must
   have its public verification key pinned by independent review; no caller
   flag or self-signed approval. VERIFIER is deliberately unset pending this.
   Sign the exact canonical JSON in _gate plus checked_at (UTC epoch seconds)
   and max_incremental_cents. Bind the one job challenge and ciphertext
   digest through the trusted operator session. Never sign on missing proof.

## One attempt and recovery

Run Canary.run only on the designated MSI using its existing protected
PrivateEvidence directory. Preserve the exclusive attempt file even if
the request fails. Require a successful create-only PUT and verified read.
Each GET requires its own exclusive, flushed reservation in the same protected
MSI directory. Failed or ambiguous reads spend that slot. Keep all four files
(attempt, verify, verified, restore). No remote read on a bad key or digest.
An independent operator then invokes restore on that MSI with an independently
retrieved key, authenticated read-only client, and locally pinned ciphertext
digest. Retain the receipt and verify manifest, pack, count and replay.
No other copies or recurring work. On a conflict, timeout or integrity
failure halt, preserve all evidence and reconcile the one attempted key
before any separately authorized action. Do not remove the attempt marker,
overwrite or delete objects, rotate keys, reclaim sources, or restart services.
Conditional creation prevents overwrite by this client; it is not WORM
protection against account administrators.
