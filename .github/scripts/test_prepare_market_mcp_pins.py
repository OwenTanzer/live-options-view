"""Offline release replay. The two fixed commits must be available locally."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import prepare_market_mcp_pins as pins

SOURCE = "9b6766324cd6e37d07478a6a7a2c97549338376d"
MERGED = "eca85c9e090de5acc4eafd61261784447b879452"
HEAD = "dc68767f6747b7b7339c222df79b6047d9264da0"
PARENT = "5369c77347064f7f67d84e4b716d97637344e31a"
TREE = "45066c7e15fbc8c387b1f79a9729121a83535516"
ROLLBACK = "sha256:9bc162801f4bcd58452831695e0441ac21c2a69c5549debb5b052ac3f9478bde"


def railway():
    service = {
        "serviceId": pins.READER, "source": {"image": f"ghcr.io/{pins.PACKAGE}@{ROLLBACK}"},
        "activeDeployments": [{"id": "active"}],
        "latestDeployment": {"id": "active", "status": "SUCCESS", "meta": {"imageDigest": ROLLBACK}},
    }
    env = {"id": pins.PRODUCTION, "serviceInstances": {"edges": [{"node": service}]}}
    return {"id": pins.PROJECT, "environments": {"edges": [{"node": env}]}}, service


class Pins(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        names = pins.git("diff", "--name-only", PARENT, SOURCE).decode().splitlines()
        cls.files = [{"filename": n, "sha": pins.rev(f"{SOURCE}:{n}"), "status": "modified"}
                     for n in names]

    def setUp(self):
        self.pr = {"number": 548, "merge_commit_sha": SOURCE, "merged_at": "2027-01-01T15:51:38Z",
                   "base": {"sha": PARENT, "ref": "master", "repo": {"full_name": pins.REPO}},
                   "user": {"login": "OwenTanzer"}, "head": {"sha": HEAD}}
        self.approval = {"state": "APPROVED", "user": {"login": "ChejDevi"}, "commit_id": HEAD,
                         "submitted_at": "2027-01-01T15:50:13Z"}
        self.responses = {
            f"commits/{SOURCE}/pulls?per_page=100": [self.pr],
            f"git/commits/{HEAD}": {"tree": {"sha": TREE}},
            "pulls/548/reviews?per_page=100": [self.approval],
            "pulls/548/files?per_page=100": self.files,
            "git/ref/heads/master": {"object": {"sha": SOURCE}},
            f"pulls?state=open&base=master&head=OwenTanzer:reader-pins-{SOURCE}": [],
        }
        mock = patch.object(pins, "api", side_effect=self.responses.__getitem__)
        mock.start()
        self.addCleanup(mock.stop)

    def test_exact_review(self):
        self.assertEqual(pins.reviewed_paths(SOURCE, PARENT, TREE), [f["filename"] for f in self.files])

    def test_approval_is_specific_and_current(self):
        for change in [{"commit_id": PARENT}, {"state": "DISMISSED"}, {"user": {"login": "other"}},
                       {"submitted_at": "2027-01-01T15:52:00Z"}]:
            self.responses["pulls/548/reviews?per_page=100"] = [self.approval | change]
            with self.subTest(change=change), self.assertRaises(pins.GuardError):
                pins.reviewed_paths(SOURCE, PARENT, TREE)
        self.responses["pulls/548/reviews?per_page=100"] = [self.approval]
        self.pr["user"]["login"] = "ChejDevi"
        with self.assertRaises(pins.GuardError):
            pins.reviewed_paths(SOURCE, PARENT, TREE)

    def test_changed_tree_or_unreviewed_path(self):
        with self.assertRaises(pins.GuardError):
            pins.reviewed_paths(SOURCE, PARENT, HEAD)
        for diff in [{"filename": "site/shared.js"}, {"filename": "market_mcp/x$(echo).js"},
                     {"status": "renamed"}, {"sha": TREE}]:
            self.responses["pulls/548/files?per_page=100"] = [self.files[0] | diff]
            with self.subTest(diff=diff), self.assertRaises(pins.GuardError):
                pins.reviewed_paths(SOURCE, PARENT, TREE)
        self.responses["pulls/548/files?per_page=100"] = self.files[:1]
        with self.assertRaises(pins.GuardError):
            pins.reviewed_paths(SOURCE, PARENT, TREE)

    def test_previous_publication_tied_to_workflow_and_registry(self):
        run = {"id": 53162848219, "run_attempt": 1, "head_sha": MERGED, "path": pins.PUBLISHER,
               "event": "workflow_dispatch", "head_branch": "master", "conclusion": "success"}
        key = ("actions/workflows/publish-market-mcp-guide-525.yml/runs?"
               "branch=master&event=workflow_dispatch&status=success&per_page=1")
        self.responses[key] = {"workflow_runs": [run]}
        with patch.object(pins, "urlopen") as fetch:
            response = fetch.return_value.__enter__.return_value
            response.read.side_effect = [b'{"token":"anonymous"}', b"manifest"] * 2
            response.headers = {"Docker-Content-Digest": "sha256:" + pins.sha256(b"manifest")}
            self.assertEqual(pins.previous_digest(MERGED), response.headers["Docker-Content-Digest"])
            self.assertTrue(fetch.call_args.args[0].full_url.endswith(f"/{SOURCE}-run-53162848219-1"))
            response.headers = {"Docker-Content-Digest": ROLLBACK}
            with self.assertRaisesRegex(pins.GuardError, "registry digest mismatch"):
                pins.previous_digest(MERGED)
            run["head_sha"] = SOURCE
            with self.assertRaisesRegex(pins.GuardError, "publisher differs"):
                pins.previous_digest(MERGED)
            run["event"] = "pull_request"
            with self.assertRaisesRegex(pins.GuardError, "unexpected previous run"):
                pins.previous_digest(MERGED)

    def test_live_service_identity(self):
        status, service = railway()
        pins.check_live(status, ROLLBACK)
        for change in [{"activeDeployments": []}, {"serviceId": "other"}, {"source": {"image": "tag"}},
                       {"activeDeployments": [{"id": "other"}]},
                       {"latestDeployment": service["latestDeployment"] | {"status": "DEPLOYING"}},
                       {"latestDeployment": service["latestDeployment"] | {"meta": {"imageDigest": "old"}}}]:
            with patch.dict(service, change), self.assertRaises(pins.GuardError):
                pins.check_live(status, ROLLBACK)

    def test_refuse_template_and_rollback_drift(self):
        workflow = pins.blob(SOURCE, pins.PUBLISHER).decode()
        with self.assertRaises(pins.GuardError):
            pins.runtime(SOURCE, workflow.replace("site/shared.js", "unexpected"))
        for digest in ["latest", pins.field(workflow, "ROLLBACK", "sha256:" + pins.HASH)]:
            with self.assertRaises(pins.GuardError):
                pins.render(SOURCE, PARENT, TREE, [], digest)

    def test_end_to_end_patch_in_disposable_checkout(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "reader"
            artifact = Path(tmp) / "reader.patch"
            pins.git("clone", "-q", "--shared", "--no-checkout", ".", str(root))
            original = os.getcwd()
            try:
                os.chdir(root)
                pins.git("checkout", "-q", "--detach", SOURCE)
                pins.git("update-ref", "refs/remotes/origin/master", SOURCE)
                with patch.object(pins, "previous_digest", return_value=ROLLBACK), \
                        patch.object(sys, "argv", ["pins", "--prepare", str(artifact)]):
                    pins.main()
                self.assertEqual(pins.git("status", "--porcelain"), b"")
                expected = artifact.read_bytes()
                artifact.write_bytes(expected + b"tampered")
                real = subprocess.check_output

                def output(cmd, **kw):
                    if cmd[0] == "mock-railway":
                        self.assertEqual(cmd[1], "status")
                        return json.dumps(railway()[0]).encode()
                    return real(cmd, **kw)

                with patch.object(pins, "previous_digest", return_value=ROLLBACK), \
                        patch.object(sys, "argv", ["pins", "--apply", str(artifact)]), \
                        patch.object(pins.shutil, "which", return_value="mock-railway"), \
                        patch.object(subprocess, "check_output", side_effect=output):
                    with self.assertRaisesRegex(pins.GuardError, "candidate differs"):
                        pins.main()
                    artifact.write_bytes(expected)
                    self.responses["git/ref/heads/master"]["object"]["sha"] = MERGED
                    with self.assertRaisesRegex(pins.GuardError, "master moved"):
                        pins.main()
                    self.assertEqual(pins.git("status", "--porcelain"), b"")
                    self.responses["git/ref/heads/master"]["object"]["sha"] = SOURCE
                    pins.main()
                self.assertEqual(pins.git("write-tree").decode().strip(), pins.rev(MERGED + "^{tree}"))
            finally:
                os.chdir(original)
