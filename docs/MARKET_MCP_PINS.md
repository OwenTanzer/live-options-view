# Prepare a Market MCP reader pin PR

The [preparation workflow](../.github/workflows/prepare-market-mcp-pins.yml) runs
on a push to master touching `market_mcp/`. It uses read access and creates
a seven-day candidate patch. It cannot open a PR, approve, publish or deploy.
The [publisher](../.github/workflows/publish-market-mcp-guide-525.yml) and
its source, tag, image and manual release checks stay separate.

## What qualifies

Use one independently reviewed reader PR. ChejDevi's CM-32 approval must
cover the final head before merge. The merge must preserve that exact tree
and its first-parent diff must match the PR's files and blobs. Only ordinary
added or modified top-level reader files qualify. A changed file layout,
mixed merge, outstanding change request, missing review, ambiguous history,
stale master or unverified previous release stops preparation. Use the existing
manual review procedure for exceptions. Never broaden a guard to recover a run.

The generator reads Git blobs to compute the source, tree, first parent,
explicit path list, 27-file LF and Windows manifests, guide fingerprint and
release tag prefix. It resolves the previous successful manual publisher run
to a GHCR digest. That digest is a **candidate rollback** until the operator
checks production. Actions has no Railway credential. The candidate job runs
the proposed smoke checks against unstamped and stamped exports. The full
image build runs on the subsequent pin PR.

## Operator steps

1. Check the successful preparation run for the exact reader merge. Start
   with a clean, full-history checkout, authenticated GitHub and Railway
   CLIs and Python 3.10+. Set `SOURCE` to that 40-character merge SHA,
   `RUN` to the preparation run ID and `ATTEMPT` to its attempt number.
   Use a fresh directory outside the repository for the downloaded patch.

   ```bash
   git fetch origin master
   git worktree add -b "reader-pins-$SOURCE" "../reader-pins-$SOURCE" "$SOURCE"
   cd "../reader-pins-$SOURCE"
   evidence="$(mktemp -d)"
   gh run download "$RUN" -n "reader-pins-$SOURCE-$ATTEMPT" -D "$evidence"
   python3 -B .github/scripts/prepare_market_mcp_pins.py --apply "$evidence/reader.patch"
   git diff --cached --check
   git diff --cached
   ```

2. The command regenerates the patch, compares its bytes, checks master and
   the canonical open PR branch, and reads Railway status for the one
   production reader. The configured image, sole active deployment, latest
   successful deployment and registry digest must agree. Only the local
   index and working files change. Review the diff against the source and
   running rollback. A pin may be unchanged when its input bytes are unchanged.
3. Use an existing workflow-authorized login to commit, push the branch and
   open a draft PR against master. Include the source, rollback and preparation
   run. Require independent review on that exact pin PR head and the normal
   publisher verification checks. If master or the deployment changes, stop
   and reconcile before release.
4. After approval and merge, the existing authorized operator still dispatches
   publication manually. Confirm the published digest and the reader rollout
   separately. Never restart collectors or other services for this procedure.

Run the offline replay and rejection tests from the repository root with
`python3 -B -m unittest discover -s .github/scripts -p 'test_prepare_market_mcp_pins.py'`.
The replay uses the historical #548 and #549 commits in a disposable clone.
