"""One synthetic run using the incumbent spool format and private keys."""
import json
from datetime import datetime, timezone

from market_data.news import archive, config, reader
from market_data.news.normalize import iso, normalize_entry, sha256_hex
from .core import Profile, require


class VerifiedRun:
    """Expose only the four authoritative responses to the existing replay reader."""
    def __init__(self, objects):
        self.objects = objects

    def list(self, prefix):
        return [key for key in self.objects if key.startswith(prefix)]

    def get(self, key):
        return self.objects.get(key)


def restore(objects):
    history = reader.load_archive(VerifiedRun(objects), use_checkpoint=False)
    require(not history.problems and not history.uncommitted and len(history.runs) == 1,
            "restore failed")
    result = reader.as_of(history, history.runs[0]["committed_at"], mode="archive")
    require(len(result["items"]) == 1 and result["items"][0]["classification"],
            "restore revision unavailable")
    item = result["items"][0]
    return dict(revision_id=item["revision_id"], observed_at=item["observed_at"],
                archived_at=item["archived_at"], items=len(result["items"]))


def synthetic():
    """An exact allowlist, including payloads. No user-supplied News data."""
    started = datetime(2026, 11, 16, 12, tzinfo=timezone.utc)
    run = "20261116T120000Z-fixture1"
    source = config.Source("fixture", "Synthetic", "https://fixture.invalid", ())
    observation, _ = normalize_entry({"title": "Synthetic drain test", "guid": "fixture-1"},
                                     source, run, iso(started), config.config_digest(), {})
    classified = archive.classify_rules(observation, run, started)
    draft, blobs = archive._draft(run, "collect", started, started,
                                  [{"source_id": "fixture", "status": "ok"}],
                                  {"new_items": 1}, {}, [observation], [classified], "complete")
    draft["git_revision"] = "offline-fixture-v1"
    prefix = archive.run_prefix(draft["observation_date"], run)
    manifest = archive.encode_json(draft)
    objects = {prefix + name + ".jsonl.gz": body for name, body in blobs.items()}
    objects[prefix + "manifest.json"] = manifest
    # Deterministic fixture clock. This record is published only after the
    # manifest readback. No wall-clock availability claim for a real run.
    objects[prefix + "commit.json"] = archive.encode_json({
        "schema_version": config.COMMIT_SCHEMA, "run_id": run,
        "manifest_sha256": sha256_hex(manifest), "committed_at": "2026-11-16T12:00:01Z"})
    return Profile("mediaflow-synthetic-v1", run, "news-spool", prefix, objects, restore)


def local_names(profile):
    return {key: ("manifest.draft.json" if key.endswith("/manifest.json") else key.split("/")[-1])
            for key in profile.files if not key.endswith("/commit.json")}


def seed(profile, root):
    draft = json.loads(profile.files[profile.prefix + "manifest.json"])
    blobs = {name: profile.files[meta["key"]] for name, meta in draft["objects"].items()}
    archive.spool_run(root / profile.writer_mount, draft, blobs)
    (root / "private" / profile.prefix).mkdir(parents=True)
