"""Prepare a review patch only. No PR writes, publication or deployment."""
import argparse
import difflib
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from urllib.request import Request, urlopen

from market_mcp_source_guard import GuardError, validate_source
from market_mcp_tag_guard import PACKAGE, ACCEPT, release_tag

REPO = "OwenTanzer/live-options-view"
PUBLISHER = ".github/workflows/publish-market-mcp-guide-525.yml"
SMOKE = ".github/scripts/market_mcp_525_smoke.cjs"
PROJECT = "ea9f4549-e34f-47cd-a09e-573b24d696a8"
PRODUCTION = "2dcc91a4-fafc-408f-bef8-e5ce24b2ec6a"
READER = "7222ee91-be95-4aea-843b-2ff1258e21da"
SHA = r"[0-9a-f]{40}"
HASH = r"[0-9a-f]{64}"


def require(ok, reason):
    if not ok:
        raise GuardError(reason)


def git(*args):
    return subprocess.check_output(["git", *args])


def rev(ref):
    return git("rev-parse", "--verify", ref).decode().strip()


def blob(sha, path):
    return git("show", f"{sha}:{path}")


def api(path):
    return json.loads(subprocess.check_output(
        ["gh", "api", "--hostname", "github.com", f"repos/{REPO}/{path}"], timeout=30))


def only(items, label):
    require(len(items) == 1, f"expected exactly one {label}")
    return items[0]


def reviewed_paths(sha, parent, tree):
    prs = api(f"commits/{sha}/pulls?per_page=100")
    pr = only([p for p in prs if p["merge_commit_sha"] == sha and p["merged_at"]
               and p["base"]["repo"]["full_name"] == REPO and p["base"]["ref"] == "master"],
              "merged master PR")
    require(pr["base"]["sha"] == parent, "merge base differs from first parent")
    head = pr["head"]["sha"]
    require(re.fullmatch(SHA, head) and api(f"git/commits/{head}")["tree"]["sha"] == tree,
            "merged tree differs from reviewed head")
    number = int(pr["number"])
    reviews = api(f"pulls/{number}/reviews?per_page=100")
    require(len(reviews) < 100, "ambiguous review history")
    decisions = {}
    for review in reviews:
        if review["state"] in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
            decisions[review["user"]["login"]] = review
    approval = decisions.get("ChejDevi")
    require(approval and pr["user"]["login"] != "ChejDevi"
            and approval["state"] == "APPROVED" and approval["commit_id"] == head
            and approval["submitted_at"] <= pr["merged_at"]
            and not any(r["state"] == "CHANGES_REQUESTED" for r in decisions.values()),
            "missing independent CM-32 approval on exact head or outstanding changes")
    files = api(f"pulls/{number}/files?per_page=100")
    require(0 < len(files) < 100, "empty or ambiguous PR file list")
    paths = []
    for f in files:
        name = f["filename"]
        require(re.fullmatch(r"market_mcp/[A-Za-z0-9_][A-Za-z0-9_.-]*", name)
                and f["status"] in ("added", "modified")
                and git("ls-tree", sha, "--", name).startswith(b"100644 blob ")
                and rev(f"{sha}:{name}") == f["sha"], "unexpected path, mode or blob")
        paths.append(name)
    actual = git("diff", "--no-renames", "--name-only", parent, sha).decode().splitlines()
    require(sorted(paths) == actual, "reviewed paths differ from merge")
    return actual


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def runtime(sha, workflow):
    # Parse just the existing literal file list, never evaluate shell syntax.
    block = only(re.findall(r"^          files=\(\n(.*?)^          \)$", workflow, re.M | re.S),
                 "runtime closure")
    names = []
    for word in block.split():
        match = re.fullmatch(r"([\w/.-]+)\{([\w,-]+)\}(\.js)", word)
        if match:
            prefix, choices, suffix = match.groups()
            names.extend(prefix + name + suffix for name in choices.split(","))
        else:
            names.append(word)
    require(len(names) == len(set(names)) == 27 and all(
        re.fullmatch(r"(?:market_mcp|site(?:/shared)?|market_data/overview)/[\w-]+\.(js|json)", n)
        for n in names), "review changed runtime closure manually")
    return {name: blob(sha, name) for name in sorted(names)}


def manifest(files, windows=False):
    lines = []
    for name, data in files.items():
        if windows and not (name.startswith("site/") and name.endswith(".js")):
            data = data.replace(b"\n", b"\r\n")
        lines.append(f"{sha256(data)}  {name}\n")
    return sha256("".join(lines).encode())


def field(workflow, name, pattern=SHA):
    return only(re.findall(rf"^  {name}: ({pattern})$", workflow, re.M), name)


def replace_once(text, pattern, replacement):
    result, count = re.subn(pattern, lambda _: replacement, text, flags=re.M)
    require(count == 1, "publisher template changed")
    return result


