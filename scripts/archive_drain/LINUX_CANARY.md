# One encrypted IBIT copy on Linux

Review only. Based directly on #527, independent of the paused #528.
No cloud requests, schedule, source retirement, service changes or merge.
Only the closed Dec 29 IBIT pack is admissible. Use Python 3.11+ with
cryptography on the designated MSI. Run unittest discovery from the repo
root with -s tests -p test_linux_canary.py on Windows and Linux. The
receiver tests use a temporary directory on Linux and no SSH.

1. After CM-32 approval verify the clean exact reviewed checkout, including
   linux_receiver.py. Compare the Linux Box Ed25519 host fingerprint
   independently via Desktop Commander with the existing MSI known_hosts
   record. HOST_PIN commits to the full single address, algorithm and key
   line without its line ending. Confirm owner UID, sole private group,
   existing ext4 free space, empty provisioned target and an unchanged restricted MSI
   PrivateEvidence ACL. Any conflict stops the trial. No new host trust.
   The exact target is /srv/optionsview-ibit-20261229. Have the local
   administrator create it once with mkdir -m 0700 and only on success
   chown 1000:1000. Never adopt or modify an unknown existing directory.
   Check stat and getfacl independently before any key or transfer. Require
   root:root 0755 on / and /srv, UID:GID 1000:1000 and 0700 on the leaf,
   no extended or default ACL anywhere, same filesystem and no symlinks.
   No home storage fallback. Leave an unused directory empty on hold.
2. Use the existing MSI CurrentUser DPAPI evidence reader. Pipe only in memory
   the original manifest followed by artifacts 0000 through 0132 in order to
   linux_canary.run(raw). No plaintext on disk, terminal or command line.
   Disable debug logging and traceback locals. Allow the owner's native
   1Password session when requested. Check the pinned account and Personal
   vault, create one distinct random key via stdin, and retrieve by returned
   item ID before sending any ciphertext. Keep that key only in Personal.
3. One SSH upload of 9,823,425 bytes. One verification and one independent
   restore download of that size each. Total payload 29,470,275 bytes.
   No retries. One pre-provisioned private directory, one staged ciphertext inode with
   a create-only final hard link, two remote read markers and ten or fewer
   MSI receipts. No Linux key, persistent helper, network listener or paid
   resource. Remote stdin contains ciphertext only. The public receiver
   program and digest travel as SSH command arguments.
4. An independent operator in a new MSI process imports only linux_canary
   and invokes restore(item, pin) using the nonsecret item ID and encrypted
   SHA-256 returned from step 2. Preserve the host and attempt receipts.
   No DPAPI source, upload process state or cached recovery key required.
   Verify 133 artifacts, 387210 records, pinned manifest and pack, and
   reclaim=false. The second machine protects against loss of originals.
   Disaster recovery without MSI receipts needs a separate reviewed read.
5. On timeout, partial creation, key conflict, failed replay or uncertain
   acknowledgment stop. Preserve all receipts, item, staging link and
   source. No automatic rollback deletion, overwrites, resets or retries.
   Record the last completed stage privately for reconciliation. There
   is no live service or configuration to roll back.