def render(sha, parent, tree, paths, rollback):
    require(re.fullmatch("sha256:" + HASH, rollback), "invalid rollback digest")
    workflow = blob(sha, PUBLISHER).decode()
    old = field(workflow, "SOURCE_SHA")
    require(sha != old and workflow.count(old) == 2, "already pinned or unexpected tag")
    require(f"      RELEASE_TAG: {old}-run-" in workflow, "unexpected release tag")
    require(field(workflow, "ROLLBACK", "sha256:" + HASH) != rollback, "stale rollback")
    workflow = workflow.replace(old, sha)
    for key, value, pattern in [("SOURCE_TREE", tree, SHA), ("ROLLBACK", rollback, "sha256:" + HASH)]:
        workflow = replace_once(workflow, rf"^  {key}: {pattern}$", f"  {key}: {value}")
    prefix = '          test "$(git -C source rev-parse HEAD^1)" = '
    workflow = replace_once(workflow, "^" + re.escape(prefix) + SHA + "$", prefix + parent)
    allow = " \\\n".join("            " + " ".join("--allow " + p for p in paths[i:i+2])
                         for i in range(0, len(paths), 2))
    workflow = replace_once(workflow, r"(?:^            --allow .+\n)+", allow + "\n")
    files = runtime(sha, workflow)
    guide = only(re.findall(rf"^Interface SHA-256 `({HASH})`$",
                            blob(sha, "market_mcp/GUIDE.md").decode(), re.M), "guide fingerprint")
    smoke = blob(sha, SMOKE).decode()
    for anchor, value in [("hash(manifest.join(''))", manifest(files)),
                          ("hash(reviewManifest.join(''))", manifest(files, True)),
                          ("guide.structuredContent.interface_sha256", guide)]:
        pattern = re.escape(anchor) + r",\n( +)'" + HASH + r"'\);"
        indent = only(re.findall(pattern, smoke), anchor)
        smoke = replace_once(smoke, pattern, f"{anchor},\n{indent}'{value}');")
    return {PUBLISHER: workflow, SMOKE: smoke}


def patch(sha, updates):
    return "".join(line for path, new in updates.items()
                   for line in difflib.unified_diff(blob(sha, path).decode().splitlines(True),
                                                   new.splitlines(True), "a/" + path, "b/" + path)).encode()


def previous_digest(sha):
    runs = api(f"actions/workflows/{Path(PUBLISHER).name}/runs?"
               "branch=master&event=workflow_dispatch&status=success&per_page=1")
    run = only(runs["workflow_runs"], "successful publication")
    prior = run["head_sha"]
    require(re.fullmatch(SHA, prior) and run["path"] == PUBLISHER
            and run["event"] == "workflow_dispatch" and run["head_branch"] == "master"
            and run["conclusion"] == "success", "unexpected previous run")
    git("merge-base", "--is-ancestor", prior, sha)
    require(all(blob(prior, path) == blob(sha, path) for path in (PUBLISHER, SMOKE)),
            "publisher differs from last successful dispatch")
    source = field(blob(prior, PUBLISHER).decode(), "SOURCE_SHA")
    tag = release_tag(str(run["id"]), str(run["run_attempt"]), source)
    # Anonymous public pull, never send the Actions token to the registry.
    with urlopen(f"https://ghcr.io/token?scope=repository:{PACKAGE}:pull&service=ghcr.io",
                 timeout=15) as response:
        token = json.load(response)["token"]
    request = Request(f"https://ghcr.io/v2/{PACKAGE}/manifests/{tag}",
                      headers={"Accept": ACCEPT, "Authorization": f"Bearer {token}"})
    with urlopen(request, timeout=15) as response:
        digest = "sha256:" + sha256(response.read(1_000_000))
        require(response.headers.get("Docker-Content-Digest") == digest, "registry digest mismatch")
    return digest


def check_live(status, digest):
    require(status["id"] == PROJECT, "unexpected Railway project")
    env = only([e["node"] for e in status["environments"]["edges"]
                if e["node"]["id"] == PRODUCTION], "production environment")
    service = only([s["node"] for s in env["serviceInstances"]["edges"]
                    if s["node"]["serviceId"] == READER], "reader")
    active = only(service["activeDeployments"], "active reader deployment")
    latest = service["latestDeployment"]
    require(service["source"]["image"] == f"ghcr.io/{PACKAGE}@{digest}"
            and latest["id"] == active["id"] and latest["status"] == "SUCCESS"
            and latest["meta"]["imageDigest"] == digest, "live rollback mismatch or transition")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--prepare", type=Path, help="write a new candidate patch outside the checkout")
    mode.add_argument("--apply", type=Path, help="recompute, verify live rollback and apply locally")
    args = parser.parse_args()
    sha = rev("HEAD")
    parent, tree = rev("HEAD^1"), rev("HEAD^{tree}")
    paths = reviewed_paths(sha, parent, tree)
    validate_source(".", sha, "refs/remotes/origin/master", paths)
    digest = previous_digest(sha)
    candidate = patch(sha, render(sha, parent, tree, paths, digest))
    subprocess.run(["git", "apply", "--check", "--cached", "-"], input=candidate, check=True)
    if args.apply:
        require(args.apply.read_bytes() == candidate, "candidate differs from recomputed patch")
        railway = shutil.which("railway")
        require(railway, "Railway CLI required for read-only production status")
        status = subprocess.check_output([railway, "status", "--project", PROJECT,
                                          "--environment", "production", "--json"], timeout=30)
        check_live(json.loads(status), digest)
    require(api("git/ref/heads/master")["object"]["sha"] == sha, "master moved, review manually")
    require(not api(f"pulls?state=open&base=master&head=OwenTanzer:reader-pins-{sha}"),
            "candidate PR already open")
    if args.prepare:
        require(Path.cwd() not in args.prepare.resolve().parents, "write outside the checkout")
        with args.prepare.open("xb") as out:
            out.write(candidate)
        print("Candidate only. Recheck the live rollback before review.")
    else:
        subprocess.run(["git", "apply", "--index", "-"], input=candidate, check=True)
        print("Staged locally for independent review. No PR, publication or deployment.")
    print(f"Source {sha}\nTree {tree}\nRollback {digest}\nPatch SHA-256 {sha256(candidate)}")


if __name__ == "__main__":
    try:
        main()
    except (GuardError, OSError, KeyError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"Reader pin preparation stopped: {exc}")
